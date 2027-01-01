"""Service health checks for HTTP(S) URLs and TCP ports.

Services are listed in CC_SERVICES (or --services) as comma-separated entries:

    Plex=http://192.168.1.10:32400/web
    NAS-SMB=192.168.1.10:445

An HTTP(S) check is "up" when the service answers with a status below 500.
A 401 or 403 counts as up, because the service answered. A TCP check is "up"
when a connection opens. Checks only contact the addresses you list.
"""

from __future__ import annotations

import http.client
import socket
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit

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

    @property
    def target(self) -> str:
        if self.url:
            return self.url
        return f"[{self.host}]:{self.port}" if ":" in (self.host or "") else f"{self.host}:{self.port}"


def make_spec(name: str, target: str) -> ServiceSpec:
    """Validate one service. The target is an http(s) URL or host:port."""
    name, target = name.strip(), target.strip()
    if not name or len(name) > 60 or not name.isprintable():
        raise ValueError("Enter a service name of up to 60 characters")
    if name.lower().startswith("asset:"):
        raise ValueError("A service name cannot start with asset:")
    if not target or len(target) > 300 or not target.isprintable() or " " in target:
        raise ValueError(f"{name}: enter an http(s) URL or host:port")
    if target.lower().startswith(("http://", "https://")):
        parts = urlsplit(target)
        if not parts.hostname:
            raise ValueError(f"{name}: the URL has no host name")
        if parts.username or parts.password:
            raise ValueError(f"{name}: leave user names and passwords out of the URL")
        parts.port  # raises ValueError when out of range
        return ServiceSpec(name=name, url=target)
    host, colon, port_text = target.rpartition(":")
    if not colon or not host or "/" in host:
        raise ValueError(f"{name}: expected host:port or an http(s) URL, got {target!r}")
    if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
        raise ValueError(f"{name}: port must be 1 to 65535, got {port_text!r}")
    return ServiceSpec(name=name, host=host.strip("[]"), port=int(port_text))


def parse_service_list(text: str | None) -> list[ServiceSpec]:
    specs: list[ServiceSpec] = []
    for raw in (text or "").replace("\n", ",").split(","):
        item = raw.strip()
        if not item:
            continue
        name, sep, target = item.partition("=")
        if not sep or not name.strip() or not target.strip():
            raise ValueError(f"expected 'Name=URL' or 'Name=host:port', got {item!r}")
        specs.append(make_spec(name, target))
    return specs


def _http_status(spec: ServiceSpec, method: str) -> int:
    # Home services often use self-signed certificates. No secrets are sent, and the
    # question is only whether the service answers, so the certificate is not checked.
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    request = urllib.request.Request(spec.url, method=method)
    try:
        with urllib.request.urlopen(request, timeout=spec.timeout, context=context) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        exc.close()
        return exc.code


def check_service(spec: ServiceSpec, checked_at: str) -> dict[str, str]:
    """Run one check and return a row for the service_checks table."""
    started = time.monotonic()
    try:
        if spec.url:
            code = _http_status(spec, "HEAD")
            if code >= 500:  # some servers do not support HEAD
                code = _http_status(spec, "GET")
            status = "up" if code < 500 else "down"
            detail = f"HTTP {code}"
        else:
            with socket.create_connection((spec.host, spec.port), timeout=spec.timeout):
                pass
            status = "up"
            detail = "Port is open"
    except (OSError, ValueError, http.client.HTTPException) as exc:
        status = "down"
        reason = getattr(exc, "reason", None) or exc
        detail = (getattr(reason, "strerror", None) or str(reason) or type(exc).__name__)[:200]
    elapsed_ms = int((time.monotonic() - started) * 1000)
    return {
        "name": spec.name,
        "status": status,
        "detail": f"{detail} ({elapsed_ms} ms)",
        "checked_at": checked_at,
    }
