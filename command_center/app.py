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
import json
import re
import secrets
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import __version__, apps, certificates, drives, home, identity, network, qr, register, slides, summary, trends
from .alerts import is_late, update_container_alerts
from .backup import backup_bytes, restore
from .collector import collector_is_running, run_checks
from .containers import ContainerError, describe, parse_docker_ps, read_docker_ps
from .db import Database, utcnow
from .health import clean_report
from .services import make_spec

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_BODY = 2_000_000
MAX_BACKUP = 1_000_000_000
MAX_REPORT = 512_000
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]", "::1")


@dataclass
class AppConfig:
    db: Database
    password: str | None = None
    username: str = "admin"
    docker_enabled: bool = False
    agent_token: str = ""
    oui_table: dict[str, str] = field(default_factory=dict)


def status_data(config: AppConfig) -> dict[str, Any]:
    meta = config.db.all_meta()
    day_ago = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
    containers = config.db.list_containers()
    hosts = [host | {"late": is_late(host)} for host in config.db.list_hosts()]
    local = next((h for h in hosts if h["source"] == "local"), {})
    shown = [describe(row) | {"host": local.get("name", ""), "address": ""} for row in containers]
    for host in hosts:
        # A machine that stopped reporting may look fine in its last report, so leave it out.
        for row in [] if host["late"] else host.get("containers") or []:
            entry = describe(row) | {"host": host["name"], "address": host.get("address", "")}
            entry["published"] = [p for p in entry["published"] if not str(p["host"]).startswith("127.")]
            shown.append(entry)
        host.pop("containers", None)
    return {
        "version": __version__,
        "services": config.db.service_overview(day_ago),
        "devices": config.db.device_overview(day_ago),
        "containers": shown,
        "local_address": local.get("address", ""),
        "containers_at": containers[0]["observed_at"] if containers else "",
        "containers_on": meta.get("collector_docker") == "1" or config.docker_enabled,
        "containers_error": meta.get("containers_error", ""),
        "collector_running": collector_is_running(meta),
        "collector_at": meta.get("collector_at", ""),
        "hosts": hosts,
        "certificates": certificates.listed(meta),
        "disk_limit": float(meta.get("disk_limit", 95)),
        "backup": json.loads(meta.get("backup") or "null"),
        "alerts_on": meta.get("alerts_on") == "1",
        "alert_test_result": meta.get("alert_test_result", ""),
    }


def same_text(given: str, expected: str) -> bool:
    """Compare secrets without revealing how much matched."""
    return hmac.compare_digest(given.encode(), expected.encode())


