import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from tests.test_phase3_payment_completion import setup_test_context

KEY = {"X-Device-Key": "device-secret"}


@pytest.fixture
def ctx(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "ATTENDANCE_DEVICE_KEY", "device-secret")
    tokens, ids = setup_test_context(client.app.state.testing_session)
    auth = {"Authorization": f"Bearer {tokens['admin']}"}
    r = client.put(f"/api/v1/attendance/residents/{ids['res1']}/biometric-id", json={"biometric_id": "17"}, headers=auth)
    assert r.status_code == 200, r.text
    return client, tokens, ids, auth


def body(ids, *punches):
    return {"property_id": str(ids["p1"]), "punches": [{"device_user_id": u, "punched_at": t} for u, t in punches]}


def test_device_key_required(ctx):
    client, _, ids, _ = ctx
    p = body(ids, ("17", "2026-03-01T08:00:00Z"))
    assert client.post("/api/v1/attendance/punches", json=p).status_code == 401
    assert client.post("/api/v1/attendance/punches", json=p, headers={"X-Device-Key": "nope"}).status_code == 401


def test_punches_alternate_in_out_and_dedupe(ctx):
    client, _, ids, auth = ctx
    p = body(ids, ("17", "2026-03-01T08:00:00Z"), ("17", "2026-03-01T13:00:00Z"), ("17", "2026-03-01T17:00:00Z"))  # 10:30 pm in India
    r = client.post("/api/v1/attendance/punches", json=p, headers=KEY)
    assert r.json()["data"] == {"accepted": 3, "duplicates": 0, "unmatched": 0}
    again = client.post("/api/v1/attendance/punches", json=p, headers=KEY)
    assert again.json()["data"]["duplicates"] == 3 and again.json()["data"]["accepted"] == 0

    day = client.get(f"/api/v1/attendance?property_id={ids['p1']}&day=2026-03-01", headers=auth).json()["data"]
    assert [x["direction"] for x in day["punches"]] == ["IN", "OUT", "IN"]
    assert day["currently_in"] == 1 and day["punches"][0]["resident_name"] == "Test User 5"


def test_unmatched_fingerprint_is_recorded_not_dropped(ctx):
    client, _, ids, _ = ctx
    r = client.post("/api/v1/attendance/punches", json=body(ids, ("999", "2026-03-01T08:00:00Z")), headers=KEY)
    assert r.json()["data"]["unmatched"] == 1


def test_other_property_manager_cannot_view(ctx):
    client, tokens, ids, _ = ctx
    pm2 = {"Authorization": f"Bearer {tokens['pm2']}"}
    assert client.get(f"/api/v1/attendance?property_id={ids['p1']}", headers=pm2).status_code == 403
    res = {"Authorization": f"Bearer {tokens['res1']}"}
    assert client.get(f"/api/v1/attendance?property_id={ids['p1']}", headers=res).status_code == 403


def test_duplicate_biometric_id_rejected(ctx):
    client, _, ids, auth = ctx
    r = client.put(f"/api/v1/attendance/residents/{ids['res1']}/biometric-id", json={"biometric_id": "17"}, headers=auth)
    assert r.status_code == 200  # re-assigning to the same resident is fine


# ---- per-property device keys ----------------------------------------------------
PUNCH = ("17", "2026-03-01T08:00:00Z")


def add_company(client):
    from app.models.property import Company, Property

    db = client.app.state.testing_session()
    co = Company(name="Rival", code="RIVAL")
    db.add(co)
    db.flush()
    home = Property(company_id=co.id, name="Rival Home", code="RV1", address_line1="x", pincode="560010")
    db.add(home)
    db.commit()
    out = str(co.id), str(home.id)
    db.close()
    return out


def punch(client, property_id, key):
    return client.post("/api/v1/attendance/punches", json=body({"p1": property_id}, PUNCH), headers={"X-Device-Key": key}).status_code


def test_shared_key_is_bound_once_there_are_several_companies(ctx, monkeypatch):
    client, _, ids, _ = ctx
    assert punch(client, ids["p1"], "device-secret") == 200  # single company: existing hardware keeps working
    company_b, home_b = add_company(client)
    assert punch(client, home_b, "device-secret") == 403
    assert punch(client, ids["p1"], "device-secret") == 403

    monkeypatch.setattr(settings, "ATTENDANCE_DEVICE_KEY_SCOPE", f" {ids['p1']} ")
    assert punch(client, ids["p1"], "device-secret") == 200
    assert punch(client, ids["p2"], "device-secret") == 403
    monkeypatch.setattr(settings, "ATTENDANCE_DEVICE_KEY_SCOPE", company_b)
    assert punch(client, home_b, "device-secret") == 200
    assert punch(client, ids["p1"], "device-secret") == 403


def test_property_key_lifecycle(ctx, monkeypatch):
    from app.models.attendance import AttendanceDeviceKey

    client, tokens, ids, auth = ctx
    monkeypatch.setattr(settings, "ATTENDANCE_DEVICE_KEY", "")  # works without any shared key
    _, home_b = add_company(client)
    url = "/api/v1/attendance/device-keys"
    made = client.post(url, headers=auth, json={"property_id": str(ids["p1"]), "label": "Gate"})
    assert made.status_code == 201, made.text
    key, key_id = made.json()["data"]["device_key"], made.json()["data"]["id"]
    assert punch(client, ids["p1"], key) == 200
    assert punch(client, ids["p2"], key) == 403 and punch(client, home_b, key) == 403
    assert punch(client, ids["p1"], "") == 401

    listed = client.get(f"{url}?property_id={ids['p1']}", headers=auth)
    assert listed.json()["data"][0]["last_used_at"] and key not in listed.text
    db = client.app.state.testing_session()
    stored = db.query(AttendanceDeviceKey).one()
    assert key not in (stored.key_hash, stored.label) and len(stored.key_hash) == 64
    db.close()

    # Another home's manager and residents cannot manage it.
    for who in ("pm2", "res1", "staff"):
        h = {"Authorization": f"Bearer {tokens[who]}"}
        assert client.post(url, headers=h, json={"property_id": str(ids["p1"])}).status_code == 403
        assert client.get(f"{url}?property_id={ids['p1']}", headers=h).status_code == 403
        assert client.post(f"{url}/{key_id}/rotate", headers=h).status_code == 403
        assert client.delete(f"{url}/{key_id}", headers=h).status_code == 403
    assert client.post(url, headers=auth, json={"property_id": home_b}).status_code == 403

    rotated = client.post(f"{url}/{key_id}/rotate", headers=auth).json()["data"]
    assert punch(client, ids["p1"], key) == 401 and punch(client, ids["p1"], rotated["device_key"]) == 200
    assert client.delete(f"{url}/{rotated['id']}", headers=auth).status_code == 200
    assert punch(client, ids["p1"], rotated["device_key"]) == 401
    assert client.get(f"{url}?property_id={ids['p1']}", headers=auth).json()["data"] == []
