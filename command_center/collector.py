"""The background loop: service checks, container snapshots, scans and alerts.

The web page and the collector may run in different containers. They talk through the
database: the page leaves a request, and the collector picks it up within seconds.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import apps, certificates, drives, identity, media, network, slides, trends, weather
from .alerts import (
    Alerter,
    deliver,
    note_busy,
    update_certificate_alerts,
    update_container_alerts,
    update_device_alerts,
    update_host_alerts,
    update_media_alerts,
    update_service_alerts,
    update_warranty_alerts,
)
from .backup import daily_backup, list_backups
from .containers import ContainerError, parse_docker_ps, read_docker_ps
from .db import Database, utcnow
from .devices import Device, check_devices, valid_ips
from .health import host_name, local_address, read_health
from .services import check_service, make_spec

POLL_SECONDS = 2


def observations_csv(observations) -> str:
    """Turn scanned observations into the mac,ip CSV the review queue accepts.

    Multicast and broadcast entries are skipped, because the queue only accepts unicast MACs.
    """
    lines = ["mac,ip"]
    for obs in observations:
        if obs.mac and obs.ip and not int(obs.mac.split(":")[0], 16) & 1:
            lines.append(f"{obs.mac},{obs.ip}")
    return "\n".join(lines) + "\n"


def queue_observations(db: Database, network: str, observations) -> int:
    result = identity.import_observations(
        db, {"network": network, "source": "ARP scan", "csv": observations_csv(observations)})
    return result["added"]


def run_checks(db: Database) -> list[dict[str, str]]:
    """Check every service once, a few at a time, and record the results."""
    specs = [make_spec(s["name"], s["target"]) for s in db.list_services()]
    if not specs:
        return []
    now = utcnow()
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(lambda spec: check_service(spec, now), specs))
    current = {s["name"] for s in db.list_services()}  # one may have been removed meanwhile
    for row in rows:
        if row["name"] in current:
            db.record_service_check(row["name"], row["status"], row["detail"], row["checked_at"])
    return rows


def watched_devices(db: Database) -> list[Device]:
    devices = []
    for asset in db.watched_assets():
        ips = valid_ips(asset["ip"]) + [i["ip"] for i in asset["linked"] if valid_ips(i["ip"] or "")]
        macs = [m.replace("-", ":") for m in identity.MAC_IN_TEXT.findall(asset["mac"].lower())]
        macs += [i["mac"] for i in asset["linked"]]
        devices.append(Device(asset["id"], tuple(dict.fromkeys(ips)), frozenset(macs)))
    return devices


def run_device_checks(db: Database, check=check_devices) -> None:
    devices = watched_devices(db)
    if not devices:
        return
    results = check(devices)
    now = utcnow()
    current = {a["id"] for a in db.watched_assets()}  # one may have been removed meanwhile
    for asset_id, (online, detail) in results.items():
        if asset_id in current:
            db.record_service_check(f"asset:{asset_id}", "up" if online else "down", detail, now)


def collector_is_running(meta: dict[str, str]) -> bool:
    try:
        seen = datetime.fromisoformat(meta["collector_at"])
        limit = 2 * int(meta["collector_interval"]) + 120
    except (KeyError, ValueError):
        return False
    return (datetime.now(timezone.utc) - seen).total_seconds() < limit


@dataclass
class Collector:
    db: Database
    interval: int = 300
    networks: list = field(default_factory=list)
    network_label: str = "lan"
    docker: bool = False
    alerter: Alerter | None = None
    disk_limit: float = 95
    apps: list = field(default_factory=list)
    free_limit: float = 50e9
    sweep: bool = False
    scan_problem: str = ""  # why scanning is off although ranges were given
    new_device_alerts: bool = True
    oui_table: dict = field(default_factory=dict)
    backup_dir: Path | None = None
    weather: weather.Weather | None = None
    photo_album: str = ""
    summary_day: str = ""  # the weekday of the weekly message, or empty
    backup_keep: int = 14
    _media_at: float = 0.0
    _home_at: float = -60.0
    _health_at: float = -60.0
    _calendar_at: float = 0.0

    def _containers(self) -> None:
        try:
            rows = parse_docker_ps(read_docker_ps())
        except ContainerError as exc:
            print(f"containers: {exc}", file=sys.stderr)
            self.db.set_meta("containers_error", str(exc))
            return
        before = self.db.list_containers()
        self.db.replace_containers(rows, utcnow())
        self.db.set_meta("containers_error", "")
        update_container_alerts(self.db, before, rows)

    def _scan(self) -> None:
        for device in network.scan(self.db, self.network_label, self.networks, self.sweep, utcnow(), self.oui_table):
            if self.new_device_alerts:
                maker = f", {device['maker']}" if device["maker"] else ""
                self.db.open_alert(f"newdevice:{device['mac']}", f"{device['ip']} ({device['mac']}{maker})")

    def _backup(self) -> None:
        if not self.backup_keep:
            return
        folder = self.backup_dir or Path(self.db.path).parent / "backups"
        try:
            daily_backup(Path(self.db.path), folder, self.backup_keep, datetime.now().date().isoformat())
            error = ""
        except (OSError, sqlite3.Error) as exc:
            error = f"Could not back up to {folder}: {getattr(exc, 'strerror', None) or exc}"
            print(f"backup: {error}", file=sys.stderr, flush=True)
            self.db.open_alert("backup:daily", error)
        backups = list_backups(folder)
        self.db.set_meta("backup", json.dumps({"error": error, "folder": str(folder), "count": len(backups),
                                               "latest": backups[-1].stem[-10:] if backups else ""}))

    def _media(self) -> None:
        if not self.apps:
            self.db.take_meta("media")
            return
        meta = self.db.all_meta()
        titles = json.loads(meta.get("media_titles") or "{}")
        known = len(titles)
        data = media.snapshot(self.apps, self.db.list_containers(), json.loads(meta.get("media") or "{}"),
                              titles, self.free_limit)
        self.db.set_meta("media", json.dumps(data))
        if len(titles) != known:
            self.db.set_meta("media_titles", json.dumps(dict(list(titles.items())[-2000:])))
        self._media_at = time.monotonic()
        for app in data["apps"].values():
            if app["error"]:
                print(f"{app['label']}: {app['error']}", file=sys.stderr, flush=True)

    def _calendar(self) -> None:
        """Release dates change slowly, so they are read twice an hour."""
        if not any(a.kind in media.ARRS for a in self.apps):
            self.db.take_meta("calendar")
            return
        if self._calendar_at and time.monotonic() - self._calendar_at < 1800:
            return
        before = json.loads(self.db.all_meta().get("calendar") or "{}")
        self.db.set_meta("calendar", json.dumps(media.calendar(self.apps, self.db.list_containers(), before)))
        self._calendar_at = time.monotonic()

    def _slides(self) -> None:
        immich = next((a for a in self.apps if a.kind == "immich"), None)
        if not immich:
            slides.forget(self.db)
            self.db.take_meta("slides_error")
            return
        before = json.loads(self.db.all_meta().get("slides") or "{}")
        if 0 <= time.time() - before.get("at", 0) < 3600 and before.get("album") == self.photo_album:
            return
        try:
            slides.update(self.db, immich, media.find_url(immich, self.db.list_containers()), self.photo_album)
            error = ""
        except (media.AppError, OSError) as exc:
            error = str(exc) if isinstance(exc, media.AppError) else "The photos could not be written to the data folder."
            print(f"photos: {error}", file=sys.stderr, flush=True)
        self.db.set_meta("slides_error", error)

    def _health(self) -> None:
        self._health_at = time.monotonic()
        report = read_health(host_name(), self.interval, self.docker)
        if report:
            report["address"] = local_address()
            self.db.save_host(report, "local", utcnow())

    def _playing(self) -> None:
        plex = next((a for a in self.apps if a.kind == "plex"), None)
        if not plex:
            self.db.take_meta("playing")
            return
        try:
            data = {"items": media.read_playing(plex, media.find_url(plex, self.db.list_containers())), "error": ""}
        except media.AppError as exc:
            data = {"items": [], "error": str(exc)}
        self.db.set_meta("playing", json.dumps(data | {"at": utcnow()}))

    def cycle(self, scan: bool = True) -> None:
        for row in run_checks(self.db):
            if row["status"] == "down":
                print(f"down  {row['name']}: {row['detail']}", flush=True)
        update_service_alerts(self.db)
        run_device_checks(self.db)
        update_device_alerts(self.db)
        if self.docker:
            self._containers()
        if scan and self.networks:
            self._scan()
        self._media()
        update_media_alerts(self.db)
        update_warranty_alerts(self.db)
        certificates.update(self.db)
        update_certificate_alerts(self.db)
        self._health()
        update_host_alerts(self.db, self.disk_limit)
        note_busy(self.db)
        drives.note_slow(self.db)
        trends.record(self.db)
        trends.tidy(self.db)
        self._backup()
        deliver(self.db, self.alerter, self.disk_limit)
        from .summary import send_when_due  # it uses this module

        send_when_due(self.db, self.alerter, self.summary_day)
        self._calendar()
        self._playing()
        if self.weather:
            self.weather.update()
        self._slides()
        apps.update_icons(self.db)
        self.db.set_meta("collector_at", utcnow())

    def _requests(self) -> None:
        if self.db.take_meta("request_check"):
            self.cycle(scan=False)
        # An open Downloads page asks for fresh numbers. Alerts stay with the regular cycle.
        if self.db.take_meta("request_media") and time.monotonic() - self._media_at > 10:
            self._media()
        # So does an open Home page, but only for this machine and what is playing.
        if self.db.take_meta("request_home") and time.monotonic() - self._home_at > 10:
            self._home_at = time.monotonic()
            self._playing()
            if time.monotonic() - self._health_at > 50:  # asking Docker about every container is work too
                self._health()
        if self.db.take_meta("request_icons"):
            apps.update_icons(self.db)
        if self.db.take_meta("request_alert_test"):
            result = "Alerts are not set up. Set CC_ALERT_URL."
            if self.alerter:
                try:
                    self.alerter.send("Test", "Homelab Command Center alerts are working.")
                    result = "Test alert sent."
                except (OSError, ValueError) as exc:
                    result = f"Could not send the test alert ({type(exc).__name__}). Check CC_ALERT_URL."
            self.db.set_meta("alert_test_result", result)

    def announce(self) -> None:
        self.db.set_meta("collector_interval", str(self.interval))
        self.db.set_meta("collector_docker", "1" if self.docker else "0")
        self.db.set_meta("scan_networks", json.dumps([str(n) for n in self.networks]))
        self.db.set_meta("scan_error", self.scan_problem)
        self.db.set_meta("scan_sweep", "1" if self.sweep else "0")
        self.db.set_meta("disk_limit", str(self.disk_limit))
        if not self.weather:
            weather.forget(self.db)
        self.db.set_meta("summary_day", self.summary_day if self.alerter else "")
        self.db.set_meta("alerts_on", "1" if self.alerter else "0")
        self.db.set_meta("collector_at", utcnow())

    def run(self, stop: threading.Event | None = None) -> None:
        stop = stop or threading.Event()
        self.announce()
        if self.weather:
            self.weather.start(stop)
        next_cycle = 0.0
        while not stop.is_set():
            try:
                if time.monotonic() >= next_cycle:
                    next_cycle = time.monotonic() + self.interval
                    self.cycle()
                self._requests()
            except Exception as exc:  # one bad cycle must not end monitoring
                print(f"collector: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            stop.wait(POLL_SECONDS)
