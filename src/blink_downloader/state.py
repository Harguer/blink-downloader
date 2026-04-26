from __future__ import annotations

import json
try:
    import sqlite3
except ModuleNotFoundError:
    from pysqlite3 import dbapi2 as sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dateutil.parser import parse as parse_datetime

from .paths import AppPaths

OVERLAP_HOURS = 48


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_iso_utc(value: str) -> datetime:
    parsed = parse_datetime(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def save_session(session_file: Path, data: dict[str, Any]) -> None:
    if not data:
        if session_file.exists():
            session_file.unlink()
        return

    session_file.parent.mkdir(parents=True, exist_ok=True)
    session_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
    session_file.chmod(0o600)


def load_session(session_file: Path) -> dict[str, Any]:
    if not session_file.exists():
        return {}

    data = json.loads(session_file.read_text(encoding="utf-8"))
    if not data.get("token") and not data.get("refresh_token"):
        return {}
    return data


def build_session_payload(auth_data: dict[str, Any]) -> dict[str, Any]:
    if not auth_data.get("token") or not auth_data.get("refresh_token"):
        return {}

    allowed = {
        "username",
        "token",
        "expires_in",
        "expiration_date",
        "refresh_token",
        "host",
        "region_id",
        "client_id",
        "account_id",
        "user_id",
        "hardware_id",
        "uid",
        "device_id",
    }
    return {
        key: value
        for key, value in auth_data.items()
        if key in allowed and value is not None
    }


@dataclass
class ClipRecord:
    remote_key: str
    camera_name: str
    created_at_utc: str
    file_path: str
    status: str
    size_bytes: int | None = None
    sha256: str | None = None
    last_error: str | None = None
    downloaded_at_utc: str | None = None
    metadata_json: str | None = None


class ArchiveState:
    def __init__(self, paths: AppPaths):
        self.paths = paths
        self.paths.ensure()
        self.conn = sqlite3.connect(self.paths.archive_db)
        self.conn.row_factory = sqlite3.Row
        self._init_db()

    def close(self) -> None:
        self.conn.close()

    def _init_db(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS clips (
                remote_key TEXT PRIMARY KEY,
                camera_name TEXT NOT NULL,
                created_at_utc TEXT NOT NULL,
                file_path TEXT NOT NULL,
                size_bytes INTEGER,
                sha256 TEXT,
                status TEXT NOT NULL,
                attempt_count INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                downloaded_at_utc TEXT,
                metadata_json TEXT
            );

            CREATE TABLE IF NOT EXISTS sync_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    def record_attempt(
        self,
        *,
        remote_key: str,
        camera_name: str,
        created_at_utc: str,
        file_path: str,
        status: str,
        metadata: dict[str, Any],
        size_bytes: int | None = None,
        sha256: str | None = None,
        last_error: str | None = None,
    ) -> None:
        downloaded_at = utc_now_iso() if status == "downloaded" else None
        self.conn.execute(
            """
            INSERT INTO clips (
                remote_key, camera_name, created_at_utc, file_path, size_bytes,
                sha256, status, attempt_count, last_error, downloaded_at_utc, metadata_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
            ON CONFLICT(remote_key) DO UPDATE SET
                camera_name=excluded.camera_name,
                created_at_utc=excluded.created_at_utc,
                file_path=excluded.file_path,
                size_bytes=excluded.size_bytes,
                sha256=excluded.sha256,
                status=excluded.status,
                attempt_count=clips.attempt_count + 1,
                last_error=excluded.last_error,
                downloaded_at_utc=excluded.downloaded_at_utc,
                metadata_json=excluded.metadata_json
            """,
            (
                remote_key,
                camera_name,
                created_at_utc,
                file_path,
                size_bytes,
                sha256,
                status,
                last_error,
                downloaded_at,
                json.dumps(metadata, sort_keys=True),
            ),
        )
        self.conn.commit()

    def is_downloaded(self, remote_key: str) -> bool:
        row = self.conn.execute(
            "SELECT status FROM clips WHERE remote_key = ?",
            (remote_key,),
        ).fetchone()
        return bool(row and row["status"] == "downloaded")

    def latest_downloaded_created_at(self) -> str | None:
        row = self.conn.execute(
            "SELECT MAX(created_at_utc) AS created_at_utc FROM clips WHERE status = 'downloaded'"
        ).fetchone()
        if not row:
            return None
        return row["created_at_utc"]

    def incremental_since(self) -> str:
        latest = self.latest_downloaded_created_at()
        if latest is None:
            return "1970-01-01 00:00:00+00:00"
        value = parse_iso_utc(latest) - timedelta(hours=OVERLAP_HOURS)
        return value.isoformat()

    def set_sync_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            """
            INSERT INTO sync_meta(key, value) VALUES(?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )
        self.conn.commit()

    def get_sync_meta(self, key: str) -> str | None:
        row = self.conn.execute(
            "SELECT value FROM sync_meta WHERE key = ?",
            (key,),
        ).fetchone()
        return None if row is None else row["value"]

    def verify_files(self, dest_root: Path) -> tuple[int, int]:
        rows = self.conn.execute(
            "SELECT file_path, status FROM clips WHERE status = 'downloaded'"
        ).fetchall()
        found = 0
        missing = 0
        for row in rows:
            path = Path(row["file_path"])
            if not path.is_absolute():
                path = dest_root / path
            if path.exists():
                found += 1
            else:
                missing += 1
        return found, missing
