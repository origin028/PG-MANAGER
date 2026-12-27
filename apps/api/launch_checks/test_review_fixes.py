"""Launch checks for the security review of the launch-hardening branch (M1, M2, L1, L3, L5)."""
import pytest

from launch_checks.test_firestore_security import MONTH, V, a, b, fs, http  # noqa: F401 -- fixtures
from launch_checks.test_phase4 import TOKEN, _register, pushes  # noqa: F401 -- fixtures
from launch_checks.test_privacy import manager  # noqa: F401 -- fixture

PHOTO = ("id.jpg", b"\xff\xd8\xff\xe0" + b"0" * 2000, "image/jpeg")
DOCS = {"aadhaar_front_file": PHOTO, "aadhaar_back_file": PHOTO}


# ------------------------------------------------------------------ M1: a manager sees only their homes' alerts
def _alerts(http, h):
    return http.get(V + "/notifications", headers=h).json()["data"]


def _unread(http, h):
    return http.get(V + "/notifications/unread-count", headers=h).json()["data"]["unread_count"]


def test_limited_manager_sees_only_alerts_of_their_homes(http, a, fs, manager):
    from app.firestore_db import ops, privacy, repo

    there = repo.get_resident(manager["there"]["id"])
    privacy.request_deletion(there, source="APP", reason="secret reason")  # a home the manager does not manage
    ops.notify_owners(a.co["id"], title="Here: KYC", body="b", kind="KYC", property_id=a.pg["id"])
    ops.notify_owners(a.co["id"], title="Company: mail paused", body="b", kind="SYSTEM")  # no home: company-wide
    h = manager["h"]
    seen = _alerts(http, h)
    assert [n["title"] for n in seen] == ["Here: KYC"], seen
    assert "Elsewhere" not in http.get(V + "/notifications", headers=h).text
    assert _unread(http, h) == 1
    hidden = [i for i, n in fs.data["notifications"].items() if n["title"] != "Here: KYC"]
    for i in hidden:
        assert http.patch(f"{V}/notifications/{i}/read", headers=h).status_code == 404
    assert http.post(V + "/notifications/read-all", headers=h).json()["data"]["updated"] == 1
    assert all(not fs.data["notifications"][i]["is_read"] for i in hidden)
    # the owner (and any manager of every home) still sees everything
    assert len(_alerts(http, a.owner)) == 3 and _unread(http, a.owner) == 2


def test_alerts_about_one_resident_carry_their_home(http, a, fs, manager):
    from app.firestore_db import privacy, repo

    privacy.request_deletion(repo.get_resident(manager["there"]["id"]), source="APP")
    _, me = a.resident(phone="9876500099", bed=2, name="Here")
    assert http.post(V + "/resident/complaints", headers=me, json={
        "category": "OTHER", "title": "Tap leaks", "description": "The tap in the bathroom leaks"}).status_code == 201
    homes = {n["kind"]: n.get("property_id") for n in fs.data["notifications"].values()}
    assert homes["ACCOUNT_DELETION_REQUEST"] == manager["other"]["id"]
    assert homes["COMPLAINT"] == a.pg["id"]


def test_older_alerts_without_a_home_stay_with_the_owner(http, a, fs, manager):
    fs.data.setdefault("notifications", {})["old1"] = {
        "company_id": a.co["id"], "audience": "OWNER", "user_id": None, "title": "Old alert", "body": "b", "kind": "KYC",
        "is_read": False, "created_at": "2026-01-01T00:00:00+00:00"}
    assert _alerts(http, manager["h"]) == []
    assert [n["title"] for n in _alerts(http, a.owner)] == ["Old alert"]


def test_owner_pushes_go_only_to_people_who_may_see_the_alert(http, a, fs, manager, pushes):
    from app.firestore_db import ops
    from app.firestore_db.push import drain

    _register(http, a.owner)
    _register(http, manager["h"], "ExponentPushToken[manager-phone]")
    ops.notify_owners(a.co["id"], title="Other home", body="b", kind="KYC", property_id=manager["other"]["id"])
    ops.notify_owners(a.co["id"], title="No home", body="b", kind="SYSTEM")
    drain()
    assert sorted(m["to"] for m in pushes.sent) == [TOKEN, TOKEN]
    pushes.sent.clear()
    ops.notify_owners(a.co["id"], title="Their home", body="b", kind="KYC", property_id=a.pg["id"])
    drain()
    assert sorted(m["to"] for m in pushes.sent) == sorted([TOKEN, "ExponentPushToken[manager-phone]"])


