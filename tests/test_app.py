import base64

from command_center.app import create_app
from command_center.db import Database, utcnow
from command_center.identity import Observation, process_observations
from command_center.services import ServiceSpec


def make_client(**kwargs):
    db = Database(":memory:")
    process_observations(
        db,
        [Observation(ip="192.0.2.10", mac="02:00:00:00:00:10", hostname="demo-nas")],
        now=utcnow(),
    )
    return create_app(database=db, **kwargs).test_client(), db


def basic(user: str, password: str) -> dict:
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def test_health_and_index():
    client, _ = make_client()
    assert client.get("/api/health").get_json()["status"] == "ok"
    assert client.get("/").status_code == 200


def test_list_shows_online_status_and_labeled_facts():
    client, _ = make_client()
    assets = client.get("/api/assets").get_json()
    assert len(assets) == 1
    assert assets[0]["status"] == "online"
    assert assets[0]["attributes"]["hostname"]["confidence"] == "discovered"


def test_user_can_confirm_an_allowed_attribute():
    client, _ = make_client()
    asset_id = client.get("/api/assets").get_json()[0]["id"]
    r = client.post(f"/api/assets/{asset_id}/attributes", json={"name": "room", "value": "Lab"})
    assert r.status_code == 200
    assert r.get_json()["attributes"]["room"]["confidence"] == "confirmed"


def test_unknown_attribute_is_rejected():
    client, _ = make_client()
    asset_id = client.get("/api/assets").get_json()[0]["id"]
    r = client.post(f"/api/assets/{asset_id}/attributes", json={"name": "mac", "value": "x"})
    assert r.status_code == 400


def test_missing_asset_returns_404():
    client, _ = make_client()
    assert client.get("/api/assets/HCC-NOPE").status_code == 404


def test_password_protects_everything_except_health():
    client, _ = make_client(password="s3cret-test-value")
    assert client.get("/api/health").status_code == 200
    assert client.get("/").status_code == 401
    assert client.get("/api/assets", headers=basic("admin", "wrong")).status_code == 401
    assert client.get("/api/assets", headers=basic("admin", "s3cret-test-value")).status_code == 200


def test_service_checks_run_and_are_listed():
    services = [ServiceSpec(name="nothing", host="127.0.0.1", port=9, timeout=1)]
    client, _ = make_client(services=services)
    results = client.post("/api/services/run").get_json()
    assert results[0]["name"] == "nothing"
    assert results[0]["status"] == "down"
    listed = client.get("/api/services").get_json()
    assert listed[0]["name"] == "nothing"


def test_container_refresh_is_refused_when_disabled():
    client, _ = make_client(docker_enabled=False)
    r = client.post("/api/containers/refresh")
    assert r.status_code == 403


def test_containers_endpoint_returns_recorded_rows():
    client, db = make_client()
    db.replace_containers(
        [{"container_id": "abc", "name": "plex", "image": "img", "state": "running",
          "status": "Up", "ports": ""}],
        utcnow(),
    )
    rows = client.get("/api/containers").get_json()
    assert [r["name"] for r in rows] == ["plex"]
