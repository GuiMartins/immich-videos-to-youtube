"""Testes de fumaça: sobem um Immich falso e exercitam o fluxo em DRY_RUN."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ASSETS = [
    {
        "id": "asset-1",
        "type": "VIDEO",
        "originalFileName": "PXL_20240115_natal.mp4",
        "localDateTime": "2024-01-15T19:30:00.000Z",
        "fileCreatedAt": "2024-01-15T22:30:00.000Z",
        "duration": "0:02:13.500",
        "isFavorite": True,
        "isArchived": False,
        "exifInfo": {
            "description": "Ceia na casa da vó",
            "city": "Curitiba",
            "country": "Brasil",
            "make": "Google",
            "model": "Pixel 8",
            "fileSizeInByte": 42 * 1024 * 1024,
        },
    },
    {
        "id": "asset-2",
        "type": "VIDEO",
        "originalFileName": "clipe-curto.mp4",
        "localDateTime": "2024-03-02T08:00:00.000Z",
        "fileCreatedAt": "2024-03-02T11:00:00.000Z",
        "duration": "0:00:01.200",
        "isFavorite": False,
        "isArchived": False,
        "exifInfo": {"fileSizeInByte": 900 * 1024},
    },
]

VIDEO_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"x" * 4096


class FakeImmich(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silencia o log do servidor de teste
        pass

    def _json(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("x-api-key") != "chave-de-teste":
            return self._json({"error": "unauthorized"}, 401)
        if self.path == "/api/server/ping":
            return self._json({"res": "pong"})
        if self.path == "/api/users/me":
            return self._json({"email": "teste@example.com"})
        if self.path == "/api/albums":
            return self._json([{"id": "album-1", "albumName": "Natal"}])
        if self.path == "/api/albums/album-1":
            return self._json({"id": "album-1", "assets": ASSETS[:1]})
        if self.path.endswith("/original"):
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(VIDEO_BYTES)))
            self.end_headers()
            self.wfile.write(VIDEO_BYTES)
            return
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        if self.path != "/api/search/metadata":
            return self._json({"error": "not found"}, 404)
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or "{}")
        assert body["type"] == "VIDEO"
        items = ASSETS if body.get("page", 1) == 1 else []
        if body.get("isFavorite"):
            items = [a for a in items if a["isFavorite"]]
        return self._json({"assets": {"total": len(items), "items": items, "nextPage": None}})


class SmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeImmich)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ.update(
            {
                "IMMICH_URL": self.url,
                "IMMICH_API_KEY": "chave-de-teste",
                "STATE_DIR": self.tmp,
                "DRY_RUN": "true",
                "RUN_ONCE": "true",
                "LOG_LEVEL": "WARNING",
                "MIN_DURATION_SECONDS": "3",
                "YOUTUBE_TITLE_TEMPLATE": "{basename} ({date})",
                "YOUTUBE_DESCRIPTION_TEMPLATE": "{description}\\n\\n{city} em {datetime}",
            }
        )
        for key in ("IMMICH_ALBUM_NAMES", "IMMICH_ALBUM_IDS", "ONLY_FAVORITES"):
            os.environ.pop(key, None)

    # ---------------------------------------------------------------- unidade
    def test_template_e_contexto(self):
        from app.config import load_config
        from app.main import build_context, render

        cfg = load_config()
        ctx = build_context(ASSETS[0])
        self.assertEqual(render(cfg.title_template, ctx), "PXL_20240115_natal (15/01/2024)")
        self.assertEqual(
            render(cfg.description_template, ctx),
            "Ceia na casa da vó\n\nCuritiba em 15/01/2024 19:30",
        )

    def test_template_tolera_placeholder_vazio(self):
        from app.main import build_context, render

        ctx = build_context(ASSETS[1])
        self.assertEqual(render("{description}\n\n{city} em {date}", ctx), "em 02/03/2024")
        self.assertEqual(render("{inexistente}x", ctx), "x")

    def test_duracao(self):
        from app.immich import parse_duration

        self.assertAlmostEqual(parse_duration("0:02:13.500"), 133.5)
        self.assertAlmostEqual(parse_duration("0:00:01.200"), 1.2)
        self.assertEqual(parse_duration(None), 0.0)
        self.assertEqual(parse_duration("lixo"), 0.0)

    def test_filtro_duracao_minima(self):
        from app.config import load_config
        from app.main import filter_asset

        cfg = load_config()
        self.assertIsNone(filter_asset(ASSETS[0], cfg))
        self.assertIn("duração", filter_asset(ASSETS[1], cfg))

    def test_estado_e_cota(self):
        from app.state import Store
        from app.youtube import COST_VIDEO_INSERT

        store = Store(os.path.join(self.tmp, "state.db"))
        self.assertFalse(store.is_done("asset-1"))
        store.mark_done("asset-1", "vid123", "Titulo", "a.mp4")
        self.assertTrue(store.is_done("asset-1"))

        store.mark_failed("asset-2", "boom", "b.mp4")
        self.assertTrue(store.should_retry("asset-2", max_attempts=3))
        store.mark_failed("asset-2", "boom", "b.mp4")
        store.mark_failed("asset-2", "boom", "b.mp4")
        self.assertFalse(store.should_retry("asset-2", max_attempts=3))

        store.quota_add(COST_VIDEO_INSERT)
        self.assertEqual(store.quota_used(), 1600)
        self.assertEqual(store.quota_remaining(10000), 8400)
        store.close()

    def test_download_do_immich(self):
        from app.immich import ImmichClient

        client = ImmichClient(self.url, "chave-de-teste")
        client.ping()
        dest = os.path.join(self.tmp, "video.mp4")
        size = client.download_original("asset-1", dest)
        self.assertEqual(size, len(VIDEO_BYTES))
        self.assertEqual(os.path.getsize(dest), len(VIDEO_BYTES))

    def test_api_key_invalida(self):
        from app.immich import ImmichClient, ImmichError

        client = ImmichClient(self.url, "errada")
        with self.assertRaises(ImmichError):
            client.ping()

    # ------------------------------------------------------------ ponta a ponta
    def test_run_dry_run_marca_estado(self):
        from app.main import main
        from app.state import Store

        self.assertEqual(main(["run", "--once"]), 0)
        store = Store(os.path.join(self.tmp, "state.db"))
        # asset-2 é curto demais e vira "skipped"; asset-1 seria enviado.
        self.assertTrue(store.is_done("asset-2"))
        self.assertEqual(store.get("asset-2")["status"], "skipped")
        self.assertIsNone(store.get("asset-1"))  # dry run não grava envio
        store.close()

    def test_filtro_por_album(self):
        from app.config import load_config
        from app.immich import ImmichClient
        from app.main import collect_videos

        os.environ["IMMICH_ALBUM_NAMES"] = "Natal"
        cfg = load_config()
        client = ImmichClient(self.url, "chave-de-teste")
        assets = collect_videos(client, cfg)
        self.assertEqual([a["id"] for a in assets], ["asset-1"])

    def test_album_inexistente_falha_claro(self):
        from app.config import load_config
        from app.immich import ImmichClient, ImmichError
        from app.main import collect_videos

        os.environ["IMMICH_ALBUM_NAMES"] = "Não existe"
        client = ImmichClient(self.url, "chave-de-teste")
        with self.assertRaises(ImmichError):
            collect_videos(client, load_config())

    def test_comandos_list_e_status(self):
        from app.main import main

        self.assertEqual(main(["list"]), 0)
        self.assertEqual(main(["status"]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