# ------------------------------------------------------------------ M2: an expense's repeat key is the creator's own
def _expense(http, h, home, title, key, amount=100):
    r = http.post(V + "/expenses", headers=h, json={"property_id": home, "title": title, "amount": amount, "idempotency_key": key})
    assert r.status_code == 201, r.text
    return r.json()["data"]


def test_expense_repeat_key_never_returns_another_home_or_persons_expense(http, a, fs, manager):
    _expense(http, a.owner, manager["other"]["id"], "Secret salary", "k-123", 54321)
    _expense(http, a.owner, a.pg["id"], "Owner's own", "k-123", 1)
    mine = _expense(http, manager["h"], a.pg["id"], "Manager's", "k-123", 2)
    assert mine["title"] == "Manager's" and mine["amount"] == 2
    assert len(fs.data["expenses"]) == 3


def test_expense_sent_twice_is_recorded_once(http, a, fs):
    first = _expense(http, a.owner, a.pg["id"], "Groceries", "k-9", 500)
    again = _expense(http, a.owner, a.pg["id"], "Groceries", "k-9", 500)
    assert again["id"] == first["id"] and len(fs.data["expenses"]) == 1


def test_expense_repeat_key_is_race_safe(http, a, fs, monkeypatch):
    """Two copies of one form arriving together: the key is claimed in the same atomic write as the expense,
    so the loser gets the winner's record instead of a second one."""
    from app.firestore_db import expenses

    args = dict(company_id=a.co["id"], prop=a.pg, actor={"id": "u1", "name": "Owner"}, category="OTHER", title="Gas",
                amount_paise=10000, method="UPI", date=f"{MONTH}-02", notes=None, repeat_key="race-1")
    first = expenses.create(**args)
    real, calls = expenses._repeat_of, []

    def misses_the_first_time(ref):  # what a request that started before the other copy was saved sees
        calls.append(ref)
        return None if len(calls) == 1 else real(ref)

    monkeypatch.setattr(expenses, "_repeat_of", misses_the_first_time)
    second = expenses.create(**args)
    assert second["id"] == first["id"] and len(fs.data["expenses"]) == 1


def test_deleting_an_expense_frees_its_repeat_key(http, a, fs):
    first = _expense(http, a.owner, a.pg["id"], "Milk", "k-del")
    assert http.delete(f"{V}/expenses/{first['id']}", headers=a.owner).status_code in (200, 204)
    again = _expense(http, a.owner, a.pg["id"], "Milk", "k-del")
    assert again["id"] != first["id"] and len(fs.data["expenses"]) == 1


# ------------------------------------------------------------------ L1: sign-ups cannot use up the sign-in codes
def _signup(http, a, i):
    return http.post(V + "/auth/resident/register/otp/request", files={"x": (None, "y")}, data={
        "primary_phone": f"98765{i:05d}", "email": f"new{i}@test.in", "full_name": "New Person", "property_id": a.pg["id"]})


def test_signups_cannot_use_up_sign_in_codes(http, a, fs, monkeypatch):
    from app.core.config import settings
    from app.integrations.email import DevMockEmailProvider

    monkeypatch.setattr(settings, "SIGNUP_EMAILS_DAILY", 1)
    assert [_signup(http, a, i).status_code for i in range(2)] == [200, 429]
    a.resident(phone="9876500011", email="asha@test.in")
    r = http.post(V + "/auth/resident/login/otp/request", json={"phone": "9876500011"})
    assert r.status_code == 200, r.text
    assert DevMockEmailProvider.get_last_otp("asha@test.in"), "the sign-in code was not sent"


