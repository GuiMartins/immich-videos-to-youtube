"""Sincroniza vídeos do Immich para o YouTube."""
from __future__ import annotations

import argparse
import logging
import os
import re
import shutil
import signal
import sys
import time
from datetime import datetime
from typing import Dict, Iterable, List, Optional

from . import youtube as yt
from .config import Config, ConfigError, load_config, parse_optional_date
from .immich import ImmichClient, ImmichError, parse_duration
from .state import Store

log = logging.getLogger("immich2yt")

_stop = False


def _handle_signal(signum, _frame) -> None:
    global _stop
    _stop = True
    log.info("Sinal %s recebido, encerrando após a etapa atual.", signum)


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:  # pragma: no cover - formatação tolerante
        return ""


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logging.getLogger("googleapiclient.discovery_cache").setLevel(logging.ERROR)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


# ------------------------------------------------------------------ metadados
def _asset_datetime(asset: Dict) -> Optional[datetime]:
    raw = asset.get("localDateTime") or asset.get("fileCreatedAt")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def build_context(asset: Dict) -> Dict[str, str]:
    exif = asset.get("exifInfo") or {}
    filename = asset.get("originalFileName") or asset["id"]
    dt = _asset_datetime(asset)
    return {
        "filename": filename,
        "basename": os.path.splitext(filename)[0],
        "id": asset["id"],
        "date": dt.strftime("%d/%m/%Y") if dt else "",
        "date_iso": dt.strftime("%Y-%m-%d") if dt else "",
        "time": dt.strftime("%H:%M") if dt else "",
        "datetime": dt.strftime("%d/%m/%Y %H:%M") if dt else "",
        "year": dt.strftime("%Y") if dt else "",
        "month": dt.strftime("%m") if dt else "",
        "description": (exif.get("description") or "").strip(),
        "city": exif.get("city") or "",
        "state": exif.get("state") or "",
        "country": exif.get("country") or "",
        "camera": " ".join(filter(None, [exif.get("make"), exif.get("model")])),
        "duration": asset.get("duration") or "",
    }


def render(template: str, context: Dict[str, str]) -> str:
    text = template.format_map(_SafeDict(context))
    # Limpa linhas vazias sobrando quando um placeholder veio em branco.
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text


def recording_date(asset: Dict) -> Optional[str]:
    dt = _asset_datetime(asset)
    if not dt:
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------- seleção
def collect_videos(client: ImmichClient, cfg: Config) -> List[Dict]:
    if cfg.album_ids or cfg.album_names:
        album_ids = client.resolve_album_ids(cfg.album_ids, cfg.album_names)
        log.info("Buscando vídeos em %d álbum(ns)", len(album_ids))
        assets = list(client.videos_from_albums(album_ids))
    else:
        log.info("Buscando todos os vídeos da biblioteca")
        assets = list(
            client.search_videos(
                only_favorites=cfg.only_favorites,
                include_archived=cfg.include_archived,
                taken_after=parse_optional_date(cfg.taken_after),
                taken_before=parse_optional_date(cfg.taken_before),
                order="asc" if cfg.oldest_first else "desc",
            )
        )
    assets.sort(
        key=lambda a: a.get("localDateTime") or a.get("fileCreatedAt") or "",
        reverse=not cfg.oldest_first,
    )
    return assets


def filter_asset(asset: Dict, cfg: Config) -> Optional[str]:
    """Devolve o motivo para pular o asset, ou None se ele deve ser enviado."""
    exif = asset.get("exifInfo") or {}
    if cfg.min_duration_seconds:
        duration = parse_duration(asset.get("duration"))
        if duration and duration < cfg.min_duration_seconds:
            return f"duração {duration:.0f}s < {cfg.min_duration_seconds}s"
    size = exif.get("fileSizeInByte") or 0
    if size and size > cfg.max_file_size_gb * 1024**3:
        return f"arquivo de {size / 1024**3:.1f} GB acima do limite"
    if cfg.only_favorites and not asset.get("isFavorite"):
        return "não é favorito"
    if not cfg.include_archived and asset.get("isArchived"):
        return "arquivado no Immich"
    return None


