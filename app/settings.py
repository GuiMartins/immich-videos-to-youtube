"""Configurações editáveis pela interface, guardadas no SQLite.

As variáveis de ambiente continuam funcionando: elas são o valor inicial na
primeira execução. Depois disso, o que vale é o que foi salvo pela interface.
"""
from __future__ import annotations

import copy
import json
import os
import threading
from typing import Any, Dict, Optional

from .describe import DEFAULT_BLOCKS
from .state import Store

CONFIG_KEY = "settings"


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if not raw:
        return default
    return raw.lower() in ("1", "true", "yes", "y", "on", "sim")


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name) or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name) or default)
    except ValueError:
        return default


def _env_list(name: str) -> list:
    raw = _env(name)
    return [item.strip() for item in raw.split(",") if item.strip()] if raw else []


def defaults() -> Dict[str, Any]:
    return {
        "immich": {
            "url": _env("IMMICH_URL"),
            "api_key": _env("IMMICH_API_KEY"),
            "auto_detect": _env_bool("IMMICH_AUTO_DETECT", True),
        },
        "youtube": {
            "client_id": _env("GOOGLE_CLIENT_ID"),
            "client_secret": _env("GOOGLE_CLIENT_SECRET"),
            "privacy": _env("YOUTUBE_PRIVACY_STATUS", "private"),
            "category_id": _env("YOUTUBE_CATEGORY_ID", "22"),
            "playlist_id": _env("YOUTUBE_PLAYLIST_ID"),
            "tags": _env_list("YOUTUBE_TAGS"),
            "made_for_kids": _env_bool("YOUTUBE_MADE_FOR_KIDS", False),
            "keep_extension": _env_bool("YOUTUBE_KEEP_EXTENSION", False),
            "default_language": _env("YOUTUBE_DEFAULT_LANGUAGE", "pt-BR"),
            "footer": _env("YOUTUBE_FOOTER", "Enviado automaticamente do Immich."),
            "blocks": dict(DEFAULT_BLOCKS),
        },
        "selection": {
            "album_ids": _env_list("IMMICH_ALBUM_IDS"),
            "album_names": _env_list("IMMICH_ALBUM_NAMES"),
            "only_favorites": _env_bool("ONLY_FAVORITES", False),
            "include_archived": _env_bool("INCLUDE_ARCHIVED", False),
            "taken_after": _env("TAKEN_AFTER"),
            "taken_before": _env("TAKEN_BEFORE"),
            "min_duration_seconds": _env_int("MIN_DURATION_SECONDS", 0),
            "min_file_size_mb": _env_float("MIN_FILE_SIZE_MB", 0.0),
            "max_file_size_gb": _env_float("MAX_FILE_SIZE_GB", 100.0),
            "oldest_first": _env_bool("OLDEST_FIRST", True),
        },
        "schedule": {
            "interval_minutes": _env_int("INTERVAL_MINUTES", 360),
            "daily_quota": _env_int("YOUTUBE_DAILY_QUOTA", 10000),
            "max_per_run": _env_int("MAX_UPLOADS_PER_RUN", 0),
            "max_attempts": _env_int("MAX_ATTEMPTS", 3),
            "paused": _env_bool("START_PAUSED", False),
        },
        "advanced": {
            "immich_timeout": _env_int("IMMICH_TIMEOUT", 60),
            "chunk_size_mb": _env_int("UPLOAD_CHUNK_SIZE_MB", 16),
            "log_level": _env("LOG_LEVEL", "INFO").upper(),
        },
        "onboarding": {"done": False},
    }


def deep_merge(base: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    """Mescla `patch` em cima de `base` sem perder chaves não enviadas."""
    result = copy.deepcopy(base)
    for key, value in (patch or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


class Settings:
    """Leitura e escrita das configurações, com cache em memória."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._lock = threading.Lock()
        raw = store.config_get(CONFIG_KEY)
        saved = json.loads(raw) if raw else {}
        self._data = deep_merge(defaults(), saved)

    @property
    def data(self) -> Dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def get(self, section: str, key: str, fallback: Any = None) -> Any:
        with self._lock:
            return self._data.get(section, {}).get(key, fallback)

    def section(self, name: str) -> Dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data.get(name, {}))

    def update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self._data = deep_merge(self._data, patch)
            self._store.config_set(CONFIG_KEY, json.dumps(self._data))
            return copy.deepcopy(self._data)

    # --------------------------------------------------------------- estados
    def immich_ready(self) -> bool:
        immich = self.section("immich")
        return bool(immich.get("url") and immich.get("api_key"))

    def youtube_configured(self) -> bool:
        yt = self.section("youtube")
        return bool(yt.get("client_id") and yt.get("client_secret"))

    def public_data(self) -> Dict[str, Any]:
        """Igual a `data`, mas sem devolver segredos para o navegador."""
        data = self.data
        immich = data.get("immich", {})
        yt = data.get("youtube", {})
        immich["api_key_set"] = bool(immich.pop("api_key", ""))
        yt["client_secret_set"] = bool(yt.pop("client_secret", ""))
        return data


def redact(value: Optional[str], keep: int = 4) -> str:
    if not value:
        return ""
    if len(value) <= keep:
        return "•" * len(value)
    return "•" * (len(value) - keep) + value[-keep:]
