"""Alerts when a service, container or NAS has a problem, and when it recovers.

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
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .db import Database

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


def update_container_alerts(db: Database, before: list[dict[str, str]], after: list[dict[str, str]]) -> None:
    """Open an alert only for a container that was fine in the last snapshot."""
    was_fine = {r["name"] for r in before if r["state"] == "running" and not container_problem(r)}
    for row in after:
        problem = container_problem(row)
        if problem and row["name"] in was_fine:
            db.open_alert(f"container:{row['name']}", f"Container {row['name']} {problem}")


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


def _recovered(db: Database, key: str, containers: dict[str, dict[str, str]]) -> bool:
    kind, _, name = key.partition(":")
    if kind == "service":
        history = db.service_history(name, 1)
        return bool(history) and history[0]["status"] == "up"
    row = containers.get(name)
    return row is not None and row["state"] == "running" and not container_problem(row)


def deliver(db: Database, alerter: Alerter | None, disk_limit: float = 95) -> None:
    """Send new problems and recoveries. Anything that cannot be sent is tried again next time."""
    containers = {r["name"]: r for r in db.list_containers()}
    services = {s["name"] for s in db.list_services()}
    hosts = {h["name"] for h in db.list_hosts()}
    open_alerts = db.open_alerts()
    current = host_problems(db, disk_limit, open_alerts)
    for key, alert in open_alerts.items():
        kind, _, name = key.partition(":")
        if kind == "host":
            gone = name.split("|", 1)[0] not in hosts
            recovered = not gone and key not in current
            solved = f"No longer a problem: {alert['message']}"
        else:
            gone = name not in (services if kind == "service" else containers)
            recovered = not gone and _recovered(db, key, containers)
            solved = f"{name} is working again"
        try:
            if alerter and recovered and alert["sent"]:
                alerter.send("Recovered", solved)
            elif alerter and not gone and not recovered and not alert["sent"]:
                alerter.send("Problem", alert["message"])
                db.mark_alert_sent(key)
        except (OSError, ValueError) as exc:
            print(f"alerts: could not send ({type(exc).__name__})", file=sys.stderr)
            continue
        if gone or recovered:
            db.close_alert(key)
