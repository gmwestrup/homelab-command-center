"""Smoke tests for Homelab Command Center. Plain asserts, no third-party packages.

Run with: python tests/test_smoke.py
"""

import base64
import http.client
import json
import sqlite3
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from command_center import __version__, identity, register  # noqa: E402
from command_center.app import AppConfig, create_server  # noqa: E402
from command_center.containers import parse_docker_ps  # noqa: E402
from command_center.db import ASSETS_SQL, FIELDS, OBSERVATION_MIGRATION, Database  # noqa: E402
from command_center.discovery import (  # noqa: E402
    filter_scope,
    parse_ip_neigh,
    parse_networks,
    parse_proc_arp,
    parse_windows_arp,
)
from command_center.services import ServiceSpec, check_service, parse_service_list  # noqa: E402

NOW = "2026-01-01T00:00:00+00:00"
TMP = tempfile.mkdtemp(prefix="hcc-test-")
_counter = [0]


def fresh_db() -> Database:
    _counter[0] += 1
    return Database(Path(TMP) / f"test-{_counter[0]}.db")


# Register ---------------------------------------------------------------------

def test_register_persists_and_updates_with_stable_ids():
    db = fresh_db()
    asset = register.put(db, {"name": "NAS", "category": "NAS / Server", "status": "Active", "tags": "media"})
    reopened = Database(db.path)
    assert [a["id"] for a in register.all_assets(reopened)] == [asset["id"]]
    changed = register.put(reopened, asset | {"name": "Media NAS"}, asset["id"])
    assert changed["id"] == asset["id"]
    assert register.all_assets(reopened)[0]["name"] == "Media NAS"


def test_register_rejects_bad_values():
    for bad in ({"name": ""}, {"name": "x", "category": "Nope"}, {"name": "x", "warranty_end": "not-a-date"}):
        try:
            register.normalize(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted bad value: {bad}")


def test_csv_round_trip_skips_duplicates_and_reports_row_errors():
    source = fresh_db()
    register.put(source, {"name": "Switch", "serial": "SN-123", "purchase_date": "2026-01-01", "tags": "rack"})
    target = fresh_db()
    exported = register.export_csv(source)
    first = register.import_csv(target, exported)
    assert first["added"] == 1
    assert register.all_assets(target) == register.all_assets(source)
    again = register.import_csv(target, exported)
    assert again["skipped"] == 1 and again["added"] == 0
    result = register.import_csv(fresh_db(), "name,category,warranty_end\nBad,Nope,\nInvalid,IoT,not-a-date\nGood,IoT,2027-01-01\n")
    assert result["added"] == 1 and len(result["errors"]) == 2


def test_demo_is_labeled_and_idempotent():
    db = fresh_db()
    register.seed_demo(db)
    register.seed_demo(db)
    assets = register.all_assets(db)
    assert len(assets) == len(register.DEMO_ASSETS)
    assert all(a["source"] == "DEMO" for a in assets)


# Observation review -------------------------------------------------------------

def test_observations_never_match_on_ip_and_history_is_kept():
    db = fresh_db()
    identity.import_observations(db, {"network": "Office LAN", "source": "Router",
                                      "csv": "mac,ip,hostname\n02-00-00-00-00-01,192.0.2.1,example-nas\n"})
    device = identity.observed_devices(db)[0]
    asset = register.put(db, {"name": "Confirmed NAS", "ip": "192.0.2.50", "category": "NAS / Server"})
    identity.identify(db, device["id"], {"asset_id": asset["id"]})
    identity.import_observations(db, {"network": "office lan", "source": "DHCP",
                                      "csv": "mac,ip\n0200.0000.0001,2001:0db8::1\n020000000002,192.0.2.1\n"})
    identity.import_observations(db, {"network": "guest", "source": "ARP scan",
                                      "csv": "mac,ip\n02:00:00:00:00:01,192.0.2.1\n"})
    devices = identity.observed_devices(db)
    assert len(devices) == 3
    assert [d["id"] for d in devices if d["asset_id"]] == [device["id"]]
    history = identity.observation_history(db, device["id"])
    assert [(h["ip"], h["source"]) for h in history] == [("2001:db8::1", "DHCP"), ("192.0.2.1", "Router")]
    assert register.all_assets(db) == [asset]


def test_scan_never_creates_assets_on_its_own():
    db = fresh_db()
    identity.import_observations(db, {"network": "lan", "source": "ARP scan", "csv": "mac,ip\n020000000001,192.0.2.1\n"})
    assert register.all_assets(db) == []
    assert len(identity.observed_devices(db)) == 1


def test_bad_observation_rows_are_counted_not_stored():
    db = fresh_db()
    result = identity.import_observations(db, {
        "network": "lan", "source": "Router",
        "csv": "mac,ip,hostname\n02:00:00:00:00:01,192.0.2.1,example-nas\n"
               "020000000001,192.0.2.1,example-nas\n"
               "ff:ff:ff:ff:ff:ff,192.0.2.1,\n020000000002,wrong,\n020000000003,192.0.2.1\n",
    })
    assert (result["added"], result["skipped"], result["rejected"]) == (1, 1, 3)
    assert len(identity.observed_devices(db)) == 1


def test_simultaneous_review_creates_one_asset():
    db = fresh_db()
    identity.import_observations(db, {"network": "lan", "source": "Router", "csv": "mac,ip\n020000000001,192.0.2.1\n"})
    device = identity.observed_devices(db)[0]

    def confirm(name):
        try:
            return identity.identify(db, device["id"], {"new_asset": {"name": name, "category": "IoT"}})["asset_id"]
        except identity.LinkConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(confirm, ("Example sensor", "Example switch")))
    assert sum(r is not None for r in results) == 1
    assert len(register.all_assets(db)) == 1


