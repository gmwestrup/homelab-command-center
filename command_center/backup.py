"""Copies of Command Center's own database, made while it is in use."""

from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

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
