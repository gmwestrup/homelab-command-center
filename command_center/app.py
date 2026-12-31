"""Flask web app and JSON API.

Read-only, except for user-confirmed inventory facts and on-demand checks that
you start yourself. If a password is set, every page and API call except
/api/health requires HTTP Basic authentication.
"""

from __future__ import annotations

import hmac
import os
from datetime import datetime, timezone
from typing import Any

from flask import Flask, Response, abort, jsonify, render_template_string, request

from . import __version__
from .containers import ContainerError, parse_docker_ps, read_docker_ps
from .db import Database, utcnow
from .services import ServiceSpec, check_service

EDITABLE_ATTRIBUTES = {"friendly_name", "room", "owner", "category", "tags"}
MAX_VALUE_LENGTH = 200
DEFAULT_ONLINE_WINDOW = 600  # seconds since last seen

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Homelab Command Center</title>
<style>
 body { font-family: system-ui, sans-serif; margin: 2rem; background: #f7f7f8; color: #1c1c1e; }
 h1 { margin-bottom: .25rem; }
 h2 { margin-top: 2rem; }
 .sub { color: #666; margin-top: 0; }
 table { border-collapse: collapse; width: 100%; background: #fff; }
 th, td { text-align: left; padding: .5rem .6rem; border-bottom: 1px solid #e3e3e6; vertical-align: top; font-size: .92rem; }
 th { background: #efeff2; }
 .online, .up { color: #15803d; font-weight: 600; }
 .offline, .down { color: #b45309; font-weight: 600; }
 .conf { color: #6b7280; font-size: .8rem; }
</style>
</head>
<body>
<h1>Homelab Command Center</h1>
<p class="sub">Version {{ version }}. Each inventory fact is labeled discovered, inferred, or confirmed.</p>

<h2>Services ({{ services|length }})</h2>
<table>
<thead><tr><th>Name</th><th>Status</th><th>Detail</th><th>Checked</th></tr></thead>
<tbody>
{% for s in services %}
<tr><td>{{ s.name }}</td><td class="{{ s.status }}">{{ s.status }}</td><td>{{ s.detail }}</td><td>{{ s.checked_at }}</td></tr>
{% else %}
<tr><td colspan="4">No service checks yet. Set CC_SERVICES and run <code>command-center check</code>.</td></tr>
{% endfor %}
</tbody>
</table>

<h2>Containers ({{ containers|length }})</h2>
<table>
<thead><tr><th>Name</th><th>Image</th><th>State</th><th>Status</th><th>Ports</th></tr></thead>
<tbody>
{% for c in containers %}
<tr><td>{{ c.name }}</td><td>{{ c.image }}</td><td>{{ c.state }}</td><td>{{ c.status }}</td><td>{{ c.ports }}</td></tr>
{% else %}
<tr><td colspan="5">{% if docker_enabled %}No containers recorded yet.{% else %}Container inventory is off. Set CC_DOCKER=1 to enable it.{% endif %}</td></tr>
{% endfor %}
</tbody>
</table>

<h2>Inventory ({{ total }})</h2>
<table>
<thead><tr><th>Asset ID</th><th>Name</th><th>Status</th><th>IP addresses</th><th>MAC addresses</th><th>Manufacturer</th><th>Last seen</th></tr></thead>
<tbody>
{% for a in assets %}
<tr>
 <td><code>{{ a.id }}</code></td>
 <td>{% if a.attributes.friendly_name %}{{ a.attributes.friendly_name.value }}{% elif a.attributes.hostname %}{{ a.attributes.hostname.value }} <span class="conf">(discovered)</span>{% else %}<span class="conf">unnamed</span>{% endif %}</td>
 <td class="{{ a.status }}">{{ a.status }}</td>
 <td>{% for x in a.addresses if x.kind == 'ip' %}{{ x.value }}<br>{% endfor %}</td>
 <td>{% for x in a.addresses if x.kind == 'mac' %}{{ x.value }}<br>{% endfor %}</td>
 <td>{% if a.attributes.manufacturer %}{{ a.attributes.manufacturer.value }} <span class="conf">({{ a.attributes.manufacturer.confidence }})</span>{% else %}<span class="conf">unknown</span>{% endif %}</td>
 <td>{{ a.last_seen }}</td>
</tr>
{% else %}
<tr><td colspan="7">No assets yet. Run a scan or load the demo data.</td></tr>
{% endfor %}
</tbody>
</table>
</body>
</html>
"""


def derive_status(last_seen: str, window: int) -> str:
    last = datetime.fromisoformat(last_seen)
    age = (datetime.now(timezone.utc) - last).total_seconds()
    return "online" if age <= window else "offline"


def serialize(asset: dict[str, Any], window: int) -> dict[str, Any]:
    return {
        "id": asset["id"],
        "first_seen": asset["first_seen"],
        "last_seen": asset["last_seen"],
        "status": derive_status(asset["last_seen"], window),
        "addresses": asset["addresses"],
        "attributes": asset["attributes"],
    }


def create_app(
    db_path: str | None = None,
    database: Database | None = None,
    online_window: int = DEFAULT_ONLINE_WINDOW,
    services: list[ServiceSpec] | None = None,
    docker_enabled: bool = False,
    password: str | None = None,
    username: str = "admin",
) -> Flask:
    app = Flask(__name__)
    db = database or Database(db_path or os.environ.get("CC_DB", "data/command-center.db"))
    service_list = list(services or [])
    expected_password = password

    if expected_password:
        @app.before_request
        def require_login():
            if request.path == "/api/health":
                return None
            auth = request.authorization
            ok = (
                auth is not None
                and hmac.compare_digest(auth.username or "", username)
                and hmac.compare_digest(auth.password or "", expected_password)
            )
            if not ok:
                return Response(
                    "Login required", 401,
                    {"WWW-Authenticate": 'Basic realm="Homelab Command Center"'},
                )
            return None

    @app.get("/")
    def index():
        assets = [serialize(db.get_asset(i), online_window) for i in db.list_asset_ids()]
        return render_template_string(
            PAGE,
            version=__version__,
            assets=assets,
            total=len(assets),
            services=db.latest_service_checks(),
            containers=db.list_containers(),
            docker_enabled=docker_enabled,
        )

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": __version__}

    @app.get("/api/assets")
    def list_assets():
        return jsonify([serialize(db.get_asset(i), online_window) for i in db.list_asset_ids()])

    @app.get("/api/assets/<asset_id>")
    def get_asset(asset_id: str):
        asset = db.get_asset(asset_id)
        if asset is None:
            abort(404)
        return jsonify(serialize(asset, online_window))

    @app.post("/api/assets/<asset_id>/attributes")
    def confirm_attribute(asset_id: str):
        if db.get_asset(asset_id) is None:
            abort(404)
        body = request.get_json(silent=True) or {}
        name = str(body.get("name", "")).strip()
        value = str(body.get("value", "")).strip()
        if name not in EDITABLE_ATTRIBUTES:
            return jsonify(error=f"unknown attribute {name!r}"), 400
        if not value or len(value) > MAX_VALUE_LENGTH:
            return jsonify(error=f"value must be 1 to {MAX_VALUE_LENGTH} characters"), 400
        db.set_attribute(asset_id, name, value, "confirmed", "user", utcnow())
        return jsonify(serialize(db.get_asset(asset_id), online_window))

    @app.get("/api/services")
    def list_services():
        return jsonify(db.latest_service_checks())

    @app.post("/api/services/run")
    def run_services():
        results = []
        for spec in service_list:
            row = check_service(spec, utcnow())
            db.record_service_check(row["name"], row["status"], row["detail"], row["checked_at"])
            results.append(row)
        return jsonify(results)

    @app.get("/api/containers")
    def list_containers():
        return jsonify(db.list_containers())

    @app.post("/api/containers/refresh")
    def refresh_containers():
        if not docker_enabled:
            return jsonify(error="container inventory is off; set CC_DOCKER=1"), 403
        try:
            rows = parse_docker_ps(read_docker_ps())
        except ContainerError as exc:
            return jsonify(error=str(exc)), 503
        db.replace_containers(rows, utcnow())
        return jsonify(db.list_containers())

    return app