# Compatibility with TechInventory databases -------------------------------------------

def test_opens_an_existing_techinventory_database_unchanged():
    path = Path(TMP) / "techinventory.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute(ASSETS_SQL)
        for statement in OBSERVATION_MIGRATION:
            conn.execute(statement)
        conn.execute("PRAGMA user_version = 1")
        conn.execute("INSERT INTO assets VALUES (" + ",".join("?" for _ in FIELDS) + ")",
                     ["starter-1", "Existing asset"] + [""] * (len(FIELDS) - 2))
    db = Database(path)
    assert [a["id"] for a in register.all_assets(db)] == ["starter-1"]
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1


# Discovery parsers ----------------------------------------------------------------

def test_arp_parsers_and_scope():
    neigh = ("192.0.2.10 dev eth0 lladdr 02:00:00:00:00:10 REACHABLE\n"
             "192.0.2.11 dev eth0 lladdr 02:00:00:00:00:11 FAILED\n"
             "198.51.100.5 dev eth0 lladdr 02:00:00:00:00:12 STALE\n")
    assert [o.ip for o in parse_ip_neigh(neigh)] == ["192.0.2.10", "198.51.100.5"]
    kept = filter_scope(parse_ip_neigh(neigh), parse_networks("192.0.2.0/24"))
    assert [o.ip for o in kept] == ["192.0.2.10"]
    windows = ("Interface: 192.0.2.5 --- 0x8\n"
               "  Internet Address      Physical Address      Type\n"
               "  192.0.2.10            02-00-00-00-00-10     dynamic\n"
               "  224.0.0.22            01-00-5e-00-00-16     static\n")
    assert [(o.ip, o.mac) for o in parse_windows_arp(windows)] == [("192.0.2.10", "02:00:00:00:00:10"),
                                                                   ("224.0.0.22", "01:00:5e:00:00:16")]
    proc = ("IP address HW type Flags HW address Mask Device\n"
            "192.0.2.10 0x1 0x2 02:00:00:00:00:10 * eth0\n"
            "192.0.2.12 0x1 0x0 00:00:00:00:00:00 * eth0\n")
    assert [o.ip for o in parse_proc_arp(proc)] == ["192.0.2.10"]
    for bad in ("10.0.0.0/8", "2001:db8::/64"):
        try:
            parse_networks(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted out-of-policy scope {bad}")


# Services and containers ---------------------------------------------------------------

def test_service_list_parsing():
    specs = parse_service_list("Plex=http://192.0.2.10:32400/web, NAS=192.0.2.10:445")
    assert specs[0] == ServiceSpec(name="Plex", url="http://192.0.2.10:32400/web")
    assert specs[1] == ServiceSpec(name="NAS", host="192.0.2.10", port=445)
    for bad in ("no-equals", "Name=", "Name=hostonly", "Name=h:70000"):
        try:
            parse_service_list(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted bad service entry {bad}")


def test_tcp_check_up_and_down():
    import socket

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    try:
        port = listener.getsockname()[1]
        assert check_service(ServiceSpec(name="up", host="127.0.0.1", port=port), NOW)["status"] == "up"
    finally:
        listener.close()
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    closed_port = probe.getsockname()[1]
    probe.close()
    assert check_service(ServiceSpec(name="down", host="127.0.0.1", port=closed_port, timeout=1), NOW)["status"] == "down"


def test_docker_ps_parsing_ignores_garbage():
    sample = ('{"ID":"abc","Names":"plex","Image":"img","State":"running","Status":"Up","Ports":""}\n'
              "not json\n")
    rows = parse_docker_ps(sample)
    assert [r["name"] for r in rows] == ["plex"]


# HTTP behaviour -----------------------------------------------------------------------

def _serve(config: AppConfig):
    server = create_server(config, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _request(server, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    payload = json.dumps(body).encode() if body is not None else None
    base = {"Content-Type": "application/json"} if body is not None else {}
    conn.request(method, path, body=payload, headers=base | (headers or {}))
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response.status, data


def test_localhost_server_and_api_basics():
    server = _serve(AppConfig(db=fresh_db()))
    try:
        assert _request(server, "GET", "/api/health")[0] == 200
        status, body = _request(server, "POST", "/api/assets", {"name": "Router"})
        assert status == 201 and json.loads(body)["name"] == "Router"
        status, body = _request(server, "GET", "/api/assets")
        assert status == 200 and len(json.loads(body)) == 1
        assert _request(server, "GET", "/status")[0] == 200
        assert b"Version " + __version__.encode() in _request(server, "GET", "/")[1]
        for path in ("/", "/style.css", "/ui.js", "/icon.svg"):
            assert _request(server, "GET", path)[0] == 200, path
        status, _ = _request(server, "POST", "/api/assets", {"name": "Evil"}, {"Origin": "http://evil.example"})
        assert status == 403
    finally:
        server.shutdown()
        server.server_close()


def test_password_protects_everything_except_health():
    password = "test-only-password"
    server = _serve(AppConfig(db=fresh_db(), password=password))
    try:
        assert _request(server, "GET", "/api/health")[0] == 200
        assert _request(server, "GET", "/api/assets")[0] == 401
        wrong = {"Authorization": "Basic " + base64.b64encode(b"admin:wrong").decode()}
        assert _request(server, "GET", "/api/assets", headers=wrong)[0] == 401
        right = {"Authorization": "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()}
        assert _request(server, "GET", "/api/assets", headers=right)[0] == 200
        assert _request(server, "GET", "/status", headers=right)[0] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_container_refresh_refused_when_disabled():
    server = _serve(AppConfig(db=fresh_db(), docker_enabled=False))
    try:
        assert _request(server, "POST", "/api/containers/refresh")[0] == 403
    finally:
        server.shutdown()
        server.server_close()


def main() -> int:
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_") and callable(value)]
    failures = 0
    for test in tests:
        try:
            test()
            print(f"ok    {test.__name__}")
        except Exception as exc:  # report every failure, then exit non-zero
            failures += 1
            print(f"FAIL  {test.__name__}: {exc!r}")
    print(f"{len(tests) - failures} of {len(tests)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
