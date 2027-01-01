"""Network observation sources and scope controls.

Live reads use the neighbor (ARP) table of the machine the tool runs on:
`ip -4 neigh show` on Linux and `arp -a` on Windows. A saved dump of either
can be read on any platform. Active probing is not included yet. Scanning only
covers ranges you explicitly list.
"""

from __future__ import annotations

import ipaddress
import re
import subprocess
import sys

from dataclasses import dataclass


@dataclass(frozen=True)
class Observation:
    ip: str | None = None
    mac: str | None = None
    hostname: str | None = None
    source: str = "scan"


def normalize_mac(raw: str) -> str:
    mac = raw.strip().lower().replace("-", ":")
    if not re.fullmatch(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}", mac):
        raise ValueError(f"invalid MAC address: {raw!r}")
    return mac

SHARED = ipaddress.ip_network("100.64.0.0/10")  # used inside some providers' and VPN networks
MIN_PREFIXLEN = 16  # refuse scope ranges broader than a /16

WINDOWS_ARP_RE = re.compile(
    r"^\s*(\d{1,3}(?:\.\d{1,3}){3})\s+([0-9A-Fa-f]{2}(?:-[0-9A-Fa-f]{2}){5})\s+(\S+)\s*$"
)


class DiscoveryError(RuntimeError):
    pass


def parse_networks(text: str | None) -> list[ipaddress.IPv4Network]:
    networks: list[ipaddress.IPv4Network] = []
    for item in (text or "").split(","):
        item = item.strip()
        if not item:
            continue
        try:
            net = ipaddress.ip_network(item, strict=False)
        except ValueError as exc:
            raise ValueError(f"invalid network {item!r}: {exc}") from exc
        if not isinstance(net, ipaddress.IPv4Network):
            raise ValueError(f"{item} is not an IPv4 range; only IPv4 is supported in this release")
        if net.prefixlen < MIN_PREFIXLEN:
            raise ValueError(f"{item} is too broad; use /{MIN_PREFIXLEN} or smaller")
        if not (net.is_private or net.subnet_of(SHARED)):
            hint = ""
            try:  # a lost first digit is an easy slip
                if ipaddress.ip_network(f"1{item}", strict=False).is_private:
                    hint = f" Did you mean 1{item}?"
            except ValueError:
                pass
            raise ValueError(f"{item} is on the public internet, not your own network.{hint or ' Home networks start with 192.168, 10, or 172.16 to 172.31.'}")
        networks.append(net)
    return networks


def in_scope(ip: str, networks: list[ipaddress.IPv4Network]) -> bool:
    addr = ipaddress.ip_address(ip)
    return any(addr in net for net in networks)


def filter_scope(observations: list[Observation], networks: list[ipaddress.IPv4Network]) -> list[Observation]:
    return [o for o in observations if o.ip and in_scope(o.ip, networks)]


def parse_ip_neigh(text: str, source: str = "ip-neigh") -> list[Observation]:
    """Parse `ip -4 neigh show` output. Failed and incomplete entries are skipped."""
    observations: list[Observation] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 3 or "lladdr" not in parts:
            continue
        if parts[-1].upper() in ("FAILED", "INCOMPLETE"):
            continue
        try:
            addr = ipaddress.ip_address(parts[0])
        except ValueError:
            continue
        if addr.version != 4:
            continue
        mac_index = parts.index("lladdr") + 1
        if mac_index >= len(parts):
            continue
        try:
            mac = normalize_mac(parts[mac_index])
        except ValueError:
            continue
        observations.append(Observation(ip=str(addr), mac=mac, source=source))
    return observations


def parse_windows_arp(text: str, source: str = "arp-a") -> list[Observation]:
    """Parse `arp -a` output from Windows. Only dynamic and static entries are kept."""
    observations: list[Observation] = []
    for line in text.splitlines():
        match = WINDOWS_ARP_RE.match(line)
        if not match:
            continue
        ip, raw_mac, kind = match.groups()
        if kind.lower() not in ("dynamic", "static"):
            continue
        try:
            addr = ipaddress.ip_address(ip)
            mac = normalize_mac(raw_mac)
        except ValueError:
            continue
        observations.append(Observation(ip=str(addr), mac=mac, source=source))
    return observations


def parse_proc_arp(text: str, source: str = "proc-arp") -> list[Observation]:
    """Parse /proc/net/arp. Only entries with the 'complete' flag are kept."""
    observations: list[Observation] = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 4:
            continue
        try:
            flags = int(parts[2], 16)
            addr = ipaddress.ip_address(parts[0])
            mac = normalize_mac(parts[3])
        except ValueError:
            continue
        if not flags & 0x2:
            continue
        observations.append(Observation(ip=str(addr), mac=mac, source=source))
    return observations


def read_live_arp() -> str:
    """Return the neighbor table of this machine, in the format its parser expects."""
    command = ["arp", "-a"] if sys.platform == "win32" else ["ip", "-4", "neigh", "show"]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=15, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise DiscoveryError(f"could not read the neighbor table with {command[0]!r}: {exc}") from exc
    return result.stdout


def parse_live_arp(text: str) -> list[Observation]:
    """Parse text from read_live_arp() for the current platform."""
    if sys.platform == "win32":
        return parse_windows_arp(text, source="arp-a")
    return parse_ip_neigh(text, source="ip-neigh")
