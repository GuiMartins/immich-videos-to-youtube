"""Configuração via variáveis de ambiente."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List, Optional


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name)
    if not raw:
        return default
    return raw.lower() in ("1", "true", "yes", "y", "on", "sim")


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} precisa ser um número inteiro (valor: {raw!r})") from exc


def _env_list(name: str) -> List[str]:
    raw = _env(name)
    if not raw:
        return []
    return [item.strip() for item in raw.split(",") if item.strip()]


def _env_template(name: str, default: str) -> str:
    """Templates vêm de arquivos .env, que não aceitam quebra de linha real."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.replace("\\n", "\n")


class ConfigError(RuntimeError):
    pass


@dataclass
class Config:
    # --- Immich ---
    immich_url: str = field(default_factory=lambda: _env("IMMICH_URL").rstrip("/"))
    immich_api_key: str = field(default_factory=lambda: _env("IMMICH_API_KEY"))
    immich_timeout: int = field(default_factory=lambda: _env_int("IMMICH_TIMEOUT", 60))

    # --- Seleção de vídeos ---
    album_ids: List[str] = field(default_factory=lambda: _env_list("IMMICH_ALBUM_IDS"))
    album_names: List[str] = field(default_factory=lambda: _env_list("IMMICH_ALBUM_NAMES"))
    only_favorites: bool = field(default_factory=lambda: _env_bool("ONLY_FAVORITES"))
    include_archived: bool = field(default_factory=lambda: _env_bool("INCLUDE_ARCHIVED"))
    taken_after: str = field(default_factory=lambda: _env("TAKEN_AFTER"))
    taken_before: str = field(default_factory=lambda: _env("TAKEN_BEFORE"))
    min_duration_seconds: int = field(default_factory=lambda: _env_int("MIN_DURATION_SECONDS", 0))
    max_file_size_gb: float = field(
        default_factory=lambda: float(_env("MAX_FILE_SIZE_GB", "100") or 100)
    )
    oldest_first: bool = field(default_factory=lambda: _env_bool("OLDEST_FIRST", True))

    # --- YouTube ---
    privacy_status: str = field(default_factory=lambda: _env("YOUTUBE_PRIVACY_STATUS", "private"))
    category_id: str = field(default_factory=lambda: _env("YOUTUBE_CATEGORY_ID", "22"))
    playlist_id: str = field(default_factory=lambda: _env("YOUTUBE_PLAYLIST_ID"))
    tags: List[str] = field(default_factory=lambda: _env_list("YOUTUBE_TAGS"))
    title_template: str = field(
        default_factory=lambda: _env_template("YOUTUBE_TITLE_TEMPLATE", "{basename} ({date})")
    )
    description_template: str = field(
        default_factory=lambda: _env_template(
            "YOUTUBE_DESCRIPTION_TEMPLATE",
            "{description}\n\nGravado em {datetime}\nEnviado automaticamente do Immich.",
        )
    )
    made_for_kids: bool = field(default_factory=lambda: _env_bool("YOUTUBE_MADE_FOR_KIDS"))
    default_language: str = field(default_factory=lambda: _env("YOUTUBE_DEFAULT_LANGUAGE", "pt-BR"))

    # --- Cotas e ritmo ---
    daily_quota_units: int = field(default_factory=lambda: _env_int("YOUTUBE_DAILY_QUOTA", 10000))
    max_uploads_per_run: int = field(default_factory=lambda: _env_int("MAX_UPLOADS_PER_RUN", 0))
    interval_minutes: int = field(default_factory=lambda: _env_int("INTERVAL_MINUTES", 360))
    run_once: bool = field(default_factory=lambda: _env_bool("RUN_ONCE"))
    dry_run: bool = field(default_factory=lambda: _env_bool("DRY_RUN"))
    max_attempts: int = field(default_factory=lambda: _env_int("MAX_ATTEMPTS", 3))

    # --- Google OAuth ---
    client_id: str = field(default_factory=lambda: _env("GOOGLE_CLIENT_ID"))
    client_secret: str = field(default_factory=lambda: _env("GOOGLE_CLIENT_SECRET"))

    # --- Infra ---
    state_dir: str = field(default_factory=lambda: _env("STATE_DIR", "/data"))
    tmp_dir: str = field(default_factory=lambda: _env("TMP_DIR", ""))
    log_level: str = field(default_factory=lambda: _env("LOG_LEVEL", "INFO").upper())
    chunk_size_mb: int = field(default_factory=lambda: _env_int("UPLOAD_CHUNK_SIZE_MB", 16))

    def __post_init__(self) -> None:
        if not self.tmp_dir:
            self.tmp_dir = os.path.join(self.state_dir, "tmp")

    @property
    def credentials_path(self) -> str:
        return os.path.join(self.state_dir, "credentials.json")

    @property
    def db_path(self) -> str:
        return os.path.join(self.state_dir, "state.db")

    def validate_immich(self) -> None:
        if not self.immich_url:
            raise ConfigError("IMMICH_URL não configurada (ex.: http://immich-server:2283)")
        if not self.immich_api_key:
            raise ConfigError("IMMICH_API_KEY não configurada")

    def validate_google(self) -> None:
        if not self.client_id or not self.client_secret:
            raise ConfigError(
                "GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET não configurados. "
                "Crie credenciais OAuth no Google Cloud Console."
            )

    def validate(self) -> None:
        self.validate_immich()
        self.validate_google()
        if self.privacy_status not in ("private", "unlisted", "public"):
            raise ConfigError(
                "YOUTUBE_PRIVACY_STATUS precisa ser private, unlisted ou public "
                f"(valor: {self.privacy_status!r})"
            )


def load_config() -> Config:
    return Config()


def parse_optional_date(value: str) -> Optional[str]:
    """Aceita YYYY-MM-DD ou ISO completo e devolve ISO 8601 com Z."""
    if not value:
        return None
    if len(value) == 10:
        return f"{value}T00:00:00.000Z"
    return value
