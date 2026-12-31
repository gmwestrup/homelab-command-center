"""SQLite storage for Homelab Command Center.

The asset and observation tables use the same schema as TechInventory (user_version 1),
so an existing TechInventory database opens unchanged. The service-check and container
tables are added beside them and do not change that schema.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 1
SERVICE_HISTORY_LIMIT = 500  # check rows kept per service

FIELDS = (
    "id", "name", "category", "manufacturer", "model", "serial", "location", "owner",
    "status", "ip", "mac", "purchase_date", "warranty_end", "tags", "notes", "source",
)

ASSETS_SQL = (
    "CREATE TABLE IF NOT EXISTS assets (id TEXT PRIMARY KEY, "
    + ", ".join(f"{f} TEXT NOT NULL" for f in FIELDS[1:])
    + ")"
)

OBSERVATION_MIGRATION = (
    """CREATE TABLE observation_imports (
        id INTEGER PRIMARY KEY, network TEXT NOT NULL, source TEXT NOT NULL,
        imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        added INTEGER NOT NULL, skipped INTEGER NOT NULL, rejected INTEGER NOT NULL
    )""",
    """CREATE TABLE observed_interfaces (
        id INTEGER PRIMARY KEY, network TEXT NOT NULL, mac TEXT NOT NULL,
        asset_id TEXT REFERENCES assets(id), UNIQUE(network, mac)
    )""",
    """CREATE TABLE observations (
        id INTEGER PRIMARY KEY, interface_id INTEGER NOT NULL REFERENCES observed_interfaces(id),
        import_id INTEGER NOT NULL REFERENCES observation_imports(id),
        ip TEXT NOT NULL, hostname TEXT NOT NULL
    )""",
    "CREATE INDEX observations_by_interface ON observations(interface_id, id DESC)",
)

ADDITIONAL_SQL = (
    """CREATE TABLE IF NOT EXISTS service_checks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('up', 'down')),
        detail TEXT NOT NULL,
        checked_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_service_checks_name ON service_checks (name, id)",
    """CREATE TABLE IF NOT EXISTS containers (
        container_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        image TEXT NOT NULL,
        state TEXT NOT NULL,
        status TEXT NOT NULL,
        ports TEXT NOT NULL,
        observed_at TEXT NOT NULL
    )""",
)


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.Lock()
        self._initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Open a connection that commits on success and rolls back on error."""
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def _initialize(self) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise ValueError("Database was created by a newer version of this tool")
            db.execute(ASSETS_SQL)
            if version == 0:
                for statement in OBSERVATION_MIGRATION:
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            for statement in ADDITIONAL_SQL:
                db.execute(statement)

    # Service checks ---------------------------------------------------------

    def record_service_check(self, name: str, status: str, detail: str, checked_at: str) -> None:
        if status not in ("up", "down"):
            raise ValueError(f"unknown service status: {status!r}")
        with self._write_lock, self.connect() as db:
            db.execute(
                "INSERT INTO service_checks (name, status, detail, checked_at) VALUES (?, ?, ?, ?)",
                (name, status, detail, checked_at),
            )
            db.execute(
                "DELETE FROM service_checks WHERE name = ? AND id NOT IN ("
                "SELECT id FROM service_checks WHERE name = ? ORDER BY id DESC LIMIT ?)",
                (name, name, SERVICE_HISTORY_LIMIT),
            )

    def latest_service_checks(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT s.name, s.status, s.detail, s.checked_at FROM service_checks s "
                "JOIN (SELECT name, MAX(id) AS max_id FROM service_checks GROUP BY name) m "
                "ON s.id = m.max_id ORDER BY s.name"
            )
            return [dict(row) for row in rows]

    # Containers -------------------------------------------------------------

    def replace_containers(self, rows: list[dict[str, str]], observed_at: str) -> None:
        """Replace the container snapshot. Containers that disappeared are removed."""
        with self._write_lock, self.connect() as db:
            db.execute("DELETE FROM containers")
            db.executemany(
                "INSERT INTO containers (container_id, name, image, state, status, ports, observed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (r["container_id"], r["name"], r["image"], r["state"], r["status"], r["ports"], observed_at)
                    for r in rows
                ],
            )

    def list_containers(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM containers ORDER BY name")]
