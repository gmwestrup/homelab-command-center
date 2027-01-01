"""Health of a Linux machine or NAS: processor, memory, temperatures, volumes and RAID.

Everything is read from /proc and /sys, which show the host's values inside a container
too. Volumes come from the folders mounted into the container, so mount the host's root
at /host (read-only) to see them all. No file on a volume is ever opened: only the
size and free space of the volume are asked for.
"""

from __future__ import annotations

import functools
import http.client
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import drives
from .containers import ContainerError, parse_docker_ps, read_docker_ps

REAL_FILESYSTEMS = {"ext2", "ext3", "ext4", "btrfs", "xfs", "zfs", "f2fs", "ntfs", "ntfs3", "fuseblk", "exfat", "vfat", "ufsd"}
MIN_VOLUME = 16 * 10**9  # smaller ones are system partitions
CPU_SENSORS = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "soc_thermal")
DRIVE_SENSORS = ("drivetemp", "nvme")
CONTAINER_FIELDS = {"name": 120, "image": 300, "state": 20, "status": 120, "ports": 1000}
PROC, SYS = Path("/proc"), Path("/sys")
METER = drives.Meter()


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _cpu_times(proc: Path) -> tuple[int, int]:
    """(idle, total) since boot."""
    values = [int(v) for v in _read(proc / "stat").splitlines()[0].split()[1:9]]
    return values[3] + values[4], sum(values)


def cpu_percent(proc: Path = PROC, seconds: float = 1.0) -> float | None:
    try:
        idle1, total1 = _cpu_times(proc)
        time.sleep(seconds)
        idle2, total2 = _cpu_times(proc)
    except (IndexError, ValueError):
        return None
    span = total2 - total1
    return round(100 * (1 - (idle2 - idle1) / span), 1) if span > 0 else None


def memory(proc: Path = PROC) -> tuple[int, int] | None:
    """(used, total) in bytes. Cache that can be given back does not count as used."""
    values = {m[1]: int(m[2]) * 1024 for m in re.finditer(r"(?m)^(\w+):\s+(\d+) kB", _read(proc / "meminfo"))}
    total = values.get("MemTotal", 0)
    if not total:
        return None
    return total - values.get("MemAvailable", values.get("MemFree", 0)), total


def temperatures(sys_root: Path = SYS) -> tuple[int | None, int | None]:
    """(processor, hottest drive) in Celsius."""
    found: dict[str, list[int]] = {"cpu": [], "drive": []}
    for sensor in sorted((sys_root / "class" / "hwmon").glob("*")):
        name = _read(sensor / "name")
        kind = "cpu" if name in CPU_SENSORS else "drive" if name in DRIVE_SENSORS else ""
        if not kind:
            continue
        for item in sensor.glob("temp*_input"):
            value = _read(item)
            if re.fullmatch(r"\d+", value) and 0 < int(value) < 150_000:
                found[kind].append(round(int(value) / 1000))
    if not found["cpu"]:
        for zone in (sys_root / "class" / "thermal").glob("thermal_zone*"):
            value = _read(zone / "temp")
            if _read(zone / "type") in ("x86_pkg_temp", "cpu-thermal", "cpu_thermal") and value.isdigit():
                found["cpu"].append(round(int(value) / 1000))
    return max(found["cpu"], default=None), max(found["drive"], default=None)


def raid_state(source: str, sys_root: Path = SYS) -> dict[str, Any] | None:
    """State of the RAID array under a volume, following LVM and encryption layers down."""
    block = sys_root / "block"
    name = source.rsplit("/", 1)[-1]
    if source.startswith("/dev/mapper/"):
        name = next((d.name for d in block.glob("dm-*") if _read(d / "dm" / "name") == name), "")
    queue, seen, arrays = [name], set(), []
    while queue:
        device = queue.pop()
        if not device or device in seen:
            continue
        seen.add(device)
        if (block / device / "md").is_dir():
            arrays.append(block / device / "md")
        else:
            queue += [s.name for s in (block / device / "slaves").glob("*")]
    if not arrays:
        return None
    missing = sum(int(v) for a in arrays if (v := _read(a / "degraded")).isdigit())
    actions = [a for a in (_read(x / "sync_action") for x in arrays) if a not in ("", "idle", "frozen")]
    return {"level": _read(arrays[0] / "level"), "missing": missing, "action": actions[0] if actions else ""}


def _volume_name(mountpoint: str) -> str:
    if mountpoint == "/host":
        return "system"
    if mountpoint.startswith("/host/"):
        return mountpoint[len("/host/"):]
    return "data folder" if mountpoint == "/app/data" else mountpoint