# ------------------------------------------------------------------- execução
def run_once(cfg: Config, store: Store, client: ImmichClient) -> None:
    assets = collect_videos(client, cfg)
    log.info("%d vídeo(s) encontrados no Immich", len(assets))

    pending = []
    for asset in assets:
        if store.is_done(asset["id"]):
            continue
        if not store.should_retry(asset["id"], cfg.max_attempts):
            continue
        pending.append(asset)

    log.info("%d vídeo(s) pendentes de envio", len(pending))
    if not pending:
        return

    remaining_quota = store.quota_remaining(cfg.daily_quota_units)
    possible = remaining_quota // yt.COST_VIDEO_INSERT
    if possible <= 0:
        log.warning(
            "Cota diária do YouTube esgotada (%d/%d unidades). Tentando de novo depois.",
            store.quota_used(),
            cfg.daily_quota_units,
        )
        return
    log.info(
        "Cota: %d/%d unidades usadas hoje → cabem %d upload(s)",
        store.quota_used(),
        cfg.daily_quota_units,
        possible,
    )

    limit = possible
    if cfg.max_uploads_per_run:
        limit = min(limit, cfg.max_uploads_per_run)

    uploader = None
    if not cfg.dry_run:
        creds = yt.load_credentials(cfg.credentials_path, cfg.client_id, cfg.client_secret)
        uploader = yt.YouTubeUploader(creds, cfg.chunk_size_mb)
        log.info("Enviando para o canal: %s", uploader.channel_title())

    sent = 0
    for asset in pending:
        if _stop:
            break
        if sent >= limit:
            log.info("Limite desta execução atingido (%d upload(s)).", sent)
            break

        reason = filter_asset(asset, cfg)
        if reason:
            log.info("Pulando %s: %s", asset.get("originalFileName"), reason)
            store.mark_skipped(asset["id"], reason, asset.get("originalFileName", ""))
            continue

        try:
            if process_asset(asset, cfg, store, client, uploader):
                sent += 1
        except yt.QuotaExceeded as exc:
            log.warning("Cota do YouTube estourou: %s", exc)
            store.quota_add(cfg.daily_quota_units)  # trava o resto do dia
            break
        except yt.AuthError:
            raise
        except Exception as exc:  # noqa: BLE001 - um vídeo ruim não derruba o loop
            log.exception("Falha ao processar %s", asset.get("originalFileName"))
            store.mark_failed(asset["id"], str(exc), asset.get("originalFileName", ""))

    log.info("Execução concluída: %d upload(s) nesta rodada.", sent)


def process_asset(
    asset: Dict,
    cfg: Config,
    store: Store,
    client: ImmichClient,
    uploader: Optional[yt.YouTubeUploader],
) -> bool:
    context = build_context(asset)
    title = render(cfg.title_template, context) or context["filename"]
    description = render(cfg.description_template, context)
    filename = context["filename"]

    if cfg.dry_run:
        log.info("[DRY RUN] enviaria %s como %r", filename, title)
        return True

    os.makedirs(cfg.tmp_dir, exist_ok=True)
    dest = os.path.join(cfg.tmp_dir, f"{asset['id']}{os.path.splitext(filename)[1] or '.mp4'}")

    exif = asset.get("exifInfo") or {}
    expected = int(exif.get("fileSizeInByte") or 0)
    free = shutil.disk_usage(cfg.tmp_dir).free
    if expected and free < expected * 1.1:
        raise RuntimeError(
            f"Espaço insuficiente em {cfg.tmp_dir}: "
            f"{free / 1024**3:.1f} GB livres para um arquivo de {expected / 1024**3:.1f} GB"
        )

    try:
        log.info("Baixando %s do Immich...", filename)
        size = client.download_original(asset["id"], dest)
        log.info("Baixado (%.1f MB). Enviando para o YouTube como %r", size / 1024**2, title)

        assert uploader is not None
        video_id = uploader.upload(
            dest,
            title=title,
            description=description,
            tags=cfg.tags,
            category_id=cfg.category_id,
            privacy_status=cfg.privacy_status,
            made_for_kids=cfg.made_for_kids,
            default_language=cfg.default_language,
            recording_date=recording_date(asset),
        )
        store.quota_add(yt.COST_VIDEO_INSERT)
        store.mark_done(asset["id"], video_id, title, filename)
        log.info("OK: https://youtu.be/%s", video_id)

        if cfg.playlist_id:
            uploader.add_to_playlist(video_id, cfg.playlist_id)
            store.quota_add(yt.COST_PLAYLIST_INSERT)
        return True
    finally:
        if os.path.exists(dest):
            try:
                os.remove(dest)
            except OSError:
                log.warning("Não consegui remover o temporário %s", dest)


