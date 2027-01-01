"""The drives of a machine: what each is used for, how hard it works, and which apps depend on it.

Everything comes from /sys and /proc, which Linux keeps in memory, so no drive is woken up to answer.
Whether a drive is failing (S.M.A.R.T.) can only be read with full control over it. That is not asked
for here. What can be seen without it: a drive that answers much slower than the others next to it.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any

from .db import Database

PROC, SYS, HOST = Path("/proc"), Path("/sys"), Path("/host")
SMALLEST = 16 * 10**9  # smaller ones hold only the system of the NAS
DRIVE = re.compile(r"(sd[a-z]+|hd[a-z]+|vd[a-z]+|nvme\d+n\d+)")
SLOW_TIMES, SLOW_MS, SLOW_AFTER = 3, 40, timedelta(minutes=30)
ROOM = 50 * 10**9  # free space on an SSD that makes moving worth a thought

# Folders of an app that hold its settings, database or temporary files, and not your media.
WORK = re.compile(r"(^|[/_.-])(config|conf|appdata|db|databases?|postgres(ql)?|pgdata|mysql|mariadb|redis|valkey|incomplete|temp|tmp|"
                  r"transcodes?|cache|metadata|logs?)([/_.-]|$)", re.I)
MEDIA = re.compile(r"(^|[/_.-])(media|movies?|films?|tv|shows?|series|music|books?|audiobooks?|podcasts?|comics?|manga|photos?|pictures|"
                   r"videos?|library|upload|downloads?|complete)([/_.-]|$)", re.I)
TEMPORARY = re.compile(r"(^|[/_.-])(incomplete|temp|tmp|transcodes?|cache|config)([/_.-]|$)", re.I)
APP_FOLDER = re.compile(r"/(docker|appdata|containers?)/", re.I)
SYSTEM = ("/etc", "/dev", "/proc", "/sys", "/run", "/var/run", "/lib", "/usr", "/boot")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def drives_under(source: str, sys_root: Path = SYS) -> list[str]:
    """The physical drives below a volume, through RAID, LVM, encryption and caches."""
    block = sys_root / "block"
    name = source.rsplit("/", 1)[-1]
    if source.startswith("/dev/mapper/"):
        name = next((d.name for d in block.glob("dm-*") if _read(d / "dm" / "name") == name), "")
    queue, seen, found = [name], set(), set()
    while queue:
        device = queue.pop()
        if not device or device in seen:
            continue
        seen.add(device)
        if not (block / device).exists():  # a part of a drive, such as sda4
            device = next((p.parent.name for p in block.glob(f"*/{device}")), "")
        below = [s.name for s in (block / device / "slaves").glob("*")] if device else []
        if below:
            queue += below
        elif DRIVE.fullmatch(device):
            found.add(device)
    return sorted(found)


def _temperature(device: Path) -> int | None:
    for pattern in ("device/hwmon/hwmon*/temp1_input", "device/hwmon*/temp1_input", "device/device/hwmon/hwmon*/temp1_input"):
        for item in device.glob(pattern):
            value = _read(item)
            if value.isdigit() and 0 < int(value) < 150_000:
                return round(int(value) / 1000)
    return None


def _counters(proc: Path) -> dict[str, tuple[int, int, int]]:
    """{drive: (requests, milliseconds that requests took, milliseconds that it was busy)} since it started."""
    found = {}
    for line in _read(proc / "diskstats").splitlines():
        parts = line.split()
        if len(parts) >= 14 and DRIVE.fullmatch(parts[2]):
            n = [int(p) for p in parts[3:14]]
            found[parts[2]] = (n[0] + n[4], n[3] + n[7], n[9])
    return found


class Meter:
    """How hard each drive worked since the last report."""

    def __init__(self, proc: Path = PROC, sys_root: Path = SYS) -> None:
        self.proc, self.sys = proc, sys_root
        self._before: tuple[float, dict[str, tuple[int, int, int]]] | None = None

    def read(self, volumes: list[dict[str, Any]], now: float | None = None) -> list[dict[str, Any]]:
        now = time.monotonic() if now is None else now
        counters, (then, before) = _counters(self.proc), self._before or (now, {})
        self._before = now, counters
        passed = now - then
        found = []
        for device in sorted((self.sys / "block").glob("*")):
            size = _read(device / "size")
            if not DRIVE.fullmatch(device.name) or not size.isdigit() or int(size) * 512 < SMALLEST:
                continue
            ssd = _read(device / "queue" / "rotational") == "0"
            used = [v for v in volumes if device.name in v.get("drives", [])]
            entry = {"name": device.name, "model": " ".join(_read(device / "device" / "model").split()), "ssd": ssd, "size": int(size) * 512,
                     "temp": _temperature(device), "volumes": [v["name"] for v in used],
                     # An SSD below a volume that also has spinning drives speeds it up, and holds nothing of its own.
                     "cache": ssd and any(v.get("kind") == "mixed" for v in used), "busy": None, "wait": None, "ops": None}
            old, new = before.get(device.name), counters.get(device.name)
            if old and new and passed >= 5 and new[0] >= old[0]:
                requests = new[0] - old[0]
                entry["ops"] = round(requests / passed, 1)
                entry["busy"] = round(min(100.0, (new[2] - old[2]) / passed / 10), 1)
                entry["wait"] = round((new[1] - old[1]) / requests, 1) if requests else 0.0
            found.append(entry)
        return found


def describe_volumes(volumes: list[dict[str, Any]], sys_root: Path = SYS) -> None:
    """Add to each volume its drives, and whether they are SSDs."""
    for volume in volumes:
        volume["drives"] = drives_under(volume.get("source", ""), sys_root)
        kinds = {_read(sys_root / "block" / d / "queue" / "rotational") == "0" for d in volume["drives"]}
        volume["kind"] = "" if not kinds else "mixed" if len(kinds) == 2 else "ssd" if kinds.pop() else "hdd"


# Where apps keep their files ------------------------------------------------------

def resolve(path: str, root: Path = HOST) -> str:
    """Follow links as the machine itself would. Inside the container its root is at /host."""
    done, left, hops = "", [p for p in path.split("/") if p], 0
    while left:
        part = left.pop(0)
        if part == "..":
            done = done.rpartition("/")[0]
            continue
        if part == ".":
            continue
        step = f"{done}/{part}"
        try:
            target = os.readlink(f"{root}{step}")
        except OSError:  # an ordinary folder, or one that may not be looked at
            done = step
            continue
        hops += 1
        if hops > 40:
            return path
        left = [p for p in target.split("/") if p] + left
        if target.startswith("/"):
            done = ""
    return done or "/"


def is_work(inside: str, outside: str) -> bool:
    """True for settings, databases and temporary files, which profit from an SSD."""
    if TEMPORARY.search(inside):
        return True
    if MEDIA.search(inside):
        return False
    return bool(WORK.search(inside) or APP_FOLDER.search(outside + "/"))


def places(containers: Any, volumes: list[dict[str, Any]], proc: Path = PROC, root: Path = HOST) -> list[dict[str, Any]]:
    """Each folder that a container uses, with the volume it is on."""
    sources = {v["source"]: v["name"] for v in volumes if v.get("source")}
    mounts = []
    for line in _read(proc / "self" / "mounts").splitlines():
        parts = line.split()
        if len(parts) > 2 and (parts[1] == str(root) or parts[1].startswith(f"{root}/")):
            mounts.append((re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), parts[1])[len(str(root)):] or "/", parts[0]))
    if not mounts:
        return []  # the folders of the machine are not visible here
    mounts.sort(key=lambda m: -len(m[0]))
    found = []
    for row in containers if isinstance(containers, list) else []:
        name = str((row.get("Names") or [""])[0]).lstrip("/")
        for mount in row.get("Mounts") or []:
            outside, inside = str(mount.get("Source") or ""), str(mount.get("Destination") or "")
            if not name or not outside.startswith("/") or outside == "/" or outside.endswith(".sock") or \
                    any(outside == s or outside.startswith(s + "/") for s in SYSTEM):
                continue
            real = resolve(outside, root)
            device = next((d for m, d in mounts if m == "/" or real == m or real.startswith(m + "/")), "")
            found.append({"app": name, "folder": outside, "inside": inside, "volume": sources.get(device, ""), "work": is_work(inside, outside)})
    return sorted(found, key=lambda p: (p["app"].lower(), not p["work"], p["folder"]))


def shared_folders(volumes: list[dict[str, Any]], proc: Path = PROC, root: Path = HOST) -> tuple[list[dict[str, str]], list[str]]:
    """(the shared folders in /share with their volume, folders ending in .old that were left after moving an app)."""
    try:
        names = sorted(os.listdir(f"{root}/share"))[:200]
    except OSError:
        names = []
    row = {"Names": ["x"], "Mounts": [{"Source": f"/share/{n}", "Destination": "/x"} for n in names]}
    shares = [{"path": p["folder"], "volume": p["volume"]} for p in places([row], volumes, proc, root) if p["volume"]]
    left = []
    for share in shares:
        for folder in (share["path"], f"{share['path']}/Docker"):
            if APP_FOLDER.search(folder + "/"):
                try:
                    left += [f"{folder}/{n}" for n in sorted(os.listdir(f"{root}{resolve(folder, root)}")) if n.endswith(".old")]
                except OSError:
                    pass
    return shares, left[:200]


# Moving apps to an SSD --------------------------------------------------------------

DOCKERS_OWN = re.compile(r"/(docker_lib|docker)/volumes/[^/]+/_data(/|$)")


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def _whole_folder(folders: list[str], others: list[str]) -> str:
    """The folder that holds all of an app's folders and nothing of another app, such as /share/Docker/Radarr."""
    top = os.path.commonpath(folders).replace(os.sep, "/")
    base = [m.end() - 1 for m in APP_FOLDER.finditer(top + "/")]
    if not base:
        return top
    # Climb, but stay below the folder that all apps share.
    while (above := top.rpartition("/")[0]) and len(above) > base[-1] and not any(_inside(o, above) for o in others):
        top = above
    return top


