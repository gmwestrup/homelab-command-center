"""Web interface and JSON API for Homelab Command Center. Standard library only.

Without a password the server accepts only requests addressed to localhost, which
guards against DNS rebinding. With a password every route except /api/health
requires HTTP Basic authentication. Every write also checks that the Origin header,
when present, matches the Host header, which blocks cross-site form posts.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import html
import json
import re
import sys
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import __version__, identity, register
from .containers import ContainerError, parse_docker_ps, read_docker_ps
from .db import Database, utcnow
from .services import ServiceSpec, check_service

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_BODY = 2_000_000
NO_BODY_ROUTES = ("/api/services/run", "/api/containers/refresh")
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]", "::1")


@dataclass
class AppConfig:
    db: Database
    password: str | None = None
    username: str = "admin"
    services: list[ServiceSpec] = field(default_factory=list)
    docker_enabled: bool = False
    oui_table: dict[str, str] = field(default_factory=dict)


def _status_page(config: AppConfig) -> str:
    services = config.db.latest_service_checks()
    containers = config.db.list_containers()

    def rows(items, render, empty):
        return "".join(render(item) for item in items) or f"<tr><td colspan='5'>{html.escape(empty)}</td></tr>"

    service_rows = rows(
        services,
        lambda s: f"<tr><td>{html.escape(s['name'])}</td><td>{html.escape(s['status'])}</td>"
                  f"<td>{html.escape(s['detail'])}</td><td>{html.escape(s['checked_at'])}</td></tr>",
        "No service checks yet. Set CC_SERVICES and run the check command.",
    )
    container_rows = rows(
        containers,
        lambda c: f"<tr><td>{html.escape(c['name'])}</td><td>{html.escape(c['image'])}</td>"
                  f"<td>{html.escape(c['state'])}</td><td>{html.escape(c['status'])}</td>"
                  f"<td>{html.escape(c['ports'])}</td></tr>",
        "Container inventory is off. Set CC_DOCKER=1 to enable it." if not config.docker_enabled
        else "No containers recorded yet.",
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Status - Homelab Command Center</title><link rel="icon" type="image/svg+xml" href="/icon.svg"><link rel="stylesheet" href="/style.css"></head>
<body class="plain"><main>
<h1>Status</h1>
<p><a href="/">Back to the register</a></p>
<h2>Services</h2>
<table><thead><tr><th>Name</th><th>Status</th><th>Detail</th><th>Checked</th></tr></thead><tbody>{service_rows}</tbody></table>
<h2>Containers</h2>
<table><thead><tr><th>Name</th><th>Image</th><th>State</th><th>Status</th><th>Ports</th></tr></thead><tbody>{container_rows}</tbody></table>
</main></body></html>"""


