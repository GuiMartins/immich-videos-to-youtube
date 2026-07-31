"""Ponto de entrada: sobe a interface web ou executa comandos de manutenção."""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
from typing import Iterable, Optional

from . import detect
from . import youtube as yt
from .server import App, create_app
from .settings import Settings
from .state import Store

log = logging.getLogger("immich2yt")


def setup_logging() -> None:
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logging.getLogger("googleapiclient.discovery_cache").setLevel(logging.ERROR)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def state_dir() -> str:
    return os.environ.get("STATE_DIR", "/data")


def _context() -> App:
    return App(state_dir())


# ------------------------------------------------------------------- comandos
def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    porta = int(os.environ.get("PORT", args.port))
    log.info("Interface disponível em http://0.0.0.0:%d", porta)
    uvicorn.run(
        create_app(state_dir()),
        host="0.0.0.0",
        port=porta,
        log_level=os.environ.get("LOG_LEVEL", "info").lower(),
        access_log=False,
    )
    return 0


def cmd_auth(_args: argparse.Namespace) -> int:
    store = Store(os.path.join(state_dir(), "state.db"))
    settings = Settings(store)
    client_id = settings.get("youtube", "client_id", "")
    client_secret = settings.get("youtube", "client_secret", "")
    if not client_id or not client_secret:
        print(
            "Client ID/Secret do Google ainda não configurados.\n"
            "Use a interface web (mais fácil) ou defina GOOGLE_CLIENT_ID e "
            "GOOGLE_CLIENT_SECRET no .env."
        )
        return 1
    yt.device_flow(client_id, client_secret, os.path.join(state_dir(), "credentials.json"))
    store.close()
    return 0


def cmd_run(_args: argparse.Namespace) -> int:
    ctx = _context()
    ctx.worker.run_cycle()
    ctx.store.close()
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    ctx = _context()
    estado = ctx.worker.status()
    contagem = estado["counts"]
    cota = estado["quota"]
    print("Immich  :", ctx.settings.get("immich", "url", "") or "não configurado")
    print("YouTube :", "autorizado" if os.path.exists(
        os.path.join(state_dir(), "credentials.json")) else "não autorizado")
    print(f"Enviados: {contagem['done']}  falhas: {contagem['failed']}  ignorados: {contagem['skipped']}")
    print(
        f"Cota    : {cota['used']}/{cota['limit']} unidades "
        f"({cota['remaining_uploads']} envio(s) ainda hoje)"
    )
    for evento in reversed(ctx.store.events(10)):
        print(f"  {evento['ts'][11:19]} [{evento['level']}] {evento['message']}")
    ctx.store.close()
    return 0


def cmd_list(_args: argparse.Namespace) -> int:
    ctx = _context()
    itens = ctx.video_list(force=True)
    print(f"{len(itens)} vídeo(s)\n")
    for item in itens:
        print(f"  [{item['status']:>8s}] {item['filename']}  →  {item['title']}")
    ctx.store.close()
    return 0


def cmd_detect(_args: argparse.Namespace) -> int:
    print("Socket do Docker:", "disponível" if detect.docker_socket_available() else "indisponível")
    achado = detect.discover()
    if not achado:
        print("Nenhum Immich encontrado neste ambiente.")
        return 1
    print(f"Immich em {achado.url} (via {achado.source})")
    if achado.container:
        print(f"Container: {achado.container}")
    if achado.version:
        print(f"Versão: {achado.version}")
    return 0


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="immich2youtube", description="Envia os vídeos do Immich para o YouTube"
    )
    sub = parser.add_subparsers(dest="command")

    p_serve = sub.add_parser("serve", help="sobe a interface web (padrão)")
    p_serve.add_argument("--port", type=int, default=8099)
    p_serve.set_defaults(func=cmd_serve)

    sub.add_parser("auth", help="autoriza o YouTube pelo terminal").set_defaults(func=cmd_auth)
    sub.add_parser("run", help="roda uma sincronização e sai").set_defaults(func=cmd_run)
    sub.add_parser("status", help="resumo do que já foi enviado").set_defaults(func=cmd_status)
    sub.add_parser("list", help="lista os vídeos e seus estados").set_defaults(func=cmd_list)
    sub.add_parser("detect", help="procura o Immich no ambiente").set_defaults(func=cmd_detect)

    args = parser.parse_args(list(argv) if argv is not None else None)
    if not getattr(args, "func", None):
        args = parser.parse_args(["serve"])

    setup_logging()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
