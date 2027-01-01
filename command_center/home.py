"""The home page: everything that needs attention, and how reliable things have been."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from . import drives, network, trends, weather
from .alerts import is_late
from .apps import app_links
from .collector import collector_is_running
from .db import Database

HISTORY_DAYS = 30
# Alert kind: (what to call it, where to look, is it a problem or only something to check)
AREAS = {
    "service": ("Service", "/status#services", "problem"),
    "device": ("Device", "/status#devices", "problem"),
    "container": ("Container", "/status#containers", "problem"),
    "host": ("NAS", "/status#nas", "problem"),
    "media": ("Download", "/downloads", "problem"),
    "backup": ("Backup", "/status", "problem"),
    "warranty": ("Warranty", "/inventory", "check"),
    "certificate": ("Certificate", "/status#certificates", "check"),
}


def _seconds(start: str, end: str) -> float:
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()


def uptime(outages: list[dict[str, Any]], since: str, now: datetime, days: int) -> float | None:
    """Percent of the time that something was up, from its outages."""
    end = now.isoformat(timespec="seconds")
    start = max(since, (now - timedelta(days=days)).isoformat(timespec="seconds"))
    length = _seconds(start, end)
    if length <= 0:
        return None
    down = sum(max(0.0, _seconds(max(start, o["started_at"]), min(end, o["ended_at"] or end))) for o in outages
               if (o["ended_at"] or end) > start)
    percent = 100 * (1 - min(down, length) / length)
    return 99.9 if 99.9 < percent < 100 else round(percent, 1)  # never call it 100 when it was down


def names(db: Database) -> dict[str, dict[str, str]]:
    """Everything that is being checked: {name in the history: what to show}"""
    found = {s["name"]: {"label": s["name"], "kind": "service"} for s in db.list_services()}
    found |= {f"asset:{a['id']}": {"label": a["name"], "kind": "device"} for a in db.watched_assets()}
    return found


def history(db: Database, name: str, now: datetime | None = None) -> dict[str, Any]:
    """Outages and uptime of one service or device. Raises KeyError when it is not checked."""
    now = now or datetime.now(timezone.utc)
    known = names(db)
    if name not in known:
        raise KeyError("This is not being watched")
    since = db.checked_since().get(name, "")
    outages = db.outages((now - timedelta(days=HISTORY_DAYS)).isoformat(timespec="seconds"), name)
    return known[name] | {
        "name": name, "since": since, "now": now.isoformat(timespec="seconds"), "outages": outages,
        "uptime": {str(d): uptime(outages, since, now, d) if since else None for d in (1, 7, 30)},
    }


def reliability(db: Database, now: datetime, days: int = 7) -> dict[str, Any]:
    """What dropped out most, and the latest events."""
    known, since = names(db), db.checked_since()
    outages = [o for o in db.outages((now - timedelta(days=days)).isoformat(timespec="seconds")) if o["name"] in known]
    per_name: dict[str, list[dict[str, Any]]] = {}
    for outage in outages:
        per_name.setdefault(outage["name"], []).append(outage)
    worst = [{"name": n, "label": known[n]["label"], "count": len(rows),
              "uptime": uptime(rows, since.get(n) or rows[-1]["started_at"], now, days)} for n, rows in per_name.items()]
    worst.sort(key=lambda w: (-w["count"], w["uptime"] if w["uptime"] is not None else 100, w["label"].lower()))
    return {"worst": worst[:6], "recent": [o | {"label": known[o["name"]]["label"]} for o in outages[:8]]}


def attention(db: Database, meta: dict[str, str], view: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    """Open problems first, then things to look at when there is time."""
    items = []

    def add(key: str, area: str, text: str, link: str, level: str = "check", since: str = "", hidden: bool = False) -> None:
        items.append({"key": key, "area": area, "text": text, "link": link, "level": level, "since": since, "hidden": hidden})

    if not collector_is_running(meta):
        seen = meta.get("collector_at", "")
        add("", "Collector", "Nothing is being checked, because the collector is not running",
            "/help#problems", "problem", seen)
    stamp = now.isoformat(timespec="seconds")
    for key, alert in db.open_alerts().items():
        kind = key.partition(":")[0]
        if kind in AREAS:
            area, link, level = AREAS[kind]
            add(key, area, alert["message"], link, level, alert["opened_at"], alert["hidden_until"] > stamp)
    if meta.get("containers_error"):
        add("", "Containers", f"The container list could not be read: {meta['containers_error']}", "/status#containers")
    if meta.get("scan_error"):
        add("", "Network", f"Scanning is off: {meta['scan_error']}", "/network")
    for app in json.loads(meta.get("media") or "{}").get("apps", {}).values():
        if app["error"]:
            add("", app["label"], app["error"], "/downloads")
    for host in db.list_hosts():
        since = json.loads(meta.get("busy_since") or "{}").get(host["name"])
        minutes = _seconds(since, stamp) / 60 if since else 0
        if minutes >= 15:
            long = f"{minutes / 60:.0f} hours" if minutes >= 120 else f"{minutes:.0f} minutes"
            task = next((t for t in (host.get("busy") or {}).get("tasks", []) if t["kind"] != "rest"), None)
            add("", "NAS", f"{host['name']} has been busy for {long}."
                + (f" Most of the work: {task['name']} ({task['cpu']:.0f}%)" if task else ""), "/status#nas", since=since)
    for drive in drives.lasting_slow(meta, now):
        add("", "Drive", f"{drive['host']}: drive {drive['name']} answers {drive['times']:.0f} times slower than the others in its volume. "
            "Check its health in the settings of your NAS", "/drives", since=drive["since"])
    full = {k.split("|")[0].partition(":")[2] + k.split("|")[2] for k in db.open_alerts() if "|disk|" in k}
    for disk in trends.soon_full(db, now):
        if disk["host"] + disk["name"] not in full:  # that one is already full
            add("", "NAS", disk["text"], "/trends")
    moved = [i for i in view["issues"] if i["kind"] == "moved"]
    if len(moved) > 2:
        add("", "Network", f"{len(moved)} devices have moved to another address", "/network")
    for issue in view["issues"]:
        if issue["kind"] != "moved" or len(moved) <= 2:
            add("", "Network", issue["text"], "/network")
    return sorted(items, key=lambda i: i["level"] != "problem")


def coming_up(meta: dict[str, str], now: datetime) -> list[dict[str, Any]] | None:
    """Releases around the next week. The browser knows its own time zone, so it picks the exact days."""
    data = json.loads(meta.get("calendar") or "null")
    if data is None:
        return None
    first, last = ((now + timedelta(days=d)).date().isoformat() for d in (-1, 8))
    return [e for e in data["events"] if first <= (e.get("at") or e["day"])[:10] <= last][:400]


def photo_panel(meta: dict[str, str], media: dict[str, Any] | None) -> dict[str, Any] | None:
    app = (media or {}).get("apps", {}).get("immich")
    if not app:
        return None
    slides = json.loads(meta.get("slides") or "{}")
    return {"slides": slides.get("photos", []), "url": app["url"], "library": media.get("library"),
            "error": app["error"] or meta.get("slides_error", "")}


def overview(db: Database, oui_table: dict[str, str] | None = None, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    meta = db.all_meta()
    view = network.overview(db, oui_table, now)
    day_ago = (now - timedelta(days=1)).isoformat(timespec="seconds")
    services, devices = db.service_overview(day_ago, 1), db.device_overview(day_ago)
    online = [e for e in view["addresses"].values() if any(d["online"] for d in e["devices"])]
    hosts = []
    for host in db.list_hosts():
        fullest = max(host["volumes"], key=lambda v: v["percent"], default=None)
        hosts.append({"busy": host.get("busy"),
                      "raid": next((v["raid"]["action"] for v in host["volumes"] if v["raid"] and v["raid"]["action"]), ""),
                      "name": host["name"], "late": is_late(host, now), "cpu": host["cpu"],
                      "memory": round(100 * host["memory_used"] / host["memory_total"])
                      if host["memory_total"] and host["memory_used"] is not None else None,
                      "disk": {"name": fullest["name"], "percent": fullest["percent"], "free": fullest["free"]} if fullest else None})
    downloads = json.loads(meta.get("media") or "null")
    count = lambda rows, status: sum(r["status"] == status for r in rows)
    return {
        "items": attention(db, meta, view, now), "checked_at": meta.get("collector_at", ""),
        "apps": app_links(db, meta),
        "services": {"up": count(services, "up"), "total": len(services)},
        "devices": {"up": count(devices, "up"), "total": len(devices)},
        "network": {"online": len(online), "unknown": sum(not any(d["name"] for d in e["devices"] if d["online"]) for e in online)}
        if view["scanning"] else None,
        "hosts": hosts, "disk_limit": float(meta.get("disk_limit", 95)),
        "downloads": {
            "active": [{k: i[k] for k in ("title", "percent", "timeleft")} for i in downloads["items"]
                       if i["step"] == "downloading" and not i["problem"]][:4],
            "waiting": sum(i["step"] in ("waiting", "requested") and not i["problem"] for i in downloads["items"]),
            "speed": downloads["speed"],
            "recent": [{"title": r["title"], "at": r["at"]} for r in downloads["recent"] if r["step"] == "added"][:5],
        } if downloads else None,
        "playing": json.loads(meta.get("playing") or "null"),
        "coming": coming_up(meta, now),
        "weather": weather.overview(meta, now),
        "indexers": {"list": downloads["indexers"], "error": downloads["apps"]["prowlarr"]["error"]}
        if downloads and "prowlarr" in downloads["apps"] else None,
        "photos": photo_panel(meta, downloads),
        "reliability": reliability(db, now),
    }
