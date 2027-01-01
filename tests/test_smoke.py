"""Smoke tests for Homelab Command Center. Plain asserts, no third-party packages.

Run with: python tests/test_smoke.py
"""

import base64
import http.client
import json
import os
import sqlite3
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from command_center import __version__, identity, register  # noqa: E402
from command_center.app import AppConfig, create_server  # noqa: E402
from command_center import apps, backup, health, home, media, network  # noqa: E402
from command_center.alerts import host_problems, make_alerter, update_device_alerts, update_host_alerts, update_container_alerts, update_service_alerts, deliver  # noqa: E402
from command_center.collector import Collector, collector_is_running, run_checks, run_device_checks  # noqa: E402
from command_center.containers import describe, parse_docker_ps, published_ports  # noqa: E402
from command_center.devices import Device, check_devices, parse_neighbors  # noqa: E402
from command_center.db import ASSETS_SQL, FIELDS, OBSERVATION_MIGRATION, Database, utcnow  # noqa: E402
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
        for path in ("/", "/style.css", "/ui.js", "/help", "/status", "/status.js", "/icon.svg"):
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


class FakeAlerter:
    def __init__(self):
        self.sent, self.broken = [], False

    def send(self, title, message):
        if self.broken:
            raise OSError("offline")
        self.sent.append((title, message))


def _record(db, name, *statuses):
    for status in statuses:
        db.record_service_check(name, status, "test", NOW)


def test_service_alert_needs_two_failures_and_recovers_once():
    db, alerter = fresh_db(), FakeAlerter()
    db.add_service("Plex", "127.0.0.1:1")
    _record(db, "Plex", "up", "down")
    update_service_alerts(db)
    deliver(db, alerter)
    assert alerter.sent == []  # one hiccup must NOT alert
    _record(db, "Plex", "down")
    alerter.broken = True
    update_service_alerts(db)
    deliver(db, alerter)
    alerter.broken = False
    for _ in range(3):  # a failed delivery is retried, and then sent only once
        update_service_alerts(db)
        deliver(db, alerter)
    assert [t for t, _ in alerter.sent] == ["Problem"]
    _record(db, "Plex", "up")
    for _ in range(2):
        update_service_alerts(db)
        deliver(db, alerter)
    assert [t for t, _ in alerter.sent] == ["Problem", "Recovered"]


def _box(name, state, status):
    return {"container_id": name, "name": name, "image": "img", "state": state, "status": status, "ports": ""}


def test_container_alert_only_for_crashes_of_running_containers():
    db, alerter = fresh_db(), FakeAlerter()
    before = [_box("a", "running", "Up 1 hour"), _box("b", "running", "Up 1 hour"),
              _box("c", "running", "Up 1 hour (healthy)"), _box("old", "exited", "Exited (137) 2 months ago")]
    after = [_box("a", "exited", "Exited (1) 5 seconds ago"), _box("b", "exited", "Exited (0) 5 seconds ago"),
             _box("c", "running", "Up 1 hour (unhealthy)"), _box("old", "exited", "Exited (137) 2 months ago")]
    db.replace_containers(after, NOW)
    update_container_alerts(db, before, after)
    deliver(db, alerter)
    assert sorted(m for _, m in alerter.sent) == ["Container a stopped with exit code 1", "Container c is unhealthy"]


