"""How busy and how full each machine was over time, and when a disk will be full.

Every report is kept for three days. After that, one average for each hour is kept for 13 months.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any

from .db import Database

RAW_DAYS, KEEP_DAYS = 3, 400
RANGES = {"day": (1, 300), "week": (7, 3600), "month": (30, 3 * 3600), "year": (365, 86_400)}  # days, seconds for each point
FORECAST_DAYS = 30  # how much of the past decides the pace
ENOUGH_DAYS = 7
SOON_DAYS = 42


def _epoch(text: str) -> int:
    return int(datetime.fromisoformat(text).timestamp())


def _average(values: list[float | None]) -> float | None:
    known = [v for v in values if v is not None]
    return round(sum(known) / len(known), 2) if known else None


def record(db: Database) -> None:
    """Keep the latest report of each machine, once."""
    rows = []
    for host in db.list_hosts():
        memory = 100 * host["memory_used"] / host["memory_total"] if host["memory_total"] and host["memory_used"] is not None else None
        rows.append((host["name"], _epoch(host["seen_at"]), host["cpu"], None if memory is None else round(memory, 2),
                     host["cpu_temp"], json.dumps({v["name"]: [v["used"], v["used"] + v["free"]] for v in host["volumes"]})))
    with db._write_lock, db.connect() as conn:
        conn.executemany("INSERT OR IGNORE INTO host_samples (host, at, cpu, memory, temp, disks) VALUES (?, ?, ?, ?, ?, ?)", rows)


def tidy(db: Database, now: datetime | None = None) -> None:
    """Turn old reports into one average for each hour, and forget the oldest."""
    now = now or datetime.now(timezone.utc)
    hour = lambda at: at - at % 3600
    edge = hour(int((now - timedelta(days=RAW_DAYS)).timestamp()))
    with db._write_lock, db.connect() as conn:
        conn.execute("DELETE FROM host_samples WHERE at < ?", (int((now - timedelta(days=KEEP_DAYS)).timestamp()),))
        groups: dict[tuple[str, int], list[Any]] = {}
        for row in conn.execute("SELECT * FROM host_samples WHERE at < ? AND hourly = 0 ORDER BY at", (edge,)):
            groups.setdefault((row["host"], hour(row["at"])), []).append(row)
        conn.execute("DELETE FROM host_samples WHERE at < ? AND hourly = 0", (edge,))
        conn.executemany(
            "INSERT OR REPLACE INTO host_samples (host, at, cpu, memory, temp, disks, hourly) VALUES (?, ?, ?, ?, ?, ?, 1)",
            [(host, at, *(_average([r[k] for r in rows]) for k in ("cpu", "memory", "temp")), rows[-1]["disks"])
             for (host, at), rows in groups.items()])


def pace(days: list[tuple[float, float]]) -> float:
    """Growth in bytes a day: the middle of the pace between every two days. One big delete or copy hardly moves it."""
    return median((b[1] - a[1]) / (b[0] - a[0]) for i, a in enumerate(days) for b in days[i + 1:])


def forecasts(db: Database, now: datetime | None = None) -> list[dict[str, Any]]:
    """For each volume: how it changed, and in how many days it will be full at this pace."""
    now = now or datetime.now(timezone.utc)
    end, found = now.timestamp(), []
    for host in db.list_hosts():
        with db.connect() as conn:
            rows = conn.execute("SELECT at, disks FROM host_samples WHERE host = ? AND at > ? ORDER BY at",
                                (host["name"], int(end - FORECAST_DAYS * 86_400))).fetchall()
        history: dict[str, dict[int, tuple[float, float, float]]] = {}
        for row in rows:
            for name, (used, size) in json.loads(row["disks"]).items():
                history.setdefault(name, {})[row["at"] // 86_400] = (row["at"] / 86_400, used, size)  # the last of each day
        for volume in host["volumes"]:
            size = volume["used"] + volume["free"]
            # A volume that was made larger or smaller starts over.
            days = [(at, used) for at, used, was in history.get(volume["name"], {}).values() if abs(was - size) < 0.02 * size]
            known = days[-1][0] - days[0][0] if days else 0
            entry = {"host": host["name"], "name": volume["name"], "percent": volume["percent"], "used": volume["used"],
                     "free": volume["free"], "known_days": round(known, 1), "pace": None, "full_in": None, "week": None,
                     "line": [[int(at * 86_400), round(100 * used / size, 2)] for at, used in days] if size else []}
            week = [d for d in days if end / 86_400 - 8.5 <= d[0] <= end / 86_400 - 5.5]
            if week:
                entry["week"] = volume["used"] - min(week, key=lambda d: abs(d[0] - (end / 86_400 - 7)))[1]
            if known >= ENOUGH_DAYS - 0.5 and len(days) >= 5:
                entry["pace"] = pace(days)
                if entry["pace"] > size * 1e-5:
                    left = volume["free"] / entry["pace"]
                    entry["full_in"] = round(left) if left <= 730 else None
            found.append(entry)
    return found


def in_words(days: float) -> str:
    if days < 1:
        return "within a day"
    if days < 14:
        return f"in about {days:.0f} day{'' if round(days) == 1 else 's'}"
    return f"in about {days / 7:.0f} weeks" if days < 70 else f"in about {days / 30.4:.0f} months"


def soon_full(db: Database, now: datetime | None = None) -> list[dict[str, str]]:
    return [{"host": f["host"], "name": f["name"], "text": f"{f['host']}: at its current pace, {f['name']} will be full {in_words(f['full_in'])}"}
            for f in forecasts(db, now) if f["full_in"] is not None and f["full_in"] <= SOON_DAYS]


def series(db: Database, span: str, now: datetime | None = None) -> dict[str, Any]:
    """Points for the graphs. Raises ValueError for an unknown range."""
    if span not in RANGES:
        raise ValueError("range must be day, week, month or year")
    now = now or datetime.now(timezone.utc)
    days, step = RANGES[span]
    end = int(now.timestamp())
    start = end - days * 86_400
    hosts = {h["name"]: {"name": h["name"], "points": []} for h in db.list_hosts()}
    with db.connect() as conn:
        rows = conn.execute("SELECT host, at, cpu, memory, temp FROM host_samples WHERE at >= ? ORDER BY at", (start,)).fetchall()
    groups: dict[tuple[str, int], list[Any]] = {}
    for row in rows:
        if row["host"] in hosts:
            groups.setdefault((row["host"], row["at"] - row["at"] % step), []).append(row)
    for (host, at), items in groups.items():
        hosts[host]["points"].append([at + step // 2 if step > 300 else items[0]["at"], *(_average([r[k] for r in items]) for k in ("cpu", "memory", "temp"))])
    return {"start": start, "end": end, "step": step, "hosts": list(hosts.values())}
