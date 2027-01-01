"""Alerts when a service, device, container or NAS has a problem, and when it recovers.

CC_ALERT_URL is where alerts are sent. Three formats are understood:
  - an ntfy topic, for example https://ntfy.sh/your-secret-topic (the default)
  - a Discord webhook (recognized by its address)
  - any other webhook, as JSON with "title" and "message" (set CC_ALERT_FORMAT=json)
CC_ALERT_TOKEN is sent as a bearer token when it is set.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from . import certificates, media
from .db import Database

WARRANTY_DAYS = 30
GROUP_OVER = 3  # more new alerts than this at once are sent as one message
DOWN_CHECKS = 2  # failed checks in a row before an alert, so one hiccup stays quiet


@dataclass(frozen=True)
class Alerter:
    url: str = field(repr=False)
    token: str = field(default="", repr=False)
    format: str = "ntfy"

    def send(self, title: str, message: str) -> None:
        headers = {"User-Agent": "homelab-command-center"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self.format == "ntfy":
            headers["Title"] = title.encode("ascii", "replace").decode()
            body = message.encode()
        else:
            headers["Content-Type"] = "application/json"
            data = ({"content": f"**{title}**\n{message}"} if self.format == "discord"
                    else {"title": title, "message": message})
            body = json.dumps(data).encode()
        request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(request, timeout=10):
            pass


def make_alerter(url: str | None, token: str | None = "", format: str | None = "") -> Alerter | None:
    url, format = (url or "").strip(), (format or "").strip().lower()
    if not url:
        return None
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("CC_ALERT_URL must start with http:// or https://")
    if format not in ("", "ntfy", "discord", "json"):
        raise ValueError("CC_ALERT_FORMAT must be ntfy, discord or json")
    if not format:
        format = "discord" if parts.hostname.endswith(("discord.com", "discordapp.com")) else "ntfy"
    return Alerter(url=url, token=(token or "").strip(), format=format)


def update_service_alerts(db: Database) -> None:
    open_keys = db.open_alerts()
    for service in db.list_services():
        key = f"service:{service['name']}"
        history = db.service_history(service["name"], DOWN_CHECKS)
        if key not in open_keys and len(history) == DOWN_CHECKS and all(h["status"] == "down" for h in history):
            db.open_alert(key, f"{service['name']} is down: {history[0]['detail']}")


def container_problem(row: dict[str, str]) -> str:
    """A crash or a failed health check. A clean stop (exit code 0) is not a problem."""
    if "(unhealthy)" in row["status"]:
        return "is unhealthy"
    match = re.match(r"Exited \((\d+)\)", row["status"])
    if (match and match.group(1) != "0") or row["state"] == "dead":
        return "stopped" + (f" with exit code {match.group(1)}" if match else "")
    return ""


def update_container_alerts(db: Database, before: list[dict[str, str]], after: list[dict[str, str]],
                            host: str = "") -> None:
    """Open an alert only for a container that was fine in the last snapshot."""
    was_fine = {r["name"] for r in before if r["state"] == "running" and not container_problem(r)}
    for row in after:
        problem = container_problem(row)
        if problem and row["name"] in was_fine:
            where = f" on {host}" if host else ""
            key = f"{host}|{row['name']}" if host else row["name"]
            db.open_alert(f"container:{key}", f"Container {row['name']}{where} {problem}")


def update_device_alerts(db: Database) -> None:
    open_keys = db.open_alerts()
    for asset in db.watched_assets():
        key = f"device:{asset['id']}"
        history = db.service_history(f"asset:{asset['id']}", DOWN_CHECKS)
        if key not in open_keys and len(history) == DOWN_CHECKS and all(h["status"] == "down" for h in history):
            db.open_alert(key, f"{asset['name']} is offline: {history[0]['detail']}")


def is_late(host: dict, now: datetime | None = None) -> bool:
    """True when a machine has missed about three reports."""
    age = (now or datetime.now(timezone.utc)) - datetime.fromisoformat(host["seen_at"])
    return age.total_seconds() > max(900, 3 * host["interval"] + 60)


def host_problems(db: Database, disk_limit: float, open_keys=()) -> dict[str, str]:
    """Current problems of each machine, by alert key."""
    problems = {}
    for host in db.list_hosts():
        name = host["name"]
        if is_late(host):
            problems[f"host:{name}|late"] = f"{name} has stopped reporting"
        for volume in host["volumes"]:
            key = f"host:{name}|disk|{volume['name']}"
            # Once reported, it has to drop 2 points to count as solved, so it cannot flap.
            limit = disk_limit - 2 if key in open_keys else disk_limit
            if volume["percent"] >= limit:
                problems[key] = f"{name}: {volume['name']} is {volume['percent']:.0f}% full"
            raid = volume["raid"]
            if raid and raid["missing"]:
                problems[f"host:{name}|raid|{volume['name']}"] = (
                    f"{name}: the RAID for {volume['name']} is missing {raid['missing']} "
                    f"drive{'s' if raid['missing'] > 1 else ''}")
    return problems


def update_host_alerts(db: Database, disk_limit: float) -> None:
    open_keys = db.open_alerts()
    for key, message in host_problems(db, disk_limit, open_keys).items():
        if key not in open_keys:
            db.open_alert(key, message)


BUSY_PERCENT = 80


def note_busy(db: Database, now: datetime | None = None) -> None:
    """Remember since when a machine has been working hard without a break. Shown on the Home page, and not sent."""
    now = now or datetime.now(timezone.utc)
    before = json.loads(db.all_meta().get("busy_since") or "{}")
    db.set_meta("busy_since", json.dumps({
        h["name"]: before.get(h["name"]) or now.isoformat(timespec="seconds")
        for h in db.list_hosts() if (h["cpu"] or 0) >= BUSY_PERCENT and not is_late(h, now)}))


def update_media_alerts(db: Database) -> None:
    open_keys = db.open_alerts()
    for key, (_, message) in media.problems(_media_data(db)).items():
        if key not in open_keys:
            db.open_alert(key, message)


def _media_data(db: Database) -> dict:
    return json.loads(db.all_meta().get("media") or "{}")


def _warranties(db: Database) -> dict[str, str]:
    """Warranties that end within the next 30 days. Older ones are not news."""
    today = datetime.now().date()
    last = (today + timedelta(days=WARRANTY_DAYS)).isoformat()
    rows = db.warranties_between(today.isoformat(), last)
    return {f"warranty:{r['id']}|{r['warranty_end']}": f"The warranty for {r['name']} ends on {r['warranty_end']}"
            for r in rows}


def update_warranty_alerts(db: Database) -> None:
    for key, message in _warranties(db).items():
        db.open_alert(key, message)


def update_certificate_alerts(db: Database) -> None:
    for key, message in certificates.ending(db.all_meta()).items():
        db.open_alert(key, message)


def _last_is_up(db: Database, name: str) -> bool:
    history = db.service_history(name, 1)
    return bool(history) and history[0]["status"] == "up"


def _send_all(alerter: Alerter, title: str, messages: list[str]) -> None:
    """A few messages go out one by one. Many at once, as when a switch fails, go out as one."""
    if len(messages) > GROUP_OVER:
        shown = messages[:25] + ([f"and {len(messages) - 25} more"] if len(messages) > 25 else [])
        alerter.send(f"{title} ({len(messages)})", "\n".join(shown))
        return
    for message in messages:
        alerter.send(title, message)


def deliver(db: Database, alerter: Alerter | None, disk_limit: float = 95) -> None:
    """Send new problems and recoveries. Anything that cannot be sent is tried again next time."""
    hosts = db.list_hosts()
    containers = {r["name"]: r for r in db.list_containers()}
    for host in hosts:
        containers.update({f"{host['name']}|{r['name']}": r for r in host.get("containers") or []})
    host_names = {h["name"] for h in hosts}
    services = {s["name"] for s in db.list_services()}
    devices = {a["id"]: a["name"] for a in db.watched_assets()}
    open_alerts = db.open_alerts()
    current = host_problems(db, disk_limit, open_alerts)

    downloads = _media_data(db)
    stuck = media.problems(downloads)
    app_errors = {k: a["error"] for k, a in downloads.get("apps", {}).items()}
    dates = _warranties(db) | certificates.ending(db.all_meta())

    problems: list[tuple[str, str]] = []
    reminders: list[tuple[str, str]] = []
    arrivals: list[tuple[str, str]] = []
    solved: list[tuple[str, str]] = []
    for key, alert in open_alerts.items():
        kind, _, name = key.partition(":")
        if kind == "host":
            gone = name.split("|", 1)[0] not in host_names
            recovered = key not in current
            good_news = f"No longer a problem: {alert['message']}"
        elif kind == "media":
            app = name.partition(":")[0]
            gone = not downloads or (app in media.KINDS and app not in app_errors)
            recovered = key not in stuck
            good_news = f"No longer a problem: {alert['message']}"
        elif kind == "newdevice":
            # News, not a problem: told once and then done.
            if alerter:
                arrivals.append((key, alert["message"]))
            else:
                db.close_alert(key)
            continue
        elif kind == "backup":
            gone = False
            recovered = not json.loads(db.all_meta().get("backup") or '{"error": ""}')["error"]
            good_news = "Backups work again"
        elif kind in ("warranty", "certificate"):
            # A reminder: sent once, and quietly forgotten when the date has passed or the certificate was renewed.
            if key not in dates:
                db.close_alert(key)
            elif alerter and not alert["sent"]:
                reminders.append((key, alert["message"]))
            continue
        elif kind == "device":
            gone = name not in devices
            recovered = not gone and _last_is_up(db, f"asset:{name}")
            good_news = f"{devices.get(name)} is back online"
        elif kind == "service":
            gone = name not in services
            recovered = not gone and _last_is_up(db, name)
            good_news = f"{name} is working again"
        else:
            row = containers.get(name)
            gone = row is None
            recovered = not gone and row["state"] == "running" and not container_problem(row)
            good_news = f"{name.replace('|', ': ')} is working again"
        if gone or (recovered and not (alerter and alert["sent"])):
            db.close_alert(key)  # nothing was said about it, so there is nothing to take back
        elif recovered:
            solved.append((key, good_news))
        elif alerter and not alert["sent"]:
            problems.append((key, alert["message"]))

    for title, items, finish in (("Problem", problems, db.mark_alert_sent), ("Reminder", reminders, db.mark_alert_sent),
                                 ("New device on your network", arrivals, db.close_alert),
                                 ("Recovered", solved, db.close_alert)):
        # A group is sent and noted as a whole. Otherwise one at a time, so that a failure
        # halfway does not repeat the ones that got through.
        batches = [items] if len(items) > GROUP_OVER else [[item] for item in items]
        for batch in batches:
            try:
                _send_all(alerter, title, [message for _, message in batch])
            except (OSError, ValueError) as exc:
                print(f"alerts: could not send ({type(exc).__name__})", file=sys.stderr)
                break
            for key, _ in batch:
                finish(key)
