"""Firestore backend: kitchen logins from creation to removal, and the menu the kitchen edits."""
import uuid

import pytest

from app.core.config import settings
from app.core.rate_limit import reset_rate_limits
from app.core.security import get_password_hash
from tests.firestore_support import World, at_once, build_client, needs_emulator

pytestmark = needs_emulator
OFF = "switched off"


@pytest.fixture(scope="module")
def client():
    return build_client()


@pytest.fixture
def w(client, monkeypatch):
    reset_rate_limits()
    monkeypatch.setattr(settings, "MEAL_DEMO_OPEN", True)
    return World(client)


def number():
    return f"9{uuid.uuid4().int % 10**9:09d}"


def new_login(w, **over):
    body = {"full_name": "Ramu Cook", "username": f"cook.{uuid.uuid4().hex[:8]}", "phone": number(), "password": "cook1234", **over}
    return w.call("POST", "/kitchen/staff", json=body), body


def sign_in(w, who, password="cook1234"):
    reset_rate_limits()  # the per-address limit: every test shares one address
    return w.client.post("/api/v1/auth/login", json={"identifier": who, "password": password, "client_type": "admin_mobile"})


def bearer(r):
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['data']['access_token']}"}


def switch(w, on, **q):
    r = w.call("PUT", "/kitchen/settings", json={"enabled": on}, params=q)
    assert r.status_code == 200 and r.json()["data"] == {"enabled": on}


def settings_of(w):
    return w.call("GET", "/kitchen/settings").json()["data"]


# --- sign-in ------------------------------------------------------------------------------------

def test_kitchen_login_works_end_to_end(w):
    made, body = new_login(w)
    assert made.status_code == 201, made.text
    staff = made.json()["data"]
    assert staff == {"id": staff["id"], "name": "Ramu Cook", "username": body["username"], "phone": body["phone"], "is_active": True}
    off = sign_in(w, body["username"])
    assert off.status_code == 403 and OFF in off.json()["error"]["message"]

    switch(w, True)
    for who in (body["username"], body["username"].upper(), body["phone"], "+91 " + body["phone"]):
        assert sign_in(w, who).status_code == 200, who
    assert sign_in(w, body["username"], "wrong-one").status_code == 401
    tokens = sign_in(w, body["username"]).json()["data"]
    cook = {"Authorization": f"Bearer {tokens['access_token']}"}
    me = w.call("GET", "/auth/me", cook).json()["data"]
    assert (me["role"]["name"], me["full_name"], me["phone"]) == ("KITCHEN", "Ramu Cook", body["phone"])
    assert [p["id"] for p in w.call("GET", "/properties", cook).json()["data"]] == [w.pid]

    token = w.call("GET", "/resident/meal-pass", w.resident().headers).json()["data"]["token"]
    assert w.call("POST", "/kitchen/scan", cook, json={"token": token}).json()["data"]["status"] == "SERVED"
    assert len(w.call("GET", f"/kitchen/today?property_id={w.pid}", cook).json()["data"]["recent"]) == 1
    for method, path in (("GET", "/residents?property_id=" + w.pid), ("GET", "/reports/homes"), ("GET", "/kitchen/settings"),
                         ("POST", "/kitchen/staff"), ("GET", "/staff"), ("GET", "/complaints"), ("GET", "/settings/company")):
        assert w.call(method, path, cook).status_code == 403, path

    fresh = w.client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert w.call("GET", f"/kitchen/today?property_id={w.pid}", bearer(fresh)).status_code == 200
    assert w.client.post("/api/v1/auth/logout", json={"refresh_token": fresh.json()["data"]["refresh_token"]}).status_code == 200
    assert w.call("GET", "/auth/me", bearer(fresh)).status_code == 401


def test_switching_the_kitchen_off_locks_out_a_signed_in_cook(w):
    _, body = new_login(w)
    switch(w, True)
    cook = bearer(sign_in(w, body["username"]))
    switch(w, False)
    for method, path in (("GET", f"/kitchen/today?property_id={w.pid}"), ("GET", f"/food-menus?property_id={w.pid}"), ("GET", "/auth/me")):
        r = w.call(method, path, cook)
        assert r.status_code == 403 and OFF in r.json()["error"]["message"]
    switch(w, True)
    assert w.call("GET", f"/kitchen/today?property_id={w.pid}", cook).status_code == 200


def test_reset_disable_and_enable(w):
    made, body = new_login(w)
    sid, name = made.json()["data"]["id"], body["username"]
    change = lambda **kw: w.call("PATCH", f"/kitchen/staff/{sid}", json=kw)  # noqa: E731
    switch(w, True)
    cook = bearer(sign_in(w, name))
    assert change(password="newpass99").status_code == 200
    assert w.call("GET", "/auth/me", cook).status_code == 401  # signed out everywhere
    assert sign_in(w, name).status_code == 401
    cook = bearer(sign_in(w, name, "newpass99"))
    assert change(is_active=False).json()["data"]["is_active"] is False
    assert w.call("GET", "/auth/me", cook).status_code == 401 and sign_in(w, name, "newpass99").status_code == 401
    assert settings_of(w)["staff"][0]["is_active"] is False
    assert change(is_active=True).status_code == 200
    assert w.call("GET", "/auth/me", cook).status_code == 401  # the old session stays closed
    assert sign_in(w, name, "newpass99").status_code == 200
    assert change().status_code == 200 and change(password="short").status_code == 422


