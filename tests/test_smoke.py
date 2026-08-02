"""Testes de fumaça: Immich falso + API real, sem tocar no YouTube."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ALBUNS = [
    {"id": "alb-1", "albumName": "Natal 2024", "assetCount": 12},
    {"id": "alb-2", "albumName": "Viagem Litoral", "assetCount": 5},
]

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
        "people": [{"id": "p1", "name": "Ana"}, {"id": "p2", "name": "Pedro"}],
        "tags": [{"id": "t1", "value": "natal"}],
        "exifInfo": {
            "description": "Ceia na casa da vó",
            "city": "Curitiba",
            "state": "Paraná",
            "country": "Brasil",
            "make": "Google",
            "model": "Pixel 8",
            "fileSizeInByte": 42 * 1024 * 1024,
            "exifImageWidth": 3840,
            "exifImageHeight": 2160,
        },
    },
    {
        "id": "asset-2",
        "type": "VIDEO",
        "originalFileName": "clipe-curto.mp4",
        "localDateTime": "2024-03-02T08:00:00.000Z",
        "duration": "0:00:01.200",
        "isFavorite": False,
        "isArchived": False,
        "exifInfo": {"fileSizeInByte": 900 * 1024},
    },
]

VIDEO_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"x" * 4096
JPEG = bytes.fromhex("ffd8ffdb0043") + b"\x00" * 32 + bytes.fromhex("ffd9")


class FakeImmich(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _bin(self, data, mime):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlparse(self.path)
        path, query = parsed.path, parse_qs(parsed.query)
        if path == "/api/server/ping":
            return self._json({"res": "pong"})
        if path == "/api/server/version":
            return self._json({"major": 1, "minor": 119, "patch": 0})
        if self.headers.get("x-api-key") != "chave-de-teste":
            return self._json({"error": "unauthorized"}, 401)
        if path == "/api/users/me":
            return self._json({"email": "teste@example.com"})
        if path == "/api/albums":
            if "assetId" in query:
                return self._json([ALBUNS[0]])
            return self._json(ALBUNS)
        if path.startswith("/api/albums/"):
            return self._json({"id": path.rsplit("/", 1)[-1], "assets": ASSETS[:1]})
        if path.endswith("/thumbnail"):
            return self._bin(JPEG, "image/jpeg")
        if path.endswith("/original"):
            return self._bin(VIDEO_BYTES, "video/mp4")
        if path.startswith("/api/assets/"):
            aid = path.rsplit("/", 1)[-1]
            for a in ASSETS:
                if a["id"] == aid:
                    return self._json(a)
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        if urlparse(self.path).path != "/api/search/metadata":
            return self._json({"error": "not found"}, 404)
        if self.headers.get("x-api-key") != "chave-de-teste":
            return self._json({"error": "unauthorized"}, 401)
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or "{}")
        items = ASSETS if body.get("page", 1) == 1 else []
        if body.get("isFavorite"):
            items = [a for a in items if a["isFavorite"]]
        return self._json({"assets": {"total": len(items), "items": items, "nextPage": None}})


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeImmich)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        for chave in list(os.environ):
            if chave.startswith(("IMMICH_", "YOUTUBE_", "GOOGLE_", "ONLY_", "MIN_", "MAX_")):
                os.environ.pop(chave, None)
        os.environ["STATE_DIR"] = self.tmp
        os.environ["IMMICH_AUTO_DETECT"] = "false"


# ------------------------------------------------------------------ descrição
class TestDescricao(Base):
    def test_titulo_vem_do_nome_do_arquivo(self):
        from app import describe

        self.assertEqual(describe.build_title(ASSETS[0]), "PXL_20240115_natal")
        self.assertEqual(
            describe.build_title(ASSETS[0], keep_extension=True), "PXL_20240115_natal.mp4"
        )

    def test_descricao_junta_tudo_do_immich(self):
        from app import describe

        texto = describe.build_description(ASSETS[0], ALBUNS[:1], footer="Enviado do Immich.")
        self.assertIn("Ceia na casa da vó", texto)
        self.assertIn("15 de janeiro de 2024", texto)
        self.assertIn("Curitiba, Paraná, Brasil", texto)
        self.assertIn("Ana, Pedro", texto)
        self.assertIn("Natal 2024", texto)
        self.assertIn("natal", texto)
        self.assertIn("Google Pixel 8", texto)
        self.assertIn("42.0 MB", texto)
        self.assertTrue(texto.endswith("Enviado do Immich."))

    def test_blocos_desligados_somem(self):
        from app import describe

        texto = describe.build_description(
            ASSETS[0], ALBUNS[:1], enabled={"people": False, "albums": False, "camera": False}
        )
        self.assertNotIn("Ana", texto)
        self.assertNotIn("Natal 2024", texto)
        self.assertNotIn("Pixel", texto)
        self.assertIn("Curitiba", texto)

    def test_video_sem_metadados_nao_quebra(self):
        from app import describe

        texto = describe.build_description(ASSETS[1], [])
        self.assertIn("clipe-curto.mp4", texto)
        self.assertNotIn("📍", texto)

    def test_formatacoes(self):
        from app import describe

        self.assertEqual(describe.format_duration("0:02:13.500"), "2min13s")
        self.assertEqual(describe.format_duration("1:05:00.000"), "1h05min00s")
        self.assertEqual(describe.format_duration("0:00:09.000"), "9s")
        self.assertEqual(describe.format_size(42 * 1024 * 1024), "42.0 MB")

    def test_duracao_em_milissegundos(self):
        """A v3 do Immich manda a duração como número, em milissegundos."""
        from app import describe
        from app.immich import parse_duration

        # 72160 ms: conferido com ffprobe no arquivo original (72.160000 s).
        self.assertAlmostEqual(parse_duration(72160), 72.16)
        self.assertEqual(describe.format_duration(72160), "1min12s")
        self.assertEqual(describe.format_duration(334040), "5min34s")
        self.assertEqual(describe.format_duration(3_900_000), "1h05min00s")
        # Formato antigo, em texto, continua valendo.
        self.assertAlmostEqual(parse_duration("0:02:13.500"), 133.5)
        # Ausente ou ilegível não quebra nem inventa duração.
        for vazio in (None, 0, "", "sei lá"):
            self.assertEqual(describe.format_duration(vazio), "")
            self.assertEqual(parse_duration(vazio), 0.0)


# -------------------------------------------------------------------- detecção
class TestDeteccao(Base):
    def test_normaliza_endereco(self):
        from app.detect import normalize_url

        self.assertEqual(normalize_url("192.168.1.10"), "http://192.168.1.10:2283")
        self.assertEqual(normalize_url("192.168.1.10:3001"), "http://192.168.1.10:3001")
        self.assertEqual(normalize_url("http://immich-server:2283/"), "http://immich-server:2283")
        self.assertEqual(normalize_url("https://fotos.exemplo.com"), "https://fotos.exemplo.com")
        self.assertEqual(normalize_url(""), "")

    def test_probe_reconhece_o_immich(self):
        from app.detect import discover, probe

        self.assertTrue(probe(self.url))
        self.assertFalse(probe("http://127.0.0.1:1"))
        achado = discover([self.url])
        self.assertIsNotNone(achado)
        self.assertEqual(achado.url, self.url)
        self.assertEqual(achado.version, "1.119.0")

    def test_ignora_componentes_que_nao_sao_a_api(self):
        from app.detect import _looks_like_immich

        self.assertTrue(_looks_like_immich({"Image": "ghcr.io/immich-app/immich-server:v1.119", "Names": ["/immich_server"]}))
        self.assertFalse(_looks_like_immich({"Image": "redis:6", "Names": ["/immich_redis"]}))
        self.assertFalse(_looks_like_immich({"Image": "ghcr.io/immich-app/immich-machine-learning", "Names": ["/immich_ml"]}))
        self.assertFalse(_looks_like_immich({"Image": "postgres:16", "Names": ["/db"]}))


# ------------------------------------------------------------ estado e ajustes
class TestEstado(Base):
    def test_uploads_cota_config_e_eventos(self):
        from app.state import Store

        store = Store(os.path.join(self.tmp, "state.db"))
        self.assertFalse(store.is_done("a1"))
        store.mark_done("a1", "vid1", "Título", "a.mp4")
        self.assertTrue(store.is_done("a1"))
        self.assertFalse(store.should_retry("a1", 3))

        for _ in range(3):
            store.mark_failed("a2", "boom", "b.mp4")
        self.assertFalse(store.should_retry("a2", 3))
        self.assertEqual(store.reset_failures(), 1)
        self.assertTrue(store.should_retry("a2", 3))

        store.quota_add(1600)
        self.assertEqual(store.quota_used(), 1600)
        self.assertEqual(store.quota_remaining(10000), 8400)

        store.config_set("settings", '{"a": 1}')
        self.assertEqual(store.config_get("settings"), '{"a": 1}')

        store.add_event("info", "oi")
        self.assertEqual(store.events(5)[0]["message"], "oi")
        store.close()

    def test_ajustes_mesclam_e_escondem_segredos(self):
        from app.settings import Settings
        from app.state import Store

        store = Store(os.path.join(self.tmp, "state.db"))
        cfg = Settings(store)
        cfg.update({"immich": {"api_key": "secreta"}, "youtube": {"blocks": {"tags": False}}})

        # A mesclagem não pode zerar as outras chaves da mesma seção.
        self.assertTrue(cfg.get("youtube", "blocks")["people"])
        self.assertFalse(cfg.get("youtube", "blocks")["tags"])
        self.assertEqual(cfg.get("immich", "api_key"), "secreta")

        publico = cfg.public_data()
        self.assertNotIn("api_key", publico["immich"])
        self.assertTrue(publico["immich"]["api_key_set"])

        # Recarregar do banco precisa manter tudo.
        outro = Settings(store)
        self.assertEqual(outro.get("immich", "api_key"), "secreta")
        store.close()


# ------------------------------------------------------------------- API HTTP
class TestAPI(Base):
    def setUp(self):
        super().setUp()
        from fastapi.testclient import TestClient

        from app.server import create_app

        self.client = TestClient(create_app(self.tmp))

    def test_sem_immich_o_app_fica_parado(self):
        estado = self.client.get("/api/state").json()
        self.assertFalse(estado["setup"]["immich_connected"])
        self.assertFalse(estado["setup"]["onboarding_done"])

        ctx = self.client.app.state.ctx
        ctx.worker.run_cycle()
        self.assertEqual(ctx.worker.status()["blocked"], "immich_missing")
        self.assertEqual(ctx.store.counts(), {})

    def test_conectar_e_listar_videos(self):
        r = self.client.post(
            "/api/immich/connect", json={"url": self.url, "api_key": "chave-de-teste"}
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["videos"], 2)

        videos = self.client.get("/api/videos").json()
        self.assertEqual(videos["total"], 2)
        primeiro = videos["items"][0]
        self.assertEqual(primeiro["title"], "PXL_20240115_natal")
        self.assertEqual(primeiro["status"], "pending")
        self.assertEqual(primeiro["city"], "Curitiba")

        thumb = self.client.get(f"/api/videos/{primeiro['id']}/thumb")
        self.assertEqual(thumb.status_code, 200)
        self.assertEqual(thumb.headers["content-type"], "image/jpeg")

    def test_chave_errada_da_erro_claro(self):
        r = self.client.post("/api/immich/connect", json={"url": self.url, "api_key": "errada"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("inválida", r.json()["detail"])

    def test_previa_usa_metadados_do_immich(self):
        self.client.post(
            "/api/immich/connect", json={"url": self.url, "api_key": "chave-de-teste"}
        )
        previa = self.client.get("/api/preview/sample").json()
        self.assertEqual(previa["title"], "PXL_20240115_natal")
        self.assertIn("Ana, Pedro", previa["description"])
        self.assertIn("Natal 2024", previa["description"])

    def test_salvar_ajustes_sem_apagar_segredo(self):
        self.client.post(
            "/api/immich/connect", json={"url": self.url, "api_key": "chave-de-teste"}
        )
        r = self.client.put(
            "/api/settings",
            json={"immich": {"url": self.url, "api_key": ""}, "schedule": {"interval_minutes": 90}},
        )
        self.assertEqual(r.status_code, 200)
        ctx = self.client.app.state.ctx
        self.assertEqual(ctx.settings.get("immich", "api_key"), "chave-de-teste")
        self.assertEqual(ctx.settings.get("schedule", "interval_minutes"), 90)

    def test_filtro_de_duracao_marca_como_ignorado(self):
        self.client.post(
            "/api/immich/connect", json={"url": self.url, "api_key": "chave-de-teste"}
        )
        self.client.put("/api/settings", json={"selection": {"min_duration_seconds": 5}})
        videos = self.client.get("/api/videos?refresh=true").json()["items"]
        curto = [v for v in videos if v["filename"] == "clipe-curto.mp4"][0]
        self.assertEqual(curto["status"], "ignored")
        self.assertIn("duração", curto["reason"])

    def test_filtro_de_tamanho_minimo_marca_como_ignorado(self):
        self.client.post(
            "/api/immich/connect", json={"url": self.url, "api_key": "chave-de-teste"}
        )
        # clipe-curto.mp4 tem 900 KB; PXL_20240115_natal.mp4 tem 42 MB.
        self.client.put("/api/settings", json={"selection": {"min_file_size_mb": 5}})
        videos = self.client.get("/api/videos?refresh=true").json()["items"]
        por_nome = {v["filename"]: v for v in videos}
        curto = por_nome["clipe-curto.mp4"]
        self.assertEqual(curto["status"], "ignored")
        self.assertIn("MB abaixo do mínimo", curto["reason"])
        self.assertNotEqual(por_nome["PXL_20240115_natal.mp4"]["status"], "ignored")

    def test_sem_tamanho_minimo_nada_e_ignorado_por_tamanho(self):
        self.client.post(
            "/api/immich/connect", json={"url": self.url, "api_key": "chave-de-teste"}
        )
        self.client.put("/api/settings", json={"selection": {"min_file_size_mb": 0}})
        videos = self.client.get("/api/videos?refresh=true").json()["items"]
        for v in videos:
            self.assertNotIn("abaixo do mínimo", v.get("reason") or "")

    def test_albuns_e_pausa(self):
        self.client.post(
            "/api/immich/connect", json={"url": self.url, "api_key": "chave-de-teste"}
        )
        albuns = self.client.get("/api/immich/albums").json()
        self.assertEqual(albuns[0]["name"], "Natal 2024")

        r = self.client.post("/api/sync/pause", json={"paused": True})
        self.assertTrue(r.json()["paused"])
        ctx = self.client.app.state.ctx
        ctx.worker.run_cycle()
        self.assertEqual(ctx.worker.status()["phase"], "paused")

    def test_youtube_nao_autorizado_bloqueia_o_envio(self):
        self.client.post(
            "/api/immich/connect", json={"url": self.url, "api_key": "chave-de-teste"}
        )
        ctx = self.client.app.state.ctx
        ctx.worker.run_cycle()
        self.assertEqual(ctx.worker.status()["blocked"], "youtube_missing")
        self.assertEqual(ctx.store.counts().get("done", 0), 0)

    def test_estatisticas_e_previsao(self):
        self.client.post(
            "/api/immich/connect", json={"url": self.url, "api_key": "chave-de-teste"}
        )
        ctx = self.client.app.state.ctx
        ctx.store.mark_done("asset-1", "vid1", "PXL", "PXL_20240115_natal.mp4", 42 * 1024**2, "0:02:13.500")
        ctx.invalidate_videos()

        e = self.client.get("/api/stats").json()
        self.assertEqual(e["uploaded"], 1)
        self.assertEqual(e["uploaded_bytes"], 42 * 1024**2)
        self.assertEqual(e["library_total"], 2)
        self.assertEqual(e["pending"], 1)
        self.assertEqual(e["uploads_per_day"], 6)  # 10000 / 1600
        self.assertEqual(len(e["per_day"]), 14)
        self.assertEqual(e["per_day"][-1]["count"], 1)  # o de hoje

        historico = self.client.get("/api/history").json()
        self.assertEqual(historico[0]["asset_id"], "asset-1")
        self.assertEqual(historico[0]["size_bytes"], 42 * 1024**2)

    def test_previsao_respeita_o_teto_por_rodada(self):
        self.client.post(
            "/api/immich/connect", json={"url": self.url, "api_key": "chave-de-teste"}
        )
        self.client.put(
            "/api/settings",
            json={"schedule": {"max_per_run": 1, "interval_minutes": 720}},
        )
        e = self.client.get("/api/stats").json()
        self.assertEqual(e["uploads_per_day"], 2)  # 1 por rodada × 2 rodadas ao dia

    def test_detalhe_do_video(self):
        self.client.post(
            "/api/immich/connect", json={"url": self.url, "api_key": "chave-de-teste"}
        )
        d = self.client.get("/api/videos/asset-1/detail").json()
        self.assertEqual(d["title"], "PXL_20240115_natal")
        self.assertEqual(d["status"], "pending")
        self.assertIn("Ana", d["meta"]["people"])
        self.assertIn("Natal 2024", d["meta"]["albums"])
        self.assertEqual(d["meta"]["resolution"], "3840x2160")
        self.assertEqual(d["meta"]["duration"], "2min13s")
        self.assertIn("Curitiba", d["meta"]["location"])
        self.assertIn("Ana, Pedro", d["description"])

    def test_detalhe_mostra_o_motivo_de_ser_ignorado(self):
        self.client.post(
            "/api/immich/connect", json={"url": self.url, "api_key": "chave-de-teste"}
        )
        self.client.put("/api/settings", json={"selection": {"min_duration_seconds": 5}})
        d = self.client.get("/api/videos/asset-2/detail").json()
        self.assertIn("duração", d["skip_reason"])

    def test_ajustes_avancados_valem_na_hora(self):
        ctx = self.client.app.state.ctx
        r = self.client.put(
            "/api/settings",
            json={"advanced": {"immich_timeout": 15, "chunk_size_mb": 8, "log_level": "DEBUG"}},
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(ctx.settings.get("advanced", "immich_timeout"), 15)

        self.client.post(
            "/api/immich/connect", json={"url": self.url, "api_key": "chave-de-teste"}
        )
        self.assertEqual(ctx.worker.client().timeout, 15)

    def test_cota_informa_quando_renova(self):
        cota = self.client.get("/api/state").json()["status"]["quota"]
        self.assertEqual(cota["cost_per_upload"], 1600)
        self.assertEqual(cota["uploads_per_day"], 6)
        self.assertTrue(cota["resets_at"] > datetime.now(timezone.utc).isoformat())

    def test_autorizacao_vencida_e_diferente_de_nunca_autorizado(self):
        """Token caduco (o Google derruba em 7 dias fora de produção) tem aviso próprio."""
        self.client.post(
            "/api/immich/connect", json={"url": self.url, "api_key": "chave-de-teste"}
        )
        ctx = self.client.app.state.ctx
        ctx.settings.update({"youtube": {"client_id": "abc", "client_secret": "xyz"}})
        with open(os.path.join(self.tmp, "credentials.json"), "w", encoding="utf-8") as fh:
            json.dump({"token": "velho", "refresh_token": None}, fh)

        ctx.worker.run_cycle()
        self.assertEqual(ctx.worker.status()["blocked"], "youtube_expired")
        self.assertTrue(
            any("autorização do youtube" in e["message"].lower() for e in ctx.store.events(5))
        )
        # A culpa não é do vídeo: nenhuma tentativa pode ser gasta com ele.
        self.assertEqual(ctx.store.counts().get("failed", 0), 0)

    def test_interface_e_servida(self):
        pagina = self.client.get("/")
        self.assertEqual(pagina.status_code, 200)
        self.assertIn("Immich", pagina.text)
        self.assertEqual(self.client.get("/assets/app.js").status_code, 200)
        self.assertEqual(self.client.get("/assets/styles.css").status_code, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