def make_handler(config: AppConfig) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "HomelabCommandCenter"

        def log_message(self, format, *args):  # keep the console quiet; errors still print
            pass

        def send_data(self, data: Any, status: int = 200, mime: str = "application/json; charset=utf-8",
                      attachment: str | None = None) -> None:
            body = json.dumps(data).encode() if mime.startswith("application/json") else (
                data.encode() if isinstance(data, str) else data
            )
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'",
            )
            if attachment:
                self.send_header("Content-Disposition", f"attachment; filename={attachment}")
            self.end_headers()
            self.wfile.write(body)

        def _host_ok(self) -> bool:
            if config.password:
                return True
            host = (self.headers.get("Host") or "").lower()
            return any(host == f"{name}:{self.server.server_port}" or host == name for name in LOOPBACK_HOSTS)

        def _authorized(self) -> bool:
            if not config.password:
                return True
            header = self.headers.get("Authorization") or ""
            if not header.startswith("Basic "):
                return False
            try:
                user, _, password = base64.b64decode(header[6:]).decode("utf-8").partition(":")
            except (binascii.Error, UnicodeDecodeError):
                return False
            return (hmac.compare_digest(user, config.username)
                    and hmac.compare_digest(password, config.password))

        def _gate(self, method: str) -> bool:
            """Return True when the request may continue. Otherwise it has already been answered."""
            path = urlsplit(self.path).path
            if not self._host_ok():
                self.send_data({"error": "Localhost access only, unless a password is set"}, 403)
                return False
            if path == "/api/health" and method == "GET":
                return True
            if not self._authorized():
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="Homelab Command Center"')
                self.send_header("Content-Length", "0")
                self.end_headers()
                return False
            if method != "GET":
                origin = self.headers.get("Origin")
                if origin and urlsplit(origin).netloc.lower() != (self.headers.get("Host") or "").lower():
                    self.send_data({"error": "Origin not allowed"}, 403)
                    return False
            return True

        def do_GET(self):
            if not self._gate("GET"):
                return
            path = urlsplit(self.path).path
            try:
                if path == "/api/health":
                    return self.send_data({"status": "ok", "version": __version__})
                if path == "/api/assets":
                    return self.send_data(register.all_assets(config.db))
                if path == "/api/discovery":
                    return self.send_data(identity.observed_devices(config.db, config.oui_table))
                history = re.fullmatch(r"/api/discovery/([0-9]{1,18})/history", path)
                if history:
                    return self.send_data(identity.observation_history(config.db, int(history[1])))
                if path == "/api/export":
                    return self.send_data(register.export_csv(config.db).encode(),
                                          mime="text/csv; charset=utf-8", attachment="assets.csv")
                if path == "/api/services":
                    return self.send_data(config.db.latest_service_checks())
                if path == "/api/containers":
                    return self.send_data(config.db.list_containers())
                if path == "/status":
                    return self.send_data(_status_page(config), mime="text/html; charset=utf-8")
                static_files = {
                    "/": ("index.html", "text/html"),
                    "/style.css": ("style.css", "text/css"),
                    "/ui.js": ("ui.js", "text/javascript"),
                    "/icon.svg": ("icon.svg", "image/svg+xml"),
                }
                if path in static_files:
                    name, mime = static_files[path]
                    data = (STATIC_DIR / name).read_bytes().replace(b"__VERSION__", __version__.encode())
                    return self.send_data(data, mime=f"{mime}; charset=utf-8")
                self.send_data({"error": "Not found"}, 404)
            except KeyError as exc:
                self.send_data({"error": str(exc.args[0]) if exc.args else "Not found"}, 404)
            except Exception:  # never leak internals to the browser
                print("error handling GET", path, file=sys.stderr)
                self.send_data({"error": "Internal error"}, 500)

        def do_POST(self):
            self._mutate(update=False)

        def do_PUT(self):
            self._mutate(update=True)

        def _mutate(self, update: bool) -> None:
            if not self._gate("PUT" if update else "POST"):
                return
            path = urlsplit(self.path).path
            try:
                if not update and path == "/api/services/run":
                    results = []
                    for spec in config.services:
                        row = check_service(spec, utcnow())
                        config.db.record_service_check(row["name"], row["status"], row["detail"], row["checked_at"])
                        results.append(row)
                    return self.send_data(results)
                if not update and path == "/api/containers/refresh":
                    if not config.docker_enabled:
                        return self.send_data({"error": "Container inventory is off; set CC_DOCKER=1"}, 403)
                    config.db.replace_containers(parse_docker_ps(read_docker_ps()), utcnow())
                    return self.send_data(config.db.list_containers())

                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > MAX_BODY:
                    raise ValueError("Invalid request size")
                raw = self.rfile.read(length).decode("utf-8")
                content_type = self.headers.get_content_type()

                if not update and path == "/api/import" and content_type == "text/csv":
                    return self.send_data(register.import_csv(config.db, raw))
                if content_type != "application/json":
                    raise ValueError("JSON required")
                record = json.loads(raw)
                if not isinstance(record, dict):
                    raise ValueError("JSON object required")
                if not update and path == "/api/assets":
                    return self.send_data(register.put(config.db, record), 201)
                if update and path.startswith("/api/assets/"):
                    return self.send_data(register.put(config.db, record, path.rsplit("/", 1)[-1]))
                if not update and path == "/api/discovery/import":
                    return self.send_data(identity.import_observations(config.db, record))
                identify = re.fullmatch(r"/api/discovery/([0-9]{1,18})/identify", path)
                if not update and identify:
                    return self.send_data(identity.identify(config.db, int(identify[1]), record))
                self.send_data({"error": "Not found"}, 404)
            except identity.LinkConflict as exc:
                self.send_data({"error": str(exc)}, 409)
            except KeyError as exc:
                self.send_data({"error": str(exc.args[0]) if exc.args else "Not found"}, 404)
            except ContainerError as exc:
                self.send_data({"error": str(exc)}, 503)
            except Exception as exc:
                if type(exc).__name__ == "IntegrityError":
                    return self.send_data({"error": "Asset ID already exists"}, 409)
                if isinstance(exc, (ValueError, TypeError, UnicodeError)):
                    return self.send_data({"error": str(exc)}, 400)
                print("error handling", path, file=sys.stderr)
                self.send_data({"error": "Internal error"}, 500)

    return Handler


class Server(ThreadingHTTPServer):
    # On Windows, address reuse would let two programs share one port without an error.
    allow_reuse_address = sys.platform != "win32"


def create_server(config: AppConfig, host: str, port: int) -> ThreadingHTTPServer:
    return Server((host, port), make_handler(config))
