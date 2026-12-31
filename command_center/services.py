"""Service health checks for HTTP(S) URLs and TCP ports.

Services are listed in CC_SERVICES (or --services) as comma-separated entries:

    Plex=http://192.168.1.10:32400/web
    NAS-SMB=192.168.1.10:445

An HTTP(S) check is "up" when the service answers with a status below 500.
A 401 or 403 counts as up, because the service answered. A TCP check is "up"
when a connection opens. Checks only contact the addresses you list.
"""

from __future__ import annotations

import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

DEFAULT_TIMEOUT = 5.0


@dataclass(frozen=True)
class ServiceSpec:
    name: str
    url: str | None = None  # http:// or https://
    host: str | None = None
    port: int | None = None
    timeout: float = DEFAULT_TIMEOUT

    @property
    def kind(self) -> str:
        return "http" if self.url else "tcp"


def parse_service_list(text: str | None) -> list[ServiceSpec]:
    specs: list[ServiceSpec] = []
    for raw in (text or "").replace("\n", ",").split(","):
        item = raw.strip()
        if not item:
            continue
        name, sep, target = item.partition("=")
        name, target = name.strip(), target.strip()
        if not sep or not name or not target:
            raise ValueError(f"expected 'Name=URL' or 'Name=host:port', got {item!r}")
        if target.lower().startswith(("http://", "https://")):
            specs.append(ServiceSpec(name=name, url=target))
            continue
        host, colon, port_text = target.rpartition(":")
        if not colon or not host:
            raise ValueError(f"{name}: expected host:port or an http(s) URL, got {target!r}")
        try:
            port = int(port_text)
        except ValueError as exc:
            raise ValueError(f"{name}: port must be a number, got {port_text!r}") from exc
        if not 1 <= port <= 65535:
            raise ValueError(f"{name}: port out of range: {port}")
        specs.append(ServiceSpec(name=name, host=host.strip("[]"), port=port))
    return specs


def check_service(spec: ServiceSpec, checked_at: str) -> dict[str, str]:
    """Run one check and return a row for the service_checks table."""
    started = time.monotonic()
    try:
        if spec.url:
            request = urllib.request.Request(spec.url, method="HEAD")
            try:
                with urllib.request.urlopen(request, timeout=spec.timeout) as response:
                    code = response.status
            except urllib.error.HTTPError as exc:
                code = exc.code
            status = "up" if code < 500 else "down"
            detail = f"HTTP {code}"
        else:
            with socket.create_connection((spec.host, spec.port), timeout=spec.timeout):
                pass
            status = "up"
            detail = "TCP connect ok"
    except (OSError, ValueError) as exc:
        status = "down"
        detail = f"{type(exc).__name__}: {exc}"[:200]
    elapsed_ms = int((time.monotonic() - started) * 1000)
    return {
        "name": spec.name,
        "status": status,
        "detail": f"{detail} ({elapsed_ms} ms)",
        "checked_at": checked_at,
    }
