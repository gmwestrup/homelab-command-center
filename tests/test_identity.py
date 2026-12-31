from command_center.db import Database
from command_center.identity import Observation, process_observations

NOW1 = "2026-01-01T00:00:00+00:00"
NOW2 = "2026-01-01T01:00:00+00:00"


def test_same_mac_keeps_one_asset_and_records_ip_history():
    db = Database(":memory:")
    a = process_observations(db, [Observation(ip="192.0.2.10", mac="02:00:00:00:00:10")], now=NOW1)[0]
    b = process_observations(db, [Observation(ip="192.0.2.99", mac="02:00:00:00:00:10")], now=NOW2)[0]
    assert a == b
    ips = {x["value"] for x in db.get_asset(a)["addresses"] if x["kind"] == "ip"}
    assert ips == {"192.0.2.10", "192.0.2.99"}


def test_different_macs_create_different_assets():
    db = Database(":memory:")
    a, b = process_observations(
        db,
        [
            Observation(ip="192.0.2.10", mac="02:00:00:00:00:10"),
            Observation(ip="192.0.2.11", mac="02:00:00:00:00:11"),
        ],
        now=NOW1,
    )
    assert a != b


def test_hostname_does_not_override_a_different_mac():
    db = Database(":memory:")
    a = process_observations(
        db, [Observation(ip="192.0.2.10", mac="02:00:00:00:00:10", hostname="nas")], now=NOW1
    )[0]
    b = process_observations(
        db, [Observation(ip="192.0.2.11", mac="02:00:00:00:00:11", hostname="nas")], now=NOW2
    )[0]
    assert a != b


def test_ip_only_match_is_recorded_as_weak():
    db = Database(":memory:")
    a = process_observations(db, [Observation(ip="192.0.2.50")], now=NOW1)[0]
    b = process_observations(db, [Observation(ip="192.0.2.50")], now=NOW2)[0]
    assert a == b
    basis = db.get_asset(a)["attributes"]["identity_basis"]
    assert basis["confidence"] == "inferred"
    assert "weak" in basis["value"]


def test_confirmed_fact_is_not_overwritten_by_a_scan():
    db = Database(":memory:")
    a = process_observations(
        db, [Observation(ip="192.0.2.10", mac="02:00:00:00:00:10", hostname="nas")], now=NOW1
    )[0]
    db.set_attribute(a, "hostname", "my-nas", "confirmed", "user", NOW1)
    changed = db.set_attribute(a, "hostname", "scanned-name", "discovered", "scan", NOW2)
    assert changed is False
    assert db.get_asset(a)["attributes"]["hostname"]["value"] == "my-nas"


def test_randomized_mac_gets_no_vendor_but_known_prefix_does():
    db = Database(":memory:")
    table = {"00:aa:bb": "Example Vendor"}
    random_asset, vendor_asset = process_observations(
        db,
        [
            Observation(ip="192.0.2.10", mac="02:aa:bb:00:00:01"),
            Observation(ip="192.0.2.11", mac="00:aa:bb:00:00:02"),
        ],
        now=NOW1,
        oui_table=table,
    )
    random_attrs = db.get_asset(random_asset)["attributes"]
    vendor_attrs = db.get_asset(vendor_asset)["attributes"]
    assert "manufacturer" not in random_attrs
    assert random_attrs["mac_type"]["value"].startswith("locally administered")
    assert vendor_attrs["manufacturer"] == {
        "name": "manufacturer",
        "value": "Example Vendor",
        "confidence": "inferred",
        "source": "oui-prefix",
        "updated_at": NOW1,
    }
