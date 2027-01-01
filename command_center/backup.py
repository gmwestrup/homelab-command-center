"""Copies of Command Center's own database, made while it is in use."""

from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from .db import FIELDS, SCHEMA_VERSION, Database

# Written by the collector from its settings. They describe this machine, so they survive a restore.
KEEP = ("collector_at", "collector_interval", "collector_docker", "scan_networks", "scan_error", "scan_sweep", "disk_limit",
        "summary_day", "alerts_on", "backup", "weather_since")
NAME = re.compile(r"command-center-\d{4}-\d{2}-\d{2}\.db")


def copy_database(source: Path, target: Path) -> None:
    """Write a complete, checked copy. The target appears only when it is good."""
    part = target.with_name(target.name + ".part")
    part.unlink(missing_ok=True)
    try:
        with closing(sqlite3.connect(source, timeout=30)) as original, closing(sqlite3.connect(part)) as copy:
            original.backup(copy)
            if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise OSError("the copy is damaged, so it was not kept")
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)


def backup_bytes(source: Path) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / "copy.db"
        copy_database(source, target)
        return target.read_bytes()


def list_backups(folder: Path) -> list[Path]:
    """Oldest first. Only files that this program named itself."""
    return sorted(p for p in folder.glob("command-center-*.db") if NAME.fullmatch(p.name)) if folder.is_dir() else []


def check_backup(path: Path) -> int:
    """How many assets a backup holds. Raises ValueError when it is not one of ours, or damaged."""
    with open(path, "rb") as file:
        if file.read(16) != b"SQLite format 3\x00":
            raise ValueError("This is not a backup of Command Center")
    try:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("This backup is damaged")
            kinds = {(kind, name) for kind, name in db.execute("SELECT type, name FROM sqlite_master")}
            columns = {row[1] for row in db.execute("PRAGMA table_info(assets)")}
            # Command Center makes no views or triggers, which could change data behind its back.
            if not set(FIELDS) <= columns or ("table", "observations") not in kinds or {k for k, _ in kinds} & {"view", "trigger"}:
                raise ValueError("This is not a backup of Command Center")
            if db.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
                raise ValueError("This backup was made by a newer version. Update Command Center first.")
            return db.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
    except sqlite3.DatabaseError:
        raise ValueError("This backup is damaged") from None


def restore(db: Database, upload: Path, now: str) -> dict[str, object]:
    """Replace everything with a backup, after keeping a copy of what is here now."""
    assets = check_backup(upload)
    live = Path(db.path)
    folder = live.parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    kept = folder / f"before-restore-{re.sub(r'[^0-9]', '', now)[:14]}.db"
    copy_database(live, kept)
    settings = {k: v for k, v in db.all_meta().items() if k in KEEP}
    with db._write_lock, closing(sqlite3.connect(upload)) as source, closing(sqlite3.connect(live, timeout=30)) as target:
        source.backup(target)
    db._initialize()  # a backup of an older version is brought up to date
    for key in KEEP:
        if key in settings:
            db.set_meta(key, settings[key])
        else:
            db.take_meta(key)
    return {"assets": assets, "kept": kept.name}


def daily_backup(source: Path, folder: Path, keep: int, today: str) -> Path | None:
    """Make today's copy if there is none yet, then remove the oldest above the limit."""
    target = folder / f"command-center-{today}.db"
    if target.exists():
        return None
    folder.mkdir(parents=True, exist_ok=True)
    copy_database(source, target)
    for old in list_backups(folder)[:-keep]:
        old.unlink()
    return target