def test_owner_reset_lifts_a_lockout(w, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    made, body = new_login(w)
    switch(w, True)
    for _ in range(settings.LOGIN_MAX_ATTEMPTS):
        w.client.post("/api/v1/auth/login", json={"identifier": body["username"], "password": "wrong"})
    assert sign_in(w, body["username"]).status_code == 429
    assert w.call("PATCH", f"/kitchen/staff/{made.json()['data']['id']}", json={"password": "newpass99"}).status_code == 200
    assert w.client.post("/api/v1/auth/login", json={"identifier": body["username"], "password": "newpass99"}).status_code == 200


def test_names_and_numbers_belong_to_one_person(w, client):
    made, body = new_login(w)
    other = World(client)
    assert new_login(w, username=body["username"].upper())[0].status_code == 409
    assert new_login(other, phone="0" + body["phone"])[0].status_code == 409
    assert new_login(w, username=number())[0].status_code == 400  # someone else's number one day
    own = number()
    assert new_login(w, username=own, phone=own)[0].status_code == 201
    for bad in ({"phone": "abcdefghij"}, {"password": body["phone"], "phone": body["phone"]}):
        assert new_login(w, **bad)[0].status_code == 400, bad
    same = number()
    assert sorted(at_once(4, lambda i: new_login(w, phone=same)[0].status_code)) == [201, 409, 409, 409]

    # Switched off, their number is free for e.g. a resident; switching on again cannot take it back.
    sid = made.json()["data"]["id"]
    assert w.repo.identifier_in_use(body["phone"])
    w.call("PATCH", f"/kitchen/staff/{sid}", json={"is_active": False})
    assert w.call("POST", "/residents/onboard", json={"property_id": w.pid, "full_name": "New Person", "phone": body["phone"], "monthly_rent": 1}).status_code in (200, 201)
    assert w.call("PATCH", f"/kitchen/staff/{sid}", json={"is_active": True}).status_code == 409
    assert w.repo.get_user(sid)["is_active"] is False


def test_logins_made_before_sign_in_worked_are_carried_over(w):
    from app.firestore_db.client import db

    def old(name, **kw):
        sid = str(uuid.uuid4())
        w.repo.claim_login_identifiers({"kitchen_staff_id": sid}, [name], also=[("set", db().collection("kitchen_staff").document(sid), {
            "company_id": w.cid, "name": "Old Cook", "username": name, "phone": number(), "password_hash": get_password_hash("cook1234"), "is_active": True, **kw})])
        return sid

    names = [f"old.{uuid.uuid4().hex[:8]}" for _ in range(3)]
    ids = [old(names[0]), old(names[1], is_active=False), old(names[2], phone=w.call("POST", "/kitchen/staff", json={
        "full_name": "New", "username": f"n{uuid.uuid4().hex[:8]}", "phone": number(), "password": "cook1234"}).json()["data"]["phone"])]
    switch(w, True)
    assert sorted(r.status_code for r in at_once(3, lambda i: w.client.post("/api/v1/auth/login", json={"identifier": names[0], "password": "cook1234"}))) == [200] * 3
    listed = {s["id"]: s for s in settings_of(w)["staff"]}
    assert set(ids) < set(listed) and len(listed) == 4
    assert listed[ids[0]]["name"] == "Old Cook" and listed[ids[1]]["is_active"] is False
    assert sign_in(w, listed[ids[0]]["phone"]).status_code == 200
    assert sign_in(w, names[1]).status_code == 401
    assert sign_in(w, names[2]).status_code == 200  # its number belongs to the newer login, its name still works
    assert w.call("PATCH", f"/kitchen/staff/{ids[1]}", json={"is_active": True}).status_code == 200
    assert sign_in(w, names[1]).status_code == 200


def test_the_switch_covers_homes_added_later(client):
    w = World(client)
    w.repo.deactivate_property(w.pid)
    assert settings_of(w)["enabled"] is False
    switch(w, True)  # before the first home exists
    assert settings_of(w)["enabled"] is True
    home = w.call("POST", "/properties", json={"name": "Second"}).json()["data"]["id"]
    r = w.resident(property_id=home)
    assert w.call("GET", "/resident/meal-pass", r.headers).json()["data"]["enabled"] is True
    switch(w, False, property_id=home)
    assert settings_of(w)["enabled"] is False
    switch(w, True, property_id=home)
    assert settings_of(w)["enabled"] is True


def test_homes_added_after_an_older_switch_on(w):
    w.repo.set_kitchen_settings(w.pid, True)  # as stored before the company kept the switch itself
    home = w.call("POST", "/properties", json={"name": "Second"}).json()["data"]["id"]
    r = w.resident(property_id=home)
    assert w.call("GET", "/resident/meal-pass", r.headers).json()["data"]["enabled"] is True
