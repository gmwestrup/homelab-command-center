"""Is a watched device on the network?

Many cameras and smart devices ignore ping, but every device must answer ARP to use the
network at all. So on Linux a small packet is sent to each address, which makes the system
look the device up, and then the neighbor table says who answered. That also shows when a
different device has taken over the address. No special permission is needed.

Devices on another network have no neighbor entry. For those, and on Windows, ping or a
connection attempt is used instead. A refused connection also proves that it is there.
"""

from __future__ import annotations

import re
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from .discovery import DiscoveryError, parse_windows_arp, read_live_arp

PORTS = (80, 443, 554, 8000, 22)
SETTLE_SECONDS = 12  # Linux needs up to about 8 seconds to confirm an old entry
ANSWERED = {"REACHABLE", "PERMANENT", "NOARP"}
IP_IN_TEXT = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")


@dataclass(frozen=True)
class Device:
    id: str
    ips: tuple[str, ...]
    macs: frozenset[str] = frozenset()


def valid_ips(text: str) -> list[str]:
    return [ip for ip in IP_IN_TEXT.findall(text or "") if all(int(p) <= 255 for p in ip.split("."))]


def parse_neighbors(text: str) -> dict[str, tuple[str, str]]:
    """{ip: (mac, state)} from `ip -4 neigh show`. An address can be listed once per network port."""
    found: dict[str, tuple[str, str]] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2 or not valid_ips(parts[0]):
            continue
        state = parts[-1].upper()
        mac = parts[parts.index("lladdr") + 1].lower() if "lladdr" in parts[:-1] else ""
        if parts[0] not in found or state in ANSWERED:
            found[parts[0]] = (mac, state)
    return found


def _neighbors() -> dict[str, tuple[str, str]]:
    return parse_neighbors(read_live_arp())


def _nudge(ips) -> None:
    """Send one tiny packet to the 'discard' port of each address."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        for ip in ips:
            try:
                sock.sendto(b"", (ip, 9))
            except OSError:
                pass


def _answers(ip: str) -> bool:
    """Ping on Windows, then a few common ports."""
    if sys.platform == "win32":
        try:
            result = subprocess.run(["ping", "-n", "2", "-w", "1000", ip], capture_output=True, text=True, timeout=10)
            if "TTL=" in result.stdout.upper():
                return True
        except (OSError, subprocess.SubprocessError):
            pass
    for port in PORTS:
        try:
            socket.create_connection((ip, port), 1).close()
            return True
        except ConnectionRefusedError:
            return True
        except OSError:
            continue
    return False


def check_devices(devices: list[Device], *, neighbors=None, nudge=_nudge, answers=_answers,
                  sleep=time.sleep, settle: int = SETTLE_SECONDS) -> dict[str, tuple[bool, str]]:
    """{device id: (online, explanation)}"""
    ips = sorted({ip for device in devices for ip in device.ips})
    table: dict[str, tuple[str, str]] = {}
    if neighbors is None and sys.platform == "win32":
        settle = 0  # Windows keeps old entries without saying so, so only ping counts there
    read = neighbors or _neighbors
    try:
        for second in range(settle):
            waiting = [ip for ip in ips if table.get(ip, ("", ""))[1] not in ANSWERED]
            if not waiting:
                break
            if second % 3 == 0:
                nudge(waiting)
            sleep(1)
            table = read()
    except DiscoveryError as exc:
        print(f"devices: {exc}", file=sys.stderr)

    unsure = [ip for ip in ips if table.get(ip, ("", ""))[1] not in ANSWERED]
    with ThreadPoolExecutor(max_workers=32) as pool:
        answered = dict(zip(unsure, pool.map(answers, unsure)))
    if sys.platform == "win32" and neighbors is None:
        try:
            table = {o.ip: (o.mac, "") for o in parse_windows_arp(read_live_arp())}
        except DiscoveryError:
            table = {}

    results = {}
    for device in devices:
        online, detail = False, "No answer" if device.ips else "No IP address"
        for ip in device.ips:
            mac, state = table.get(ip, ("", ""))
            if state not in ANSWERED and not answered.get(ip):
                continue
            if mac and device.macs and mac not in device.macs:
                detail = f"Another device is using {ip} ({mac})"
                continue
            online, detail = True, f"Answered at {ip}"
            break
        results[device.id] = (online, detail)
    return results