def test_sign_in_codes_have_their_own_daily_cap_and_owner_alert(http, a, fs, monkeypatch):
    from app.core.config import settings
    from app.integrations.email import DevMockEmailProvider

    monkeypatch.setattr(settings, "LOGIN_CODE_EMAILS_DAILY", 1)
    monkeypatch.setattr(settings, "SIGNUP_EMAILS_DAILY", 1)
    for i, phone in enumerate(("9876500021", "9876500022")):
        a.resident(phone=phone, bed=i, email=f"r{i}@test.in")
        assert http.post(V + "/auth/resident/login/otp/request", json={"phone": phone}).status_code == 200
    assert DevMockEmailProvider.get_last_otp("r0@test.in") and not DevMockEmailProvider.get_last_otp("r1@test.in")
    assert _signup(http, a, 5).status_code == 200  # the sign-up budget is separate
    assert _signup(http, a, 6).status_code == 429
    paused = sorted(n["title"] for n in fs.data["notifications"].values() if "paused" in n["title"])
    assert len(paused) == 2 and paused[0] != paused[1], paused


# ------------------------------------------------------------------ L3: ID photos need the "I agree" box when required
@pytest.mark.parametrize("required, consent, code", [(True, None, 400), (True, "2026-12-draft", 200), (False, None, 200)])
def test_kyc_photos_need_consent_when_required(http, a, fs, monkeypatch, required, consent, code):
    from app.core.config import settings

    monkeypatch.setattr(settings, "REQUIRE_ID_PHOTO_CONSENT", required)
    _, h = a.resident()
    r = http.post(V + "/resident/kyc", headers=h, data={"city": "Pune", **({"consent_version": consent} if consent else {})}, files=DOCS)
    assert r.status_code == code, r.text
    if code == 400:
        assert "agree" in r.text.lower()


@pytest.mark.parametrize("required, consent, code", [(True, None, 400), (True, "2026-12-draft", 200), (False, None, 200)])
def test_signup_photos_need_consent_when_required(http, a, fs, monkeypatch, required, consent, code):
    from app.core.config import settings

    monkeypatch.setattr(settings, "REQUIRE_ID_PHOTO_CONSENT", required)
    r = http.post(V + "/auth/resident/register/otp/request", files=DOCS, data={
        "primary_phone": "9876512345", "email": "consent@test.in", "full_name": "Ravi", "property_id": a.pg["id"],
        "verification_method": "AADHAAR", **({"consent_version": consent} if consent else {})})
    assert r.status_code == code, r.text


def test_signup_without_photos_needs_no_consent(http, a, fs, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "REQUIRE_ID_PHOTO_CONSENT", True)
    assert _signup(http, a, 7).status_code == 200


# ------------------------------------------------------------------ L5: bill types and payment modes are fixed lists
@pytest.mark.parametrize("kind", ["WATER", "MOVE_OUT_BALANCE", "move_out_balance", "x" * 40, "RENT;DROP"])
def test_bill_type_must_be_one_the_app_offers(http, a, fs, kind):
    res, _ = a.resident()
    r = http.post(V + "/invoices", headers=a.owner, json={
        "property_id": a.pg["id"], "resident_id": res["id"], "invoice_type": kind, "amount": 100, "due_date": f"{MONTH}-28"})
    assert r.status_code == 422, r.text
    assert not fs.data.get("charges")


def test_bill_type_is_case_normalised(http, a, fs):
    res, _ = a.resident()
    r = http.post(V + "/invoices", headers=a.owner, json={
        "property_id": a.pg["id"], "resident_id": res["id"], "invoice_type": " electricity ", "amount": 100,
        "due_date": f"{MONTH}-28"})
    assert r.status_code == 201, r.text
    assert r.json()["data"]["invoice_type"] == "ELECTRICITY"


@pytest.mark.parametrize("mode, code", [("BITCOIN", 422), ("cash;x", 422), ("upi", 201), ("Bank_Transfer", 201)])
def test_payment_mode_must_be_one_the_app_offers(http, a, fs, mode, code):
    res, _ = a.resident()
    r = http.post(V + "/payments/collect", headers=a.owner, json={
        "resident_id": res["id"], "invoice_id": f"{res['id']}:{MONTH}", "property_id": a.pg["id"], "collect_amount": 100,
        "payment_mode": mode, "transaction_reference": "UTR-MODE-0001"})
    assert r.status_code == code, r.text
    from app.firestore_db.summaries import COL

    fields = {k for s in fs.data.get(COL, {}).values() for k in s}
    assert not any(k.lower().endswith(("bitcoin", "cash;x")) for k in fields), fields
    if code == 201:
        assert fs.data["payments"][r.json()["data"]["payment_id"]]["method"] in ("UPI", "BANK_TRANSFER")