def volumes(proc: Path = PROC, sys_root: Path = SYS, statvfs=getattr(os, "statvfs", None)) -> list[dict[str, Any]]:
    """One entry for each disk volume that is visible here, whatever folders of it are mounted."""
    by_source: dict[str, list[str]] = {}
    for line in _read(proc / "self" / "mounts").splitlines():
        parts = line.split()
        if len(parts) < 3 or parts[2] not in REAL_FILESYSTEMS:
            continue
        if not parts[0].startswith("/dev/") and parts[2] != "zfs":
            continue
        path = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), parts[1])
        by_source.setdefault(parts[0], []).append(path)
    found = []
    for source, paths in by_source.items():
        # The clearest name: a folder under /host, then the shortest path.
        path = min(paths, key=lambda p: (not p.startswith("/host/"), p.count("/"), len(p)))
        if path.startswith("/etc/"):
            continue  # Docker's own files, which say nothing about where they are
        try:
            info = statvfs(path)
        except OSError:
            continue
        total = info.f_blocks * info.f_frsize
        used = (info.f_blocks - info.f_bfree) * info.f_frsize
        free = info.f_bavail * info.f_frsize
        if total < MIN_VOLUME:
            continue
        found.append({"name": _volume_name(path)[:60], "total": total, "used": used, "free": free,
                      "percent": round(100 * used / (used + free), 1) if used + free else 0.0,
                      "raid": raid_state(source, sys_root), "source": source})
    return sorted(found, key=lambda v: [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", v["name"])])


def host_name() -> str:
    name = os.environ.get("CC_HOST_NAME", "").strip() or _read(Path("/host/etc/hostname")) or socket.gethostname()
    return name[:60]


def local_address(toward: str = "192.0.2.1", source_ip: str = "") -> str:
    """The address this machine uses to reach another one. Nothing is sent."""
    if source_ip:
        return source_ip
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((toward, 9))
            return sock.getsockname()[0]
    except OSError:
        return ""


def read_health(name: str, interval: int, docker: bool = False) -> dict[str, Any] | None:
    """A report for this machine, or None where it is not supported (Windows)."""
    if not sys.platform.startswith("linux"):
        return None
    from .busy import SOCKET, _docker, measure  # it uses this module

    busy = measure(docker)
    found = volumes()
    drives.describe_volumes(found)
    shares, left = drives.shared_folders(found)
    rows = _docker("/containers/json?all=true", os.environ.get("DOCKER_HOST", "") or SOCKET) if docker else []
    mem = memory()
    cpu_temp, drive_temp = temperatures()
    uptime = _read(PROC / "uptime").split()
    return clean_report({
        "name": name, "interval": interval, "cpu": busy["cpu"] if busy else cpu_percent(), "busy": busy, "cores": os.cpu_count(),
        "memory_used": mem[0] if mem else None, "memory_total": mem[1] if mem else None,
        "cpu_temp": cpu_temp, "drive_temp": drive_temp,
        "uptime": float(uptime[0]) if uptime else None, "volumes": found,
        "drives": METER.read(found), "places": drives.places(rows, found),
        "shares": shares, "left": left,
    })


def _number(value: Any, low: float, high: float) -> float | int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        return None
    return value


def _text(value: Any, limit: int) -> str:
    return "".join(c for c in str(value or "") if c.isprintable()).strip()[:limit]


def clean_report(data: Any) -> dict[str, Any]:
    """Keep only the expected fields with sensible values. Reports arrive over the network."""
    if not isinstance(data, dict) or not isinstance(data.get("volumes", []), list):
        raise ValueError("Not a health report")
    name = _text(data.get("name"), 60).replace("|", "/")
    if not name:
        raise ValueError("The report has no machine name")
    size = 10**18
    report: dict[str, Any] = {
        "name": name,
        "interval": int(_number(data.get("interval"), 10, 86_400) or 300),
        "cpu": _number(data.get("cpu"), 0, 100),
        "cores": _number(data.get("cores"), 1, 4096),
        "memory_used": _number(data.get("memory_used"), 0, size),
        "memory_total": _number(data.get("memory_total"), 1, size),
        "cpu_temp": _number(data.get("cpu_temp"), -50, 200),
        "drive_temp": _number(data.get("drive_temp"), -50, 200),
        "uptime": _number(data.get("uptime"), 0, 10**10),
        "volumes": [],
        "address": address if (address := _text(data.get("address"), 45)) and re.fullmatch(r"[0-9a-fA-F.:]+", address) else "",
        "containers": None,  # None: not read. An empty list: read, and there are none.
    }
    busy = data.get("busy")
    report["busy"] = None
    if isinstance(busy, dict) and isinstance(busy.get("tasks"), list):
        report["busy"] = {"wait": _number(busy.get("wait"), 0, 100), "tasks": [
            {"name": _text(t.get("name"), 120), "kind": t["kind"], "cpu": _number(t.get("cpu"), 0, 100) or 0,
             "memory": _number(t.get("memory"), 0, size), "disk": _number(t.get("disk"), 0, size)}
            for t in busy["tasks"][:20] if isinstance(t, dict) and t.get("kind") in ("container", "program", "rest")]}
    if isinstance(data.get("containers"), list):
        report["containers"] = [
            {key: _text(row.get(key), limit) for key, limit in CONTAINER_FIELDS.items()}
            for row in data["containers"][:300] if isinstance(row, dict) and _text(row.get("name"), 120)
        ]
    # None: from an older version that did not look.
    report["drives"] = [
        {"name": _text(d.get("name"), 20), "model": _text(d.get("model"), 60), "ssd": d.get("ssd") is True, "cache": d.get("cache") is True,
         "size": _number(d.get("size"), 0, size) or 0, "temp": _number(d.get("temp"), -50, 200),
         "busy": _number(d.get("busy"), 0, 100), "wait": _number(d.get("wait"), 0, 10**7), "ops": _number(d.get("ops"), 0, 10**9),
         "volumes": [_text(v, 60).replace("|", "/") for v in d.get("volumes") or [] if isinstance(v, str)][:20]}
        for d in data["drives"][:100] if isinstance(d, dict) and _text(d.get("name"), 20) and isinstance(d.get("volumes", []), list)
    ] if isinstance(data.get("drives"), list) else None
    report["places"] = [
        {"app": _text(p.get("app"), 120), "folder": _text(p.get("folder"), 300), "inside": _text(p.get("inside"), 300),
         "volume": _text(p.get("volume"), 60).replace("|", "/"), "work": p.get("work") is True}
        for p in data["places"][:1000] if isinstance(p, dict) and _text(p.get("app"), 120)
    ] if isinstance(data.get("places"), list) else []
    report["shares"] = [{"path": _text(s.get("path"), 300), "volume": _text(s.get("volume"), 60).replace("|", "/")}
                        for s in (data.get("shares") if isinstance(data.get("shares"), list) else [])[:200] if isinstance(s, dict)]
    report["left"] = [_text(f, 300) for f in (data.get("left") if isinstance(data.get("left"), list) else [])[:200] if isinstance(f, str)]
    for volume in data.get("volumes", [])[:64]:
        if not isinstance(volume, dict):
            continue
        entry = {"name": _text(volume.get("name"), 60).replace("|", "/"), "percent": _number(volume.get("percent"), 0, 100)}
        entry.update({key: _number(volume.get(key), 0, size) for key in ("total", "used", "free")})
        if not entry["name"] or None in entry.values():
            continue
        entry["kind"] = volume["kind"] if volume.get("kind") in ("ssd", "hdd", "mixed") else ""
        raid = volume.get("raid")
        entry["raid"] = {
            "level": _text(raid.get("level"), 20),
            "missing": int(_number(raid.get("missing"), 0, 1000) or 0),
            "action": _text(raid.get("action"), 20),
        } if isinstance(raid, dict) else None
        report["volumes"].append(entry)
    return report


def _opener(source_ip: str) -> urllib.request.OpenerDirector:
    """Opens connections from one of this machine's own addresses."""
    source = {"source_address": (source_ip, 0)} if source_ip else {}

    class Http(urllib.request.HTTPHandler):
        def http_open(self, request):
            return self.do_open(functools.partial(http.client.HTTPConnection, **source), request)

    class Https(urllib.request.HTTPSHandler):
        def https_open(self, request):
            return self.do_open(functools.partial(http.client.HTTPSConnection, **source), request)

    return urllib.request.build_opener(Http, Https)


def send_report(server: str, token: str, report: dict[str, Any], source_ip: str = "") -> None:
    request = urllib.request.Request(
        server.rstrip("/") + "/api/agent/report", data=json.dumps(report).encode(), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    with _opener(source_ip).open(request, timeout=15):
        pass


def agent_report(server: str, name: str, interval: int, docker: bool, source_ip: str) -> dict[str, Any]:
    report = read_health(name, interval, docker) or {}
    report["address"] = local_address(urlsplit(server).hostname or "", source_ip)
    if docker:
        try:
            report["containers"] = [{key: row[key] for key in CONTAINER_FIELDS}
                                    for row in parse_docker_ps(read_docker_ps())]
        except ContainerError as exc:
            print(f"containers: {exc}", file=sys.stderr, flush=True)
    return report


def run_agent(server: str, token: str, name: str, interval: int, docker: bool = False, source_ip: str = "") -> None:
    """Send this machine's health to Command Center until stopped."""
    working = None
    while True:
        problem = ""
        try:
            send_report(server, token, agent_report(server, name, interval, docker, source_ip), source_ip)
        except urllib.error.HTTPError as exc:
            exc.close()
            problem = {401: "the token does not match CC_AGENT_TOKEN on Command Center",
                       403: "CC_AGENT_TOKEN is not set on Command Center",
                       404: "Command Center is older than 0.3.0"}.get(exc.code, f"HTTP {exc.code}")
        except (OSError, ValueError) as exc:
            reason = getattr(exc, "reason", None) or exc
            problem = str(reason)
            if isinstance(reason, TimeoutError):
                problem += (f" (no answer from {server}). If this machine has two network ports, "
                            "set CC_SOURCE_IP to its other address")
        if problem:
            print(f"could not report: {problem}", file=sys.stderr, flush=True)
        elif not working:
            print(f"Reporting as {name}.", flush=True)
        working = not problem
        time.sleep(interval if working else min(interval, 60))