def loop(cfg: Config, store: Store, client: ImmichClient) -> None:
    while not _stop:
        started = time.time()
        try:
            run_once(cfg, store, client)
        except (ImmichError, yt.AuthError) as exc:
            log.error("%s", exc)
        except Exception:  # noqa: BLE001
            log.exception("Erro inesperado na execução")

        if cfg.run_once or _stop:
            break

        elapsed = time.time() - started
        sleep_for = max(60.0, cfg.interval_minutes * 60 - elapsed)
        log.info("Próxima verificação em %.0f minuto(s).", sleep_for / 60)
        deadline = time.time() + sleep_for
        while time.time() < deadline and not _stop:
            time.sleep(min(5.0, deadline - time.time()))


# ------------------------------------------------------------------- comandos
def cmd_auth(cfg: Config, args: argparse.Namespace) -> int:
    cfg.validate_google()
    if args.mode == "manual":
        yt.manual_flow(cfg.client_id, cfg.client_secret, cfg.credentials_path)
    else:
        yt.device_flow(cfg.client_id, cfg.client_secret, cfg.credentials_path)
    creds = yt.load_credentials(cfg.credentials_path, cfg.client_id, cfg.client_secret)
    uploader = yt.YouTubeUploader(creds, cfg.chunk_size_mb)
    print(f"Canal autorizado: {uploader.channel_title()}")
    return 0


def cmd_run(cfg: Config, args: argparse.Namespace) -> int:
    cfg.validate_immich()
    if not cfg.dry_run:
        cfg.validate_google()
    if args.once:
        cfg.run_once = True

    client = ImmichClient(cfg.immich_url, cfg.immich_api_key, cfg.immich_timeout)
    client.ping()
    store = Store(cfg.db_path)
    try:
        loop(cfg, store, client)
    finally:
        store.close()
    return 0


def cmd_status(cfg: Config, _args: argparse.Namespace) -> int:
    store = Store(cfg.db_path)
    try:
        counts = store.counts()
        print("Estado dos envios:")
        for status in ("done", "failed", "skipped"):
            print(f"  {status:8s}: {counts.get(status, 0)}")
        print(
            f"\nCota usada hoje: {store.quota_used()}/{cfg.daily_quota_units} unidades "
            f"({store.quota_remaining(cfg.daily_quota_units) // yt.COST_VIDEO_INSERT} upload(s) restantes)"
        )
        rows = store.recent(15)
        if rows:
            print("\nÚltimos registros:")
            for row in rows:
                link = f"https://youtu.be/{row['video_id']}" if row["video_id"] else ""
                extra = link or (row["last_error"] or "")[:60]
                print(f"  [{row['status']:7s}] {row['filename'] or row['asset_id']}  {extra}")
    finally:
        store.close()
    return 0


def cmd_list(cfg: Config, _args: argparse.Namespace) -> int:
    cfg.validate_immich()
    client = ImmichClient(cfg.immich_url, cfg.immich_api_key, cfg.immich_timeout)
    client.ping()
    store = Store(cfg.db_path)
    try:
        assets = collect_videos(client, cfg)
        print(f"{len(assets)} vídeo(s) encontrados\n")
        for asset in assets:
            state = "enviado" if store.is_done(asset["id"]) else "pendente"
            reason = filter_asset(asset, cfg)
            if reason and state == "pendente":
                state = f"pular ({reason})"
            context = build_context(asset)
            print(f"  [{state:>28s}] {context['filename']}  →  {render(cfg.title_template, context)}")
    finally:
        store.close()
    return 0


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="immich2youtube", description="Envia os vídeos do Immich para o YouTube"
    )
    sub = parser.add_subparsers(dest="command")

    p_auth = sub.add_parser("auth", help="autoriza o canal do YouTube (uma vez só)")
    p_auth.add_argument(
        "--mode",
        choices=["device", "manual"],
        default="device",
        help="device = OAuth Client tipo TV; manual = tipo Desktop app",
    )
    p_auth.set_defaults(func=cmd_auth)

    p_run = sub.add_parser("run", help="sincroniza (padrão: em loop)")
    p_run.add_argument("--once", action="store_true", help="roda uma vez e sai")
    p_run.set_defaults(func=cmd_run)

    sub.add_parser("status", help="mostra o que já foi enviado").set_defaults(func=cmd_status)
    sub.add_parser("list", help="lista os vídeos e o que seria enviado").set_defaults(func=cmd_list)

    args = parser.parse_args(list(argv) if argv is not None else None)
    if not getattr(args, "func", None):
        args = parser.parse_args(["run"])

    cfg = load_config()
    setup_logging(cfg.log_level)
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    try:
        return args.func(cfg, args)
    except (ConfigError, ImmichError, yt.AuthError) as exc:
        log.error("%s", exc)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
