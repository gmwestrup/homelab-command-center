"""What keeps a machine busy: the containers and programs that use the most processor and disk.

Containers are asked of Docker (read-only, and only with CC_DOCKER=1). Programs outside of
containers are visible only when the collector may see them, with `pid: host` in the stack.
Without that, their share is shown as one line.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .health import PROC, _cpu_times, _read

SOCKET = "/var/run/docker.sock"
SHOWN = 10


class _SocketConnection(http.client.HTTPConnection):
    def __init__(self, path: str) -> None:
        super().__init__("localhost", timeout=10)
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def _docker(path: str, where: str) -> Any:
    """Ask Docker something. Only GET is ever used."""
    if where.startswith("tcp://"):  # a proxy that allows only reading
        parts = urlsplit(where)
        connection: http.client.HTTPConnection = http.client.HTTPConnection(parts.hostname or "", parts.port or 2375, timeout=10)
    else:
        connection = _SocketConnection(where.removeprefix("unix://"))
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read(5_000_000)
        return json.loads(body) if response.status == 200 else None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        connection.close()


def _container_numbers(stats: Any) -> dict[str, float] | None:
    """Processor time in seconds, memory and disk traffic in bytes, all so far."""
    try:
        memory = stats.get("memory_stats") or {}
        inside = memory.get("stats") or {}
        cache = inside.get("inactive_file", inside.get("total_inactive_file", 0))
        devices: dict[tuple, float] = {}
        for row in (stats.get("blkio_stats") or {}).get("io_service_bytes_recursive") or []:
            if str(row.get("op")).lower() in ("read", "write"):
                device = (row.get("major"), row.get("minor"))
                devices[device] = devices.get(device, 0) + row["value"]
        # A RAID volume and the drives under it can all be listed, so adding them up counts the same work twice.
        return {"cpu": stats["cpu_stats"]["cpu_usage"]["total_usage"] / 1e9,
                "memory": max(0, memory.get("usage", 0) - cache), "disk": max(devices.values(), default=0)}
    except (AttributeError, KeyError, TypeError):
        return None


def read_containers(where: str) -> dict[str, dict[str, Any]]:
    """{id: name and numbers} for every running container."""
    found = {}
    rows = [r for r in _docker("/containers/json", where) or [] if isinstance(r, dict) and re.fullmatch(r"[0-9a-f]{12,64}", str(r.get("Id")))]

    def one(row: dict[str, Any]) -> tuple[dict[str, Any], float, dict[str, float] | None]:
        stats = _docker(f"/containers/{row['Id']}/stats?stream=false&one-shot=true", where)
        return row, time.monotonic(), _container_numbers(stats)

    if rows:
        with ThreadPoolExecutor(max_workers=12) as pool:
            for row, at, numbers in pool.map(one, rows[:300]):
                if numbers:
                    name = str((row.get("Names") or [row["Id"][:12]])[0]).lstrip("/")
                    found[row["Id"]] = numbers | {"name": name, "at": at}
    return found


def read_programs(proc: Path = PROC) -> dict[str, dict[str, Any]] | None:
    """{process id: name and processor time} outside of containers. None when they cannot be seen."""
    if _read(proc / "2" / "comm") != "kthreadd":  # process 2 of every Linux machine, and of no container
        return None
    ticks = os.sysconf("SC_CLK_TCK")
    own = _read(proc / "self" / "cgroup")
    inside = own.endswith("::/") and _read(proc / "2" / "cgroup") != own  # a container sees its own group as the top one
    found = {}
    for folder in proc.iterdir():
        if not folder.name.isdigit():
            continue
        group = _read(folder / "cgroup")
        if re.search(r"[0-9a-f]{64}", group) or (inside and group == own):
            continue  # part of a container, which Docker already counted
        # The name is in brackets and may itself hold spaces and brackets.
        name, _, rest = _read(folder / "stat").partition("(")[2].rpartition(")")
        fields = rest.split()
        if len(fields) > 12:
            # Linux numbers its own helpers, such as kworker/3:1 and md0_raid5.
            found[folder.name] = {"name": name.split("/")[0], "cpu": (int(fields[11]) + int(fields[12])) / ticks}
    return found


def measure(docker: bool, seconds: float = 3.0, proc: Path = PROC, where: str = "") -> dict[str, Any] | None:
    """Watch for a few seconds. Shares are percent of the whole machine, so they add up to its total."""
    where = where or os.environ.get("DOCKER_HOST", "") or SOCKET
    cores = os.cpu_count() or 1
    try:
        idle1, total1 = _cpu_times(proc)
        wait1 = int(_read(proc / "stat").split()[5])
        containers1 = read_containers(where) if docker else {}
        programs1, at1 = read_programs(proc), time.monotonic()
        time.sleep(seconds)
        containers2 = read_containers(where) if docker else {}
        programs2, at2 = read_programs(proc), time.monotonic()
        idle2, total2 = _cpu_times(proc)
        wait2 = int(_read(proc / "stat").split()[5])
    except (IndexError, ValueError, OSError):
        return None
    span = total2 - total1
    if span <= 0:
        return None
    share = lambda used, time_passed: max(0.0, min(100.0, 100 * used / max(time_passed, 0.1) / cores))
    tasks = []
    for key, now in containers2.items():
        if before := containers1.get(key):
            passed = now["at"] - before["at"]
            tasks.append({"name": now["name"], "kind": "container", "cpu": share(now["cpu"] - before["cpu"], passed),
                          "memory": now["memory"], "disk": max(0, now["disk"] - before["disk"]) / max(passed, 0.1)})
    total = 100 * (1 - (idle2 - idle1) / span)
    if programs1 is not None and programs2 is not None:
        by_name: dict[str, float] = {}
        for key, now in programs2.items():
            before = programs1.get(key)
            if before and before["name"] == now["name"]:
                by_name[now["name"]] = by_name.get(now["name"], 0) + now["cpu"] - before["cpu"]
        tasks += [{"name": name, "kind": "program", "cpu": share(used, at2 - at1), "memory": None, "disk": None}
                  for name, used in by_name.items()]
    elif docker and containers2:
        tasks.append({"name": "", "kind": "rest", "cpu": max(0.0, total - sum(t["cpu"] for t in tasks)), "memory": None, "disk": None})
    worth = [t for t in tasks if t["cpu"] >= 1 or (t["disk"] or 0) >= 1e6]
    worth.sort(key=lambda t: (t["cpu"], t["disk"] or 0), reverse=True)
    for task in worth:
        task["cpu"] = round(task["cpu"], 1)
    return {"cpu": round(total, 1), "wait": round(100 * (wait2 - wait1) / span, 1), "tasks": worth[:SHOWN]}
