"""Motor de sincronização: roda em segundo plano e reporta progresso ao vivo."""
from __future__ import annotations

import logging
import os
import queue
import shutil
import threading
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional

from . import describe, detect
from . import youtube as yt
from .immich import ImmichClient, ImmichError, parse_duration
from .settings import Settings
from .state import Store, quota_resets_at

log = logging.getLogger("worker")

PHASE_IDLE = "idle"
PHASE_SCANNING = "scanning"
PHASE_DOWNLOADING = "downloading"
PHASE_UPLOADING = "uploading"
PHASE_PAUSED = "paused"
PHASE_BLOCKED = "blocked"

BLOCK_IMMICH = "immich_missing"
BLOCK_YOUTUBE = "youtube_missing"
BLOCK_YOUTUBE_EXPIRED = "youtube_expired"
BLOCK_QUOTA = "quota_exhausted"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RateMeter:
    """Velocidade média suavizada, para mostrar MB/s e tempo restante."""

    def __init__(self, smoothing: float = 0.3) -> None:
        self.smoothing = smoothing
        self.reset()

    def reset(self) -> None:
        self._t = time.time()
        self._bytes = 0
        self.speed = 0.0

    def update(self, bytes_done: int) -> float:
        agora = time.time()
        dt = agora - self._t
        if dt < 0.75:
            return self.speed
        instantanea = max(0.0, (bytes_done - self._bytes) / dt)
        self.speed = (
            instantanea if self.speed == 0 else
            self.smoothing * instantanea + (1 - self.smoothing) * self.speed
        )
        self._t, self._bytes = agora, bytes_done
        return self.speed

    def eta(self, bytes_done: int, bytes_total: int) -> int:
        if not bytes_total or self.speed <= 0 or bytes_done >= bytes_total:
            return 0
        return int((bytes_total - bytes_done) / self.speed)


