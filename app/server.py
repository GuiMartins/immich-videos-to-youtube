"""API HTTP e entrega da interface."""
from __future__ import annotations

import json
import logging
import os
import queue
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import describe, detect
from . import youtube as yt
from .immich import ImmichClient, ImmichError
from .settings import Settings
from .state import Store
from .worker import Worker

log = logging.getLogger("server")

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
VIDEO_CACHE_TTL = 60.0


class App:
    """Cola entre a API, o worker e o estado."""

    def __init__(self, state_dir: str) -> None:
        os.makedirs(state_dir, exist_ok=True)
        self.state_dir = state_dir
        self.store = Store(os.path.join(state_dir, "state.db"))
        self.settings = Settings(self.store)
        self.worker = Worker(self.store, self.settings, state_dir)
        self._device: Dict[str, Any] = {}
        self._videos: Dict[str, Any] = {"ts": 0.0, "items": []}

    # ------------------------------------------------------------------ vídeos
    def video_list(self, force: bool = False) -> List[Dict]:
        agora = time.time()
        if not force and agora - self._videos["ts"] < VIDEO_CACHE_TTL and self._videos["items"]:
            return self._videos["items"]

        client = self.worker.client()
        if client is None:
            return []
        assets = self.worker.collect(client)
        estados = self.store.all_uploads()

        itens = []
        for asset in assets:
            registro = estados.get(asset["id"])
            motivo = self.worker.skip_reason(asset)
            if registro:
                estado = registro["status"]
            elif motivo:
                estado = "ignored"
            else:
                estado = "pending"
            exif = asset.get("exifInfo") or {}
            itens.append(
                {
                    "id": asset["id"],
                    "filename": asset.get("originalFileName", ""),
                    "title": (registro or {}).get("title")
                    or describe.build_title(
                        asset, self.settings.get("youtube", "keep_extension", False)
                    ),
                    "status": estado,
                    "reason": (registro or {}).get("last_error") or motivo or "",
                    "video_id": (registro or {}).get("video_id") or "",
                    "duration": describe.format_duration(asset.get("duration")),
                    "size": describe.format_size(exif.get("fileSizeInByte")),
                    "taken_at": asset.get("localDateTime") or asset.get("fileCreatedAt") or "",
                    "city": exif.get("city") or "",
                    "country": exif.get("country") or "",
                    "favorite": bool(asset.get("isFavorite")),
                }
            )
        self._videos = {"ts": agora, "items": itens}
        return itens

    def invalidate_videos(self) -> None:
        self._videos = {"ts": 0.0, "items": []}