def _new_name(root: str, app: str) -> str:
    """Where it goes below the new Docker folder: the same place as before, or a name that no other app can have."""
    match = None
    for match in APP_FOLDER.finditer(root + "/"):
        pass
    rest = root[match.end():] if match else ""
    return rest or f"{app}-{root.rpartition('/')[2]}"


def moves(host: dict[str, Any]) -> list[dict[str, Any]]:
    """For every app with settings on spinning drives: which folder to move, and what uses it."""
    kinds = {v["name"]: v.get("kind", "") for v in host["volumes"]}
    rows = host.get("places") or []
    found = []
    for app in sorted({p["app"] for p in rows}, key=str.lower):
        work = [p for p in rows if p["app"] == app and p["work"] and kinds.get(p["volume"]) in ("hdd", "mixed")]
        own = [p["folder"] for p in work if DOCKERS_OWN.search(p["folder"])]
        folders = [p["folder"] for p in work if p["folder"] not in own]
        if not work:
            continue
        groups: dict[str, list[str]] = {}
        for folder in folders:  # an app can have folders in more than one place
            match = APP_FOLDER.search(folder + "/")
            groups.setdefault(folder[:match.end()] if match else folder, []).append(folder)
        others = [p["folder"] for p in rows if p["app"] != app]
        # A folder that two containers of one app use together is not a reason to stop climbing.
        apart = [o for o in others if not any(_inside(o, f) or _inside(f, o) for f in folders)]
        roots = [_whole_folder(group, apart) for group in groups.values()]
        found.append({
            "app": app, "roots": roots, "names": [_new_name(r, app) for r in roots], "own": len(own),
            "folders": sorted({p["folder"] for p in rows if any(_inside(p["folder"], r) for r in roots)}),
            "with": sorted({p["app"] for p in rows if p["app"] != app and any(_inside(p["folder"], r) for r in roots)}, key=str.lower),
            "media": any(not p["work"] and any(_inside(p["folder"], r) for r in roots) for p in rows if p["app"] == app)})
    return found


