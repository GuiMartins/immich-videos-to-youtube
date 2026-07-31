"""Persistência do que já foi enviado e do consumo de cota."""
from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS uploads (
    asset_id      TEXT PRIMARY KEY,
    status        TEXT NOT NULL,
    video_id      TEXT,
    title         TEXT,
    filename      TEXT,
    size_bytes    INTEGER NOT NULL DEFAULT 0,
    duration      TEXT,
    attempts      INTEGER NOT NULL DEFAULT 0,
    last_error    TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_uploads_status ON uploads(status);

CREATE TABLE IF NOT EXISTS quota (
    day    TEXT PRIMARY KEY,
    units  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS config (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       TEXT NOT NULL,
    level    TEXT NOT NULL,
    message  TEXT NOT NULL
);
"""

STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _pacific() -> timezone:
    """Fuso do Pacífico, que é quando a cota do YouTube vira o dia."""
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo("America/Los_Angeles")  # type: ignore[return-value]
    except Exception:  # noqa: BLE001 - sem tzdata, cai para UTC-8 fixo
        return timezone(timedelta(hours=-8))


def _quota_day() -> str:
    """Dia corrente da cota, no fuso em que o Google faz a renovação."""
    return datetime.now(_pacific()).strftime("%Y-%m-%d")


def quota_resets_at() -> str:
    """Momento (UTC, ISO) da próxima renovação da cota."""
    agora = datetime.now(_pacific())
    virada = (agora + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return virada.astimezone(timezone.utc).isoformat()


class Store:
    def __init__(self, db_path: str) -> None:
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        """Bancos criados por versões antigas ganham as colunas novas."""
        existentes = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(uploads)").fetchall()
        }
        for coluna, definicao in (
            ("size_bytes", "INTEGER NOT NULL DEFAULT 0"),
            ("duration", "TEXT"),
        ):
            if coluna not in existentes:
                self._conn.execute(f"ALTER TABLE uploads ADD COLUMN {coluna} {definicao}")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ uploads
    def get(self, asset_id: str) -> Optional[sqlite3.Row]:
        with self._lock:
            cur = self._conn.execute("SELECT * FROM uploads WHERE asset_id = ?", (asset_id,))
            return cur.fetchone()

    def is_done(self, asset_id: str) -> bool:
        row = self.get(asset_id)
        return row is not None and row["status"] in (STATUS_DONE, STATUS_SKIPPED)

    def should_retry(self, asset_id: str, max_attempts: int) -> bool:
        row = self.get(asset_id)
        if row is None:
            return True
        if row["status"] in (STATUS_DONE, STATUS_SKIPPED):
            return False
        return row["attempts"] < max_attempts

    def mark_done(
        self,
        asset_id: str,
        video_id: str,
        title: str,
        filename: str,
        size_bytes: int = 0,
        duration: str = "",
    ) -> None:
        self._upsert(
            asset_id,
            status=STATUS_DONE,
            video_id=video_id,
            title=title,
            filename=filename,
            error=None,
            bump_attempts=True,
            size_bytes=size_bytes,
            duration=duration,
        )

    def mark_failed(self, asset_id: str, error: str, filename: str = "") -> None:
        self._upsert(
            asset_id,
            status=STATUS_FAILED,
            video_id=None,
            title=None,
            filename=filename,
            error=error[:2000],
            bump_attempts=True,
        )

    def mark_skipped(self, asset_id: str, reason: str, filename: str = "") -> None:
        self._upsert(
            asset_id,
            status=STATUS_SKIPPED,
            video_id=None,
            title=None,
            filename=filename,
            error=reason[:2000],
            bump_attempts=False,
        )

    def _upsert(
        self,
        asset_id: str,
        *,
        status: str,
        video_id: Optional[str],
        title: Optional[str],
        filename: str,
        error: Optional[str],
        bump_attempts: bool,
        size_bytes: int = 0,
        duration: str = "",
    ) -> None:
        now = _now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO uploads
                    (asset_id, status, video_id, title, filename, size_bytes, duration,
                     attempts, last_error, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(asset_id) DO UPDATE SET
                    status     = excluded.status,
                    video_id   = COALESCE(excluded.video_id, uploads.video_id),
                    title      = COALESCE(excluded.title, uploads.title),
                    filename   = COALESCE(NULLIF(excluded.filename, ''), uploads.filename),
                    size_bytes = MAX(excluded.size_bytes, uploads.size_bytes),
                    duration   = COALESCE(NULLIF(excluded.duration, ''), uploads.duration),
                    attempts   = uploads.attempts + ?,
                    last_error = excluded.last_error,
                    updated_at = excluded.updated_at
                """,
                (
                    asset_id,
                    status,
                    video_id,
                    title,
                    filename,
                    size_bytes,
                    duration,
                    1 if bump_attempts else 0,
                    error,
                    now,
                    now,
                    1 if bump_attempts else 0,
                ),
            )
            self._conn.commit()

    def counts(self) -> dict:
        with self._lock:
            cur = self._conn.execute("SELECT status, COUNT(*) AS n FROM uploads GROUP BY status")
            return {row["status"]: row["n"] for row in cur.fetchall()}

    def recent(self, limit: int = 20) -> list:
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM uploads ORDER BY updated_at DESC LIMIT ?", (limit,)
            )
            return cur.fetchall()

    # -------------------------------------------------------------------- cota
    def quota_used(self) -> int:
        with self._lock:
            cur = self._conn.execute("SELECT units FROM quota WHERE day = ?", (_quota_day(),))
            row = cur.fetchone()
            return row["units"] if row else 0

    def quota_add(self, units: int) -> int:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO quota (day, units) VALUES (?, ?)
                ON CONFLICT(day) DO UPDATE SET units = quota.units + excluded.units
                """,
                (_quota_day(), units),
            )
            self._conn.commit()
            cur = self._conn.execute("SELECT units FROM quota WHERE day = ?", (_quota_day(),))
            return cur.fetchone()["units"]

    def quota_remaining(self, daily_limit: int) -> int:
        return max(0, daily_limit - self.quota_used())

    # ---------------------------------------------------------- configuração
    def config_get(self, key: str) -> Optional[str]:
        with self._lock:
            cur = self._conn.execute("SELECT value FROM config WHERE key = ?", (key,))
            row = cur.fetchone()
            return row["value"] if row else None

    def config_set(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO config (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
            self._conn.commit()

    # ------------------------------------------------------------- histórico
    def add_event(self, level: str, message: str, keep: int = 500) -> dict:
        entry = {"ts": _now(), "level": level, "message": message}
        with self._lock:
            self._conn.execute(
                "INSERT INTO events (ts, level, message) VALUES (?, ?, ?)",
                (entry["ts"], level, message),
            )
            self._conn.execute(
                "DELETE FROM events WHERE id <= "
                "(SELECT MAX(id) - ? FROM events)",
                (keep,),
            )
            self._conn.commit()
        return entry

    def events(self, limit: int = 100) -> list:
        with self._lock:
            cur = self._conn.execute(
                "SELECT ts, level, message FROM events ORDER BY id DESC LIMIT ?", (limit,)
            )
            return [dict(row) for row in cur.fetchall()]

    def all_uploads(self) -> dict:
        """Mapa asset_id → linha, para a interface cruzar com a lista do Immich."""
        with self._lock:
            cur = self._conn.execute("SELECT * FROM uploads")
            return {row["asset_id"]: dict(row) for row in cur.fetchall()}

    def stats(self, days: int = 14) -> dict:
        """Números para o painel: totais e envios por dia."""
        with self._lock:
            totais = self._conn.execute(
                """
                SELECT COUNT(*) AS n, COALESCE(SUM(size_bytes), 0) AS bytes
                FROM uploads WHERE status = ?
                """,
                (STATUS_DONE,),
            ).fetchone()
            por_dia = self._conn.execute(
                """
                SELECT substr(updated_at, 1, 10) AS dia, COUNT(*) AS n
                FROM uploads
                WHERE status = ? AND updated_at >= ?
                GROUP BY dia ORDER BY dia
                """,
                (
                    STATUS_DONE,
                    (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(),
                ),
            ).fetchall()
            primeiro = self._conn.execute(
                "SELECT MIN(updated_at) AS t FROM uploads WHERE status = ?", (STATUS_DONE,)
            ).fetchone()
            ultimo = self._conn.execute(
                "SELECT MAX(updated_at) AS t FROM uploads WHERE status = ?", (STATUS_DONE,)
            ).fetchone()

        historico = {row["dia"]: row["n"] for row in por_dia}
        hoje = datetime.now(timezone.utc).date()
        serie = []
        for offset in range(days - 1, -1, -1):
            dia = (hoje - timedelta(days=offset)).isoformat()
            serie.append({"day": dia, "count": historico.get(dia, 0)})

        return {
            "uploaded": totais["n"],
            "uploaded_bytes": totais["bytes"],
            "first_upload_at": primeiro["t"] or "",
            "last_upload_at": ultimo["t"] or "",
            "per_day": serie,
        }

    def history(self, limit: int = 30) -> list:
        with self._lock:
            cur = self._conn.execute(
                """
                SELECT asset_id, status, video_id, title, filename, size_bytes,
                       duration, last_error, updated_at
                FROM uploads ORDER BY updated_at DESC LIMIT ?
                """,
                (limit,),
            )
            return [dict(row) for row in cur.fetchall()]

    def reset_failures(self) -> int:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM uploads WHERE status = ?", (STATUS_FAILED,)
            )
            self._conn.commit()
            return cur.rowcount
