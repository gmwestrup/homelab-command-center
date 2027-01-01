"""Who is at which address: sightings, new devices, conflicts and free addresses.

A scan reads the neighbor table. With CC_SCAN_SWEEP=1 it first sends one empty packet to
every address in the ranges you listed, so that quiet devices show up too.
"""

from __future__ import annotations

import ipaddress
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import identity
from .db import Database
from .devices import ANSWERED, _nudge, parse_neighbors, valid_ips
from .discovery import DiscoveryError, in_scope, parse_live_arp, read_live_arp
from .oui import is_locally_administered, vendor_for_mac

MAX_SWEEP = 1024
BATCH = 128  # Linux keeps a limited number of unanswered lookups
SETTLE_SECONDS = 12
PROXY_LIMIT = 16  # one MAC answering for more addresses than this is a router, not a device
OCCUPIED_DAYS = 30  # an address not seen for longer counts as free
NEW_DAYS = 7
KEEP_DAYS = 180


def _is_device(mac: str) -> bool:
    return bool(mac) and mac != "00:00:00:00:00:00" and not int(mac[:2], 16) & 1


def own_addresses(run=subprocess.run, sys_net: Path = Path("/sys/class/net")) -> dict[str, str]:
    """{ip: mac} of this machine, which never appears in its own neighbor table."""
    if not sys.platform.startswith("linux"):
        return {}
    try:
        text = run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=10, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    found = {}
    for line in text.splitlines():
        match = re.match(r"\d+:\s+(\S+)\s+inet\s+([\d.]+)", line)
        if match:
            try:
                mac = (sys_net / match[1].split("@")[0] / "address").read_text().strip().lower()
            except OSError:
                continue
            if re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", mac) and _is_device(mac):
                found[match[2]] = mac
    return found


def sweep_targets(networks: list[ipaddress.IPv4Network]) -> list[str]:
    """Every usable address. Raises ValueError when that is too many to ask."""
    if sum(n.num_addresses for n in networks) > MAX_SWEEP + 2 * len(networks):
        raise ValueError(f"CC_SCAN_SWEEP covers up to {MAX_SWEEP} addresses. List smaller ranges in CC_SCAN_NETWORKS.")
    return list(dict.fromkeys(str(ip) for n in networks for ip in n.hosts()))


def look_around(networks, sweep: bool, *, read=None, nudge=_nudge, sleep=time.sleep, own=own_addresses) -> set[tuple[str, str]]:
    """{(mac, ip)} of everything that is on the network right now."""
    windows = read is None and sys.platform == "win32"
    read = read or read_live_arp
    answered: dict[str, str] = {}

    def collect() -> None:
        text = read()
        if windows:
            answered.update({o.ip: o.mac for o in parse_live_arp(text) if o.ip and o.mac})
        else:
            answered.update({ip: mac for ip, (mac, state) in parse_neighbors(text).items() if state in ANSWERED and mac})

    if sweep:
        targets = sweep_targets(networks)
        for start in range(0, len(targets), BATCH):
            batch = targets[start:start + BATCH]
            for second in range(4 if windows else SETTLE_SECONDS):
                waiting = [ip for ip in batch if ip not in answered]
                if not waiting:
                    break
                if second % 3 == 0:
                    nudge(waiting)
                sleep(1)
                collect()
    else:
        collect()
    answered |= own()

    per_mac: dict[str, set[str]] = {}
    for ip, mac in answered.items():
        if _is_device(mac) and in_scope(ip, networks):
            per_mac.setdefault(mac, set()).add(ip)
    return {(mac, ip) for mac, ips in per_mac.items() if len(ips) <= PROXY_LIMIT for ip in ips}


def _asset_macs(conn) -> dict[str, set[str]]:
    """{asset id: MAC addresses}, both written on the asset and of its linked devices."""
    macs: dict[str, set[str]] = {}
    for row in conn.execute("SELECT id, mac FROM assets"):
        macs[row["id"]] = {m.replace("-", ":") for m in identity.MAC_IN_TEXT.findall(row["mac"].lower())}
    for row in conn.execute("SELECT asset_id, mac FROM observed_interfaces WHERE asset_id IS NOT NULL"):
        macs.setdefault(row["asset_id"], set()).add(row["mac"])
    return macs


