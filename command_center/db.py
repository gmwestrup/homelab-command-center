"""SQLite storage for Homelab Command Center.

The asset and observation tables use the same schema as TechInventory (user_version 1),
so an existing TechInventory database opens unchanged. The service-check and container
tables are added beside them and do not change that schema.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 1
SERVICE_HISTORY_LIMIT = 2500  # check rows kept per service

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
    # source is 'settings' (from CC_SERVICES) or 'page' (added in the browser)
    """CREATE TABLE IF NOT EXISTS services (
        name TEXT PRIMARY KEY,
        target TEXT NOT NULL,
        source TEXT NOT NULL CHECK (source IN ('settings', 'page'))
    )""",
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    # One row per open problem. sent = 0 means the alert still has to be delivered.
    """CREATE TABLE IF NOT EXISTS alert_state (
        key TEXT PRIMARY KEY,
        message TEXT NOT NULL,
        sent INTEGER NOT NULL DEFAULT 0
    )""",
    # The latest health report of each machine. source is 'local' or 'agent'.
    """CREATE TABLE IF NOT EXISTS hosts (
        name TEXT PRIMARY KEY,
        source TEXT NOT NULL CHECK (source IN ('local', 'agent')),
        seen_at TEXT NOT NULL,
        report TEXT NOT NULL
    )""",
    # Assets whose presence on the network is checked. Their results are kept in
    # service_checks under the name "asset:<id>".
    # Where each network device was seen. is_new = 1 when it was never known before.
    """CREATE TABLE IF NOT EXISTS sightings (
        network TEXT NOT NULL, mac TEXT NOT NULL, ip TEXT NOT NULL,
        first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, is_new INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (network, mac, ip)
    )""",
    # A confirmed failure of something that is checked: two failed checks in a row or more.
    """CREATE TABLE IF NOT EXISTS outages (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, detail TEXT NOT NULL,
        started_at TEXT NOT NULL, ended_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS outages_by_name ON outages(name, started_at)",
    # When checking began, which service_checks forgets after a while.
    "CREATE TABLE IF NOT EXISTS checked_since (name TEXT PRIMARY KEY, since TEXT NOT NULL)",
    # Pictures for the app buttons. own = 1 was chosen by hand. An empty version means none was found.
    """CREATE TABLE IF NOT EXISTS app_icons (
        name TEXT PRIMARY KEY, mime TEXT NOT NULL, data BLOB NOT NULL, version TEXT NOT NULL,
        own INTEGER NOT NULL DEFAULT 0, address TEXT NOT NULL, checked_at TEXT NOT NULL
    )""",
    # Reports of each machine over time. at is in seconds. hourly = 1 is the average of one hour.
    """CREATE TABLE IF NOT EXISTS host_samples (
        host TEXT NOT NULL, at INTEGER NOT NULL, cpu REAL, memory REAL, temp REAL,
        disks TEXT NOT NULL, hourly INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (host, at)
    )""",
    "CREATE TABLE IF NOT EXISTS watched_assets (asset_id TEXT PRIMARY KEY)",
    """CREATE TABLE IF NOT EXISTS link_history (
        id INTEGER PRIMARY KEY,
        interface_id INTEGER NOT NULL,
        action TEXT NOT NULL CHECK (action IN ('linked', 'unlinked')),
        asset_name TEXT NOT NULL,
        at TEXT NOT NULL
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
            columns = {r["name"] for r in db.execute("PRAGMA table_info(alert_state)")}
            for column in ("opened_at", "hidden_until"):
                if column not in columns:
                    db.execute(f"ALTER TABLE alert_state ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            if not db.execute("SELECT 1 FROM meta WHERE key = 'outages_from_checks'").fetchone():
                # Coming from a version without outages: work them out from the stored checks.
                for row in db.execute("SELECT name, status, detail, checked_at FROM service_checks ORDER BY id").fetchall():
                    self._note_outage(db, *row)
                db.execute("INSERT INTO meta (key, value) VALUES ('outages_from_checks', '1')")

    # Service checks ---------------------------------------------------------

    def record_service_check(self, name: str, status: str, detail: str, checked_at: str) -> None:
        if status not in ("up", "down"):
            raise ValueError(f"unknown service status: {status!r}")
        with self._write_lock, self.connect() as db:
            db.execute(
                "INSERT INTO service_checks (name, status, detail, checked_at) VALUES (?, ?, ?, ?)",
                (name, status, detail, checked_at),
            )
            self._note_outage(db, name, status, detail, checked_at)
            db.execute(
                "DELETE FROM service_checks WHERE name = ? AND id NOT IN ("
                "SELECT id FROM service_checks WHERE name = ? ORDER BY id DESC LIMIT ?)",
                (name, name, SERVICE_HISTORY_LIMIT),
            )

    @staticmethod
    def _note_outage(db: sqlite3.Connection, name: str, status: str, detail: str, at: str) -> None:
        """Keep the outage list up to date with one check. A single failure is only a hiccup."""
        db.execute("INSERT OR IGNORE INTO checked_since (name, since) VALUES (?, ?)", (name, at))
        key = f"failing:{name}"
        if status == "up":
            db.execute("UPDATE outages SET ended_at = ? WHERE name = ? AND ended_at IS NULL", (at, name))
            db.execute("DELETE FROM meta WHERE key = ?", (key,))
            return
        if db.execute("SELECT 1 FROM outages WHERE name = ? AND ended_at IS NULL", (name,)).fetchone():
            return
        first = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if first is None:
            db.execute("INSERT INTO meta (key, value) VALUES (?, ?)", (key, at))
            return
        db.execute("INSERT INTO outages (name, detail, started_at) VALUES (?, ?, ?)", (name, detail, first["value"]))
        db.execute("DELETE FROM meta WHERE key = ?", (key,))
        year_ago = (datetime.fromisoformat(at) - timedelta(days=365)).isoformat(timespec="seconds")
        db.execute("DELETE FROM outages WHERE ended_at < ?", (year_ago,))

    @staticmethod
    def _forget_checks(db: sqlite3.Connection, name: str) -> None:
        for table in ("service_checks", "outages", "checked_since"):
            db.execute(f"DELETE FROM {table} WHERE name = ?", (name,))
        db.execute("DELETE FROM meta WHERE key = ?", (f"failing:{name}",))

    def outages(self, since: str, name: str | None = None) -> list[dict[str, Any]]:
        """Outages that lasted into the time after since, newest first."""
        with self.connect() as db:
            return [dict(r) for r in db.execute(
                "SELECT name, detail, started_at, ended_at FROM outages WHERE (ended_at IS NULL OR ended_at > ?) "
                "AND (? IS NULL OR name = ?) ORDER BY started_at DESC, id DESC", (since, name, name))]

    def checked_since(self) -> dict[str, str]:
        with self.connect() as db:
            return {r["name"]: r["since"] for r in db.execute("SELECT name, since FROM checked_since")}

    def sync_settings_services(self, targets: dict[str, str]) -> None:
        """Make the 'settings' services match CC_SERVICES. Services added in the page are kept."""
        with self._write_lock, self.connect() as db:
            db.execute("DELETE FROM services WHERE source = 'settings'")
            db.executemany(
                "INSERT INTO services (name, target, source) VALUES (?, ?, 'settings') "
                "ON CONFLICT(name) DO UPDATE SET target = excluded.target, source = 'settings'",
                list(targets.items()),
            )

    def list_services(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM services ORDER BY name COLLATE NOCASE")]

    def add_service(self, name: str, target: str) -> None:
        with self._write_lock, self.connect() as db:
            if db.execute("SELECT 1 FROM services WHERE name = ? COLLATE NOCASE", (name,)).fetchone():
                raise ValueError(f"There is already a service called {name}")
            # A new service must not inherit the history of an old one with the same name.
            self._forget_checks(db, name)
            db.execute("INSERT INTO services (name, target, source) VALUES (?, ?, 'page')", (name, target))

    def remove_service(self, name: str) -> None:
        with self._write_lock, self.connect() as db:
            row = db.execute("SELECT source FROM services WHERE name = ?", (name,)).fetchone()
            if row is None:
                raise KeyError("Service not found")
            if row["source"] == "settings":
                raise ValueError("This service comes from CC_SERVICES. Remove it there.")
            db.execute("DELETE FROM services WHERE name = ?", (name,))
            self._forget_checks(db, name)
            db.execute("DELETE FROM alert_state WHERE key = ?", (f"service:{name}",))

    def service_history(self, name: str, limit: int) -> list[dict[str, Any]]:
        """Newest first."""
        with self.connect() as db:
            return [dict(r) for r in db.execute(
                "SELECT status, detail, checked_at FROM service_checks WHERE name = ? ORDER BY id DESC LIMIT ?",
                (name, limit))]

    @staticmethod
    def _results(db: sqlite3.Connection, name: str, since: str, recent: int) -> dict[str, Any]:
        rows = db.execute("SELECT status, detail, checked_at FROM service_checks WHERE name = ? "
                          "ORDER BY id DESC LIMIT ?", (name, recent)).fetchall()
        total, up = db.execute("SELECT COUNT(*), COALESCE(SUM(status = 'up'), 0) FROM service_checks "
                               "WHERE name = ? AND checked_at >= ?", (name, since)).fetchone()
        return {
            "status": rows[0]["status"] if rows else "waiting",
            "detail": rows[0]["detail"] if rows else "",
            "checked_at": rows[0]["checked_at"] if rows else "",
            "recent": [r["status"] for r in reversed(rows)],
            "uptime": round(100 * up / total, 1) if total else None,
        }

    def service_overview(self, since: str, recent: int = 30) -> list[dict[str, Any]]:
        """Each service with its latest check, recent results (oldest first) and uptime since a time."""
        services = self.list_services()
        with self.connect() as db:
            for service in services:
                service.update(self._results(db, service["name"], since, recent))
        return services

    # Watched devices ----------------------------------------------------------

    def set_watched(self, asset_ids: list[str], watch: bool) -> int:
        """Start or stop watching assets. Returns how many changed."""
        changed = 0
        with self._write_lock, self.connect() as db:
            for asset_id in asset_ids:
                if watch:
                    changed += db.execute("INSERT OR IGNORE INTO watched_assets SELECT id FROM assets WHERE id = ?",
                                          (asset_id,)).rowcount
                else:
                    changed += db.execute("DELETE FROM watched_assets WHERE asset_id = ?", (asset_id,)).rowcount
                    self._forget_checks(db, f"asset:{asset_id}")
                    db.execute("DELETE FROM alert_state WHERE key = ?", (f"device:{asset_id}",))
        return changed

    def watched_assets(self) -> list[dict[str, Any]]:
        """Watched assets with every address known for them: their own, then those of linked devices."""
        with self.connect() as db:
            assets = [dict(r) for r in db.execute(
                "SELECT a.id, a.name, a.category, a.location, a.ip, a.mac FROM watched_assets w "
                "JOIN assets a ON a.id = w.asset_id ORDER BY a.name COLLATE NOCASE")]
            for asset in assets:
                asset["linked"] = [dict(r) for r in db.execute(
                    "SELECT i.mac, (SELECT ip FROM observations WHERE interface_id = i.id ORDER BY id DESC LIMIT 1) "
                    "AS ip FROM observed_interfaces i WHERE i.asset_id = ?", (asset["id"],))]
        return assets

    def device_overview(self, since: str) -> list[dict[str, Any]]:
        assets = self.watched_assets()
        with self.connect() as db:
            for asset in assets:
                del asset["linked"]
                asset.update(self._results(db, f"asset:{asset['id']}", since, 1))
        return assets

    # Notes shared by the web page and the collector ---------------------------

    def new_devices_since(self, since: str) -> int:
        with self.connect() as db:
            return db.execute("SELECT COUNT(DISTINCT mac) FROM sightings WHERE is_new = 1 AND first_seen >= ?", (since,)).fetchone()[0]

    def warranties_between(self, first: str, last: str) -> list[dict[str, Any]]:
        with self.connect() as db:
            return [dict(r) for r in db.execute(
                "SELECT id, name, warranty_end FROM assets WHERE status != 'Retired' AND warranty_end BETWEEN ? AND ? "
                "ORDER BY warranty_end", (first, last))]

    def icon_sources(self) -> dict[str, dict[str, Any]]:
        with self.connect() as db:
            return {r["name"]: dict(r) for r in db.execute("SELECT name, version, own, address, checked_at FROM app_icons")}

    def icon_versions(self) -> dict[str, dict[str, Any]]:
        return {name: {"version": r["version"], "own": bool(r["own"])} for name, r in self.icon_sources().items()}

    def icon(self, name: str) -> tuple[str, bytes]:
        with self.connect() as db:
            row = db.execute("SELECT mime, data FROM app_icons WHERE name = ? AND version != ''", (name,)).fetchone()
        if row is None:
            raise KeyError("There is no picture")
        return row["mime"], row["data"]

    def save_icon(self, name: str, mime: str, data: bytes, version: str, own: bool, address: str, at: str) -> None:
        """A picture that was found never replaces one that was chosen by hand."""
        with self._write_lock, self.connect() as db:
            db.execute("""INSERT INTO app_icons (name, mime, data, version, own, address, checked_at) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET mime = excluded.mime, data = excluded.data, version = excluded.version,
                own = excluded.own, address = excluded.address, checked_at = excluded.checked_at
                WHERE excluded.own = 1 OR app_icons.own = 0""", (name, mime, data, version, int(own), address, at))

    def touch_icon(self, name: str, at: str) -> None:
        with self._write_lock, self.connect() as db:
            db.execute("UPDATE app_icons SET checked_at = ? WHERE name = ?", (at, name))

    def drop_icon(self, name: str) -> None:
        with self._write_lock, self.connect() as db:
            db.execute("DELETE FROM app_icons WHERE name = ?", (name,))

    def forget_icons(self, names: set[str]) -> None:
        """Apps that are gone. A picture chosen by hand stays, in case the app comes back."""
        with self._write_lock, self.connect() as db:
            db.executemany("DELETE FROM app_icons WHERE name = ? AND own = 0", [(n,) for n in names])

    def set_meta(self, key: str, value: str) -> None:
        with self._write_lock, self.connect() as db:
            db.execute("INSERT INTO meta (key, value) VALUES (?, ?) "
                       "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    def all_meta(self) -> dict[str, str]:
        with self.connect() as db:
            return {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM meta")}

    def take_meta(self, key: str) -> str | None:
        """Read a request and clear it."""
        with self.connect() as db:
            if db.execute("SELECT 1 FROM meta WHERE key = ?", (key,)).fetchone() is None:
                return None
        with self._write_lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            db.execute("DELETE FROM meta WHERE key = ?", (key,))
            return row["value"] if row else None

    # Machine health -----------------------------------------------------------

    def save_host(self, report: dict[str, Any], source: str, seen_at: str) -> None:
        name = report["name"]
        with self._write_lock, self.connect() as db:
            if source == "local":
                # This machine has one name. Forget the old one if it was renamed.
                db.execute("DELETE FROM hosts WHERE source = 'local' AND name != ?", (name,))
            elif db.execute("SELECT 1 FROM hosts WHERE name = ? AND source = 'local'", (name,)).fetchone():
                raise ValueError("That is the name of the machine Command Center runs on. Set CC_HOST_NAME.")
            elif (db.execute("SELECT COUNT(*) FROM hosts").fetchone()[0] >= 50
                  and not db.execute("SELECT 1 FROM hosts WHERE name = ?", (name,)).fetchone()):
                raise ValueError("Too many machines")
            db.execute("INSERT INTO hosts (name, source, seen_at, report) VALUES (?, ?, ?, ?) "
                       "ON CONFLICT(name) DO UPDATE SET source = excluded.source, "
                       "seen_at = excluded.seen_at, report = excluded.report",
                       (name, source, seen_at, json.dumps(report)))

    def list_hosts(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM hosts ORDER BY source = 'agent', name COLLATE NOCASE").fetchall()
        return [json.loads(r["report"]) | {"source": r["source"], "seen_at": r["seen_at"]} for r in rows]

    def forget_host(self, name: str) -> None:
        with self._write_lock, self.connect() as db:
            if not db.execute("DELETE FROM hosts WHERE name = ?", (name,)).rowcount:
                raise KeyError("Machine not found")
            db.execute("DELETE FROM host_samples WHERE host = ?", (name,))

    # Alerts -----------------------------------------------------------------

    def open_alerts(self) -> dict[str, dict[str, Any]]:
        with self.connect() as db:
            return {r["key"]: dict(r) for r in db.execute("SELECT * FROM alert_state")}

    def open_alert(self, key: str, message: str) -> None:
        with self._write_lock, self.connect() as db:
            db.execute("INSERT INTO alert_state (key, message, opened_at) VALUES (?, ?, ?) ON CONFLICT(key) DO NOTHING",
                       (key, message, utcnow()))

    def hide_alert(self, key: str, until: str) -> None:
        """Leave an open problem off the home page until a time. Empty shows it again."""
        with self._write_lock, self.connect() as db:
            if not db.execute("UPDATE alert_state SET hidden_until = ? WHERE key = ?", (until, key)).rowcount:
                raise KeyError("This is no longer open")

    def mark_alert_sent(self, key: str) -> None:
        with self._write_lock, self.connect() as db:
            db.execute("UPDATE alert_state SET sent = 1 WHERE key = ?", (key,))

    def close_alert(self, key: str) -> None:
        with self._write_lock, self.connect() as db:
            db.execute("DELETE FROM alert_state WHERE key = ?", (key,))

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
            return [dict(row) for row in db.execute("SELECT * FROM containers ORDER BY name COLLATE NOCASE")]
