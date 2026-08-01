"""Cliente mínimo da API do Immich (busca de vídeos + download do original)."""
from __future__ import annotations

import logging
import os
from typing import Callable, Dict, Iterator, List, Optional, Union

import requests

log = logging.getLogger(__name__)

PAGE_SIZE = 250


class ImmichError(RuntimeError):
    pass


def parse_duration(value: Union[str, int, float, None]) -> float:
    """Converte a duração do Immich em segundos.

    O campo vem em dois formatos, dependendo da versão do servidor: texto
    "0:01:23.456" nas antigas e milissegundos como número na v3 (72160 vira
    72,16 s — conferido com ffprobe contra o arquivo original).
    """
    if not value or isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return value / 1000.0
    parts = value.split(":")
    try:
        parts = [float(p) for p in parts]
    except ValueError:
        return 0.0
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + part
    return seconds


class ImmichClient:
    def __init__(self, base_url: str, api_key: str, timeout: int = 60) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(
            {
                "x-api-key": api_key,
                "Accept": "application/json",
                "User-Agent": "immich-videos-to-youtube/1.0",
            }
        )

    # ------------------------------------------------------------------ helpers
    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def ping(self) -> None:
        resp = self.session.get(self._url("/api/server/ping"), timeout=self.timeout)
        if resp.status_code == 404:  # versões antigas
            resp = self.session.get(self._url("/api/server-info/ping"), timeout=self.timeout)
        if resp.status_code != 200:
            raise ImmichError(
                f"Immich não respondeu ao ping ({resp.status_code}): {resp.text[:200]}"
            )
        # A chave de API só é validada num endpoint autenticado.
        me = self.session.get(self._url("/api/users/me"), timeout=self.timeout)
        if me.status_code == 401:
            raise ImmichError("IMMICH_API_KEY inválida (401 em /api/users/me)")
        if me.status_code == 200:
            log.info("Conectado ao Immich como %s", me.json().get("email", "?"))

    # ------------------------------------------------------------------- álbuns
    def list_albums(self) -> List[Dict]:
        resp = self.session.get(self._url("/api/albums"), timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def album_assets(self, album_id: str) -> List[Dict]:
        resp = self.session.get(self._url(f"/api/albums/{album_id}"), timeout=self.timeout)
        if resp.status_code == 400 or resp.status_code == 404:
            raise ImmichError(f"Álbum {album_id} não encontrado")
        resp.raise_for_status()
        return resp.json().get("assets", [])

    def albums_of_asset(self, asset_id: str) -> List[Dict]:
        """Álbuns que contêm este asset (usado para montar a descrição)."""
        try:
            resp = self.session.get(
                self._url("/api/albums"), params={"assetId": asset_id}, timeout=self.timeout
            )
            if resp.status_code != 200:
                return []
            return resp.json()
        except (requests.RequestException, ValueError):
            return []

    def resolve_album_ids(self, album_ids: List[str], album_names: List[str]) -> List[str]:
        ids = list(album_ids)
        if album_names:
            wanted = {name.lower() for name in album_names}
            found = {}
            for album in self.list_albums():
                name = (album.get("albumName") or "").lower()
                if name in wanted:
                    found[name] = album["id"]
            missing = wanted - set(found)
            if missing:
                raise ImmichError(
                    "Álbum(ns) não encontrado(s) no Immich: " + ", ".join(sorted(missing))
                )
            ids.extend(found.values())
        # Preserva a ordem e remove duplicados.
        return list(dict.fromkeys(ids))

    # ------------------------------------------------------------------- assets
    def asset_detail(self, asset_id: str) -> Dict:
        """Asset completo: traz `people`, `tags` e o EXIF inteiro."""
        resp = self.session.get(self._url(f"/api/assets/{asset_id}"), timeout=self.timeout)
        if resp.status_code == 404:
            resp = self.session.get(self._url(f"/api/asset/assetById/{asset_id}"), timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def thumbnail(self, asset_id: str, size: str = "preview") -> bytes:
        """Miniatura do vídeo, usada na interface."""
        attempts = [
            (f"/api/assets/{asset_id}/thumbnail", {"size": size}),
            (f"/api/asset/thumbnail/{asset_id}", {"format": "JPEG"}),
        ]
        for path, params in attempts:
            resp = self.session.get(self._url(path), params=params, timeout=self.timeout)
            if resp.status_code == 200:
                return resp.content
        raise ImmichError(f"Sem miniatura para {asset_id}")

    # -------------------------------------------------------------------- busca
    def search_videos(
        self,
        *,
        only_favorites: bool = False,
        include_archived: bool = False,
        taken_after: Optional[str] = None,
        taken_before: Optional[str] = None,
        order: str = "asc",
    ) -> Iterator[Dict]:
        """Percorre todos os assets de vídeo da biblioteca, página a página."""
        page = 1
        while True:
            body: Dict = {
                "type": "VIDEO",
                "page": page,
                "size": PAGE_SIZE,
                "withExif": True,
                "order": order,
            }
            if only_favorites:
                body["isFavorite"] = True
            if not include_archived:
                body["isArchived"] = False
            if taken_after:
                body["takenAfter"] = taken_after
            if taken_before:
                body["takenBefore"] = taken_before

            resp = self.session.post(
                self._url("/api/search/metadata"), json=body, timeout=self.timeout
            )
            if resp.status_code == 400 and "order" in body:
                # Versões mais antigas do Immich não aceitam `order` na busca.
                log.debug("Busca sem o campo `order` (o servidor recusou)")
                body.pop("order")
                resp = self.session.post(
                    self._url("/api/search/metadata"), json=body, timeout=self.timeout
                )
            if resp.status_code == 404:
                raise ImmichError(
                    "Endpoint /api/search/metadata não existe nesta versão do Immich. "
                    "Atualize o Immich ou use IMMICH_ALBUM_IDS/IMMICH_ALBUM_NAMES."
                )
            resp.raise_for_status()
            assets = resp.json().get("assets", {})
            items = assets.get("items", [])
            for item in items:
                yield item

            next_page = assets.get("nextPage")
            if not next_page or not items:
                return
            page = int(next_page)

    def videos_from_albums(self, album_ids: List[str]) -> Iterator[Dict]:
        seen = set()
        for album_id in album_ids:
            for asset in self.album_assets(album_id):
                if asset.get("type") != "VIDEO":
                    continue
                if asset["id"] in seen:
                    continue
                seen.add(asset["id"])
                yield asset

    # ----------------------------------------------------------------- download
    def download_original(
        self,
        asset_id: str,
        dest_path: str,
        on_progress: Optional[Callable[[int, int], None]] = None,
    ) -> int:
        """Baixa o arquivo original em streaming. Devolve o tamanho em bytes."""
        endpoints = [
            f"/api/assets/{asset_id}/original",
            f"/api/asset/file/{asset_id}",  # Immich < 1.106
        ]
        last_error = ""
        for endpoint in endpoints:
            with self.session.get(
                self._url(endpoint), stream=True, timeout=self.timeout
            ) as resp:
                if resp.status_code == 404:
                    last_error = f"404 em {endpoint}"
                    continue
                if resp.status_code != 200:
                    raise ImmichError(
                        f"Falha ao baixar {asset_id} ({resp.status_code}): {resp.text[:200]}"
                    )
                os.makedirs(os.path.dirname(dest_path) or ".", exist_ok=True)
                expected = int(resp.headers.get("Content-Length") or 0)
                total = 0
                with open(dest_path, "wb") as fh:
                    for chunk in resp.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            fh.write(chunk)
                            total += len(chunk)
                            if on_progress:
                                on_progress(total, expected)
                return total
        raise ImmichError(f"Nenhum endpoint de download funcionou para {asset_id}: {last_error}")