class Worker:
    def __init__(self, store: Store, settings: Settings, state_dir: str) -> None:
        self.store = store
        self.settings = settings
        self.state_dir = state_dir
        self.tmp_dir = os.path.join(state_dir, "tmp")

        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._subscribers: List[queue.Queue] = []
        self._sub_lock = threading.Lock()
        self._client: Optional[ImmichClient] = None
        self._client_key = ""

        self._rate = RateMeter()
        self._progress: Dict = {
            "phase": PHASE_IDLE,
            "blocked": "",
            "asset_id": "",
            "filename": "",
            "title": "",
            "percent": 0.0,
            "bytes_done": 0,
            "bytes_total": 0,
            "speed_bps": 0.0,
            "eta_seconds": 0,
            "started_at": "",
            "attempt": 0,
            "queue_index": 0,
            "queue_total": 0,
            "next_run_at": "",
            "last_run_at": "",
            "pending": 0,
            "scanned": 0,
            "sent_this_run": 0,
        }
        self._last_emit = 0.0

    # ------------------------------------------------------------------ eventos
    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=100)
        with self._sub_lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._sub_lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def _broadcast(self, kind: str, payload: Dict) -> None:
        message = {"kind": kind, "data": payload}
        with self._sub_lock:
            targets = list(self._subscribers)
        for q in targets:
            try:
                q.put_nowait(message)
            except queue.Full:
                pass

    def emit(self, level: str, message: str) -> None:
        entry = self.store.add_event(level, message)
        log.log(logging.WARNING if level in ("warn", "error") else logging.INFO, message)
        self._broadcast("log", entry)

    def _set_progress(self, **fields) -> None:
        self._progress.update(fields)
        now = time.time()
        # Progresso de bytes é ruidoso: no máximo dois avisos por segundo.
        if fields.get("phase") or now - self._last_emit > 0.5:
            self._last_emit = now
            self._broadcast("progress", self.status())

    # ------------------------------------------------------------------- estado
    def status(self) -> Dict:
        counts = self.store.counts()
        quota_limit = int(self.settings.get("schedule", "daily_quota", 10000))
        used = self.store.quota_used()
        por_dia = max(1, quota_limit // yt.COST_VIDEO_INSERT)
        por_rodada = int(self.settings.get("schedule", "max_per_run", 0) or 0)
        if por_rodada:
            rodadas_por_dia = max(
                1, (24 * 60) // max(1, int(self.settings.get("schedule", "interval_minutes", 360)))
            )
            por_dia = min(por_dia, por_rodada * rodadas_por_dia)

        return {
            **self._progress,
            "paused": bool(self.settings.get("schedule", "paused", False)),
            "counts": {
                "done": counts.get("done", 0),
                "failed": counts.get("failed", 0),
                "skipped": counts.get("skipped", 0),
            },
            "quota": {
                "used": used,
                "limit": quota_limit,
                "cost_per_upload": yt.COST_VIDEO_INSERT,
                "remaining_uploads": max(0, quota_limit - used) // yt.COST_VIDEO_INSERT,
                "resets_at": quota_resets_at(),
                "uploads_per_day": por_dia,
            },
        }

    # ------------------------------------------------------------------ Immich
    def client(self) -> Optional[ImmichClient]:
        """Cliente do Immich já configurado, ou None se ainda não dá para usar."""
        immich = self.settings.section("immich")
        url, key = immich.get("url", ""), immich.get("api_key", "")
        if not url or not key:
            return None
        timeout = int(self.settings.get("advanced", "immich_timeout", 60))
        cache_key = f"{url}|{key}|{timeout}"
        if self._client is None or self._client_key != cache_key:
            self._client = ImmichClient(url, key, timeout)
            self._client_key = cache_key
        return self._client

    def autodetect(self) -> Optional[dict]:
        """Procura o Immich e grava a URL encontrada, se ainda não houver uma."""
        immich = self.settings.section("immich")
        if not immich.get("auto_detect", True):
            return None
        found = detect.discover([immich.get("url", "")])
        if not found:
            return None
        if found.url != immich.get("url"):
            self.settings.update({"immich": {"url": found.url}})
            self.emit("info", f"Immich encontrado em {found.url} ({found.source})")
        return found.to_dict()

    # ------------------------------------------------------------------- seleção
    def collect(self, client: ImmichClient) -> List[Dict]:
        sel = self.settings.section("selection")
        if sel.get("album_ids") or sel.get("album_names"):
            album_ids = client.resolve_album_ids(
                sel.get("album_ids", []), sel.get("album_names", [])
            )
            assets = list(client.videos_from_albums(album_ids))
        else:
            assets = list(
                client.search_videos(
                    only_favorites=sel.get("only_favorites", False),
                    include_archived=sel.get("include_archived", False),
                    taken_after=_iso_date(sel.get("taken_after")),
                    taken_before=_iso_date(sel.get("taken_before")),
                    order="asc" if sel.get("oldest_first", True) else "desc",
                )
            )
        assets.sort(
            key=lambda a: a.get("localDateTime") or a.get("fileCreatedAt") or "",
            reverse=not sel.get("oldest_first", True),
        )
        return assets

    def skip_reason(self, asset: Dict) -> Optional[str]:
        sel = self.settings.section("selection")
        exif = asset.get("exifInfo") or {}
        minimo = int(sel.get("min_duration_seconds", 0) or 0)
        if minimo:
            duracao = parse_duration(asset.get("duration"))
            if duracao and duracao < minimo:
                return f"duração de {duracao:.0f}s abaixo do mínimo"
        tamanho = exif.get("fileSizeInByte") or 0
        piso = float(sel.get("min_file_size_mb", 0) or 0)
        if piso and tamanho and tamanho < piso * 1024**2:
            return f"arquivo de {tamanho / 1024**2:.1f} MB abaixo do mínimo"
        limite = float(sel.get("max_file_size_gb", 100) or 100)
        if tamanho and tamanho > limite * 1024**3:
            return f"arquivo de {tamanho / 1024**3:.1f} GB acima do limite"
        if sel.get("only_favorites") and not asset.get("isFavorite"):
            return "não está nos favoritos"
        if not sel.get("include_archived") and asset.get("isArchived"):
            return "arquivado no Immich"
        return None

    # ------------------------------------------------------------------- ciclo
    def run_cycle(self) -> None:
        if self.settings.get("schedule", "paused", False):
            self._set_progress(phase=PHASE_PAUSED, blocked="")
            return

        client = self.client()
        if client is None:
            self.autodetect()
            client = self.client()
        if client is None:
            self._set_progress(phase=PHASE_BLOCKED, blocked=BLOCK_IMMICH)
            return

        if not self.settings.youtube_configured() or not os.path.exists(
            os.path.join(self.state_dir, "credentials.json")
        ):
            self._set_progress(phase=PHASE_BLOCKED, blocked=BLOCK_YOUTUBE)
            return

        self._set_progress(phase=PHASE_SCANNING, blocked="", percent=0.0)
        try:
            assets = self.collect(client)
        except ImmichError as exc:
            self.emit("error", f"Falha ao listar os vídeos: {exc}")
            self._set_progress(phase=PHASE_BLOCKED, blocked=BLOCK_IMMICH)
            return

        max_attempts = int(self.settings.get("schedule", "max_attempts", 3))
        pending = [
            a
            for a in assets
            if not self.store.is_done(a["id"]) and self.store.should_retry(a["id"], max_attempts)
        ]
        self._set_progress(scanned=len(assets), pending=len(pending))
        self.emit("info", f"{len(assets)} vídeo(s) no Immich, {len(pending)} pendente(s)")

        if not pending:
            self._set_progress(phase=PHASE_IDLE)
            return

        quota_limit = int(self.settings.get("schedule", "daily_quota", 10000))
        cabem = self.store.quota_remaining(quota_limit) // yt.COST_VIDEO_INSERT
        if cabem <= 0:
            self.emit("warn", "Cota diária do YouTube esgotada. Continuo amanhã.")
            self._set_progress(phase=PHASE_BLOCKED, blocked=BLOCK_QUOTA)
            return

        limite = cabem
        por_rodada = int(self.settings.get("schedule", "max_per_run", 0) or 0)
        if por_rodada:
            limite = min(limite, por_rodada)

        try:
            creds = yt.load_credentials(
                os.path.join(self.state_dir, "credentials.json"),
                self.settings.get("youtube", "client_id", ""),
                self.settings.get("youtube", "client_secret", ""),
            )
            uploader = yt.YouTubeUploader(
                creds, int(self.settings.get("advanced", "chunk_size_mb", 16))
            )
        except yt.AuthError as exc:
            # O arquivo existe, então já houve autorização: ela caducou ou foi revogada.
            # Projetos que ficam em "Testes" no Google derrubam o token a cada 7 dias.
            self.emit(
                "error",
                f"A autorização do YouTube não vale mais ({exc}). Refaça em Ajustes — e, se o "
                "projeto no Google ainda estiver em modo de teste, publique-o para não vencer "
                "de novo em 7 dias.",
            )
            self._set_progress(phase=PHASE_BLOCKED, blocked=BLOCK_YOUTUBE_EXPIRED)
            return

        enviados = 0
        self._set_progress(queue_total=min(limite, len(pending)), queue_index=0, sent_this_run=0)
        for asset in pending:
            if self._stop.is_set() or self.settings.get("schedule", "paused", False):
                break
            if enviados >= limite:
                break
            self._set_progress(queue_index=enviados + 1)

            motivo = self.skip_reason(asset)
            if motivo:
                self.store.mark_skipped(asset["id"], motivo, asset.get("originalFileName", ""))
                self.emit("info", f"Pulei {asset.get('originalFileName')}: {motivo}")
                continue

            try:
                self.process(asset, client, uploader)
                enviados += 1
                self._set_progress(
                    pending=max(0, self._progress["pending"] - 1), sent_this_run=enviados
                )
            except yt.QuotaExceeded:
                self.emit("warn", "O YouTube recusou por cota. Paro por hoje.")
                self.store.quota_add(quota_limit)
                self._set_progress(phase=PHASE_BLOCKED, blocked=BLOCK_QUOTA)
                return
            except yt.AuthError as exc:
                # Autorização caiu no meio do caminho: o vídeo não tem culpa,
                # então não gasta tentativa dele.
                self.emit("error", f"{exc} Refaça a autorização em Ajustes.")
                self._set_progress(phase=PHASE_BLOCKED, blocked=BLOCK_YOUTUBE_EXPIRED)
                return
            except Exception as exc:  # noqa: BLE001 - um vídeo ruim não derruba a fila
                log.exception("Falha ao enviar %s", asset.get("originalFileName"))
                self.store.mark_failed(asset["id"], str(exc), asset.get("originalFileName", ""))
                self.emit("error", f"Falhou {asset.get('originalFileName')}: {exc}")

        self._set_progress(
            phase=PHASE_IDLE,
            percent=0.0,
            filename="",
            asset_id="",
            title="",
            speed_bps=0.0,
            eta_seconds=0,
            queue_index=0,
            queue_total=0,
        )
        self.emit("info", f"Rodada concluída: {enviados} envio(s).")

    # ----------------------------------------------------------------- upload
    def build_metadata(self, asset: Dict, client: ImmichClient) -> Dict:
        """Junta detalhe do asset + álbuns e monta título e descrição."""
        yt_cfg = self.settings.section("youtube")
        detalhe = asset
        try:
            detalhe = client.asset_detail(asset["id"])
        except Exception:  # noqa: BLE001 - sem detalhe, seguimos com o que temos
            log.debug("Sem detalhe para %s, usando os dados da busca", asset["id"])
        albuns = client.albums_of_asset(asset["id"]) if yt_cfg.get("blocks", {}).get("albums") else []
        return {
            "title": describe.build_title(detalhe, yt_cfg.get("keep_extension", False)),
            "description": describe.build_description(
                detalhe, albuns, yt_cfg.get("blocks"), yt_cfg.get("footer", "")
            ),
            "asset": detalhe,
        }

    def process(self, asset: Dict, client: ImmichClient, uploader: yt.YouTubeUploader) -> None:
        meta = self.build_metadata(asset, client)
        filename = asset.get("originalFileName") or asset["id"]
        exif = (meta["asset"].get("exifInfo") or {})
        esperado = int(exif.get("fileSizeInByte") or 0)

        os.makedirs(self.tmp_dir, exist_ok=True)
        livre = shutil.disk_usage(self.tmp_dir).free
        if esperado and livre < esperado * 1.1:
            raise RuntimeError(
                f"Espaço insuficiente: {livre / 1024**3:.1f} GB livres para "
                f"um arquivo de {esperado / 1024**3:.1f} GB"
            )

        destino = os.path.join(
            self.tmp_dir, f"{asset['id']}{os.path.splitext(filename)[1] or '.mp4'}"
        )
        registro = self.store.get(asset["id"])
        self._rate.reset()
        self._set_progress(
            phase=PHASE_DOWNLOADING,
            asset_id=asset["id"],
            filename=filename,
            title=meta["title"],
            percent=0.0,
            bytes_done=0,
            bytes_total=esperado,
            speed_bps=0.0,
            eta_seconds=0,
            started_at=_now_iso(),
            attempt=(registro["attempts"] if registro else 0) + 1,
        )
        self.emit("info", f"Baixando {filename}")

        try:
            def no_download(feitos: int, total: int) -> None:
                alvo = total or esperado
                velocidade = self._rate.update(feitos)
                self._set_progress(
                    bytes_done=feitos,
                    bytes_total=alvo,
                    percent=(feitos / alvo * 100) if alvo else 0.0,
                    speed_bps=velocidade,
                    eta_seconds=self._rate.eta(feitos, alvo),
                )

            tamanho = client.download_original(asset["id"], destino, on_progress=no_download)

            self._rate.reset()
            self._set_progress(
                phase=PHASE_UPLOADING,
                percent=0.0,
                bytes_done=0,
                bytes_total=tamanho,
                speed_bps=0.0,
                eta_seconds=0,
            )
            self.emit("info", f"Enviando {filename} como “{meta['title']}”")

            def no_upload(fracao: float) -> None:
                feitos = int(fracao * tamanho)
                velocidade = self._rate.update(feitos)
                self._set_progress(
                    percent=fracao * 100,
                    bytes_done=feitos,
                    speed_bps=velocidade,
                    eta_seconds=self._rate.eta(feitos, tamanho),
                )

            yt_cfg = self.settings.section("youtube")
            video_id = uploader.upload(
                destino,
                title=meta["title"],
                description=meta["description"],
                tags=yt_cfg.get("tags", []),
                category_id=yt_cfg.get("category_id", "22"),
                privacy_status=yt_cfg.get("privacy", "private"),
                made_for_kids=yt_cfg.get("made_for_kids", False),
                default_language=yt_cfg.get("default_language", "pt-BR"),
                recording_date=_recording_date(meta["asset"]),
                on_progress=no_upload,
            )
            self.store.quota_add(yt.COST_VIDEO_INSERT)
            self.store.mark_done(
                asset["id"],
                video_id,
                meta["title"],
                filename,
                size_bytes=tamanho,
                duration=meta["asset"].get("duration") or "",
            )
            self.emit("success", f"Enviado: {meta['title']} → youtu.be/{video_id}")

            playlist = yt_cfg.get("playlist_id", "")
            if playlist:
                uploader.add_to_playlist(video_id, playlist)
                self.store.quota_add(yt.COST_PLAYLIST_INSERT)
        finally:
            if os.path.exists(destino):
                try:
                    os.remove(destino)
                except OSError:
                    log.warning("Não consegui apagar o temporário %s", destino)

    # -------------------------------------------------------------------- loop
    def _loop(self) -> None:
        while not self._stop.is_set():
            inicio = time.time()
            try:
                self.run_cycle()
            except Exception:  # noqa: BLE001
                log.exception("Erro inesperado no ciclo")
                self.emit("error", "Erro inesperado no ciclo (veja os logs do container)")

            intervalo = max(1, int(self.settings.get("schedule", "interval_minutes", 360)))
            espera = max(60.0, intervalo * 60 - (time.time() - inicio))
            proxima = datetime.fromtimestamp(time.time() + espera, timezone.utc)
            self._set_progress(last_run_at=_now_iso(), next_run_at=proxima.isoformat())

            self._wake.clear()
            self._wake.wait(timeout=espera)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="sync", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def trigger(self) -> None:
        """Pede uma rodada agora."""
        self._wake.set()


def _iso_date(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    return f"{value}T00:00:00.000Z" if len(value) == 10 else value


def _recording_date(asset: Dict) -> Optional[str]:
    dt = describe.asset_datetime(asset)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None