def targets(host: dict[str, Any]) -> list[dict[str, Any]]:
    """Where apps can go: the SSD volumes, the one with the most room first."""
    shares = host.get("shares") or []
    found = []
    for volume in host["volumes"]:
        if volume.get("kind") == "ssd":
            here = [s["path"] for s in shares if s["volume"] == volume["name"]]
            named = [s for s in here if s.rpartition("/")[2].lower() == volume["name"].lower()]
            docker = [s for s in here if APP_FOLDER.search(s + "/")]
            base = docker[0] if docker else f"{(named or here or ['/' + volume['name']])[0]}/Docker"
            found.append({"volume": volume["name"], "folder": base, "free": volume["free"], "protected": protected(host, volume)})
    return sorted(found, key=lambda t: -t["free"])


def protected(host: dict[str, Any], volume: dict[str, Any]) -> bool | None:
    """True when the volume survives the failure of one drive. None when that is not known."""
    if host.get("drives") is None:
        return None
    members = [d for d in host["drives"] if volume["name"] in d["volumes"] and not d["cache"]]
    if not members:
        return None
    # Some NAS boxes call a volume with a single drive RAID 1. That mirrors nothing.
    return len(members) >= 2 and bool(volume.get("raid")) and volume["raid"]["level"] in ("raid1", "raid4", "raid5", "raid6", "raid10")