def record(db: Database, label: str, pairs: set[tuple[str, str]], now: str, baseline: bool,
           oui_table: dict[str, str] | None = None) -> list[dict[str, str]]:
    """Store sightings and queue what changed for review. Returns devices never seen before.

    With baseline set, everything found counts as already there, so a first scan is quiet.
    """
    label = label.strip().lower()
    with db.connect() as conn:
        known = {r["mac"] for r in conn.execute("SELECT mac FROM observed_interfaces UNION SELECT mac FROM sightings")}
        known |= set().union(*_asset_macs(conn).values(), set())
        observed: dict[str, set[str]] = {}
        latest: dict[str, str] = {}
        for row in conn.execute("SELECT i.mac, o.ip FROM observed_interfaces i JOIN observations o "
                                "ON o.interface_id = i.id WHERE i.network = ? ORDER BY o.id", (label,)):
            observed.setdefault(row["mac"], set()).add(row["ip"])
            latest[row["mac"]] = row["ip"]
    current: dict[str, set[str]] = {}
    for mac, ip in pairs:
        current.setdefault(mac, set()).add(ip)
    changed = sorted((mac, ip) for mac, ip in pairs
                     if ip not in observed.get(mac, set()) or latest.get(mac) not in current[mac])
    if changed:
        identity.import_observations(db, {"network": label, "source": "ARP scan",
                                          "csv": "mac,ip\n" + "".join(f"{m},{i}\n" for m, i in changed)})
    fresh = []
    with db.connect() as conn:
        for mac, ip in sorted(pairs):
            is_new = not baseline and mac not in known
            conn.execute("INSERT INTO sightings (network, mac, ip, first_seen, last_seen, is_new) VALUES (?, ?, ?, ?, ?, ?) "
                         "ON CONFLICT(network, mac, ip) DO UPDATE SET last_seen = excluded.last_seen",
                         (label, mac, ip, now, now, int(is_new)))
            if is_new:
                fresh.append({"mac": mac, "ip": ip, "maker": describe_maker(mac, oui_table)})
        oldest = (datetime.fromisoformat(now) - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
        conn.execute("DELETE FROM sightings WHERE last_seen < ?", (oldest,))
    return fresh


def describe_maker(mac: str, oui_table: dict[str, str] | None = None) -> str:
    if is_locally_administered(mac):
        return "private address, often a phone or tablet"
    return vendor_for_mac(mac, oui_table or {}) or ""


def _blocks(db: Database, meta: dict[str, str]) -> list[ipaddress.IPv4Network]:
    """The ranges to draw, as blocks of at most 256 addresses."""
    try:
        networks = [ipaddress.IPv4Network(n) for n in json.loads(meta.get("scan_networks") or "[]")]
    except ValueError:
        networks = []
    if not networks:  # not scanning: show the ranges that the assets are in
        with db.connect() as conn:
            ips = {ip for r in conn.execute("SELECT ip FROM assets WHERE ip != ''") for ip in valid_ips(r["ip"])}
        networks = [ipaddress.IPv4Network(f"{ip}/24", strict=False) for ip in ips]
        networks = [n for n in networks if n.is_private]
    blocks: list[ipaddress.IPv4Network] = []
    for network in sorted(set(networks)):
        blocks += [network] if network.prefixlen >= 24 else list(network.subnets(new_prefix=24))[:16]
    return list(dict.fromkeys(blocks))[:16]


def overview(db: Database, oui_table: dict[str, str] | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Everything the Network page shows."""
    now = now or datetime.now(timezone.utc)
    meta = db.all_meta()
    interval = int(meta.get("collector_interval") or 300)
    online_since = (now - timedelta(seconds=max(900, 3 * interval))).isoformat(timespec="seconds")
    hour_ago = (now - timedelta(hours=1)).isoformat(timespec="seconds")
    occupied_since = (now - timedelta(days=OCCUPIED_DAYS)).isoformat(timespec="seconds")
    new_since = (now - timedelta(days=NEW_DAYS)).isoformat(timespec="seconds")
    with db.connect() as conn:
        assets = {r["id"]: dict(r) for r in conn.execute("SELECT id, name, category, status, ip FROM assets")}
        macs = _asset_macs(conn)
        sightings = [dict(r) for r in conn.execute("SELECT * FROM sightings WHERE last_seen >= ?", (occupied_since,))]
        hostnames = {r["mac"]: r["hostname"] for r in conn.execute(
            "SELECT i.mac, o.hostname FROM observed_interfaces i JOIN observations o ON o.interface_id = i.id "
            "WHERE o.hostname != '' ORDER BY o.id")}
    owner: dict[str, set[str]] = {}
    for asset_id, addresses in macs.items():
        for mac in addresses:
            owner.setdefault(mac, set()).add(asset_id)

    found: dict[str, dict[str, Any]] = {}
    for asset in assets.values():
        if asset["status"] != "Retired":
            for ip in valid_ips(asset["ip"]):
                found.setdefault(ip, {"assets": [], "devices": []})["assets"].append(
                    {"id": asset["id"], "name": asset["name"], "category": asset["category"]})
    where: dict[str, set[str]] = {}
    for s in sightings:
        online = s["last_seen"] >= online_since
        owners = owner.get(s["mac"], set())
        name = assets[next(iter(owners))]["name"] if len(owners) == 1 and next(iter(owners)) in assets else ""
        found.setdefault(s["ip"], {"assets": [], "devices": []})["devices"].append({
            "mac": s["mac"], "name": name, "hostname": hostnames.get(s["mac"], ""), "online": online,
            "maker": describe_maker(s["mac"], oui_table), "first_seen": s["first_seen"], "last_seen": s["last_seen"],
            "recent": s["last_seen"] >= hour_ago, "new": bool(s["is_new"]) and s["first_seen"] >= new_since and not name})
        if online:
            where.setdefault(s["mac"], set()).add(s["ip"])

    issues = []
    for ip, entry in sorted(found.items(), key=lambda x: ipaddress.ip_address(x[0])):
        entry["devices"].sort(key=lambda d: d["last_seen"], reverse=True)
        recent = {d["mac"] for d in entry["devices"] if d["recent"]}
        entry["conflict"] = False
        if len(recent) > 1:
            entry["conflict"] = True
            names = " and ".join(d["name"] or d["mac"] for d in entry["devices"] if d["recent"])
            issues.append({"kind": "conflict", "ip": ip, "text": f"Two devices used {ip} in the last hour: {names}"})
        if len(entry["assets"]) > 1:
            entry["conflict"] = True
            names = ", ".join(a["name"] for a in entry["assets"])
            issues.append({"kind": "duplicate", "ip": ip, "text": f"{ip} is written on more than one asset: {names}"})
        online = [d for d in entry["devices"] if d["online"]]
        entry["state"] = ("conflict" if entry["conflict"] else "unknown" if online and not any(d["name"] for d in online)
                          else "online" if online else "offline")
    for asset_id, asset in sorted(assets.items(), key=lambda x: x[1]["name"].lower()):
        written = valid_ips(asset["ip"])
        now_at = sorted(set().union(*(where.get(m, set()) for m in macs.get(asset_id, ()) if len(owner[m]) == 1), set()),
                        key=ipaddress.ip_address)
        if now_at and not set(written) & set(now_at):
            issues.append({"kind": "moved", "asset_id": asset_id, "ip": now_at[0], "text":
                           f"{asset['name']} is at {now_at[0]}" + (f", but {written[0]} is written on the asset" if written else
                                                                 ", but has no address written on the asset")})
    blocks = []
    for block in _blocks(db, meta):
        first, size = int(block.network_address), block.num_addresses
        usable = {str(ip) for ip in block.hosts()}
        blocks.append({"range": str(block), "first": str(block.network_address), "size": size,
                       "used": sum(1 for ip in found if ip in usable), "usable": len(usable),
                       "prefix": str(block.network_address).rsplit(".", 1)[0], "start": first & 255})
    return {"blocks": blocks, "addresses": found, "issues": issues, "scanning": bool(json.loads(meta.get("scan_networks") or "[]")),
            "sweeping": meta.get("scan_sweep") == "1", "scan_error": meta.get("scan_error", ""), "scanned_at": meta.get("scanned_at", "")}


def use_current_address(db: Database, asset_ids: list[str]) -> int:
    """Write the address where a device is right now on its asset. A person asks for this."""
    current = {i["asset_id"]: i["ip"] for i in overview(db)["issues"] if i["kind"] == "moved"}
    with db.connect() as conn:
        return sum(conn.execute("UPDATE assets SET ip = ? WHERE id = ?", (current[a], a)).rowcount
                   for a in dict.fromkeys(asset_ids) if a in current)


def scan(db: Database, label: str, networks, sweep: bool, now: str, oui_table=None, look=look_around) -> list[dict[str, str]]:
    """Look at the network once and store it. Returns new devices to tell the person about."""
    try:
        pairs = look(networks, sweep)
    except (DiscoveryError, ValueError) as exc:
        db.set_meta("scan_error", str(exc))
        print(f"scan: {exc}", file=sys.stderr, flush=True)
        return []
    db.set_meta("scan_error", "")
    if not pairs:
        return []
    # Switching on the sweep or adding a range finds devices that were always there.
    mode = json.dumps([label.strip().lower(), sweep, sorted(map(str, networks))])
    baseline = db.all_meta().get("scan_baseline") != mode
    fresh = record(db, label, pairs, now, baseline, oui_table)
    if baseline:
        db.set_meta("scan_baseline", mode)
    db.set_meta("scanned_at", now)
    return fresh