def create_app(state_dir: Optional[str] = None) -> FastAPI:
    state_dir = state_dir or os.environ.get("STATE_DIR", "/data")
    ctx = App(state_dir)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        ctx.worker.start()
        ctx.worker.emit("info", "Serviço iniciado")
        yield
        ctx.worker.stop()

    api = FastAPI(title="Immich → YouTube", docs_url=None, redoc_url=None, lifespan=lifespan)
    api.state.ctx = ctx

    # ------------------------------------------------------------------ estado
    @api.get("/api/state")
    def get_state() -> Dict:
        immich = ctx.settings.section("immich")
        return {
            "setup": {
                "immich_connected": ctx.settings.immich_ready(),
                "immich_url": immich.get("url", ""),
                "youtube_configured": ctx.settings.youtube_configured(),
                "youtube_authorized": os.path.exists(
                    os.path.join(ctx.state_dir, "credentials.json")
                ),
                "onboarding_done": bool(ctx.settings.get("onboarding", "done", False)),
                "docker_socket": detect.docker_socket_available(),
            },
            "status": ctx.worker.status(),
            "settings": ctx.settings.public_data(),
        }

    @api.get("/api/logs")
    def get_logs(limit: int = Query(80, ge=1, le=500)) -> List[Dict]:
        return ctx.store.events(limit)

    @api.get("/api/stats")
    def get_stats() -> Dict:
        """Números do acompanhamento: total, ritmo e previsão de término."""
        estatisticas = ctx.store.stats()
        status = ctx.worker.status()
        itens = ctx.video_list()

        na_fila = len([v for v in itens if v["status"] == "pending"])
        por_dia = max(1, status["quota"]["uploads_per_day"])
        dias_restantes = -(-na_fila // por_dia) if na_fila else 0  # arredonda para cima
        previsao = ""
        if dias_restantes:
            # Hoje ainda cabem os que sobraram da cota; o resto vai para os próximos dias.
            faltam_hoje = min(na_fila, status["quota"]["remaining_uploads"])
            restante = na_fila - faltam_hoje
            dias = -(-restante // por_dia) if restante else 0
            previsao = (datetime.now(timezone.utc) + timedelta(days=dias)).isoformat()

        return {
            **estatisticas,
            "library_total": len(itens),
            "pending": na_fila,
            "ignored": len([v for v in itens if v["status"] in ("ignored", "skipped")]),
            "failed": len([v for v in itens if v["status"] == "failed"]),
            "uploads_per_day": por_dia,
            "days_left": dias_restantes,
            "estimated_finish": previsao,
        }

    @api.get("/api/history")
    def get_history(limit: int = Query(30, ge=1, le=200)) -> List[Dict]:
        return ctx.store.history(limit)

    @api.get("/api/events")
    def stream_events() -> StreamingResponse:
        def gerar():
            q = ctx.worker.subscribe()
            try:
                yield _sse("progress", ctx.worker.status())
                while True:
                    try:
                        mensagem = q.get(timeout=15)
                        yield _sse(mensagem["kind"], mensagem["data"])
                    except queue.Empty:
                        yield ": keep-alive\n\n"
            finally:
                ctx.worker.unsubscribe(q)

        return StreamingResponse(
            gerar(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ------------------------------------------------------------------ Immich
    @api.post("/api/immich/detect")
    def immich_detect() -> Dict:
        achado = detect.discover([ctx.settings.get("immich", "url", "")])
        if not achado:
            return {
                "found": False,
                "docker_socket": detect.docker_socket_available(),
            }
        return {"found": True, **achado.to_dict()}

    @api.post("/api/immich/connect")
    def immich_connect(payload: Dict = Body(...)) -> Dict:
        url = detect.normalize_url(str(payload.get("url", "")))
        chave = str(payload.get("api_key", "")).strip()
        if not url:
            raise HTTPException(400, "Informe o endereço do Immich.")
        if not chave:
            chave = ctx.settings.get("immich", "api_key", "")
        if not chave:
            raise HTTPException(400, "Informe a chave de API do Immich.")

        client = ImmichClient(url, chave)
        try:
            client.ping()
        except ImmichError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(400, f"Não consegui falar com o Immich: {exc}") from exc

        ctx.settings.update({"immich": {"url": url, "api_key": chave}})
        ctx.invalidate_videos()
        ctx.worker.emit("success", f"Immich conectado em {url}")

        try:
            total = len(ctx.worker.collect(client))
        except Exception:  # noqa: BLE001
            total = 0
        return {"ok": True, "url": url, "videos": total}

    @api.get("/api/immich/albums")
    def immich_albums() -> List[Dict]:
        client = ctx.worker.client()
        if client is None:
            raise HTTPException(400, "Immich não conectado.")
        try:
            return [
                {
                    "id": a["id"],
                    "name": a.get("albumName", ""),
                    "count": a.get("assetCount", 0),
                }
                for a in client.list_albums()
            ]
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(400, f"Falha ao listar álbuns: {exc}") from exc

    # ----------------------------------------------------------------- YouTube
    @api.post("/api/youtube/start")
    def youtube_start(payload: Dict = Body(...)) -> Dict:
        client_id = str(payload.get("client_id", "")).strip()
        client_secret = str(payload.get("client_secret", "")).strip()
        if not client_id or not client_secret:
            raise HTTPException(400, "Preencha o Client ID e o Client Secret.")

        ctx.settings.update(
            {"youtube": {"client_id": client_id, "client_secret": client_secret}}
        )
        try:
            dados = yt.start_device_flow(client_id)
        except yt.AuthError as exc:
            raise HTTPException(400, str(exc)) from exc

        ctx._device = {
            "device_code": dados["device_code"],
            "interval": int(dados.get("interval", 5)),
            "expires_at": time.time() + int(dados.get("expires_in", 1800)),
        }
        return {
            "user_code": dados["user_code"],
            "verification_url": dados.get("verification_url")
            or dados.get("verification_uri", "https://www.google.com/device"),
            "interval": ctx._device["interval"],
            "expires_in": int(dados.get("expires_in", 1800)),
        }

    @api.post("/api/youtube/poll")
    def youtube_poll() -> Dict:
        if not ctx._device:
            raise HTTPException(400, "Nenhuma autorização em andamento.")
        if time.time() > ctx._device["expires_at"]:
            ctx._device = {}
            raise HTTPException(400, "O código expirou. Gere um novo.")
        try:
            resultado = yt.poll_device_flow(
                ctx.settings.get("youtube", "client_id", ""),
                ctx.settings.get("youtube", "client_secret", ""),
                ctx._device["device_code"],
                os.path.join(ctx.state_dir, "credentials.json"),
            )
        except yt.AuthError as exc:
            ctx._device = {}
            raise HTTPException(400, str(exc)) from exc

        if resultado["status"] == "authorized":
            ctx._device = {}
            canal = _channel_title(ctx)
            ctx.worker.emit("success", f"Canal do YouTube autorizado: {canal}")
            ctx.worker.trigger()
            return {"status": "authorized", "channel": canal}
        return resultado

    @api.get("/api/youtube/account")
    def youtube_account() -> Dict:
        caminho = os.path.join(ctx.state_dir, "credentials.json")
        if not os.path.exists(caminho):
            return {"authorized": False}
        return {"authorized": True, "channel": _channel_title(ctx)}

    @api.delete("/api/youtube/account")
    def youtube_forget() -> Dict:
        caminho = os.path.join(ctx.state_dir, "credentials.json")
        if os.path.exists(caminho):
            os.remove(caminho)
        ctx.worker.emit("warn", "Autorização do YouTube removida.")
        return {"ok": True}

    # ---------------------------------------------------------------- vídeos
    @api.get("/api/videos")
    def videos(
        status: str = Query("all"),
        limit: int = Query(60, ge=1, le=500),
        offset: int = Query(0, ge=0),
        refresh: bool = Query(False),
    ) -> Dict:
        itens = ctx.video_list(force=refresh)
        if status != "all":
            itens = [v for v in itens if v["status"] == status]
        return {
            "total": len(itens),
            "items": itens[offset : offset + limit],
        }

    @api.get("/api/videos/{asset_id}/thumb")
    def thumb(asset_id: str) -> Response:
        client = ctx.worker.client()
        if client is None:
            raise HTTPException(404, "Immich não conectado.")
        try:
            dados = client.thumbnail(asset_id)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(404, str(exc)) from exc
        return Response(
            content=dados,
            media_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @api.get("/api/videos/{asset_id}/preview")
    def preview(asset_id: str) -> Dict:
        client = ctx.worker.client()
        if client is None:
            raise HTTPException(400, "Immich não conectado.")
        try:
            meta = ctx.worker.build_metadata({"id": asset_id}, client)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(404, f"Vídeo não encontrado: {exc}") from exc
        return {"title": meta["title"], "description": meta["description"]}

    @api.get("/api/videos/{asset_id}/detail")
    def video_detail(asset_id: str) -> Dict:
        """Tudo sobre um vídeo: metadados, o que será publicado e o histórico."""
        client = ctx.worker.client()
        if client is None:
            raise HTTPException(400, "Immich não conectado.")
        try:
            asset = client.asset_detail(asset_id)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(404, f"Vídeo não encontrado: {exc}") from exc

        yt_cfg = ctx.settings.section("youtube")
        albuns = client.albums_of_asset(asset_id)
        registro = ctx.store.get(asset_id)
        exif = asset.get("exifInfo") or {}
        return {
            "id": asset_id,
            "filename": asset.get("originalFileName", ""),
            "title": describe.build_title(asset, yt_cfg.get("keep_extension", False)),
            "description": describe.build_description(
                asset, albuns, yt_cfg.get("blocks"), yt_cfg.get("footer", "")
            ),
            "status": registro["status"] if registro else "pending",
            "video_id": (registro["video_id"] if registro else "") or "",
            "attempts": registro["attempts"] if registro else 0,
            "last_error": (registro["last_error"] if registro else "") or "",
            "updated_at": (registro["updated_at"] if registro else "") or "",
            "skip_reason": ctx.worker.skip_reason(asset) or "",
            "meta": {
                "taken_at": asset.get("localDateTime") or asset.get("fileCreatedAt") or "",
                "duration": describe.format_duration(asset.get("duration")),
                "size": describe.format_size(exif.get("fileSizeInByte")),
                "resolution": (
                    f"{exif.get('exifImageWidth')}x{exif.get('exifImageHeight')}"
                    if exif.get("exifImageWidth")
                    else ""
                ),
                "camera": " ".join(filter(None, [exif.get("make"), exif.get("model")])),
                "location": describe.location_line(exif),
                "people": describe.people_names(asset),
                "tags": describe.tag_names(asset),
                "albums": [a.get("albumName", "") for a in albuns],
                "favorite": bool(asset.get("isFavorite")),
            },
        }

    @api.get("/api/preview/sample")
    def preview_sample() -> Dict:
        """Mostra como ficará a descrição, usando o primeiro vídeo pendente."""
        client = ctx.worker.client()
        if client is None:
            raise HTTPException(400, "Immich não conectado.")
        itens = ctx.video_list()
        if not itens:
            raise HTTPException(404, "Nenhum vídeo no Immich.")
        alvo = next((v for v in itens if v["status"] == "pending"), itens[0])
        meta = ctx.worker.build_metadata({"id": alvo["id"]}, client)
        return {
            "filename": alvo["filename"],
            "title": meta["title"],
            "description": meta["description"],
        }

    # ------------------------------------------------------------- ajustes
    @api.get("/api/settings")
    def get_settings() -> Dict:
        return ctx.settings.public_data()

    @api.put("/api/settings")
    def put_settings(patch: Dict = Body(...)) -> Dict:
        # Campos de segredo em branco não apagam o que já está salvo.
        limpo = {k: v for k, v in patch.items() if isinstance(v, dict)}
        for secao, chave in (("immich", "api_key"), ("youtube", "client_secret")):
            if secao in limpo and not str(limpo[secao].get(chave, "") or "").strip():
                limpo[secao].pop(chave, None)
        for secao in ("immich", "youtube"):
            limpo.get(secao, {}).pop("api_key_set", None)
            limpo.get(secao, {}).pop("client_secret_set", None)

        ctx.settings.update(limpo)
        # O nível de log vale na hora, sem reiniciar o container.
        nivel = str(ctx.settings.get("advanced", "log_level", "INFO")).upper()
        logging.getLogger().setLevel(getattr(logging, nivel, logging.INFO))
        ctx.invalidate_videos()
        ctx.worker.trigger()
        return ctx.settings.public_data()

    @api.post("/api/settings/onboarding-done")
    def finish_onboarding() -> Dict:
        ctx.settings.update({"onboarding": {"done": True}})
        ctx.worker.trigger()
        return {"ok": True}

    # ---------------------------------------------------------------- controle
    @api.post("/api/sync/now")
    def sync_now() -> Dict:
        ctx.invalidate_videos()
        ctx.worker.trigger()
        ctx.worker.emit("info", "Sincronização solicitada manualmente.")
        return {"ok": True}

    @api.post("/api/sync/pause")
    def sync_pause(payload: Dict = Body(...)) -> Dict:
        pausado = bool(payload.get("paused", True))
        ctx.settings.update({"schedule": {"paused": pausado}})
        ctx.worker.emit("info", "Envios pausados." if pausado else "Envios retomados.")
        if not pausado:
            ctx.worker.trigger()
        return {"paused": pausado}

    @api.post("/api/uploads/retry-failed")
    def retry_failed() -> Dict:
        quantos = ctx.store.reset_failures()
        ctx.invalidate_videos()
        ctx.worker.trigger()
        ctx.worker.emit("info", f"{quantos} vídeo(s) voltaram para a fila.")
        return {"reset": quantos}

    # ------------------------------------------------------------- interface
    if os.path.isdir(WEB_DIR):
        api.mount("/assets", StaticFiles(directory=os.path.join(WEB_DIR, "assets")), name="assets")

        @api.get("/")
        def index() -> FileResponse:
            return FileResponse(os.path.join(WEB_DIR, "index.html"))

        @api.get("/favicon.svg")
        def favicon() -> FileResponse:
            return FileResponse(os.path.join(WEB_DIR, "assets", "icon.svg"))

    return api


def _channel_title(ctx: App) -> str:
    try:
        creds = yt.load_credentials(
            os.path.join(ctx.state_dir, "credentials.json"),
            ctx.settings.get("youtube", "client_id", ""),
            ctx.settings.get("youtube", "client_secret", ""),
        )
        return yt.YouTubeUploader(creds).channel_title()
    except Exception as exc:  # noqa: BLE001
        log.debug("Não consegui ler o canal: %s", exc)
        return ""


def _sse(kind: str, data: Any) -> str:
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