# What it means ------------------------------------------------------------------------

def advice(host: dict[str, Any]) -> str:
    """One sentence about using the SSDs better. Empty when there is nothing to gain."""
    kinds = {v["name"]: v.get("kind", "") for v in host["volumes"]}
    slow = {p["app"] for p in host.get("places") or [] if p["work"] and kinds.get(p["volume"]) in ("hdd", "mixed")}
    if not slow:
        return ""
    count = f"{len(slow)} app{'' if len(slow) == 1 else 's'} {'keeps its' if len(slow) == 1 else 'keep their'} settings or temporary files on spinning drives"
    room = max((v for v in host["volumes"] if v.get("kind") == "ssd" and v["free"] >= ROOM), key=lambda v: v["free"], default=None)
    if room:
        free = f"{room['free'] / 1e12:.1f} TB" if room["free"] >= 1e12 else f"{room['free'] / 1e9:.0f} GB"
        return f"{count}, and {room['name']} is on SSDs with {free} free. Moving those folders there makes the apps faster and the drives quieter."
    if any(d["cache"] for d in host.get("drives") or []):
        return f"{count}. The SSDs here are a cache. As a volume of their own, they could hold those folders."
    if any(d["ssd"] and not d["volumes"] for d in host.get("drives") or []):
        return f"{count}, and there is an SSD here that no volume uses."
    return f"{count}. An SSD for those folders would make them faster."


def slow_drives(host: dict[str, Any]) -> dict[str, float]:
    """{drive: how many times slower} for spinning drives that lag far behind the others of their volume."""
    found = {}
    for volume in host["volumes"]:
        group = [d for d in host.get("drives") or [] if volume["name"] in d["volumes"] and not d["ssd"] and d["wait"] is not None and (d["ops"] or 0) >= 1]
        for drive in group if len(group) >= 3 else []:
            usual = median(d["wait"] for d in group if d is not drive)
            if drive["wait"] >= SLOW_MS and drive["wait"] >= SLOW_TIMES * max(usual, 1):
                found[drive["name"]] = round(drive["wait"] / max(usual, 1), 1)
    return found


def note_slow(db: Database, now: datetime | None = None) -> None:
    """Remember since when a drive has been slow in every report."""
    now = now or datetime.now(timezone.utc)
    before = json.loads(db.all_meta().get("slow_drives") or "{}")
    db.set_meta("slow_drives", json.dumps({
        key: {"since": before.get(key, {}).get("since") or now.isoformat(timespec="seconds"), "times": times}
        for host in db.list_hosts() for name, times in slow_drives(host).items() for key in [f"{host['name']}|{name}"]}))


def lasting_slow(meta: dict[str, str], now: datetime) -> list[dict[str, Any]]:
    found = []
    for key, row in json.loads(meta.get("slow_drives") or "{}").items():
        if now - datetime.fromisoformat(row["since"]) >= SLOW_AFTER:
            host, _, name = key.rpartition("|")
            found.append({"host": host, "name": name} | row)
    return found


def overview(db: Database, now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    slow = {(s["host"], s["name"]) for s in lasting_slow(db.all_meta(), now)}
    return [{"name": h["name"], "seen_at": h["seen_at"], "advice": advice(h), "places": h.get("places") or [],
             "volumes": [{k: v.get(k) for k in ("name", "percent", "total", "free", "raid", "kind")} | {
                 "protected": protected(h, v), "drives": sum(v["name"] in d["volumes"] and not d["cache"] for d in h.get("drives") or [])} for v in h["volumes"]],
             "moves": moves(h), "targets": targets(h), "left": h.get("left") or [],
             "done": len({p["app"] for p in h.get("places") or [] if p["work"]} - {m["app"] for m in moves(h)}),
             "drives": [d | {"slow": (h["name"], d["name"]) in slow} for d in h.get("drives") or []],
             "known": h.get("drives") is not None} for h in db.list_hosts()]