def test_alert_settings():
    assert make_alerter("") is None
    assert make_alerter("https://ntfy.sh/topic").format == "ntfy"
    assert make_alerter("https://discord.com/api/webhooks/1/x").format == "discord"
    assert "topic" not in repr(make_alerter("https://ntfy.sh/topic"))
    for bad in ("ntfy.sh/topic", "ftp://host/x"):
        try:
            make_alerter(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_services_from_settings_and_page():
    db = fresh_db()
    db.sync_settings_services({"Plex": "127.0.0.1:32400", "Old": "127.0.0.1:1"})
    db.add_service("Mine", "127.0.0.1:2")
    for name in ("Mine", "plex"):
        try:
            db.add_service(name, "127.0.0.1:3")
        except ValueError:
            continue
        raise AssertionError("accepted a duplicate name")
    try:
        db.remove_service("Plex")
        raise AssertionError("removed a service that belongs to the settings")
    except ValueError:
        pass
    db.sync_settings_services({"Plex": "127.0.0.1:32401"})
    assert [(s["name"], s["target"]) for s in db.list_services()] == [("Mine", "127.0.0.1:2"), ("Plex", "127.0.0.1:32401")]
    _record(db, "Mine", "up", "down", "up", "up")
    mine = db.service_overview("2000-01-01")[0]
    assert (mine["status"], mine["uptime"], mine["recent"]) == ("up", 75.0, ["up", "down", "up", "up"])
    db.remove_service("Mine")
    assert db.service_history("Mine", 5) == []


def test_container_ports_and_names():
    ports = "3000-3001/tcp, 0.0.0.0:7080-7081->8080-8081/tcp, [::]:7080-7081->8080-8081/tcp, 127.0.0.1:5432->5432/tcp, 0.0.0.0:53->53/udp"
    assert published_ports(ports) == [{"port": 5432, "host": "127.0.0.1"}, {"port": 7080, "host": ""}, {"port": 7081, "host": ""}]
    row = _box("x", "running", "Up 7 hours") | {"image": "sha256:" + "ab" * 32}
    assert describe(row)["image_short"] == "untagged (abababababab)"


def test_non_http_reply_is_down_not_a_crash():
    import socket

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(2)

    def reply():
        for _ in range(1):
            conn, _addr = listener.accept()
            conn.recv(1024)
            conn.sendall(b"not http at all\r\n\r\n")
            conn.close()

    threading.Thread(target=reply, daemon=True).start()
    spec = ServiceSpec(name="odd", url=f"http://127.0.0.1:{listener.getsockname()[1]}", timeout=2)
    assert check_service(spec, NOW)["status"] == "down"
    listener.close()


def test_page_hands_checks_to_the_collector():
    db = fresh_db()
    server = _serve(AppConfig(db=db))
    try:
        assert _request(server, "POST", "/api/services", {"name": "Here", "target": f"127.0.0.1:{server.server_port}"})[0] == 201
        assert _request(server, "POST", "/api/services", {"name": "Bad", "target": "nonsense"})[0] == 400
        assert json.loads(_request(server, "POST", "/api/services/run")[1]) == {"queued": False, "checked": 1}
        collector = Collector(db=db, interval=300)
        collector.announce()
        assert collector_is_running(db.all_meta())
        assert _request(server, "POST", "/api/services/run")[0] == 202
        collector._requests()
        assert len(db.service_history("Here", 10)) == 2
        status = json.loads(_request(server, "GET", "/api/status")[1])
        assert status["services"][0]["status"] == "up" and status["collector_running"]
        evil = {"Origin": "http://evil.example"}
        assert _request(server, "DELETE", "/api/services/Here", headers=evil)[0] == 403
        assert _request(server, "DELETE", "/api/services/Here")[0] == 200
        assert run_checks(db) == []
    finally:
        server.shutdown()
        server.server_close()


def test_unlink_and_delete_return_devices_to_the_queue():
    db = fresh_db()
    identity.import_observations(db, {"network": "lan", "source": "Router", "csv": "mac,ip\n020000000001,192.0.2.1\n"})
    device = identity.observed_devices(db)[0]["id"]
    first = register.put(db, {"name": "Wrong"})
    second = register.put(db, {"name": "Right"})
    identity.identify(db, device, {"asset_id": first["id"]})
    identity.unlink(db, device)
    assert identity.observed_devices(db)[0]["asset_id"] is None
    assert len(register.all_assets(db)) == 2
    identity.identify(db, device, {"asset_id": second["id"]})
    identity.delete_asset(db, second["id"])
    assert identity.observed_devices(db)[0]["asset_id"] is None
    assert [(h["action"], h["asset_name"]) for h in identity.link_history(db, device)] == [
        ("unlinked", "Right"), ("linked", "Right"), ("unlinked", "Wrong"), ("linked", "Wrong")]


def _tree(files):
    _counter[0] += 1
    root = Path(TMP) / f"tree-{_counter[0]}"
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def test_volumes_and_raid_from_a_nas():
    from types import SimpleNamespace

    proc = _tree({"self/mounts":
        "overlay / overlay rw 0 0\n"
        "/dev/md0 /host ext4 ro 0 0\n"
        "/dev/mapper/ug-volume1 /host/volume1/@docker btrfs ro 0 0\n"
        "/dev/mapper/ug-volume1 /host/volume1 btrfs ro 0 0\n"
        "/dev/md2 /host/volume10 ext4 ro 0 0\n"
        "/dev/md3 /host/volume2 ext4 ro 0 0\n"
        "nas:/export /host/remote nfs ro 0 0\n"
        "/dev/sdz1 /host/My\\040Disk ext4 ro 0 0\n"
        "/dev/sdy1 /etc/hosts ext4 rw 0 0\n"})
    system = _tree({"block/dm-0/dm/name": "ug-volume1", "block/dm-0/slaves/md1": "",
                    "block/md1/md/level": "raid5", "block/md1/md/degraded": "1", "block/md1/md/sync_action": "recover",
                    "block/md2/md/level": "raid1", "block/md2/md/degraded": "0", "block/md2/md/sync_action": "idle"})
    asked = []

    def statvfs(path):
        asked.append(path)
        blocks = 1000 if path == "/host" else 10**9
        return SimpleNamespace(f_blocks=blocks, f_frsize=4096, f_bfree=blocks // 4, f_bavail=blocks // 4)

    found = health.volumes(proc, system, statvfs)
    # The small system partition, the network share and Docker's own files must NOT appear.
    assert [v["name"] for v in found] == ["My Disk", "volume1", "volume2", "volume10"]
    assert "/host/remote" not in asked and "/etc/hosts" not in asked
    by_name = {v["name"]: v for v in found}
    assert by_name["volume1"]["raid"] == {"level": "raid5", "missing": 1, "action": "recover"}
    assert by_name["volume10"]["raid"] == {"level": "raid1", "missing": 0, "action": ""}
    assert by_name["volume2"]["raid"] is None
    assert by_name["volume1"]["percent"] == 75.0


def test_temperatures_and_memory():
    system = _tree({"class/hwmon/hwmon0/name": "coretemp", "class/hwmon/hwmon0/temp1_input": "51000",
                    "class/hwmon/hwmon1/name": "drivetemp", "class/hwmon/hwmon1/temp1_input": "38000",
                    "class/hwmon/hwmon2/name": "acpitz", "class/hwmon/hwmon2/temp1_input": "99000"})
    assert health.temperatures(system) == (51, 38)
    assert health.memory(_tree({"meminfo": "MemTotal: 1000 kB\nMemFree: 100 kB\nMemAvailable: 600 kB\n"})) == (409600, 1024000)
    assert health.memory(_tree({"x": ""})) is None


def _report(name="Backup", percent=50, missing=0):
    return {"name": name, "interval": 300, "cpu": 5, "volumes": [
        {"name": "volume1", "total": 100, "used": percent, "free": 100 - percent, "percent": percent,
         "raid": {"level": "raid5", "missing": missing, "action": ""}}]}


def test_health_alerts():
    db, alerter = fresh_db(), FakeAlerter()

    def cycle(report, when=None):
        db.save_host(health.clean_report(report), "agent", when or utcnow())
        update_host_alerts(db, 95)
        deliver(db, alerter, 95)
        return [t for t, _ in alerter.sent]

    assert cycle(_report(percent=94)) == []
    assert cycle(_report(percent=96, missing=1)) == ["Problem", "Problem"]
    assert cycle(_report(percent=94, missing=1)) == ["Problem", "Problem"]  # just under: must NOT flap
    assert cycle(_report(percent=80)) == ["Problem", "Problem", "Recovered", "Recovered"]
    assert cycle(_report(), NOW)[-1] == "Problem"
    assert list(host_problems(db, 95)) == ["host:Backup|late"]
    assert cycle(_report())[-1] == "Recovered"


def test_reports_are_cleaned():
    messy = _report() | {"cpu": "<script>", "memory_total": True, "extra": 1, "interval": 1e999}
    messy["volumes"] += ["junk", {"name": "x"}, _report()["volumes"][0] | {"percent": 500}]
    clean = health.clean_report(messy)
    assert clean["cpu"] is None and clean["memory_total"] is None and "extra" not in clean
    assert len(clean["volumes"]) == 1 and clean["interval"] == 300
    for bad in ([], {}, {"name": ""}, {"name": "x", "volumes": 5}):
        try:
            health.clean_report(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_agent_token_allows_reports_and_nothing_else():
    db, token = fresh_db(), "a-test-token-of-20-ch"
    db.save_host(health.clean_report(_report("Main")), "local", utcnow())
    password = "contrase\u00f1a"
    server = _serve(AppConfig(db=db, password=password, agent_token=token))
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        health.send_report(url, token, _report())
        assert [h["name"] for h in db.list_hosts()] == ["Main", "Backup"]
        bearer = {"Authorization": f"Bearer {token}"}
        assert _request(server, "POST", "/api/agent/report", _report("Main"), bearer)[0] == 400
        assert _request(server, "POST", "/api/agent/report", _report(), {"Authorization": "Bearer wrong"})[0] == 401
        assert _request(server, "GET", "/api/status", headers=bearer)[0] == 401
        assert _request(server, "POST", "/api/assets", {"name": "x"}, bearer)[0] == 401
        login = {"Authorization": "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()}
        assert len(json.loads(_request(server, "GET", "/api/status", headers=login)[1])["hosts"]) == 2
        assert _request(server, "DELETE", "/api/hosts/Backup", headers=login)[0] == 200
    finally:
        server.shutdown()
        server.server_close()
    server = _serve(AppConfig(db=db))
    try:
        assert _request(server, "POST", "/api/agent/report", _report(), {"Authorization": "Bearer "})[0] == 403
    finally:
        server.shutdown()
        server.server_close()


def test_link_matching_uses_exact_unique_addresses():
    db = fresh_db()
    identity.import_observations(db, {"network": "lan", "source": "Router", "csv":
        "mac,ip\n020000000001,192.0.2.1\n020000000002,192.0.2.2\n020000000003,192.0.2.3\n020000000004,192.0.2.4\n"})
    nas = register.put(db, {"name": "NAS", "mac": "02-00-00-00-00-01, 02:00:00:00:00:02"})
    register.put(db, {"name": "A", "mac": "02:00:00:00:00:03"})
    register.put(db, {"name": "B", "mac": "02:00:00:00:00:03"})
    register.put(db, {"name": "C", "ip": "192.0.2.4"})
    assert identity.link_matching(db) == {"linked": 2}
    linked = {d["mac"][-1]: d["asset_id"] for d in identity.observed_devices(db)}
    # Two owners, or only the same IP, must NOT link.
    assert linked == {"1": nas["id"], "2": nas["id"], "3": None, "4": None}


def _slow_post(server, path, headers, size):
    """Send the headers first and the body a moment later, as a busy network does."""
    import socket
    import time

    with socket.create_connection(("127.0.0.1", server.server_port), timeout=5) as conn:
        lines = [f"POST {path} HTTP/1.1", f"Host: 127.0.0.1:{server.server_port}", f"Content-Length: {size}", *headers]
        conn.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        time.sleep(0.2)
        for _ in range(4):
            conn.sendall(b"x" * (size // 4))
            time.sleep(0.05)
        reply = b""
        while chunk := conn.recv(4096):
            reply += chunk
    return int(reply.split()[1])


def test_refused_requests_still_get_an_answer():
    server = _serve(AppConfig(db=fresh_db(), password="test-only-password", agent_token="a-test-token-of-20-ch"))
    try:
        assert _slow_post(server, "/api/agent/report", ["Authorization: Bearer wrong"], 4000) == 401
        assert _slow_post(server, "/api/agent/report", ["Authorization: Bearer a-test-token-of-20-ch"], 200_000) == 400
        assert _slow_post(server, "/api/assets", [], 4000) == 401
        assert _slow_post(server, "/api/health", ["Authorization: Basic bad"], 4000) == 401
    finally:
        server.shutdown()
        server.server_close()


def test_devices_online_offline_and_replaced():
    neigh = ("192.0.2.1 dev eth0 lladdr 02:00:00:00:00:01 REACHABLE\n"
             "192.0.2.2 dev eth0 FAILED\n"
             "192.0.2.3 dev eth0 lladdr 02:00:00:00:00:99 REACHABLE\n"
             "192.0.2.4 dev eth0 lladdr 02:00:00:00:00:04 STALE\n"
             "192.0.2.6 dev eth1 FAILED\n192.0.2.6 dev eth0 lladdr 02:00:00:00:00:06 router REACHABLE\n"
             "fe80::1 dev eth0 lladdr 02:00:00:00:00:07 REACHABLE\n")
    mac = "02:00:00:00:00:0{}".format
    asked = []

    def answers(ip):
        asked.append(ip)
        return ip == "192.0.2.5"

    results = check_devices([
        Device("ok", ("192.0.2.1",), frozenset({mac(1)})),
        Device("off", ("192.0.2.2",), frozenset({mac(2)})),
        Device("replaced", ("192.0.2.3",), frozenset({mac(3)})),
        Device("unconfirmed", ("192.0.2.4",), frozenset({mac(4)})),
        Device("other-network", ("192.0.2.5",)),
        Device("two-ports", ("192.0.2.2", "192.0.2.6"), frozenset({mac(2), mac(6)})),
        Device("no-address", ()),
    ], neighbors=lambda: parse_neighbors(neigh), nudge=lambda ips: None, answers=answers, sleep=lambda s: None)
    online = {key for key, (up, _) in results.items() if up}
    # An old table entry (STALE) is NOT proof, and a different MAC is NOT the same device.
    assert online == {"ok", "other-network", "two-ports"}
    assert "02:00:00:00:00:99" in results["replaced"][1]
    assert "192.0.2.1" not in asked and "192.0.2.3" not in asked


def test_watched_devices_from_page_to_alert():
    db, alerter = fresh_db(), FakeAlerter()
    cameras = [register.put(db, {"name": f"CAM {n}", "ip": f"192.0.2.{n}"})["id"] for n in range(1, 7)]
    identity.import_observations(db, {"network": "lan", "source": "Router", "csv": "mac,ip\n020000000009,192.0.2.99\n"})
    identity.identify(db, identity.observed_devices(db)[0]["id"], {"asset_id": cameras[0]})
    server = _serve(AppConfig(db=db))
    try:
        assert json.loads(_request(server, "POST", "/api/watched", {"ids": [*cameras, "nope"], "watch": True})[1]) == {"changed": 6}
        assert _request(server, "POST", "/api/watched", {"ids": "all", "watch": True})[0] == 400
        assert len(json.loads(_request(server, "GET", "/api/watched")[1])) == 6
    finally:
        server.shutdown()
        server.server_close()
    seen = {}

    def cycle(down):
        def check(devices):
            seen.update({d.id: d for d in devices})
            return {d.id: (d.id not in down, "No answer" if d.id in down else "Answered") for d in devices}
        run_device_checks(db, check)
        update_device_alerts(db)
        deliver(db, alerter)
        return alerter.sent

    assert cycle([cameras[1]]) == []
    assert seen[cameras[0]].ips == ("192.0.2.1", "192.0.2.99") and seen[cameras[0]].macs == {"02:00:00:00:00:09"}
    assert cycle([cameras[1]]) == [("Problem", "CAM 2 is offline: No answer")]
    cycle(cameras)
    assert cycle(cameras)[1][0] == "Problem (5)"  # five at once: ONE message
    assert len(alerter.sent) == 2
    assert cycle([])[2][0] == "Recovered (6)" and len(alerter.sent) == 3
    day = "2000-01-01"
    assert db.device_overview(day)[1]["uptime"] == 20.0
    assert db.set_watched([cameras[0]], False) == 1
    identity.delete_asset(db, cameras[1])
    assert len(db.watched_assets()) == 4
    try:
        db_names = [s["name"] for s in db.list_services()]
        parse_service_list("asset:x=127.0.0.1:1")
        raise AssertionError("accepted a reserved name")
    except ValueError:
        assert db_names == []


def test_containers_from_another_machine():
    db, token, alerter = fresh_db(), "a-test-token-of-20-ch", FakeAlerter()
    db.save_host(health.clean_report(_report("Main")), "local", utcnow())
    db.replace_containers([_box("plex", "running", "Up 1 hour")], utcnow())
    server = _serve(AppConfig(db=db, agent_token=token))
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        def send(status, state="running"):
            row = _box("plex", state, status) | {"ports": "0.0.0.0:8080->80/tcp, 127.0.0.1:5432->5432/tcp"}
            health.send_report(url, token, _report("Back|up") | {"address": "192.0.2.7", "containers": [row, "junk"]})
            deliver(db, alerter)

        send("Up 2 hours")
        shown = json.loads(_request(server, "GET", "/api/status")[1])["containers"]
        assert [(c["host"], c["address"]) for c in shown] == [("Main", ""), ("Back/up", "192.0.2.7")]
        assert shown[1]["published"] == [{"port": 8080, "host": ""}]  # not the one private to that machine
        send("Exited (1) 1 second ago", "exited")
        assert alerter.sent == [("Problem", "Container plex on Back/up stopped with exit code 1")]
        send("Up 1 second")
        assert alerter.sent[1:] == [("Recovered", "Back/up: plex is working again")]
    finally:
        server.shutdown()
        server.server_close()


def test_reports_can_leave_from_a_chosen_address():
    import http.server

    came_from = []

    class Receiver(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            came_from.append(self.client_address[0])
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Receiver)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        health.send_report(url, "x", {}, source_ip="127.0.0.1")
        if sys.platform.startswith("linux"):
            health.send_report(url, "x", {}, source_ip="127.0.0.5")
            assert came_from == ["127.0.0.1", "127.0.0.5"]
    finally:
        server.shutdown()
        server.server_close()


def _media_rig():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import fake_apps

    fake = fake_apps.FakeApps()
    env = {info.secret: fake_apps.LOGIN if info.secret.endswith("_LOGIN") else fake_apps.KEY for info in media.KINDS.values()}
    env |= {info.secret.rsplit("_", 1)[0] + "_URL": fake.urls[kind] for kind, info in media.KINDS.items()}
    return fake, env


def _later(minutes):
    from datetime import datetime, timedelta, timezone
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


def test_downloads_are_followed_across_apps():
    fake, env = _media_rig()
    try:
        data = media.snapshot(media.load_apps(env), [], {}, titles := {}, 50e9)
        assert {k: a["error"] for k, a in data["apps"].items()} == dict.fromkeys(media.KINDS, "")
        items = {i["title"]: i for i in data["items"]}
        assert set(items) == {"Paper Lanterns (2031)", "Quiet Harbor (2031)", "Glass Orchard (2031)", "Example Show S02 (8 episodes)",
                              "a manual download", "unpacking.now", "broken by hand", "Winter Atlas (2032)", "Other Show (2030)"}
        steps = {t.split(" (")[0]: i["step"] for t, i in items.items()}
        assert steps["Paper Lanterns"] == "downloading" and items["Paper Lanterns (2031)"]["percent"] == 62
        assert items["Paper Lanterns (2031)"]["requested"]  # joined with its request, NOT listed twice
        assert steps["Glass Orchard"] == "waiting" and steps["Example Show S02"] == "waiting" and steps["Winter Atlas"] == "requested"
        stuck = {t: i["reason"] for t, i in items.items() if i["problem"]}
        # Copper Road also failed, but Radarr knows and looks for another: NOT a problem for a person.
        assert set(stuck) == {"Quiet Harbor (2031)", "broken by hand"}
        assert "eligible for import" in stuck["Quiet Harbor (2031)"] and "password" in stuck["broken by hand"]
        recent = {(r["app"], r["title"], r["step"]) for r in data["recent"]}
        assert recent == {("radarr", "Morning Tide (2031)", "added"), ("radarr", "Copper Road (2031)", "failed"),
                          ("sonarr", "Example Show S02 (2 episodes)", "added"), ("lidarr", "The Examples - Sample Songs", "added"),
                          ("audiobookshelf", "The Long Shelf - A. N. Author", "added"), ("calibre", "Field Notes - B. Writer", "added"),
                          ("plex", "Example Show - Season 2", "added")}
        assert data["newest_books"] == ["Tides & Time - C. Scribe"]
        assert data["apps"]["radarr"]["notes"] == ["Indexers unavailable due to failures: Example"]
        assert [f["path"] for f in data["folders"] if f["low"]] == ["/tv"]
        assert len(titles) == 3 and {m for _, m, _ in fake.requests} == {"GET"}
        import fake_apps
        assert fake_apps.KEY not in json.dumps(data) and "pass:word" not in json.dumps(data)
        assert fake_apps.KEY not in repr(media.load_apps(env))
    finally:
        fake.close()


def test_stuck_downloads_alert_once_and_an_unreachable_app_solves_nothing():
    from command_center.alerts import update_media_alerts

    fake, env = _media_rig()
    db, alerter, apps = fresh_db(), FakeAlerter(), media.load_apps(env)
    data = {}

    def cycle(minutes):
        nonlocal data
        data = media.snapshot(apps, [], data, {}, 10e9, now=_later(minutes))
        db.set_meta("media", json.dumps(data))
        update_media_alerts(db)
        deliver(db, alerter)
        return [f"{t}: {m}" for t, m in alerter.sent]

    try:
        fake.answers["sabnzbd"]["history"]["history"]["slots"] = []
        assert cycle(0) == [] and cycle(0.5) == []  # a page refresh must NOT count as a second look
        assert len(cycle(5)) == 1 and "Radarr: Quiet Harbor (2031) is stuck" in alerter.sent[0][1]
        assert len(cycle(10)) == 1
        good = fake.answers["radarr"]
        fake.answers["radarr"] = {}
        assert len(cycle(15)) == 1 and "error 404" in data["apps"]["radarr"]["error"]
        fake.answers["radarr"] = good | {"queue": {"records": good["queue"]["records"][:1]}}
        assert cycle(20)[1].startswith("Recovered: No longer a problem")
        # Paper Lanterns has shown the same progress for over an hour.
        assert len(cycle(62)) == 2
        assert "Paper Lanterns (2031) is stuck. The download has not moved" in cycle(67)[2]
        fake.answers["sabnzbd"]["queue"]["queue"]["paused"] = True
        assert cycle(140)[3].startswith("Recovered")  # paused on purpose is NOT stuck
    finally:
        fake.close()


def test_media_settings_and_addresses():
    for bad in ({"CC_CALIBRE_LOGIN": "nopassword"}, {"CC_RADARR_KEY": "k", "CC_RADARR_URL": "radarr:7878"},
                {"CC_RADARR_KEY": "two\nlines"}, {"CC_RADARR_KEY": "k", "CC_RADARR_URL": "http://user:pw@host"}):
        try:
            media.load_apps(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")
    assert media.load_apps({"CC_RADARR_URL": "http://127.0.0.1:1"}) == []  # no key: not switched on

    def box(image, ports):
        return {"image": image, "ports": ports, "state": "running"}

    boxes = [box("lscr.io/linuxserver/radarr:latest", "0.0.0.0:7979->7878/tcp, [::]:7979->7878/tcp"),
             box("crocodilestick/calibre-web-automated:latest", "0.0.0.0:8083->8083/tcp"),
             box("ghcr.io/linuxserver/calibre:latest", "3000-3001/tcp, 0.0.0.0:7080->8080/tcp, 0.0.0.0:7081->8081/tcp"),
             box("ghcr.io/advplyr/audiobookshelf:latest", "0.0.0.0:13378->80/tcp"),
             box("ghcr.io/gmwestrup/abs-duplicate-finder", "0.0.0.0:5057->5057/tcp"),
             box("lscr.io/linuxserver/sonarr", "")]
    found = {kind: media.find_url(media.App(kind, "k"), boxes).rsplit(":", 1)[1]
             for kind in ("radarr", "sonarr", "cwa", "calibre", "audiobookshelf", "sabnzbd")}
    assert found == {"radarr": "7979", "sonarr": "8989", "cwa": "8083", "calibre": "7081", "audiobookshelf": "13378", "sabnzbd": "8080"}


def test_media_errors_never_repeat_the_key_or_follow_redirects():
    fake, env = _media_rig()
    import fake_apps
    try:
        fake.answers["radarr"]["queue"] = (302, fake.urls["sonarr"] + "/stolen")
        fake.answers["sonarr"]["queue"] = "<html>not json</html>"
        fake.answers["seerr"]["request?failed"] = {"results": "odd"}
        env |= {"CC_LIDARR_KEY": "wrong-key-1", "CC_SABNZBD_KEY": "wrong-key-2", "CC_CALIBRE_LOGIN": "a:wrong-key-3", "CC_PLEX_URL": "http://127.0.0.1:9"}
        data = media.snapshot(media.load_apps(env), [], {}, {}, 1)
        errors = {k: a["error"] for k, a in data["apps"].items()}
        assert "CC_LIDARR_KEY" in errors["lidarr"] and "CC_SABNZBD_KEY" in errors["sabnzbd"] and "user name" in errors["calibre"]
        assert "different address" in errors["radarr"] and "as expected" in errors["sonarr"] and "connect" in errors["plex"]
        assert errors["audiobookshelf"] == errors["cwa"] == ""
        assert "wrong-key" not in json.dumps(data) and not any("stolen" in path for _, _, path in fake.requests)
    finally:
        fake.close()


def test_downloads_page_and_refresh():
    fake, env = _media_rig()
    db = fresh_db()
    server = _serve(AppConfig(db=db))
    try:
        assert json.loads(_request(server, "GET", "/api/media")[1])["data"] is None
        collector = Collector(db=db, apps=media.load_apps(env))
        collector._requests()
        assert db.all_meta().get("media") is None  # nobody asked
        assert _request(server, "POST", "/api/media/refresh")[0] == 202
        collector._requests()
        answer = json.loads(_request(server, "GET", "/api/media")[1])
        assert len(answer["data"]["items"]) == 9
        asked = len(fake.requests)
        _request(server, "POST", "/api/media/refresh")
        collector._requests()
        assert len(fake.requests) == asked  # asked again too soon: the apps are left alone
        for path in ("/downloads", "/downloads.js"):
            assert _request(server, "GET", path)[0] == 200
        Collector(db=db)._media()
        assert json.loads(_request(server, "GET", "/api/media")[1])["data"] is None
    finally:
        server.shutdown()
        server.server_close()
        fake.close()


def test_warranty_reminder_is_sent_once():
    from datetime import date, timedelta

    from command_center.alerts import update_warranty_alerts

    db, alerter = fresh_db(), FakeAlerter()
    day = lambda n: (date.today() + timedelta(days=n)).isoformat()
    for name, end, status in (("NAS", day(10), "Active"), ("Later", day(60), "Active"), ("Over", day(-5), "Active"), ("Gone", day(10), "Retired")):
        register.put(db, {"name": name, "warranty_end": end, "status": status})
    for _ in range(3):
        update_warranty_alerts(db)
        deliver(db, alerter)
    assert alerter.sent == [("Reminder", f"The warranty for NAS ends on {day(10)}")]
    nas = next(a for a in register.all_assets(db) if a["name"] == "NAS")
    register.put(db, nas | {"warranty_end": day(400)}, nas["id"])
    deliver(db, alerter)
    assert len(alerter.sent) == 1 and db.open_alerts() == {}


def _net(text="192.0.2.0/24"):
    from command_center.discovery import parse_networks
    return parse_networks(text)


M = "02:00:00:00:00:{:02}".format  # locally administered, as all test addresses are
R = "00:00:5e:00:53:{:02}".format  # from the range reserved for documentation


def test_look_around_sweeps_in_batches_and_skips_routers():
    asked = []

    def read():
        lines = [f"192.0.2.{n} dev eth0 lladdr {R(n)} REACHABLE" for n in (5, 200)]
        lines += [f"192.0.2.{n} dev eth0 lladdr {R(99)} REACHABLE" for n in range(20, 50)]  # proxy ARP
        lines += ["192.0.2.6 dev eth0 lladdr 00:00:5e:00:53:06 STALE", "198.51.100.1 dev eth1 lladdr 00:00:5e:00:53:07 REACHABLE",
                  "192.0.2.7 dev eth0 FAILED"]
        return "\n".join(lines)

    own = lambda: {"192.0.2.1": R(1), "172.17.0.1": R(2)}
    look = lambda sweep: network.look_around(_net(), sweep, read=read, nudge=asked.append, sleep=lambda s: None, own=own)
    # An old (STALE) entry, another range and a router answering for 30 addresses must NOT count.
    assert look(True) == look(False) == {(R(5), "192.0.2.5"), (R(200), "192.0.2.200"), (R(1), "192.0.2.1")}
    assert max(map(len, asked)) <= network.BATCH and {ip for batch in asked for ip in batch} >= {"192.0.2.1", "192.0.2.254"}
    assert "192.0.2.0" not in asked[0] and "192.0.2.255" not in asked[-1]
    try:
        network.sweep_targets(_net("198.18.0.0/16"))
        raise AssertionError("accepted a huge range")
    except ValueError:
        pass
    assert len(network.sweep_targets(_net("198.18.0.0/22"))) == 1022


def test_new_devices_are_told_once_and_history_stays_small():
    db, alerter = fresh_db(), FakeAlerter()
    register.put(db, {"name": "Printer", "mac": R(3)})
    identity.import_observations(db, {"network": "lan", "source": "Router", "csv": f"mac,ip\n{R(4)},192.0.2.4\n"})
    here = {(R(1), "192.0.2.1"), (R(2), "192.0.2.2")}
    collector = Collector(db=db, networks=_net(), network_label="LAN", sweep=True)

    def cycle(pairs):
        import command_center.collector as module
        original = module.network.scan
        module.network.scan = lambda *args: original(*args, look=lambda n, s: pairs)
        try:
            collector._scan()
        finally:
            module.network.scan = original
        deliver(db, alerter)
        return [m for _, m in alerter.sent]

    def stored():
        with db.connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0]

    assert cycle(here) == []  # the first scan only learns what is there
    assert stored() == 3
    for _ in range(5):
        cycle(here)
        cycle(here - {(R(2), "192.0.2.2")})  # one device comes and goes: nothing new to store
    assert stored() == 3 and alerter.sent == []
    # Known from an asset or an earlier import: NOT new. Two addresses on one device: NOT flapping.
    both = here | {(R(3), "192.0.2.3"), (R(4), "192.0.2.4"), (R(1), "192.0.2.11")}
    for _ in range(3):
        cycle(both)
    assert alerter.sent == [] and stored() == 5
    told = cycle(both | {(R(50), "192.0.2.50"), (M(60), "192.0.2.60")})
    assert len(told) == 2 and alerter.sent[0][0] == "New device on your network"
    assert any("192.0.2.60" in m and "phone" in m for m in told)
    cycle(both | {(R(50), "192.0.2.51")})
    assert len(alerter.sent) == 2 and db.open_alerts() == {}
    collector.new_device_alerts = False
    cycle({(R(70), "192.0.2.70")})
    assert len(alerter.sent) == 2
    collector.new_device_alerts, collector.sweep = True, False
    cycle({(R(71), "192.0.2.71")})  # a different way of scanning starts with a quiet round
    assert len(alerter.sent) == 2
    new = [d["mac"] for e in network.overview(db)["addresses"].values() for d in e["devices"] if d["new"]]
    assert set(new) == {R(50), M(60), R(70)}


def test_network_overview_finds_conflicts_and_moves():
    db = fresh_db()
    db.set_meta("scan_networks", json.dumps(["192.0.2.0/24"]))
    nas = register.put(db, {"name": "NAS", "ip": "192.0.2.10", "mac": f"{R(1)}, {R(2)}"})
    cam = register.put(db, {"name": "CAM", "ip": "192.0.2.20", "mac": R(3)})
    bare = register.put(db, {"name": "Bare", "mac": R(4)})
    for name in ("Twin A", "Twin B"):
        register.put(db, {"name": name, "ip": "192.0.2.30"})
    register.put(db, {"name": "Old", "ip": "192.0.2.40", "status": "Retired"})
    now = utcnow()
    network.record(db, "lan", {(R(1), "192.0.2.10"), (R(2), "192.0.2.11"), (R(3), "192.0.2.21"), (R(4), "192.0.2.22"),
                               (R(9), "192.0.2.90"), (R(8), "192.0.2.90")}, now, True)
    view = network.overview(db)
    states = {ip.rsplit(".", 1)[1]: e["state"] for ip, e in view["addresses"].items()}
    assert states == {"10": "online", "11": "online", "20": "offline", "21": "online", "22": "online", "30": "conflict", "90": "conflict"}
    assert view["blocks"][0]["used"] == 7 and view["blocks"][0]["usable"] == 254
    # The NAS answers at its own address and at a second one: that is NOT a move.
    assert {(i["kind"], i.get("asset_id"), i["ip"]) for i in view["issues"]} == {
        ("duplicate", None, "192.0.2.30"), ("conflict", None, "192.0.2.90"),
        ("moved", cam["id"], "192.0.2.21"), ("moved", bare["id"], "192.0.2.22")}
    server = _serve(AppConfig(db=db))
    try:
        for path in ("/network", "/network.js", "/api/network"):
            assert _request(server, "GET", path)[0] == 200
        assert _request(server, "POST", "/api/network/use-address", {"ids": "x"})[0] == 400
        answer = _request(server, "POST", "/api/network/use-address", {"ids": [cam["id"], nas["id"], "nope"]})[1]
        assert json.loads(answer) == {"changed": 1}  # only what really moved
        assert {a["name"]: a["ip"] for a in register.all_assets(db)}["CAM"] == "192.0.2.21"
    finally:
        server.shutdown()
        server.server_close()
    later = network.overview(db, now=_later(60 * 24 * 31))
    assert "192.0.2.90" not in later["addresses"] and later["addresses"]["192.0.2.10"]["state"] == "offline"


def test_own_addresses():
    from types import SimpleNamespace
    if not sys.platform.startswith("linux"):
        return
    net = _tree({"eth0/address": R(1) + "\n", "lo/address": "00:00:00:00:00:00\n"})
    text = "1: lo    inet 127.0.0.1/8 scope host lo\n2: eth0    inet 192.0.2.1/24 brd 192.0.2.255 scope global eth0\n"
    assert network.own_addresses(lambda *a, **k: SimpleNamespace(stdout=text), net) == {"192.0.2.1": R(1)}


def test_backups():
    db, alerter = fresh_db(), FakeAlerter()
    register.put(db, {"name": "Keep me"})
    folder = Path(TMP) / "backups-test"
    folder.mkdir()
    (folder / "command-center-notes.db").write_text("mine")
    for day in range(1, 6):
        assert backup.daily_backup(Path(db.path), folder, 3, f"2031-01-0{day}")
    assert backup.daily_backup(Path(db.path), folder, 3, "2031-01-05") is None
    assert [p.stem[-2:] for p in backup.list_backups(folder)] == ["03", "04", "05"]
    assert (folder / "command-center-notes.db").exists()  # not ours: never touched
    assert [a["name"] for a in register.all_assets(Database(str(folder / "command-center-2031-01-05.db")))] == ["Keep me"]

    blocked = Path(TMP) / "a-file"
    blocked.write_text("")
    collector = Collector(db=db, backup_dir=blocked / "inside", backup_keep=3)
    for _ in range(2):
        collector._backup()
        deliver(db, alerter)
    assert len(alerter.sent) == 1 and "Could not back up" in alerter.sent[0][1]
    collector.backup_dir = folder
    collector._backup()
    deliver(db, alerter)
    assert alerter.sent[1] == ("Recovered", "Backups work again")

    server = _serve(AppConfig(db=db, password="test-only-password"))
    try:
        assert _request(server, "GET", "/api/backup")[0] == 401
        login = {"Authorization": "Basic " + base64.b64encode(b"admin:test-only-password").decode()}
        import urllib.request
        url = f"http://127.0.0.1:{server.server_port}/api/backup"
        with urllib.request.urlopen(urllib.request.Request(url, headers=login)) as response:
            body = response.read()
            assert "attachment" in response.headers["Content-Disposition"]
        copy = Path(TMP) / "downloaded.db"
        copy.write_bytes(body)
        assert len(register.all_assets(Database(str(copy)))) == 1
    finally:
        server.shutdown()
        server.server_close()


def _at(minutes_ago):
    return _later(-minutes_ago).isoformat(timespec="seconds")


def test_outages_are_counted_and_hiccups_are_not():
    start = _later(0)  # one clock reading for the whole test, because a slow machine may need seconds
    at = lambda ago: (start - timedelta(minutes=ago)).isoformat(timespec="seconds")
    db = fresh_db()
    db.add_service("Web", "127.0.0.1:1")
    for ago, status in ((600, "up"), (500, "down"), (490, "up"), (400, "down"), (390, "down"), (380, "down"), (340, "up"), (60, "down"), (50, "down")):
        db.record_service_check("Web", status, "test", at(ago))
    data = home.history(db, "Web", start)
    # The single failure at 500 minutes is a hiccup, NOT an outage. An outage starts at its first failure.
    assert [(o["started_at"], o["ended_at"]) for o in data["outages"]] == [(at(60), None), (at(400), at(340))]
    assert data["since"] == at(600) and data["uptime"]["7"] == 80.0  # 120 of 600 minutes down
    assert home.reliability(db, start)["worst"][0] == {"name": "Web", "label": "Web", "count": 2, "uptime": 80.0}
    assert home.uptime([{"started_at": at(2), "ended_at": at(1)}], at(60 * 24 * 7), start, 7) == 99.9
    try:
        home.history(db, "asset:nope")
        raise AssertionError("history of something unknown")
    except KeyError:
        pass
    db.remove_service("Web")
    assert db.outages("2000") == [] and db.checked_since() == {}


def test_outages_are_worked_out_when_upgrading():
    start = _later(0)  # one clock reading for the whole test, because a slow machine may need seconds
    at = lambda ago: (start - timedelta(minutes=ago)).isoformat(timespec="seconds")
    db = fresh_db()
    db.add_service("Web", "127.0.0.1:1")
    for ago, status in ((40, "up"), (30, "down"), (20, "down"), (10, "up")):
        db.record_service_check("Web", status, "test", at(ago))
    with db.connect() as conn:  # as an older version left it
        conn.execute("DROP TABLE outages")
        conn.execute("DROP TABLE checked_since")
        conn.execute("DELETE FROM meta")
        conn.execute("DROP TABLE alert_state")
        conn.execute("CREATE TABLE alert_state (key TEXT PRIMARY KEY, message TEXT NOT NULL, sent INTEGER NOT NULL DEFAULT 0)")
        conn.execute("INSERT INTO alert_state (key, message) VALUES ('service:Web', 'old')")
    for _ in range(2):  # and only once
        db = Database(db.path)
        assert [(o["started_at"], o["ended_at"]) for o in db.outages("2000")] == [(at(30), at(10))]
    assert db.open_alerts()["service:Web"]["hidden_until"] == ""


def test_home_page_says_what_needs_attention():
    db = fresh_db()
    Collector(db=db).announce()
    server = _serve(AppConfig(db=db))
    try:
        def view():
            return json.loads(_request(server, "GET", "/api/home")[1])

        assert view()["items"] == []
        db.set_meta("scan_networks", json.dumps(["192.0.2.0/24"]))
        db.add_service("Web", "127.0.0.1:1")
        db.open_alert("service:Web", "Web is down: test")
        db.open_alert("warranty:x|2031-01-01", "The warranty for NAS ends")
        for n in range(1, 5):
            register.put(db, {"name": f"CAM {n}", "ip": f"192.0.2.{n}", "mac": R(n)})
        network.record(db, "lan", {(R(n), f"192.0.2.{n + 50}") for n in range(1, 5)} | {(M(9), "192.0.2.99")}, utcnow(), True)
        items = view()["items"]
        assert [(i["area"], i["level"]) for i in items] == [("Service", "problem"), ("Warranty", "check"), ("Network", "check")]
        assert "4 devices have moved" in items[2]["text"]  # one line, NOT four
        assert view()["network"] == {"online": 5, "unknown": 1}
        assert _request(server, "POST", "/api/alerts/hide", {"key": "service:Web", "days": 7})[0] == 200
        assert [i["hidden"] for i in view()["items"]] == [True, False, False] and "service:Web" in db.open_alerts()
        assert _request(server, "POST", "/api/alerts/hide", {"key": "service:Web", "days": 0})[0] == 200
        assert not view()["items"][0]["hidden"]
        assert _request(server, "POST", "/api/alerts/hide", {"key": "service:Web", "days": 9999})[0] == 400
        assert _request(server, "POST", "/api/alerts/hide", {"key": "service:None", "days": 7})[0] == 404
        db.set_meta("collector_at", _at(60))
        assert view()["items"][0]["area"] == "Collector"
        for path in ("/", "/home.js", "/history.js", "/inventory", "/api/history?name=Web"):
            assert _request(server, "GET", path)[0] == 200, path
        assert _request(server, "GET", "/api/history?name=nope")[0] == 404
    finally:
        server.shutdown()
        server.server_close()


def test_home_apps():
    db = fresh_db()
    for name, target in (("Web", "127.0.0.1:8080"), ("Secure", "https://192.0.2.5"), ("Postgres", "127.0.0.1:5432"), ("Path", "http://192.0.2.6:80/app")):
        db.add_service(name, target)
    db.record_service_check("Web", "down", "test", utcnow())
    db.set_meta("media", json.dumps({"apps": {"radarr": {"label": "Radarr", "url": "http://127.0.0.1:7878", "error": ""},
                                              "sonarr": {"label": "Sonarr", "url": "http://127.0.0.1:8080", "error": ""}}, "items": [], "recent": [], "speed": 0}))
    server = _serve(AppConfig(db=db))
    try:
        shown = lambda: {a["name"]: a for a in json.loads(_request(server, "GET", "/api/home")[1])["apps"]}
        # A database has no page, and Sonarr here is the same address as Web: NOT listed.
        assert list(shown()) == ["Path", "Radarr", "Secure", "Web"]
        assert shown()["Web"]["status"] == "down" and shown()["Web"]["url"] == "http://127.0.0.1:8080"
        db.set_meta("home_hidden_apps", json.dumps(["Web"]))  # as version 0.7.0 kept it
        assert [n for n, a in shown().items() if a["hidden"]] == ["Web"]
        rows = [{"name": "Web", "hidden": False, "group": " My  tools "}, {"name": "Secure", "hidden": True, "group": ""}]
        assert _request(server, "POST", "/api/home/apps", {"apps": rows})[0] == 200
        # Chosen order first. The others follow by name, and none of them goes missing.
        assert list(shown()) == ["Web", "Secure", "Path", "Radarr"]
        assert shown()["Web"]["group"] == "My tools" and [n for n, a in shown().items() if a["hidden"]] == ["Secure"]
        for bad in ("Web", [{"name": 5}], [{"name": "Web"}, {"name": "Web"}], [{"name": "Web", "group": "x" * 41}]):
            assert _request(server, "POST", "/api/home/apps", {"apps": bad})[0] == 400, bad
    finally:
        server.shutdown()
        server.server_close()


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50
SVG = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


def _pages(pages):
    """A small web server. pages: {path: (status, contents or the address to go to)}"""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            status, body = pages.get(self.path, (200, b"<html>every unknown page is the app</html>"))
            self.send_response(status)
            if status == 302:
                self.send_header("Location", body)
                body = b""
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    asked = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.asked, server.address = asked, f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_app_pictures_come_from_the_app_itself():
    other = _pages({"/x.png": (200, PNG)})
    elsewhere = other.address.replace("127.0.0.1", "localhost")  # another host name is another machine
    page = (f'<base href="/ui/"><link rel="icon" href="{elsewhere}/x.png" sizes="512x512"><link rel="shortcut icon" href="small.png" sizes="16x16">'
            '<link rel="apple-touch-icon" href="touch.png">').encode()
    server = _pages({"/": (302, "/login"), "/login": (401, page), "/ui/touch.png": (200, PNG + b"touch"), "/ui/small.png": (200, PNG)})
    try:
        # It follows the app to its login page, takes the larger picture, and asks nobody else.
        assert apps.find_icon(server.address) == ("image/png", PNG + b"touch") and other.asked == []
        bare = _pages({"/favicon.ico": (200, b"\x00\x00\x01\x00rest")})
        assert apps.find_icon(bare.address + "/some/page")[0] == "image/x-icon"
        none = _pages({"/": (302, elsewhere + "/")})
        assert apps.find_icon(none.address) is None and other.asked == []
        for extra in (bare, none):
            extra.shutdown()
            extra.server_close()
    finally:
        for each in (server, other):
            each.shutdown()
            each.server_close()
    assert apps.picture_type(SVG) == "image/svg+xml"
    for text in (b"<html><body><svg></svg>", b"", b"GIF", b"MZ\x00<svg"):
        assert apps.picture_type(text) == "", text


def test_app_pictures_are_kept_and_can_be_replaced():
    import base64

    db = fresh_db()
    for name in ("Web", "Other"):
        db.add_service(name, f"127.0.0.1:{8080 + len(name)}")
        db.record_service_check(name, "up", "test", utcnow())
    asked = []

    def find(url):
        asked.append(url)
        return ("image/svg+xml", SVG) if answers else None

    answers = True
    assert apps.update_icons(db, find=find) == 2 and apps.update_icons(db, find=find) == 0  # not every time
    answers = False
    assert apps.update_icons(db, _later(60 * 24 * 8), find) == 2
    icons = lambda: {a["name"]: a for a in apps.app_links(db)}
    assert icons()["Web"]["icon"]  # an app without an answer keeps the picture it had
    server = _serve(AppConfig(db=db))
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        conn.request("GET", "/api/apps/icon?name=Web")
        response = conn.getresponse()
        headers = dict(response.getheaders())
        assert response.status == 200 and response.read() == SVG
        conn.close()
        # The drawing holds a script. Opened by itself, it must NOT run.
        policy = headers["Content-Security-Policy"]
        assert "sandbox" in policy and "default-src 'none'" in policy and "script-src" not in policy
        assert headers["X-Content-Type-Options"] == "nosniff" and headers["Content-Type"] == "image/svg+xml"
        post = lambda data: _request(server, "POST", "/api/apps/icon", data)[0]
        text = lambda data: base64.b64encode(data).decode()
        assert post({"name": "Web", "data": text(PNG)}) == 200 and icons()["Web"]["own_icon"]
        answers = True
        apps.update_icons(db, _later(60 * 24 * 30), find)
        assert db.icon("Web") == ("image/png", PNG)  # one chosen by hand is never replaced
        assert post({"name": "Web", "data": text(b"<html>")}) == 400 and post({"name": "Web", "data": "%"}) == 400
        assert post({"name": "Web", "data": text(PNG + b"0" * apps.MAX_ICON)}) == 400
        assert post({"name": "None", "data": text(PNG)}) == 404
        assert post({"name": "Web", "remove": True}) == 200 and not icons()["Web"]["icon"]
        assert _request(server, "GET", "/api/apps/icon?name=Web")[0] == 404 and db.take_meta("request_icons")
    finally:
        server.shutdown()
        server.server_close()
    db.remove_service("Other")
    apps.update_icons(db, find=find)
    assert set(db.icon_sources()) == {"Web"}


def test_calendar_and_what_is_playing():
    import fake_apps

    db = fresh_db()
    fake = fake_apps.FakeApps()
    server = _serve(AppConfig(db=db))
    get = lambda path: json.loads(_request(server, "GET", path)[1])
    try:
        assert get("/api/calendar") is None and get("/api/home")["coming"] is None and get("/api/home")["playing"] is None
        env = {"CC_PLEX_KEY": fake_apps.KEY, "CC_PLEX_URL": fake.urls["plex"]}
        for kind in media.ARRS:
            env |= {f"CC_{kind.upper()}_KEY": fake_apps.KEY, f"CC_{kind.upper()}_URL": fake.urls[kind]}
        collector = Collector(db=db, apps=media.load_apps(env))
        collector._calendar()
        collector._playing()
        events = get("/api/calendar")["events"]
        # The cinema date is long gone, so the movie is listed twice, NOT three times.
        assert sorted((e["app"], e["note"]) for e in events) == [
            ("lidarr", "More Songs"), ("radarr", "Digital release"), ("radarr", "On disc"),
            ("sonarr", "S02E01 Part 1"), ("sonarr", "S02E02 Part 2"), ("sonarr", "S02E08 Part 8")]
        assert all(("at" in e) == (e["app"] == "sonarr") for e in events)  # only TV has a time of day
        assert [e["have"] for e in events if e["app"] == "sonarr"] == [True, False, False]
        assert "On disc" not in {e["note"] for e in get("/api/home")["coming"]}  # that is 40 days away
        playing = get("/api/home")["playing"]
        assert [(p["title"], p["user"], p["player"], p["state"], p["percent"], p["converting"]) for p in playing["items"]] == [
            ("Example Show S02E01", "Sam", "Living room", "playing", 25, True), ("Morning Tide (2031)", "Alex", "Plex Web", "paused", 90, False)]
        asked = len(fake.requests)
        collector._calendar()
        assert len(fake.requests) == asked  # not again so soon
        # One that does not answer keeps its dates, and the others go on.
        fake.answers["radarr"]["calendar"] = (302, "/elsewhere")
        fake.answers["sonarr"]["calendar"] = []
        fake.answers["plex"]["/status/sessions"] = (302, "/elsewhere")
        collector._calendar_at = 0
        collector._calendar()
        collector._playing()
        assert {e["app"] for e in get("/api/calendar")["events"]} == {"radarr", "lidarr"}
        assert get("/api/home")["playing"]["error"] and fake_apps.KEY not in json.dumps(db.all_meta())
        assert _request(server, "POST", "/api/home/refresh", {})[0] == 202
        fake.requests.clear()
        collector._requests()  # an open Home page gets fresh numbers, without asking every app
        assert {r[0] for r in fake.requests} == {"plex"} and not db.take_meta("request_home")
        assert not Path("/proc/stat").exists() or any(h["source"] == "local" for h in db.list_hosts())
        assert _request(server, "GET", "/calendar")[0] == 200 and _request(server, "GET", "/calendar.js")[0] == 200
    finally:
        fake.close()
        server.shutdown()
        server.server_close()


OBS = [1588948614, 0.18, 0.22, 0.27, 144, 6, 1017.57, 22.37, 50.26, 328, 0.03, 3, 0.0, 0, 0, 0, 2.410, 1]


def _obs(ago=0, serial="ST-00000512", now=None, **values):
    import time

    row = list(OBS)
    row[0] = int(now or time.time()) - 60 * ago
    for index, value in values.items():
        row[int(index[1:])] = value
    return json.dumps({"serial_number": serial, "type": "obs_st", "hub_sn": "HB-00013030", "obs": [row]}).encode()


def test_weather_from_the_station():
    import socket
    import time

    from command_center import weather

    for bad in (b"", b"[]", b"5", b'{"type": "rapid_wind", "ob": [1, 2, 3]}', b'{"type": "obs_st", "obs": []}', b"\xff", b"[" * 5000,
                _obs(_7=None), _obs(_7=900), b'{"type": "obs_st", "obs": [[1, 2]]}'):
        assert weather.read_announcement(bad) is None, bad[:60]
    assert weather.feels_like(0, 50, 5) < -4 and weather.feels_like(33, 70, 1) > 40 and weather.feels_like(20, 50, 2) == 20
    db = fresh_db()
    view = lambda later=0: weather.overview(db.all_meta(), _later(later))
    assert view() is None
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    stop = threading.Event()
    weather.Weather(db, port=port).start(stop)
    assert view()["message"].startswith("Listening") and view(5)["message"] == "Nothing was heard from your Tempest hub."
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for _ in range(50):
            sender.sendto(b"nonsense", ("127.0.0.1", port))
            sender.sendto(_obs(), ("127.0.0.1", port))
            time.sleep(0.1)
            if view()["current"]:
                break
    finally:
        stop.set()
        sender.close()
    assert view()["current"]["temp"] == 22.37 and view()["current"]["humidity"] == 50.26 and not view()["current"]["raining"]
    assert view(15)["current"] is None  # old weather is not shown as if it were now


def test_rain_is_added_up_over_a_day():
    from command_center import weather

    db = fresh_db()
    start = _later(0).timestamp()  # one clock reading, so a slow machine cannot change what is a repeat
    add = lambda ago, rain, serial="": weather.add_reading(db, weather.read_announcement(_obs(ago, now=start, _12=rain, _13=1)), serial)
    total = lambda: json.loads(db.all_meta()["weather_station"])["rain_day"]
    assert add(60 * 30, 9) and add(60 * 20, 1) and add(2, 0.5) and add(1, 0.25)
    assert total() == 1.75  # the rain of 30 hours ago is NOT in it
    assert not add(1, 0.25) and not add(5, 3) and total() == 1.75  # heard twice, or late
    assert not add(0, 1, "ST-other") and add(0, 1, "st-00000512")


def test_forecast_and_its_errors():
    from command_center import weather

    import time
    days = [{"day_num": n, "month_num": 1, "conditions": "Clear", "icon": "clear-day", "air_temp_high": 8.4, "air_temp_low": -4.7,
             "precip_probability": 10} for n in range(1, 11)]
    now = {"time": int(time.time()), "conditions": "Clear", "icon": "clear-night", "air_temperature": 0.5, "feels_like": -2.0,
           "relative_humidity": 70, "wind_avg": 1.4, "wind_gust": 2.0, "wind_direction": 200}
    pages = {"/stations?token=secret0token": (200, json.dumps({"stations": [{"station_id": 77}]}).encode())}
    server = _pages(pages)
    path = ("/better_forecast?station_id=77&token=secret0token&units_temp=c&units_wind=mps&units_pressure=mb&units_precip=mm&units_distance=km")
    pages[path] = (200, json.dumps({"current_conditions": now, "forecast": {"daily": days}}).encode())
    db = fresh_db()
    source = weather.Weather(db, token="secret0token", base=server.address)
    view = lambda later=0: weather.overview(db.all_meta(), _later(later))
    try:
        db.set_meta("weather_since", utcnow())
        source.update()
        assert view()["current"]["temp"] == 0.5 and view()["current"]["feels"] == -2 and len(view()["days"]) == 6
        weather.add_reading(db, weather.read_announcement(_obs()))
        assert view()["current"]["temp"] == 22.37 and view()["conditions"] == "Clear"  # the station itself comes first
        asked = len(server.asked)
        source.update()
        assert len(server.asked) == asked  # not every time
        for answer, text in (((401, b"{}"), "CC_TEMPEST_TOKEN"), ((302, "/other"), "error 302"), ((200, b"<html>"), "forecast"),
                             ((200, b'{"forecast": 5}'), "not understood")):
            pages[path] = answer
            source._asked_at = 0
            source.update()
            error = json.loads(db.all_meta()["weather_forecast"])["error"]
            assert text in error and "secret0token" not in error, error
        assert view()["days"] and view(60 * 7)["days"] == []  # the last forecast stays for a few hours
        assert "secret0token" not in repr(source) and "secret0token" not in json.dumps(db.all_meta())
    finally:
        server.shutdown()
        server.server_close()
    weather.forget(db)
    assert view() is None


def test_indexers_and_photos():
    import fake_apps

    from command_center import slides

    db = fresh_db()
    fake = fake_apps.FakeApps()
    server = _serve(AppConfig(db=db))
    view = lambda: json.loads(_request(server, "GET", "/api/home")[1])
    env = {f"CC_{k}_{w}": v for k in ("PROWLARR", "IMMICH") for w, v in (("KEY", fake_apps.KEY), ("URL", fake.urls[k.lower()]))}
    try:
        collector = Collector(db=db, apps=media.load_apps(env))
        collector._media()
        collector._slides()
        assert [(i["name"], i["on"], bool(i["until"])) for i in view()["indexers"]["list"]] == [
            ("First Index", True, False), ("Second Index", True, True), ("Third Index", False, False)]  # a failure that is over does not count
        photos = view()["photos"]
        assert photos["library"] == {"photos": 45904, "videos": 793, "size": 5 * 10**11, "people": 3} and len(photos["slides"]) == 3
        assert fake.bodies[-1]["visibility"] == "timeline" and "albumIds" not in fake.bodies[-1]  # never archived or locked ones
        name = photos["slides"][0]["file"]
        status, body = _request(server, "GET", f"/api/slides/{name}")
        assert status == 200 and body.startswith(b"\xff\xd8\xff")
        for bad in ("../test.db", "..%2Ftest.db", "", "nope"):
            assert _request(server, "GET", f"/api/slides/{bad}")[0] == 404, bad
        sent = len(fake.bodies)
        collector._slides()
        assert len(fake.bodies) == sent  # once an hour
        # An album, and the photos that are no longer used are deleted.
        fake.answers["immich"]["/api/search/random"].pop()
        collector.photo_album = "family"
        collector._slides()
        assert fake.bodies[-1]["albumIds"] == ["11111111-aaaa"] and len(list(slides.folder(db).iterdir())) == 2
        collector.photo_album = "Nothing"
        collector._slides()
        assert "no album named Nothing" in view()["photos"]["error"] and len(view()["photos"]["slides"]) == 2
        # A key that may not see the whole server still counts its own photos.
        del fake.answers["immich"]["/api/server/statistics"]
        fake.answers["prowlarr"]["/api/v1/indexer"] = (302, "/login")
        collector._media()
        assert view()["photos"]["library"]["photos"] == 12 and view()["photos"]["library"]["people"] is None
        assert view()["indexers"]["error"] and len(view()["indexers"]["list"]) == 3
        assert fake_apps.KEY not in json.dumps(view()) and fake_apps.KEY not in json.dumps(db.all_meta())
        Collector(db=db)._slides()  # Immich was taken out of the settings
        assert not slides.folder(db).exists() and _request(server, "GET", f"/api/slides/{name}")[0] == 404
    finally:
        fake.close()
        server.shutdown()
        server.server_close()


def test_what_keeps_a_machine_busy():
    import socket

    from command_center import busy, health
    from command_center.alerts import note_busy

    if not sys.platform.startswith("linux"):
        return
    folder = Path(tempfile.mkdtemp())
    first, second, own = "a" * 64, "b" * 64, "0::/"
    asked = []

    def stats(cpu, disk):
        io = [{"major": m, "minor": 0, "op": op, "value": disk / 2} for m in (8, 9) for op in ("read", "write")]  # a RAID and its drive
        return {"cpu_stats": {"cpu_usage": {"total_usage": cpu}}, "memory_stats": {"usage": 3e9, "stats": {"inactive_file": 1e9}},
                "blkio_stats": {"io_service_bytes_recursive": io}}

    where = str(folder / "docker.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(where)
    server.listen(20)
    cores = os.cpu_count() or 1

    def answer():
        rounds = {}
        while True:
            try:
                conn = server.accept()[0]
            except OSError:
                return
            path = conn.recv(5000).decode().split()[1]
            asked.append(path)
            if path == "/containers/json":
                data = [{"Id": first, "Names": ["/photo-ai"]}, {"Id": second, "Names": ["/quiet"]}, {"Id": "../evil", "Names": ["/x"]}]
            else:
                rounds[path] = rounds.get(path, 0) + 1
                data = stats(rounds[path] * 0.1 * cores * 1e9, rounds[path] * 1e7) if first in path else stats(5, 0)
            body = json.dumps(data).encode()
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
            conn.close()

    threading.Thread(target=answer, daemon=True).start()
    try:
        # A real machine, such as the one that runs these tests on GitHub, lists its own programs here too.
        containers = lambda data: [t for t in data["tasks"] if t["kind"] == "container"]
        found = busy.measure(True, 0.2, where=where)
        task, = containers(found)
        assert task["name"] == "photo-ai" and 0 < task["cpu"] < 51 and task["memory"] == 2e9
        # Each round adds 10 MB and a tenth of a second, however slow this machine is.
        # So that is 1 MB for each percent, and it would be 2 MB if both devices were added up.
        assert 0.9e6 < task["disk"] / task["cpu"] < 1.1e6
        assert not any("evil" in p for p in asked) and "quiet" not in {t["name"] for t in found["tasks"]}
        assert busy.measure(True, 0.01, where=str(folder / "nothing")) is not None  # no Docker, no crash
    finally:
        server.close()

    # Programs of the machine itself, from a made-up /proc.
    def program(pid, name, group):
        (folder / str(pid)).mkdir(exist_ok=True)
        (folder / str(pid) / "comm").write_text(name)
        (folder / str(pid) / "cgroup").write_text(group)
        (folder / str(pid) / "stat").write_text(f"{pid} ({name}) S " + "0 " * 10 + "300 200 " + "0 " * 20)

    program(7, "kthreadd", "0::/../..")
    assert busy.read_programs(folder) is None  # inside a container only its own are visible
    for row in ((2, "kthreadd", "0::/../.."), (30, "md0_raid (5) x", "0::/../.."), (31, "kworker/3:1", "0::/../.."),
                (32, "python", f"0::/../{first}"), (33, "python", own)):
        program(*row)
    (folder / "self").mkdir()
    (folder / "self" / "cgroup").write_text(own)
    names = {p["name"]: p["cpu"] for p in busy.read_programs(folder).values()}
    assert set(names) == {"kthreadd", "md0_raid (5) x", "kworker"} and names["kworker"] == 500 / os.sysconf("SC_CLK_TCK")

    # A machine that stays busy is mentioned on the Home page, and one that only peaks is not.
    db = fresh_db()
    report = lambda cpu: health.clean_report({"name": "NAS", "cpu": cpu, "volumes": [], "busy": {"wait": 5, "tasks": [
        {"name": "photo-ai\n", "kind": "container", "cpu": 61, "memory": 1, "disk": 2}, {"name": "x", "kind": "odd"}, 5]}})
    assert report(5)["busy"]["tasks"] == [{"name": "photo-ai", "kind": "container", "cpu": 61, "memory": 1, "disk": 2}]
    Collector(db=db).announce()
    texts = lambda: [i["text"] for i in home.overview(db)["items"]]
    db.save_host(report(95), "local", utcnow())
    note_busy(db, _later(-40))
    note_busy(db)
    assert texts() == ["NAS has been busy for 40 minutes. Most of the work: photo-ai (61%)"] and db.open_alerts() == {}
    db.save_host(report(20), "local", utcnow())
    note_busy(db)
    db.save_host(report(95), "local", utcnow())
    note_busy(db)
    assert texts() == []


def _disk_report(name, used, cpu=10, size=1000, **more):
    from command_center import health

    return health.clean_report({"name": name, "cpu": cpu, "memory_used": 1, "memory_total": 4, "cpu_temp": 40, "volumes": [
        {"name": "volume1", "total": size * 1e9, "used": used * 1e9, "free": (size - used) * 1e9, "percent": 100 * used / size}]} | more)


def test_trends_and_when_a_disk_is_full():
    from command_center import trends

    db = fresh_db()
    now = _later(0).replace(hour=12, minute=0, second=0, microsecond=0)
    at = lambda days: (now - timedelta(days=days)).isoformat(timespec="seconds")
    # 20 days with 10 GB more each day, and one big copy of 100 GB that was deleted the next day.
    for day in range(20, -1, -1):
        for hour in (6, 3, 0):
            used = 600 - 10 * day + (100 if day == 9 else 0)
            db.save_host(_disk_report("NAS", used, cpu=20 if hour else 50), "local", (now - timedelta(days=day, hours=hour)).isoformat(timespec="seconds"))
            trends.record(db)
    trends.record(db)  # the same report again is not counted twice
    disk, = trends.forecasts(db, now)
    assert 9.9e9 < disk["pace"] < 10.1e9 and disk["full_in"] == 40 and disk["week"] == 70e9  # the one big copy does NOT change the pace
    assert "in about 6 weeks" in trends.soon_full(db, now)[0]["text"]
    count = lambda: [tuple(r) for r in _rows(db, "SELECT hourly, COUNT(*) FROM host_samples GROUP BY hourly ORDER BY hourly")]
    assert count() == [(0, 63)]
    trends.tidy(db, now)
    trends.tidy(db, now)
    assert count() == [(0, 10), (1, 53)]  # only the last three days are kept in full, and nothing is lost
    assert trends.forecasts(db, now)[0]["full_in"] == 40
    week = trends.series(db, "week", now)["hosts"][0]["points"]
    assert len(week) == 22 and {p[1] for p in week} == {20, 50} and week[0][2:] == [25, 40]
    assert len(trends.series(db, "day", now)["hosts"][0]["points"]) == 4
    try:
        trends.series(db, "century", now)
        raise AssertionError("an unknown range")
    except ValueError:
        pass
    trends.tidy(db, now + timedelta(days=500))
    assert count() == []
    # Too little history, a disk that gets emptier, and one that was replaced by a larger one.
    for days, used, size, full in ((range(3, -1, -1), lambda d: 600 - 10 * d, lambda d: 1000, None),
                                   (range(20, -1, -1), lambda d: 300 + 10 * d, lambda d: 1000, None),
                                   (range(20, -1, -1), lambda d: 500 - 10 * d, lambda d: 1000 if d > 3 else 4000, None)):
        db.forget_host("NAS")
        for day in days:
            db.save_host(_disk_report("NAS", used(day), size=size(day)), "local", at(day))
            trends.record(db)
        assert trends.forecasts(db, now)[0]["full_in"] is full
    assert [trends.in_words(d) for d in (0.5, 1, 5, 20, 90)] == ["within a day", "in about 1 day", "in about 5 days", "in about 3 weeks", "in about 3 months"]


def _rows(db, sql):
    with db.connect() as conn:
        return conn.execute(sql).fetchall()


def _certificate(start, end, issuer=b"Some CA", subject=b"host", version=True):
    """Only the parts of a certificate that are read, in the real format."""
    def item(kind, *parts):
        data = b"".join(parts)
        size = bytes([len(data)]) if len(data) < 128 else b"\x82" + len(data).to_bytes(2, "big")
        return bytes([kind]) + size + data

    when = lambda t: item(0x17, t[2:].encode()) if t < "2050" else item(0x18, t.encode())
    return item(0x30, item(0x30, item(0xA0, item(2, b"\x02")) if version else b"", item(2, b"\x01"), item(0x30, b""), item(0x30, issuer),
                           item(0x30, when(start), when(end)), item(0x30, subject), item(0x30, b"k" * 300)), item(0x30, b""))


def test_certificates():
    from command_center import certificates

    read = certificates.read_certificate
    found = read(_certificate("20310101000000Z", "20310401000000Z"))
    assert found == {"from": "2031-01-01T00:00:00+00:00", "until": "2031-04-01T00:00:00+00:00", "own": False}
    assert read(_certificate("20310101000000Z", "20610401000000Z", version=False))["until"].startswith("2061")
    assert read(_certificate("19990101000000Z", "20310401000000Z", b"x", b"x")) == {
        "from": "1999-01-01T00:00:00+00:00", "until": "2031-04-01T00:00:00+00:00", "own": True}
    good = _certificate("20310101000000Z", "20310401000000Z")
    for bad in (b"", b"0", good[:40], b"\x30\x84\xff\xff\xff\xff", b"<html>" * 50, good.replace(b"Z", b"?")):
        try:
            read(bad)
            raise AssertionError(bad[:20])
        except ValueError:
            pass
    db = fresh_db()
    for name, target in (("Site", "https://192.0.2.5"), ("Panel", "https://192.0.2.5:9443/x"), ("Plain", "http://192.0.2.6"), ("Dead", "https://192.0.2.7")):
        db.add_service(name, target)
    left, asked = {443: 10, 9443: 3}, []

    def ask(host, port):
        asked.append((host, port))
        if host.endswith("7"):
            raise OSError("no answer")
        return {"from": _later(-60 * 24 * 80).isoformat(), "until": _later(60 * 24 * left[port] + 5).isoformat(), "own": port == 9443}

    certificates.update(db, ask=ask)
    assert sorted(asked) == [("192.0.2.5", 443), ("192.0.2.5", 9443), ("192.0.2.7", 443)]
    certificates.update(db, ask=ask)
    assert len(asked) == 3  # not every round
    assert [(c["name"], c["days"], c["soon"]) for c in certificates.listed(db.all_meta())] == [("Panel", 3, True), ("Site", 10, True)]
    Collector(db=db).announce()
    from command_center.alerts import update_certificate_alerts

    update_certificate_alerts(db)
    assert [k.split("|")[0] for k in db.open_alerts()] == ["certificate:Site"]  # NOT the one that a device made for itself
    assert home.overview(db)["items"][0]["area"] == "Certificate"
    sent = []
    alerter = type("A", (), {"send": lambda self, title, text: sent.append((title, text))})()
    deliver(db, alerter)
    deliver(db, alerter)
    assert len(sent) == 1 and sent[0][0] == "Reminder"
    left[443] = 89  # it was renewed
    certificates.update(db, _later(60 * 13), ask)
    deliver(db, alerter)
    assert len(sent) == 1 and db.open_alerts() == {}
    db.remove_service("Site")
    certificates.update(db, ask=ask)
    assert set(json.loads(db.all_meta()["certificates"])) == {"Panel", "Dead"}


def test_weekly_summary():
    from command_center import summary, trends

    assert summary.parse_weekday("Sun") == summary.parse_weekday(" sunday ") == "sunday" and summary.parse_weekday("0") == ""
    for bad in ("x", "t", "1", "someday"):
        try:
            summary.parse_weekday(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    db = fresh_db()
    assert summary.week(db) == []
    now = _later(0)
    at = lambda minutes: (now - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    for name in ("Web", "Other"):
        db.add_service(name, "127.0.0.1:1")
    for ago, status in ((600, "up"), (500, "down"), (490, "down"), (400, "up")):
        db.record_service_check("Web", status, "x", at(ago))
    for day in range(10, -1, -1):
        db.save_host(_disk_report("NAS", 900 - 10 * day), "local", at(60 * 24 * day))
        trends.record(db)
    register.put(db, {"name": "Old switch", "warranty_end": (now + timedelta(days=9)).date().isoformat()})
    lines = {line["area"]: line for line in summary.week(db, now)}
    assert lines["Outages"]["text"] == "1 outage of 1 service or device. Web dropped out most: 1 time."
    assert lines["Disks"]["text"] == "NAS volume1: 70 GB more than a week ago, 90% full. Full in about 10 days at this pace." and lines["Disks"]["level"] == "check"
    assert "Old switch" in lines["Warranty"]["text"]
    sent = []
    alerter = type("A", (), {"send": lambda self, title, text: sent.append(text)})()
    broken = type("A", (), {"send": lambda self, title, text: (_ for _ in ()).throw(OSError())})()
    sunday = datetime(2031, 1, 5, 9, 1, tzinfo=timezone.utc)
    send = lambda when, by=alerter, day="sunday": summary.send_when_due(db, by, day, when)
    assert not send(sunday - timedelta(hours=1)) and not send(sunday + timedelta(days=1)) and not send(sunday, day="") and not send(sunday, None)
    assert not send(sunday, broken) and send(sunday) and not send(sunday + timedelta(hours=3)) and len(sent) == 1
    assert send(sunday + timedelta(days=7))


def test_labels_and_codes():
    from command_center import qr

    # A known example, worked out in many tutorials: these are its correction bytes.
    assert qr._correction([32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17], 10) == [196, 35, 39, 119, 235, 215, 231, 226, 93, 23]
    assert qr._remainder(0b00101, 0x537, 10) ^ (5 << 10) ^ 0x5412 == 0b100000011001110  # the table in the standard
    assert 7 << 12 | qr._remainder(7, 0x1F25, 12) == 0b000111110010010100
    assert [len(qr.matrix("x" * n)) for n in (1, 14, 15, 84, 213)] == [21, 21, 25, 37, 57]
    try:
        qr.matrix("x" * 214)
        raise AssertionError("too long")
    except ValueError:
        pass
    db = fresh_db()
    asset = register.put(db, {"name": "NAS"})
    server = _serve(AppConfig(db=db))
    get = lambda path: _request(server, "GET", path)
    try:
        status, body = get(f"/api/qr/{asset['id']}?base=http://192.168.1.5:80")
        assert status == 200 and (body.encode() if isinstance(body, str) else body) == qr.svg(f"http://192.168.1.5:80/inventory?asset={asset['id']}")
        for path in (f"/api/qr/{asset['id']}?base=javascript:alert(1)", f"/api/qr/{asset['id']}", "/api/qr/nope?base=http://x", f"/api/qr/{asset['id']}?base=http://x/%3Cb"):
            assert get(path)[0] == 404, path
        for path in ("/labels", "/labels.js", "/trends", "/trends.js", "/api/trends", "/api/trends?range=year"):
            assert get(path)[0] == 200, path
        assert get("/api/trends?range=century")[0] == 400
    finally:
        server.shutdown()
        server.server_close()


def _fake_nas(folder, cached=False):
    """/sys and /proc of a NAS with six spinning drives in volume1 and two SSDs: as volume2, or as a cache."""
    block = folder / "sys" / "block"

    def drive(name, rotational, part):
        (block / name / "queue").mkdir(parents=True)
        (block / name / "slaves").mkdir()
        (block / name / part).mkdir()
        (block / name / "device").mkdir()
        (block / name / "queue" / "rotational").write_text(f"{rotational}\n")
        (block / name / "size").write_text(str(4 * 10**12 // 512))
        (block / name / "device" / "model").write_text("EXAMPLE  4000 ")

    def layer(name, *below):
        for each in below:
            (block / name / "slaves" / each).mkdir(parents=True)

    for letter in "abcdef":
        drive(f"sd{letter}", 1, f"sd{letter}4")
    for n in (0, 1):
        drive(f"nvme{n}n1", 0, f"nvme{n}n1p4")
    drive("sdg", 0, "sdg1")  # too small: the one that the NAS starts from
    (block / "sdg" / "size").write_text(str(8 * 10**9 // 512))
    layer("md1", *(f"sd{x}4" for x in "abcdef"))
    layer("md2", "nvme0n1p4", "nvme1n1p4")
    if cached:
        layer("dm-0", "md1", "md2")
    (folder / "proc" / "self").mkdir(parents=True)
    host = folder / "host"
    lines = [f"/dev/root {host} ext4 ro 0 0", f"/dev/{'dm-0' if cached else 'md1'} {host}/volume1 btrfs ro 0 0"]
    lines += [] if cached else [f"/dev/md2 {host}/volume2 ext4 ro 0 0"]
    (folder / "proc" / "self" / "mounts").write_text("\n".join(lines))
    for path in ("volume1/Docker/radarr/config", "volume1/Media", "volume2/Apps/db", "share"):
        (host / path).mkdir(parents=True, exist_ok=True)
    return block.parent, folder / "proc", host


def _diskstats(proc, **drives):
    """drives: {name: (requests, milliseconds waited, milliseconds busy)}"""
    (proc / "diskstats").write_text("".join(f" 8 0 {n} {r} 0 0 {w} 0 0 0 0 0 {b} 0 0 0\n" for n, (r, w, b) in drives.items()))


def _volumes(cached=False):
    return [{"name": "volume1", "source": "/dev/dm-0" if cached else "/dev/md1", "total": 20e12, "used": 9e12, "free": 11e12, "percent": 45.0, "raid": None}] + (
        [] if cached else [{"name": "volume2", "source": "/dev/md2", "total": 1e12, "used": 1e11, "free": 9e11, "percent": 10.0, "raid": None}])


def test_drives_and_what_they_are_used_for():
    from command_center import drives, health
    from command_center.drives import note_slow

    sys_root, proc, host = _fake_nas(Path(tempfile.mkdtemp()))
    found = _volumes()
    drives.describe_volumes(found, sys_root)
    assert [(v["kind"], len(v["drives"])) for v in found] == [("hdd", 6), ("ssd", 2)]
    meter = drives.Meter(proc, sys_root)
    _diskstats(proc, **{f"sd{x}": (1000, 5000, 9000) for x in "abcdef"}, nvme0n1=(1, 1, 1))
    first = {d["name"]: d for d in meter.read(found, 100)}
    assert set(first) == {*(f"sd{x}" for x in "abcdef"), "nvme0n1", "nvme1n1"}  # NOT the small one
    assert first["sda"]["busy"] is None and first["sda"]["model"] == "EXAMPLE 4000" and first["nvme0n1"]["volumes"] == ["volume2"]
    _diskstats(proc, **{f"sd{x}": (4000, 5000 + 3000 * (200 if x == "d" else 12), 9000 + 150_000) for x in "abcdef"}, nvme0n1=(301, 61, 301))
    second = {d["name"]: d for d in meter.read(found, 400)}
    assert (second["sda"]["ops"], second["sda"]["wait"], second["sda"]["busy"]) == (10.0, 12.0, 50.0) and second["sdd"]["wait"] == 200.0
    _diskstats(proc, sda=(5, 5, 5))
    assert {d["name"]: d for d in meter.read(found, 700)}["sda"]["busy"] is None  # a restart sets the counters back
    assert {d["name"]: d for d in meter.read(found, 1000)}["sda"]["ops"] == 0

    # The same NAS with the SSDs as a cache in front of the spinning drives.
    sys_root2, proc2, _ = _fake_nas(Path(tempfile.mkdtemp()), cached=True)
    cached = _volumes(cached=True)
    drives.describe_volumes(cached, sys_root2)
    assert cached[0]["kind"] == "mixed" and len(cached[0]["drives"]) == 8
    (proc2 / "diskstats").write_text("")
    assert [d["name"] for d in drives.Meter(proc2, sys_root2).read(cached, 1) if d["cache"]] == ["nvme0n1", "nvme1n1"]

    # One drive that stays slow is mentioned after half an hour, and not before.
    db = fresh_db()
    Collector(db=db).announce()
    report = health.clean_report({"name": "NAS", "volumes": found, "drives": list(second.values()), "places": []})
    db.save_host(report, "local", utcnow())
    texts = lambda: [i["text"] for i in home.overview(db)["items"]]
    note_slow(db)
    assert texts() == [] and drives.slow_drives(report) == {"sdd": 16.7}
    db.set_meta("slow_drives", "{}")
    note_slow(db, _later(-31))
    note_slow(db)
    assert len(texts()) == 1 and "drive sdd answers 17 times slower" in texts()[0]
    assert [d["name"] for d in drives.overview(db)[0]["drives"] if d["slow"]] == ["sdd"]
    for drive in report["drives"]:
        drive["wait"] = 12.0
    db.save_host(report, "local", utcnow())
    note_slow(db)
    assert texts() == []
    assert health.clean_report({"name": "Old", "volumes": []})["drives"] is None  # from an older version
    odd = health.clean_report({"name": "Odd", "volumes": [], "drives": [5, {}, {"name": "sda", "volumes": 5}, {"name": "sdb", "busy": "x", "volumes": [1, "v|1"]}],
                               "places": [7, {"app": "a\n", "folder": "/x", "work": "yes"}]})
    assert [(d["name"], d["busy"], d["volumes"]) for d in odd["drives"]] == [("sdb", None, ["v/1"])] and odd["places"][0]["app"] == "a" and not odd["places"][0]["work"]


def test_where_apps_keep_their_files():
    from command_center import drives

    work = lambda inside, outside="/volume1/x": drives.is_work(inside, outside)
    for inside in ("/config", "/var/lib/postgresql/data", "/data/db", "/app/config", "/incomplete", "/downloads/incomplete", "/transcode", "/library/config", "/cache"):
        assert work(inside), inside
    for inside in ("/movies", "/data/media/tv", "/audiobooks", "/downloads", "/photos", "/usr/src/app/upload", "/mnt/stuff"):
        assert not work(inside), inside
    assert work("/app/data", "/share/Docker/app/data") and not work("/books", "/share/Docker/books")
    if not sys.platform.startswith("linux"):
        return  # the rest reads links and mounts as Linux has them
    sys_root, proc, host = _fake_nas(Path(tempfile.mkdtemp()))
    (host / "share" / "Docker").symlink_to("/volume1/Docker")  # as seen by the NAS itself, NOT from the container
    (host / "share" / "Loop").symlink_to("/share/Loop")
    (host / "volume1" / "Docker" / "moved").symlink_to("../../volume2/Apps")
    found = _volumes()
    drives.describe_volumes(found, sys_root)
    mount = lambda source, inside: {"Type": "bind", "Source": source, "Destination": inside}
    rows = [{"Names": ["/radarr"], "Mounts": [mount("/share/Docker/radarr/config", "/config"), mount("/volume1/Media", "/movies"),
                                              mount("/var/run/docker.sock", "/var/run/docker.sock"), mount("/etc/localtime", "/etc/localtime"), mount("/", "/host")]},
            {"Names": ["/photos-db"], "Mounts": [mount("/share/Docker/moved/db", "/var/lib/postgresql/data")]},
            {"Names": ["/odd"], "Mounts": [mount("/share/Loop/x", "/config"), {"Type": "tmpfs"}]}, {"Names": None, "Mounts": None}]
    places = drives.places(rows, found, proc, host)
    assert [(p["app"], p["inside"], p["volume"], p["work"]) for p in places] == [
        ("odd", "/config", "", True), ("photos-db", "/var/lib/postgresql/data", "volume2", True), ("radarr", "/config", "volume1", True), ("radarr", "/movies", "volume1", False)]
    (proc / "self" / "mounts").write_text("/dev/md1 /app/data ext4 rw 0 0")
    assert drives.places(rows, found, proc, host) == []  # the folders of the NAS are not mounted

    machine = {"volumes": found, "places": places, "drives": []}
    assert drives.advice(machine) == ("1 app keeps its settings or temporary files on spinning drives, and volume2 is on SSDs with 900 GB free. "
                                      "Moving those folders there makes the apps faster and the drives quieter.")
    found[1]["free"] = 1e9
    assert drives.advice(machine).endswith("An SSD for those folders would make them faster.")
    machine["drives"] = [{"ssd": True, "cache": False, "volumes": []}]
    assert "an SSD here that no volume uses" in drives.advice(machine)
    machine["drives"] = [{"ssd": True, "cache": True, "volumes": ["volume1"]}]
    assert "are a cache" in drives.advice(machine)
    assert drives.advice(machine | {"places": [p for p in places if p["app"] == "photos-db"]}) == ""


def _place(app, folder, volume="volume1", work=True):
    return {"app": app, "folder": folder, "inside": "/config", "volume": volume, "work": work}


def test_how_to_move_an_app():
    from command_center import drives

    drive = lambda name, volume, ssd=False, cache=False: {"name": name, "ssd": ssd, "cache": cache, "volumes": [volume], "wait": 1, "ops": 1}
    raid = lambda level: {"level": level, "missing": 0, "action": ""}
    volume = lambda name, kind, free, level="raid1": {"name": name, "kind": kind, "free": free, "total": 2e12, "percent": 1, "raid": raid(level) if level else None}
    host = {"name": "NAS", "seen_at": utcnow(), "volumes": [volume("volume1", "hdd", 1e12), volume("volume2", "ssd", 1e11), volume("volume3", "ssd", 9e11), volume("usb", "hdd", 1e12, None)],
            "drives": [drive("sda", "volume1"), drive("nvme0n1", "volume2", True), drive("nvme1n1", "volume3", True), drive("nvme2n1", "volume3", True), drive("sdb", "usb")],
            "shares": [{"path": "/share/Docker", "volume": "volume1"}, {"path": "/share/Media", "volume": "volume2"}, {"path": "/share/Volume2", "volume": "volume2"}],
            "places": [
                _place("films", "/share/Docker/Films/config"), _place("films", "/share/Media/Films", "volume2", False),
                _place("office", "/share/Docker/Office/One/data"), _place("office", "/share/Docker/Office/One/db"),
                _place("office-2", "/share/Docker/Office/Two/db"),
                _place("web", "/share/Docker/Panel/config"), _place("worker", "/share/Docker/Panel/config"),
                _place("tunnel", "/share/Docker/Tunnel/token.txt"), _place("loader", "/share/Docker/Loader/config"), _place("loader", "/share/Docker/Loader/complete", work=False),
                _place("hidden", "/volume1/.@plugins/docker-ce/docker_lib/volumes/x_db/_data"),
                _place("flat", "/volume1/settings/flat"), _place("done", "/share/Volume2/Docker/done/config", "volume2")]}
    plans = {m["app"]: m for m in drives.moves(host)}
    # Each app's whole folder, and NEVER one that holds another app.
    assert {a: m["roots"] for a, m in plans.items()} == {
        "films": ["/share/Docker/Films"], "office": ["/share/Docker/Office/One"], "office-2": ["/share/Docker/Office/Two"], "web": ["/share/Docker/Panel"],
        "worker": ["/share/Docker/Panel"], "tunnel": ["/share/Docker/Tunnel"], "loader": ["/share/Docker/Loader"], "hidden": [], "flat": ["/volume1/settings/flat"]}
    # They keep their place below the Docker folder, and anything else gets a name that cannot clash.
    assert [plans[a]["names"] for a in ("films", "office", "flat")] == [["Films"], ["Office/One"], ["flat-flat"]]
    assert plans["web"]["with"] == ["worker"] and plans["films"]["with"] == [] and plans["hidden"]["own"] == 1
    assert plans["loader"]["media"] and plans["loader"]["folders"] == ["/share/Docker/Loader/complete", "/share/Docker/Loader/config"] and not plans["films"]["media"]
    # RAID 1 with a single drive, as some NAS boxes call it, protects nothing.
    assert [(t["volume"], t["folder"], t["protected"]) for t in drives.targets(host)] == [
        ("volume3", "/volume3/Docker", True), ("volume2", "/share/Volume2/Docker", False)]
    assert [drives.protected(host, v) for v in host["volumes"]] == [False, False, True, False]
    assert drives.protected(host | {"drives": None}, host["volumes"][0]) is None
    cached = host | {"drives": [drive("sda", "volume1"), drive("nvme0n1", "volume1", True, True)]}
    assert drives.protected(cached, host["volumes"][0]) is False  # a cache is NOT a second copy
    db = fresh_db()
    from command_center import health

    db.save_host(health.clean_report(host | {"left": ["/share/Docker/Old.old", 5], "volumes": [v | {"used": 1} for v in host["volumes"]]}), "local", utcnow())
    seen, = drives.overview(db)
    assert seen["done"] == 1 and len(seen["moves"]) == 9 and seen["left"] == ["/share/Docker/Old.old"] and seen["volumes"][2]["drives"] == 2

    if sys.platform.startswith("linux"):
        sys_root, proc, root = _fake_nas(Path(tempfile.mkdtemp()))
        (root / "share" / "Docker").symlink_to("/volume1/Docker")
        (root / "share" / "Volume2").symlink_to("/volume2")
        (root / "volume1" / "Docker" / "radarr.old").mkdir()
        found = _volumes()
        drives.describe_volumes(found, sys_root)
        shares, left = drives.shared_folders(found, proc, root)
        assert shares == [{"path": "/share/Docker", "volume": "volume1"}, {"path": "/share/Volume2", "volume": "volume2"}]
        assert left == ["/share/Docker/radarr.old"]
        assert drives.shared_folders(found, proc, root / "nothing") == ([], [])


def test_restoring_a_backup():
    from command_center.backup import backup_bytes

    old, new = fresh_db(), fresh_db()
    register.put(old, {"name": "From the old NAS"})
    old.add_service("Web", "127.0.0.1:1")
    old.set_meta("home_apps", json.dumps([{"name": "Web", "hidden": False, "group": "Tools"}]))
    old.set_meta("scan_networks", json.dumps(["192.168.9.0/24"]))
    with old.connect() as conn:
        conn.execute("DROP TABLE host_samples")  # as an older version left it
    good = backup_bytes(Path(old.path))
    register.put(new, {"name": "Made by mistake"})
    Collector(db=new, interval=60).announce()
    new.set_meta("weather_since", utcnow())
    folder = Path(new.path).parent
    server = _serve(AppConfig(db=new))

    def send(data, kind="application/vnd.sqlite3"):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=20)
        conn.request("POST", "/api/restore", data, {"Content-Type": kind})
        response = conn.getresponse()
        answer = response.status, json.loads(response.read())
        conn.close()
        return answer

    def other(sql):
        path = folder / "other"
        path.unlink(missing_ok=True)
        path.write_bytes(good)
        with sqlite3.connect(path) as conn:
            conn.execute(sql)
        conn.close()
        data = path.read_bytes()
        path.unlink()
        return data

    try:
        names = lambda: [a["name"] for a in register.all_assets(new)]
        for bad in (b"hello", b"SQLite format 3\x00" + b"x" * 5000, good[:len(good) // 2], other("PRAGMA user_version = 99"), other("DROP TABLE assets"),
                    other("CREATE TRIGGER t AFTER INSERT ON assets BEGIN DELETE FROM assets; END")):
            status, answer = send(bad)
            assert status == 400 and answer["error"] and names() == ["Made by mistake"], answer
        assert send(good, "text/plain")[0] == 400
        status, answer = send(good)
        assert status == 200 and answer["assets"] == 1 and names() == ["From the old NAS"]
        assert [s["name"] for s in new.list_services()] == ["Web"] and "Tools" in new.all_meta()["home_apps"]
        meta = new.all_meta()
        assert collector_is_running(meta) and meta["collector_interval"] == "60" and json.loads(meta["scan_networks"]) == [] and "weather_since" in meta
        assert _request(server, "GET", "/api/trends")[0] == 200  # the missing table is back
        kept = Database(folder / "backups" / answer["kept"])
        assert [a["name"] for a in register.all_assets(kept)] == ["Made by mistake"]
        assert not list(folder.glob("*.part"))
        assert _request(server, "GET", "/drives")[0] == 200 and _request(server, "GET", "/api/drives")[0] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_public_ranges_are_refused_without_stopping_the_rest():
    import argparse

    from command_center.cli import _collector
    from command_center.discovery import parse_networks

    for good in ("192.168.1.0/24", "10.0.0.0/24, 172.16.5.0/24", "100.64.0.0/24"):
        assert parse_networks(good)
    for bad, hint in (("92.168.1.0/24", "Did you mean 192.168.1.0/24?"), ("8.8.8.0/24", "192.168"), ("172.32.0.0/24", "172.16")):
        try:
            parse_networks(bad)
            raise AssertionError(f"accepted {bad}")
        except ValueError as exc:
            assert hint in str(exc), exc
    db = fresh_db()
    args = argparse.Namespace(services="Web=127.0.0.1:1", networks="92.168.1.0/24", network="lan", interval=300, docker=False)
    collector = _collector(db, args)
    collector.announce()
    assert collector.networks == [] and len(db.list_services()) == 1  # nothing is scanned, the rest goes on
    assert any("Did you mean" in i["text"] for i in home.overview(db)["items"])
    args.networks = "192.168.1.0/24"
    _collector(db, args).announce()
    assert home.overview(db)["items"] == []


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
