"""Firestore backend: kitchen, KYC, complaints, enquiries, alerts and bed limit (audit findings 13, 23, 25, 30, 33, 37, 46)."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from tests.firestore_support import World, at_once, build_client, needs_emulator

pytestmark = needs_emulator
JPG = b"\xff\xd8\xff" + b"0" * 1000


@pytest.fixture(scope="module")
def client():
    return build_client()


@pytest.fixture
def w(client):
    return World(client)


@pytest.fixture
def kitchen(w, monkeypatch):
    monkeypatch.setattr(settings, "MEAL_DEMO_OPEN", True)  # some meal is always being served, whatever the hour
    w.repo.set_kitchen_settings(w.pid, True)
    return w


def _db():
    from app.firestore_db.client import db
    return db()


def _scan(w, token, headers=None):
    return w.call("POST", "/kitchen/scan", headers, json={"token": token}).json()["data"]


def _pass(w, r):
    return w.call("GET", "/resident/meal-pass", r.headers).json()["data"]


def _alerts(w, **q):
    return w.call("GET", "/notifications", params=q).json()["data"]


# --- 46 / 30 ------------------------------------------------------------------------------------

def test_meal_pass_is_signed_short_lived_and_serves_once(kitchen):
    w = kitchen
    r = w.resident()
    p = _pass(w, r)
    assert {"enabled", "meal", "token", "expires_in", "served_at", "next"} <= set(p) and p["token"] != r.id and p["served_at"] is None
    assert _scan(w, r.id)["status"] == "INVALID"  # the permanent id is not a pass
    assert _scan(w, p["token"][:-3] + "abc")["status"] == "INVALID"
    cook = w.login("KITCHEN", [w.pid])
    results = at_once(5, lambda i: _scan(w, p["token"], cook))
    assert sorted(x["status"] for x in results) == ["ALREADY_SERVED"] * 4 + ["SERVED"]
    assert next(x for x in results if x["ok"])["resident"] == {"name": "Asha Rao", "room": "101", "bed": None}
    assert _scan(w, _pass(w, r)["token"], cook)["status"] == "ALREADY_SERVED"
    assert _pass(w, r)["served_at"]
    today = w.call("GET", f"/kitchen/today?property_id={w.pid}", cook).json()["data"]
    assert (today["served"][p["meal"]], len(today["recent"]), today["residents"]) == (1, 1, 1)


def test_expired_wrong_meal_and_login_tokens_are_refused(kitchen):
    from app.core.security import create_access_token
    from app.firestore_db import meals

    w = kitchen
    r = w.resident()
    meal, now = _pass(w, r)["meal"], datetime.now(timezone.utc)
    day = meals.local(now).date()
    assert _scan(w, meals.issue_pass(r.doc, meal, day, now - timedelta(minutes=5))[0])["status"] == "EXPIRED"
    other = next(m for m in meals.MEALS if m != meal)
    assert _scan(w, meals.issue_pass(r.doc, other, day, now)[0])["status"] == "WRONG_MEAL"
    assert _scan(w, meals.issue_pass(r.doc, meal, day - timedelta(days=1), now)[0])["status"] == "WRONG_MEAL"
    assert _scan(w, create_access_token(subject=r.id))["status"] == "INVALID"


def test_meal_windows_use_local_time(w, monkeypatch):
    from app.firestore_db import meals

    monkeypatch.setattr(settings, "MEAL_DEMO_OPEN", False)
    assert meals.current_meal(w.pid, datetime(2026, 1, 5, 2, 30, tzinfo=timezone.utc))[0].meal == "BREAKFAST"  # 08:00 in India
    assert meals.current_meal(w.pid, datetime(2026, 1, 5, 11, 30, tzinfo=timezone.utc))[0] is None  # 17:00


def test_scan_checks_company_home_and_status(kitchen, client):
    from app.firestore_db import meals

    w, other = kitchen, World(client)
    other.repo.set_kitchen_settings(other.pid, True)
    r = w.resident()
    token = _pass(w, r)["token"]
    stranger = _scan(other, token)
    assert (stranger["status"], stranger["resident"]) == ("INVALID", None)
    second = w.repo.create_property(company_id=w.cid, name="Second", code="SECOND")
    w.repo.set_kitchen_settings(second["id"], True)
    assert _scan(w, token, w.login("KITCHEN", [second["id"]]))["status"] == "WRONG_HOME"
    gone = w.resident(status="CHECKED_OUT")
    assert _scan(w, meals.issue_pass(gone.doc, _pass(w, r)["meal"], meals.local().date())[0])["status"] == "NOT_ACTIVE"
    w.repo.set_kitchen_settings(w.pid, False)
    w.repo.set_kitchen_settings(second["id"], False)
    assert w.call("POST", "/kitchen/scan", json={"token": token}).status_code == 403
    assert _pass(w, r) == {"enabled": False, "meal": None}


def test_kitchen_routes_are_bound_to_company_and_home(w, client):
    other = World(client)
    assert other.call("GET", f"/kitchen/today?property_id={w.pid}").status_code == 404
    w.repo.switch_kitchen(w.cid, True)
    second = w.repo.create_property(company_id=w.cid, name="Second", code="SECOND")
    assert w.call("GET", f"/kitchen/today?property_id={w.pid}", w.login("KITCHEN", [second["id"]])).status_code == 404
    name = f"cook.{uuid.uuid4().hex[:8]}"
    body = {"full_name": "Cook", "username": name, "phone": f"9{uuid.uuid4().int % 10**9:09d}", "password": "secret1"}
    staff = w.call("POST", "/kitchen/staff", json=body).json()["data"]
    assert other.call("PATCH", f"/kitchen/staff/{staff['id']}", json={"is_active": False}).status_code == 404
    assert other.call("POST", "/kitchen/staff", json=body).status_code == 409  # cannot take over the sign-in name
    assert w.call("PATCH", f"/kitchen/staff/{staff['id']}", json={"password": "secret2"}).status_code == 200
    stored = _db().collection("users").document(staff["id"]).get().to_dict()
    assert "password" not in stored and "secret2" not in str(stored)
    for path, payload in (("/announcements", {"title": "T", "content": "C"}), ("/staff", {"name": "Ram", "phone": "9"})):
        assert other.call("POST", path, json={**payload, "property_id": w.pid}).status_code == 404


# --- 23 -----------------------------------------------------------------------------------------

def test_verified_kyc_cannot_be_reopened(w):
    r = w.resident()
    send = lambda **kw: w.call("POST", "/resident/kyc", r.headers, **kw)  # noqa: E731
    ok = send(data={"city": "Pune", "date_of_birth": "1999-08-14"}, files={"aadhaar_front_file": ("a.jpg", JPG, "text/html")})
    assert ok.status_code == 200, ok.text
    stored = w.repo.get_kyc_document(r.id, "aadhaar_front")
    assert stored["content_type"] == "image/jpeg"  # from the file itself, not from the sender
    assert w.repo.get_resident(r.id)["kyc_status"] == "SUBMITTED"
    w.repo.update_resident(r.id, {"kyc_status": "VERIFIED"})
    assert send(data={"city": "Delhi"}, files={"aadhaar_front_file": ("a.jpg", JPG + b"new", "image/jpeg")}).status_code == 409
    assert w.repo.get_resident(r.id)["city"] == "Pune"
    assert w.repo.get_kyc_document(r.id, "aadhaar_front")["data_b64"] == stored["data_b64"]


def test_verification_during_a_submit_wins(w):
    from app.core.exceptions import ConflictError
    from app.firestore_db import ops

    r = w.resident(kyc_status="VERIFIED")  # verified after the route's first check
    with pytest.raises(ConflictError):
        ops.submit_kyc(r.id, {"city": "X"}, {"passport": ("image/jpeg", JPG)})
    assert w.repo.list_kyc_document_types(r.id) == []


def test_kyc_accepts_only_known_documents_and_sane_fields(w):
    r = w.resident()
    for kw in ({"files": {"x1_file": ("a.jpg", JPG)}}, {"files": {"a/b_file": ("a.jpg", JPG)}}, {"files": {"passport_file": ("a.jpg", b"<script>")}},
               {"data": {"city": "x" * 101}}, {"data": {"date_of_birth": "soon"}}):
        assert w.call("POST", "/resident/kyc", r.headers, **kw).status_code == 400, kw
    assert w.repo.list_kyc_document_types(r.id) == [] and w.repo.get_resident(r.id)["kyc_status"] == "PENDING"


# --- 25 / 33 ------------------------------------------------------------------------------------

def test_complaints_are_capped_and_alerts_collapse(w):
    from app.firestore_db import ops

    r = w.resident()
    ops.notify_owners(w.cid, title="UPI payment to confirm", body="b", kind="PAYMENT", dedupe_key="PAYMENT:x")
    good = {"category": "WIFI", "title": "No wifi", "description": "Since morning"}
    for bad in ({**good, "description": "x" * 2001}, {**good, "category": "x" * 51}, {**good, "photo_path": "x" * 301}):
        assert w.call("POST", "/resident/complaints", r.headers, json=bad).status_code == 422
    codes = [w.call("POST", "/resident/complaints", r.headers, json=good).status_code for _ in range(9)]
    codes += at_once(4, lambda i: w.call("POST", "/resident/complaints", r.headers, json=good).status_code)
    assert sorted(codes) == [201] * 10 + [429] * 3
    alerts = _alerts(w)
    assert [a["kind"] for a in alerts] == ["COMPLAINT", "PAYMENT"]
    assert "+9 more" in alerts[0]["body"]
    first = w.call("GET", "/complaints").json()["data"][0]["id"]
    assert w.call("POST", f"/complaints/{first}/resolve", json={"resolution_notes": "Fixed"}).status_code == 200
    assert w.call("POST", "/resident/complaints", r.headers, json=good).status_code == 201


def _count_reads(monkeypatch):
    from google.cloud.firestore_v1.query import Query

    seen, real = [0], Query.stream

    def stream(self, *a, **kw):
        for s in real(self, *a, **kw):
            seen[0] += 1
            yield s

    monkeypatch.setattr(Query, "stream", stream)
    return seen


def test_owner_lists_read_one_page_and_stay_in_order(w, monkeypatch):
    from app.firestore_db import ops
    from app.firestore_db.fsutil import newest_first_id

    batch = _db().batch()
    for i in range(5):  # saved before ids were sortable
        batch.set(_db().collection("leads").document(str(uuid.uuid4())), {"company_id": w.cid, "property_id": w.pid, "name": f"old{i}", "created_at": f"2020-01-0{i + 1}"})
    batch.commit()
    for i in range(6):
        ops.create_lead(company_id=w.cid, property_id=w.pid, property_name="H", name=f"new{i}", phone="9876543210", source="WEBSITE")
    full = [x["name"] for x in w.call("GET", "/leads").json()["data"]]
    assert full == [f"new{i}" for i in range(5, -1, -1)] + [f"old{i}" for i in range(4, -1, -1)]
    paged, after = [], None
    while page := w.call("GET", "/leads", params={"limit": 4, **({"after": after} if after else {})}).json()["data"]:
        paged += [x["name"] for x in page]
        after = page[-1]["id"]
    assert paged == full
    batch = _db().batch()
    for _ in range(300):
        batch.set(_db().collection("notifications").document(newest_first_id()), {"company_id": w.cid, "audience": "OWNER", "is_read": False, "created_at": "x"})
    batch.commit()
    reads = _count_reads(monkeypatch)
    assert len(_alerts(w, limit=50)) == 50 and reads[0] == 50
    reads[0] = 0
    assert len(w.call("GET", "/leads", params={"limit": 4}).json()["data"]) == 4 and reads[0] == 4
    assert w.call("POST", "/notifications/read-all").json()["data"]["updated"] == 300
    assert _alerts(w, unread_only=True) == []


def test_resident_cannot_mark_owner_alerts_read(w):
    from app.firestore_db import ops

    ops.notify_owners(w.cid, title="t", body="b", kind="LEAD")
    alert = _alerts(w)[0]["id"]
    assert w.call("PATCH", f"/notifications/{alert}/read", w.resident().headers).status_code == 404
    assert w.call("PATCH", f"/notifications/{alert}/read").status_code == 200


def test_public_enquiries_are_deduplicated_and_capped(w, monkeypatch):
    from app.firestore_db import ops

    ask = lambda phone: w.client.post("/api/v1/public/enquiries", json={"name": "Asha", "phone": phone, "property_id": w.pid}).status_code  # noqa: E731
    assert at_once(4, lambda i: ask("9876543210")) == [201] * 4
    assert len(w.call("GET", "/leads").json()["data"]) == 1
    assert ask("9876543211") == 201
    assert len(w.call("GET", "/leads").json()["data"]) == 2 and len(_alerts(w)) == 1
    monkeypatch.setattr(ops, "MAX_ENQUIRIES_PER_DAY", 3)
    assert [ask(f"987654322{i}") for i in range(3)] == [201, 429, 429]
    assert len(w.call("GET", "/leads").json()["data"]) == 3


# --- 37 -----------------------------------------------------------------------------------------

def test_bed_limit_counts_provisioned_beds(client):
    w = World(client, bed_limit=10)
    second = w.repo.create_property(company_id=w.cid, name="Second", code="SECOND")
    add = lambda n, beds, pid=None: w.call("POST", "/rooms", json={"property_id": pid or w.pid, "room_number": str(n), "base_monthly_rent": 1, "bed_count": beds})  # noqa: E731
    room = add(1, 4).json()["data"]
    assert (room["total_beds"], room["available_beds"]) == (4, 4)
    cap = w.call("GET", "/company/bed-capacity").json()["data"]
    assert (cap["used_beds"], cap["remaining_beds"]) == (4, 6)
    codes = sorted(r.status_code for r in at_once(4, lambda i: add(10 + i, 4, second["id"])))
    assert codes == [201, 400, 400, 400]
    over = w.call("PATCH", f"/rooms/{room['id']}", json={"add_beds": 3, "room_number": "1A"})
    assert (over.status_code, over.json()["error"]["code"]) == (400, "BED_CAPACITY_EXCEEDED")
    assert w.repo.get_room(room["id"])["room_number"] == "1"
    grown = w.call("PATCH", f"/rooms/{room['id']}", json={"add_beds": 2}).json()["data"]
    assert grown["total_beds"] == 6
    assert sorted(b["bed_number"] for b in w.repo.list_beds_by_room(room["id"])) == list("ABCDEF")
    assert w.call("GET", "/company/bed-capacity").json()["data"]["is_capacity_reached"] is True


def test_company_already_over_the_limit_keeps_working(client):
    w = World(client, bed_limit=2)
    room = w.repo.create_room(property_id=w.pid, room_number="1")
    for i in range(5):
        w.repo.create_bed(property_id=w.pid, room_id=room["id"], room_number="1", bed_number=str(i), monthly_rent=1)
    assert w.call("PATCH", f"/rooms/{room['id']}", json={"base_monthly_rent": 9}).json()["data"]["total_beds"] == 5
    assert w.call("PATCH", f"/rooms/{room['id']}", json={"add_beds": 1}).status_code == 400


# --- 13 -----------------------------------------------------------------------------------------

def test_owner_alert_email_escapes_resident_text(w, monkeypatch):
    from app.firestore_db import notifications
    from app.integrations import email

    if not hasattr(email, "html_text"):
        pytest.skip("escaping lives in integrations/email.py (audit fix branch b)")
    sent = []
    monkeypatch.setattr(notifications, "get_email_provider", lambda: type("P", (), {"send_email": lambda self, *a, **kw: sent.append((a, kw))})())
    r = {"company_id": w.cid, "property_id": w.pid, "property_name": "Home", "full_name": '<a href="https://x.invalid">Asha & Co</a>', "phone": "9"}
    notifications.notify_admin_new_signup(r)
    notifications.notify_admin_first_login(r)
    for _, kw in sent:
        assert "<a href" not in kw["body_html"] and "&lt;a href" in kw["body_html"] and "&amp;amp;" not in kw["body_html"]
    assert len(sent) == 2


def test_resident_home_shows_floor_and_move_in_date(client):
    w = World(client)
    room = w.repo.create_room(property_id=w.pid, room_number="301", floor=3)
    r = w.resident(room_id=room["id"], room_number="301", check_in_date="2026-11-03")
    stay = w.call("GET", "/resident/dashboard", r.headers).json()["data"]["stay_details"]
    assert (stay["floor_number"], stay["living_since"]) == (3, "2026-11-03")
    no_room = w.resident(room_number=None)
    assert w.call("GET", "/resident/dashboard", no_room.headers).json()["data"]["stay_details"]["floor_number"] is None
