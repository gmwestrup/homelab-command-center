"""SQLite storage layer for Homelab Command Center."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS addresses (
    asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('ip', 'mac')),
    value TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    PRIMARY KEY (asset_id, kind, value)
);
CREATE TABLE IF NOT EXISTS attributes (
    asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    value TEXT NOT NULL,
    confidence TEXT NOT NULL CHECK (confidence IN ('discovered', 'inferred', 'confirmed')),
    source TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (asset_id, name)
);
CREATE INDEX IF NOT EXISTS idx_addresses_value ON addresses (kind, value);
CREATE INDEX IF NOT EXISTS idx_attributes_name_value ON attributes (name, value);
CREATE TABLE IF NOT EXISTS service_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('up', 'down')),
    detail TEXT NOT NULL,
    checked_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_service_checks_name ON service_checks (name, id);
CREATE TABLE IF NOT EXISTS containers (
    container_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    image TEXT NOT NULL,
    state TEXT NOT NULL,
    status TEXT NOT NULL,
    ports TEXT NOT NULL,
    observed_at TEXT NOT NULL
);
"""

# A higher rank can overwrite a lower one; a user-confirmed fact is never
# overwritten by a later scan.
CONFIDENCE_RANK = {"discovered": 1, "inferred": 2, "confirmed": 3}

SERVICE_HISTORY_LIMIT = 500  # check rows kept per service


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(row) for row in self._conn.execute(sql, params).fetchall()]

    def _query_one(self, sql: str, params: tuple = ()) -> dict[str, Any] | None:
        rows = self._query(sql, params)
        return rows[0] if rows else None

    def _execute(self, sql: str, params: tuple = ()) -> None:
        with self._lock:
            self._conn.execute(sql, params)
            self._conn.commit()

    # Assets -----------------------------------------------------------------

    def create_asset(self, now: str) -> str:
        asset_id = "HCC-" + uuid.uuid4().hex[:8].upper()
        self._execute(
            "INSERT INTO assets (id, first_seen, last_seen) VALUES (?, ?, ?)",
            (asset_id, now, now),
        )
        return asset_id

    def touch_asset(self, asset_id: str, now: str) -> None:
        self._execute("UPDATE assets SET last_seen = ? WHERE id = ?", (now, asset_id))

    def list_asset_ids(self) -> list[str]:
        return [r["id"] for r in self._query("SELECT id FROM assets ORDER BY first_seen")]

    def get_asset(self, asset_id: str) -> dict[str, Any] | None:
        asset = self._query_one("SELECT * FROM assets WHERE id = ?", (asset_id,))
        if asset is None:
            return None
        asset["addresses"] = self._query(
            "SELECT kind, value, first_seen, last_seen FROM addresses "
            "WHERE asset_id = ? ORDER BY kind, last_seen DESC",
            (asset_id,),
        )
        attrs = self._query(
            "SELECT name, value, confidence, source, updated_at FROM attributes WHERE asset_id = ?",
            (asset_id,),
        )
        asset["attributes"] = {a["name"]: a for a in attrs}
        return asset

    # Addresses --------------------------------------------------------------

    def find_asset_by_address(self, kind: str, value: str) -> str | None:
        row = self._query_one(
            "SELECT asset_id FROM addresses WHERE kind = ? AND value = ? "
            "ORDER BY last_seen DESC LIMIT 1",
            (kind, value),
        )
        return row["asset_id"] if row else None

    def find_asset_by_hostname(self, hostname: str) -> str | None:
        rows = self._query(
            "SELECT asset_id FROM attributes WHERE name = 'hostname' AND value = ?",
            (hostname,),
        )
        # An ambiguous hostname is not a match.
        return rows[0]["asset_id"] if len(rows) == 1 else None

    def find_asset_by_unverified_ip(self, ip: str) -> str | None:
        """Match an asset that has no MAC address and last used this IP."""
        row = self._query_one(
            "SELECT a.asset_id FROM addresses a "
            "WHERE a.kind = 'ip' AND a.value = ? "
            "AND NOT EXISTS (SELECT 1 FROM addresses m "
            "WHERE m.asset_id = a.asset_id AND m.kind = 'mac') "
            "ORDER BY a.last_seen DESC LIMIT 1",
            (ip,),
        )
        return row["asset_id"] if row else None

    def touch_address(self, asset_id: str, kind: str, value: str, now: str) -> None:
        self._execute(
            "INSERT INTO addresses (asset_id, kind, value, first_seen, last_seen) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (asset_id, kind, value) DO UPDATE SET last_seen = excluded.last_seen",
            (asset_id, kind, value, now, now),
        )

    # Attributes -------------------------------------------------------------

    def set_attribute(
        self, asset_id: str, name: str, value: str, confidence: str, source: str, now: str
    ) -> bool:
        if confidence not in CONFIDENCE_RANK:
            raise ValueError(f"unknown confidence level: {confidence!r}")
        with self._lock:
            existing = self._query_one(
                "SELECT confidence FROM attributes WHERE asset_id = ? AND name = ?",
                (asset_id, name),
            )
            if existing and CONFIDENCE_RANK[existing["confidence"]] > CONFIDENCE_RANK[confidence]:
                return False
            self._execute(
                "INSERT INTO attributes (asset_id, name, value, confidence, source, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (asset_id, name) DO UPDATE SET "
                "value = excluded.value, confidence = excluded.confidence, "
                "source = excluded.source, updated_at = excluded.updated_at",
                (asset_id, name, value, confidence, source, now),
            )
            return True

    # Service checks ---------------------------------------------------------

    def record_service_check(self, name: str, status: str, detail: str, checked_at: str) -> None:
        if status not in ("up", "down"):
            raise ValueError(f"unknown service status: {status!r}")
        with self._lock:
            self._conn.execute(
                "INSERT INTO service_checks (name, status, detail, checked_at) VALUES (?, ?, ?, ?)",
                (name, status, detail, checked_at),
            )
            # Keep the history bounded per service.
            self._conn.execute(
                "DELETE FROM service_checks WHERE name = ? AND id NOT IN ("
                "SELECT id FROM service_checks WHERE name = ? ORDER BY id DESC LIMIT ?)",
                (name, name, SERVICE_HISTORY_LIMIT),
            )
            self._conn.commit()

    def latest_service_checks(self) -> list[dict[str, Any]]:
        return self._query(
            "SELECT s.name, s.status, s.detail, s.checked_at FROM service_checks s "
            "JOIN (SELECT name, MAX(id) AS max_id FROM service_checks GROUP BY name) m "
            "ON s.id = m.max_id ORDER BY s.name"
        )

    # Containers -------------------------------------------------------------

    def replace_containers(self, rows: list[dict[str, str]], observed_at: str) -> None:
        """Replace the container snapshot. Containers that disappeared are removed."""
        with self._lock:
            self._conn.execute("DELETE FROM containers")
            self._conn.executemany(
                "INSERT INTO containers (container_id, name, image, state, status, ports, observed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (r["container_id"], r["name"], r["image"], r["state"], r["status"], r["ports"], observed_at)
                    for r in rows
                ],
            )
            self._conn.commit()

    def list_containers(self) -> list[dict[str, Any]]:
        return self._query("SELECT * FROM containers ORDER BY name")