def make_handler(config: AppConfig) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "HomelabCommandCenter"
        timeout = 30  # seconds to wait for a client that stops sending
        body_read = False

        def _read_body(self, length: int) -> bytes:
            self.body_read = True
            return self.rfile.read(length)

        def send_response(self, code, message=None):
            """Read whatever the client is still sending before answering.

            Closing a connection with unread data makes Windows (and sometimes Linux) drop
            it, and the client then sees a network error instead of the reason for a refusal.
            """
            headers = getattr(self, "headers", None)
            length = (headers.get("Content-Length") or "") if headers else ""
            if not self.body_read and length.isdigit():
                self.body_read = True
                left = min(int(length), MAX_BODY)
                try:
                    while left > 0 and (chunk := self.rfile.read(min(left, 65_536))):
                        left -= len(chunk)
                except OSError:
                    self.close_connection = True
            super().send_response(code, message)

        def log_message(self, format, *args):  # keep the console quiet; errors still print
            pass

        def send_data(self, data: Any, status: int = 200, mime: str = "application/json; charset=utf-8",
                      attachment: str | None = None, picture: bool = False) -> None:
            body = json.dumps(data).encode() if mime.startswith("application/json") else (
                data.encode() if isinstance(data, str) else data
            )
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            # The address of a picture changes with the picture, so it can be kept.
            self.send_header("Cache-Control", "private, max-age=2592000, immutable" if picture else "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                # A drawing can contain scripts. Opened by itself, it must not be able to run them.
                "default-src 'none'; style-src 'unsafe-inline'; sandbox" if picture else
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
            return same_text(user, config.username) and same_text(password, config.password)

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
                    return self.send_data({
                        "observations": identity.observation_history(config.db, int(history[1])),
                        "links": identity.link_history(config.db, int(history[1])),
                    })
                if path == "/api/export":
                    return self.send_data(register.export_csv(config.db).encode(),
                                          mime="text/csv; charset=utf-8", attachment="assets.csv")
                if path == "/api/services":
                    return self.send_data(config.db.list_services())
                if path == "/api/containers":
                    return self.send_data(config.db.list_containers())
                if path == "/api/watched":
                    return self.send_data([a["id"] for a in config.db.watched_assets()])
                if path == "/api/home":
                    return self.send_data(home.overview(config.db, config.oui_table))
                if path == "/api/apps/icon":
                    mime, data = config.db.icon(parse_qs(urlsplit(self.path).query).get("name", [""])[0])
                    return self.send_data(data, mime=mime, picture=True)
                if path.startswith("/api/slides/"):
                    mime, data = slides.photo(config.db, path[len("/api/slides/"):])
                    return self.send_data(data, mime=mime, picture=True)
                if path == "/api/trends":
                    span = parse_qs(urlsplit(self.path).query).get("range", ["week"])[0]
                    return self.send_data(trends.series(config.db, span) | {"disks": trends.forecasts(config.db),
                                                                            "week": summary.week(config.db),
                                                                            "summary_day": config.db.all_meta().get("summary_day", "")})
                if path.startswith("/api/qr/"):
                    # Only for the address of an asset on this server, so it cannot be used to make codes for anything else.
                    asset_id = unquote(path[len("/api/qr/"):])
                    base = parse_qs(urlsplit(self.path).query).get("base", [""])[0]
                    if not re.fullmatch(r"https?://[A-Za-z0-9.:\[\]-]{1,100}", base):
                        raise KeyError("The address of this page was not understood")
                    if asset_id not in {a["id"] for a in register.all_assets(config.db)}:
                        raise KeyError("There is no such asset")
                    return self.send_data(qr.svg(f"{base}/inventory?asset={quote(asset_id)}"), mime="image/svg+xml", picture=True)
                if path == "/api/drives":
                    return self.send_data(drives.overview(config.db))
                if path == "/api/calendar":
                    return self.send_data(json.loads(config.db.all_meta().get("calendar") or "null"))
                if path == "/api/history":
                    name = parse_qs(urlsplit(self.path).query).get("name", [""])[0]
                    return self.send_data(home.history(config.db, name))
                if path == "/api/network":
                    return self.send_data(network.overview(config.db, config.oui_table))
                if path == "/api/backup":
                    return self.send_data(backup_bytes(Path(config.db.path)), mime="application/vnd.sqlite3",
                                          attachment=f"command-center-{datetime.now().date().isoformat()}.db")
                if path == "/api/media":
                    meta = config.db.all_meta()
                    return self.send_data({"data": json.loads(meta.get("media") or "null"),
                                           "collector_running": collector_is_running(meta)})
                if path == "/api/status":
                    return self.send_data(status_data(config))
                static_files = {
                    "/": ("home.html", "text/html"),
                    "/home.js": ("home.js", "text/javascript"),
                    "/history.js": ("history.js", "text/javascript"),
                    "/trends": ("trends.html", "text/html"),
                    "/trends.js": ("trends.js", "text/javascript"),
                    "/labels": ("labels.html", "text/html"),
                    "/labels.js": ("labels.js", "text/javascript"),
                    "/drives": ("drives.html", "text/html"),
                    "/drives.js": ("drives.js", "text/javascript"),
                    "/busy.js": ("busy.js", "text/javascript"),
                    "/calendar": ("calendar.html", "text/html"),
                    "/calendar.js": ("calendar.js", "text/javascript"),
                    "/inventory": ("index.html", "text/html"),
                    "/style.css": ("style.css", "text/css"),
                    "/help": ("help.html", "text/html"),
                    "/network": ("network.html", "text/html"),
                    "/network.js": ("network.js", "text/javascript"),
                    "/downloads": ("downloads.html", "text/html"),
                    "/downloads.js": ("downloads.js", "text/javascript"),
                    "/status": ("status.html", "text/html"),
                    "/status.js": ("status.js", "text/javascript"),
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
            except ValueError as exc:
                self.send_data({"error": str(exc)}, 400)
            except Exception:  # never leak internals to the browser
                print("error handling GET", path, file=sys.stderr)
                self.send_data({"error": "Internal error"}, 500)

        def do_POST(self):
            self._mutate(update=False)

        def do_PUT(self):
            self._mutate(update=True)

        def do_DELETE(self):
            if not self._gate("DELETE"):
                return
            path = urlsplit(self.path).path
            try:
                if path.startswith("/api/assets/"):
                    return self.send_data(identity.delete_asset(config.db, unquote(path.rsplit("/", 1)[-1])))
                if path.startswith("/api/hosts/"):
                    config.db.forget_host(unquote(path[len("/api/hosts/"):]))
                    return self.send_data({"removed": True})
                if path.startswith("/api/services/"):
                    config.db.remove_service(unquote(path[len("/api/services/"):]))
                    return self.send_data({"removed": True})
                self.send_data({"error": "Not found"}, 404)
            except KeyError as exc:
                self.send_data({"error": str(exc.args[0]) if exc.args else "Not found"}, 404)
            except ValueError as exc:
                self.send_data({"error": str(exc)}, 409)
            except Exception:
                print("error handling DELETE", path, file=sys.stderr)
                self.send_data({"error": "Internal error"}, 500)

        def _agent_report(self) -> None:
            """A health report from another machine. The agent token allows this and nothing else."""
            if not config.agent_token:
                return self.send_data({"error": "CC_AGENT_TOKEN is not set"}, 403)
            header = self.headers.get("Authorization") or ""
            if not same_text(header, f"Bearer {config.agent_token}"):
                return self.send_data({"error": "Wrong token"}, 401)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_REPORT:
                    raise ValueError("Invalid request size")
                report = clean_report(json.loads(self._read_body(length).decode("utf-8")))
                before = next((h.get("containers") or [] for h in config.db.list_hosts()
                               if h["name"] == report["name"]), [])
                config.db.save_host(report, "agent", utcnow())
                update_container_alerts(config.db, before, report["containers"] or [], report["name"])
            except (ValueError, UnicodeError, RecursionError) as exc:
                return self.send_data({"error": str(exc)[:200]}, 400)
            self.send_data({"saved": True})

        def _restore(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= MAX_BACKUP or self.headers.get_content_type() != "application/vnd.sqlite3":
                raise ValueError("Choose a backup file of Command Center, of up to 1 GB")
            # Next to the database, because that is where there is room for it.
            upload = Path(config.db.path).parent / f"upload-{secrets.token_hex(8)}.part"
            self.body_read = True
            try:
                with open(upload, "xb") as file:
                    left = length
                    while left:
                        part = self.rfile.read(min(left, 1_000_000))
                        if not part:
                            raise ValueError("The upload was cut off")
                        file.write(part)
                        left -= len(part)
                self.send_data(restore(config.db, upload, utcnow()))
            finally:
                upload.unlink(missing_ok=True)

        def _mutate(self, update: bool) -> None:
            if not update and urlsplit(self.path).path == "/api/agent/report":
                return self._agent_report()
            if not self._gate("PUT" if update else "POST"):
                return
            path = urlsplit(self.path).path
            try:
                if not update and path == "/api/services/run":
                    # The collector sees the network the way the services do, so it does the
                    # checking whenever it is running. In Docker the page itself cannot.
                    if collector_is_running(config.db.all_meta()):
                        config.db.set_meta("request_check", "1")
                        return self.send_data({"queued": True}, 202)
                    return self.send_data({"queued": False, "checked": len(run_checks(config.db))})
                if not update and path == "/api/media/refresh":
                    config.db.set_meta("request_media", "1")
                    return self.send_data({"queued": True}, 202)
                if not update and path == "/api/home/refresh":
                    config.db.set_meta("request_home", "1")
                    return self.send_data({"queued": True}, 202)
                if not update and path == "/api/alerts/test":
                    if not collector_is_running(config.db.all_meta()):
                        raise ValueError("The collector is not running, so no alerts can be sent")
                    config.db.set_meta("alert_test_result", "")
                    config.db.set_meta("request_alert_test", "1")
                    return self.send_data({"queued": True}, 202)
                if not update and path == "/api/discovery/link-matching":
                    return self.send_data(identity.link_matching(config.db))
                unlink = re.fullmatch(r"/api/discovery/([0-9]{1,18})/unlink", path)
                if not update and unlink:
                    return self.send_data(identity.unlink(config.db, int(unlink[1])))
                if not update and path == "/api/containers/refresh":
                    if not config.docker_enabled:
                        return self.send_data({"error": "Container inventory is off; set CC_DOCKER=1"}, 403)
                    config.db.replace_containers(parse_docker_ps(read_docker_ps()), utcnow())
                    return self.send_data(config.db.list_containers())

                if not update and path == "/api/restore":
                    return self._restore()
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > MAX_BODY:
                    raise ValueError("Invalid request size")
                raw = self._read_body(length).decode("utf-8")
                content_type = self.headers.get_content_type()

                if not update and path == "/api/import" and content_type == "text/csv":
                    return self.send_data(register.import_csv(config.db, raw))
                if content_type != "application/json":
                    raise ValueError("JSON required")
                record = json.loads(raw)
                if not isinstance(record, dict):
                    raise ValueError("JSON object required")
                if not update and path == "/api/home/apps":
                    return self.send_data({"saved": apps.save_layout(config.db, record.get("apps"))})
                if not update and path == "/api/apps/icon":
                    if record.get("remove") is True:
                        config.db.drop_icon(str(record.get("name") or ""))
                        config.db.set_meta("request_icons", "1")
                        return self.send_data({"icon": ""})
                    return self.send_data({"icon": apps.save_own_icon(config.db, record.get("name"), record.get("data"))})
                if not update and path == "/api/alerts/hide":
                    key, days = record.get("key"), record.get("days")
                    if not isinstance(key, str) or isinstance(days, bool) or days not in (0, 1, 7, 30):
                        raise ValueError("Choose a problem, and 0, 1, 7 or 30 days")
                    until = datetime.now(timezone.utc) + timedelta(days=days)
                    config.db.hide_alert(key, until.isoformat(timespec="seconds") if days else "")
                    return self.send_data({"hidden": bool(days)})
                if not update and path == "/api/network/use-address":
                    ids = record.get("ids")
                    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids) or len(ids) > 5000:
                        raise ValueError("ids must be a list of asset IDs")
                    return self.send_data({"changed": network.use_current_address(config.db, ids)})
                if not update and path == "/api/watched":
                    ids = record.get("ids")
                    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids) or len(ids) > 5000:
                        raise ValueError("ids must be a list of asset IDs")
                    changed = config.db.set_watched(ids, record.get("watch") is True)
                    if changed and record.get("watch") is True:
                        config.db.set_meta("request_check", "1")
                    return self.send_data({"changed": changed})
                if not update and path == "/api/services":
                    spec = make_spec(str(record.get("name") or ""), str(record.get("target") or ""))
                    config.db.add_service(spec.name, spec.target)
                    return self.send_data({"name": spec.name, "target": spec.target}, 201)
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
