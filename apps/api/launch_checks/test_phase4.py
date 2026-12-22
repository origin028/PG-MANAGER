"""Phase 4 launch checks: features that were broken on the Firestore backend. Same in-memory Firestore
as test_firestore_security.py.

    cd apps/api
    .venv/bin/pytest launch_checks/test_phase4.py -v
"""
from datetime import date, datetime, timedelta, timezone

import pytest

from launch_checks.test_firestore_security import MONTH, V, World, _kitchen_on, a, b, fs, http  # noqa: F401 -- fixtures


def _data(r, code=200):
    assert r.status_code == code, r.text
    return r.json()["data"]


# ------------------------------------------------------------------ 4.1 kitchen logins
def _cook(http, a):
    _kitchen_on(http, a)
    staff = _data(http.post(V + "/kitchen/staff", headers=a.owner, json={
        "full_name": "Cook", "username": "cook-a", "phone": "9876522222", "password": "secret12"}), 201)
    r = http.post(V + "/auth/login", json={"identifier": "cook-a", "password": "secret12"})
    tokens = _data(r)
    return staff, tokens, {"Authorization": f"Bearer {tokens['access_token']}"}


def test_kitchen_login_refreshes_and_changes_its_password(http, a):
    _, tokens, cook = _cook(http, a)
    fresh = _data(http.post(V + "/auth/refresh", json={"refresh_token": tokens["refresh_token"]}))
    assert http.get(V + "/auth/me", headers={"Authorization": f"Bearer {fresh['access_token']}"}).status_code == 200
    me = {"Authorization": f"Bearer {fresh['access_token']}"}
    r = http.post(V + "/auth/change-password", headers=me, json={"current_password": "secret12", "new_password": "newsecret34"})
    assert r.status_code == 200, r.text
    assert http.post(V + "/auth/login", json={"identifier": "cook-a", "password": "secret12"}).status_code == 401
    assert http.post(V + "/auth/login", json={"identifier": "cook-a", "password": "newsecret34"}).status_code == 200


def test_deactivated_kitchen_login_is_refused_at_once(http, a):
    staff, tokens, cook = _cook(http, a)
    assert http.patch(f"{V}/kitchen/staff/{staff['id']}", headers=a.owner, json={"is_active": False}).status_code == 200
    assert http.get(V + "/auth/me", headers=cook).status_code == 401
    assert http.post(V + "/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401
    assert http.post(V + "/auth/login", json={"identifier": "cook-a", "password": "secret12"}).status_code in (401, 403)


@pytest.mark.parametrize("path", ["/residents", "/invoices", "/reports/finance", "/reports/financial", "/reports/homes",
                                  "/expenses", "/complaints", "/staff", "/announcements", "/leads", "/settings/company",
                                  "/resident/dashboard", "/kitchen/settings"])
def test_kitchen_login_reaches_only_the_kitchen(http, a, path):
    _, _, cook = _cook(http, a)
    sep = "&" if "?" in path else "?"
    assert http.get(f"{V}{path}{sep}property_id={a.pg['id']}", headers=cook).status_code in (403, 404), path


def test_kitchen_login_reaches_kitchen_menu_profile_and_homes(http, a):
    _, _, cook = _cook(http, a)
    for path in ("/auth/me", "/properties", f"/food-menus?property_id={a.pg['id']}", f"/kitchen/today?property_id={a.pg['id']}"):
        assert http.get(V + path, headers=cook).status_code == 200, path


# ------------------------------------------------------------------ 4.5 expenses
def _expense(http, a, **over):
    body = {"property_id": a.pg["id"], "title": "Vegetables", "amount": 1234.56, "category": "groceries",
            "method": "cash", "date": f"{MONTH}-03", **over}
    return http.post(V + "/expenses", headers=a.owner, json=body)


def test_expenses_add_list_edit_delete_in_whole_paise(http, a, fs):
    e = _data(_expense(http, a), 201)
    assert (e["amount"], e["amount_paise"], e["category"], e["method"]) == (1234.56, 123456, "GROCERIES", "CASH")
    assert fs.data["expenses"][e["id"]]["amount_paise"] == 123456 and "amount" not in fs.data["expenses"][e["id"]]
    _data(_expense(http, a, title="Salary", amount=0.1, category="SALARY", date=f"{MONTH}-04"), 201)
    listed = _data(http.get(f"{V}/expenses?property_id={a.pg['id']}", headers=a.owner))
    assert (listed["count"], listed["total_amount"]) == (2, 1234.66)
    assert [x["title"] for x in listed["expenses"]] == ["Salary", "Vegetables"]  # newest date first
    assert _data(http.get(f"{V}/expenses?category=salary", headers=a.owner))["count"] == 1
    assert _data(http.get(f"{V}/expenses?date_from={MONTH}-04&date_to={MONTH}-04", headers=a.owner))["count"] == 1
    edited = _data(http.patch(f"{V}/expenses/{e['id']}", headers=a.owner, json={"amount": "99.99", "notes": None}))
    assert (edited["amount_paise"], edited["title"]) == (9999, "Vegetables")
    assert _data(http.delete(f"{V}/expenses/{e['id']}", headers=a.owner)) == {"deleted_id": e["id"]}
    assert http.get(f"{V}/expenses/{e['id']}", headers=a.owner).status_code == 404


@pytest.mark.parametrize("bad", [{"amount": 0}, {"amount": -5}, {"amount": 1.005}, {"amount": "abc"}, {"category": "PARTY"},
                                 {"title": ""}, {"date": "yesterday"}])
def test_expense_input_is_checked(http, a, bad):
    assert _expense(http, a, **bad).status_code == 422


def test_same_expense_form_sent_twice_is_recorded_once(http, a):
    one = _data(_expense(http, a, idempotency_key="form-1"), 201)
    two = _data(_expense(http, a, idempotency_key="form-1"), 201)
    assert one["id"] == two["id"]
    assert _data(http.get(V + "/expenses", headers=a.owner))["count"] == 1


def test_expenses_stay_inside_their_company_and_away_from_residents(http, a, b):
    e = _data(_expense(http, a), 201)
    for method, path in (("GET", f"/expenses/{e['id']}"), ("PATCH", f"/expenses/{e['id']}"), ("DELETE", f"/expenses/{e['id']}")):
        assert http.request(method, V + path, headers=b.owner, json={"title": "x"}).status_code == 404, path
    assert _data(http.get(V + "/expenses", headers=b.owner))["count"] == 0
    assert http.get(f"{V}/expenses?property_id={a.pg['id']}", headers=b.owner).status_code == 404
    assert http.post(V + "/expenses", headers=b.owner, json={"property_id": a.pg["id"], "title": "x", "amount": 1}).status_code == 404
    _, me = a.resident()
    assert http.get(V + "/expenses", headers=me).status_code == 403
    assert http.post(V + "/expenses", headers=me, json={"property_id": a.pg["id"], "title": "x", "amount": 1}).status_code == 403


def test_manager_sees_only_the_expenses_of_their_homes(http, a, fs):
    from app.core.security import create_access_token

    other = a.repo.create_property(company_id=a.co["id"], name="PG other", code="PO")
    _data(_expense(http, a), 201)
    fs.data["users"]["mgr"] = {"company_id": a.co["id"], "role_name": "PROPERTY_MANAGER", "full_name": "M", "is_active": True,
                               "property_ids": [other["id"]]}
    mgr = {"Authorization": f"Bearer {create_access_token('mgr')}"}
    assert _data(http.get(V + "/expenses", headers=mgr))["count"] == 0
    assert http.get(f"{V}/expenses?property_id={a.pg['id']}", headers=mgr).status_code == 404


def test_expenses_count_in_finance_and_reports(http, a):
    res, _ = a.resident()
    _data(_expense(http, a, amount=1000, category="SALARY", date=f"{MONTH}-02"), 201)
    _data(_expense(http, a, amount=500.5, category="GROCERIES", date=f"{MONTH}-05"), 201)
    _data(_expense(http, a, amount=10, date="2020-01-01"), 201)  # another month
    cur = _data(http.get(V + "/reports/finance", headers=a.owner))["current"]
    assert (cur["spent"], cur["spent_by_category"]) == (1500.5, {"SALARY": 1000.0, "GROCERIES": 500.5})
    assert cur["profit"] == round(cur["collected"] - 1500.5, 2)
    one = _data(http.get(f"{V}/reports/finance?property_id={a.pg['id']}", headers=a.owner))["current"]
    assert one["spent"] == 1500.5
    fin = _data(http.get(V + "/reports/financial", headers=a.owner))
    assert (fin["total_expenses"], fin["expense_count"]) == (1510.5, 3)
    assert fin["net_operating_profit"] == round(fin["gross_collections"] - 1510.5, 2)


def test_postgres_only_pages_are_not_mounted_on_firestore(http, a):
    for path in ("/users", "/notices"):
        assert http.get(V + path, headers=a.owner).status_code == 404, path


# ------------------------------------------------------------------ 4.6 complaint photos
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 200


def test_complaint_photo_is_kept_and_shown_to_that_resident_and_the_owner(http, a, b):
    res, me = a.resident()
    other_res, other = a.resident(phone="9876500002", bed=1, name="Bina")
    bad = http.post(V + "/resident/complaints/upload-photo", headers=me, files={"photo": ("a.html", b"<html>", "text/html")})
    assert bad.status_code == 400
    path = _data(http.post(V + "/resident/complaints/upload-photo", headers=me, files={"photo": ("a.png", PNG, "image/png")}))["photo_path"]
    c = _data(http.post(V + "/resident/complaints", headers=me, json={"title": "Fan", "description": "Broken", "photo_path": path}), 201)
    cid = c["id"]
    assert http.get(f"{V}/complaints/{cid}/photo", headers=a.owner).status_code == 200
    assert http.get(f"{V}/complaints/{cid}/photo", headers=me).status_code == 200
    assert http.get(f"{V}/complaints/{cid}/photo", headers=other).status_code in (403, 404)
    assert http.get(f"{V}/complaints/{cid}/photo", headers=b.owner).status_code == 404


# ------------------------------------------------------------------ 4.7 daily jobs
@pytest.fixture
def outbox(monkeypatch):
    from app.integrations import email

    sent = []

    class Box:
        def send_email(self, to, subject, body_text, body_html=None):
            sent.append((to, subject))
            return True

    monkeypatch.setattr("app.tasks.firestore_jobs.get_email_provider", lambda: Box())
    return sent


def _set(fs, rid, **fields):
    fs.data["residents"][rid].update(fields)


def test_kyc_reminder_goes_once_two_days_before_the_deadline(http, a, fs, outbox):
    from app.tasks import firestore_jobs as jobs

    res, _ = a.resident(email="asha@test.in")
    now = datetime.now(timezone.utc)
    _set(fs, res["id"], kyc_status="PENDING", kyc_due_at=(now + timedelta(days=1, hours=2)).isoformat())
    assert jobs.kyc_reminders(now)["reminders_sent"] == 1
    assert jobs.kyc_reminders(now)["reminders_sent"] == 0  # same day, run again
    assert jobs.kyc_reminders(now + timedelta(days=1))["reminders_sent"] == 0  # next day: once per deadline
    assert [s for _, s in outbox] == ["PG1: please finish your KYC"]


def test_kyc_deadline_tells_resident_and_owner_once_and_access_is_paused(http, a, fs, outbox):
    from app.firestore_db.push import drain
    from app.tasks import firestore_jobs as jobs

    res, me = a.resident(email="asha@test.in")
    now = datetime.now(timezone.utc)
    _set(fs, res["id"], kyc_status="PENDING", kyc_due_at=(now - timedelta(minutes=5)).isoformat())
    assert http.get(V + "/resident/dashboard", headers=me).status_code == 403  # paused the minute it passed
    first = jobs.kyc_deadlines(now)
    again = jobs.kyc_deadlines(now)
    later = jobs.kyc_deadlines(now + timedelta(days=1))
    drain()
    assert (first["access_paused"], first["emails_sent"]) == (1, 1)
    assert (again["access_paused"], again["emails_sent"], later["access_paused"], later["emails_sent"]) == (0, 0, 0, 0)
    assert len(outbox) == 1
    alerts = [n for n in fs.data["notifications"].values() if n["kind"] == "ACCESS_PAUSED"]
    assert len(alerts) == 1
    assert http.post(f"{V}/residents/{res['id']}/kyc/verify", headers=a.owner, json={}).status_code == 200
    assert http.get(V + "/resident/dashboard", headers=me).status_code == 200  # verifying reopens access


def test_one_email_per_resident_per_day_across_jobs(http, a, fs, outbox):
    from app.tasks import firestore_jobs as jobs

    res, _ = a.resident(email="asha@test.in")
    now = datetime.now(timezone.utc)
    _set(fs, res["id"], kyc_status="PENDING", kyc_due_at=(now - timedelta(minutes=5)).isoformat())
    assert jobs.claim_today(res["id"], "rent-reminders", jobs._pg_day(now))  # a rent reminder went out today
    assert jobs.kyc_deadlines(now)["emails_sent"] == 0
    assert jobs.kyc_deadlines(now + timedelta(days=1))["emails_sent"] == 1  # tried again the next day
    assert len(outbox) == 1


def test_rent_reminders_go_once_a_day_to_those_who_owe(http, a, fs, outbox):
    from app.tasks import firestore_jobs as jobs

    owing, _ = a.resident(email="asha@test.in")
    paid, _ = a.resident(phone="9876500002", bed=1, name="Bina", email="bina@test.in")
    for r in (owing, paid):
        _set(fs, r["id"], rent_due_day=5, check_in_date=f"{MONTH}-01")
    fs.data.setdefault("payments", {})["p1"] = {
        "company_id": a.co["id"], "property_id": a.pg["id"], "resident_id": paid["id"], "amount": 8000.0, "status": "SUCCESS",
        "billing_month": MONTH, "paid_at": f"{MONTH}-02T00:00:00+00:00", "created_at": f"{MONTH}-02T00:00:00+00:00"}
    due_day = date.fromisoformat(f"{MONTH}-05")
    assert jobs.rent_reminders(due_day)["reminders_sent"] == 1
    assert jobs.rent_reminders(due_day)["reminders_sent"] == 0
    assert jobs.rent_reminders(due_day + timedelta(days=1))["reminders_sent"] == 0  # overdue: every third day
    assert jobs.rent_reminders(due_day + timedelta(days=3))["reminders_sent"] == 1
    assert [to for to, _ in outbox] == ["asha@test.in", "asha@test.in"]


def test_jobs_run_as_a_command(http, a, capsys):
    from app.tasks import firestore_jobs as jobs

    assert jobs.main(["daily"]) == 0
    assert jobs.main(["nope"]) == 2
    out = capsys.readouterr().out
    assert "kyc-deadlines" in out and "rent-reminders" in out


# ------------------------------------------------------------------ 4.8 owner push alerts
TOKEN = "ExponentPushToken[owner-phone-1]"


@pytest.fixture
def pushes():
    from app.integrations.push_notifications import MockPushProvider

    MockPushProvider.sent.clear()
    MockPushProvider.dead_tokens.clear()
    yield MockPushProvider
    MockPushProvider.sent.clear()
    MockPushProvider.dead_tokens.clear()


def _register(http, headers, token=TOKEN):
    assert http.post(V + "/notifications/device-token", headers=headers, json={"device_token": token, "platform": "ios"}).status_code == 200


def test_owner_alert_is_pushed_to_the_owners_phone(http, a, fs, pushes):
    from app.firestore_db import ops
    from app.firestore_db.push import drain

    _register(http, a.owner)
    ops.notify_owners(a.co["id"], title="New sign-up", body="Asha wants to join", kind="SIGNUP", link="/manage/approvals", dedupe_key="x")
    ops.notify_owners(a.co["id"], title="New sign-up", body="Asha wants to join", kind="SIGNUP", link="/manage/approvals", dedupe_key="x")
    drain()
    assert [(m["to"], m["title"], m["data"]["link"]) for m in pushes.sent] == [(TOKEN, "New sign-up", "/manage/approvals")]


def test_a_push_never_slows_or_fails_the_request(http, a, fs, pushes, monkeypatch):
    import threading
    import time

    from app.firestore_db.push import drain
    from app.integrations import push_notifications

    _register(http, a.owner)
    release = threading.Event()

    def stuck(self, messages):
        release.wait(5)
        raise OSError("Expo is down")

    monkeypatch.setattr(push_notifications.MockPushProvider, "send_many", stuck)
    started = time.monotonic()
    r = http.post(V + "/auth/resident/register/otp/request", files={"x": (None, "y")}, data={
        "primary_phone": "9876512121", "email": "tag@test.in", "full_name": "Ravi", "property_id": a.pg["id"]})
    from app.integrations.email import DevMockEmailProvider

    otp = DevMockEmailProvider.get_last_otp("tag@test.in")
    r = http.post(V + "/auth/resident/register/otp/verify", json={"phone": "9876512121", "otp": otp})
    assert r.status_code == 200, r.text
    assert time.monotonic() - started < 3
    release.set()
    drain()


def test_dead_phone_tokens_are_removed(http, a, fs, pushes):
    from app.firestore_db import ops
    from app.firestore_db.push import drain

    _register(http, a.owner)
    _register(http, a.owner, "ExponentPushToken[uninstalled]")
    pushes.dead_tokens.add("ExponentPushToken[uninstalled]")
    ops.notify_owners(a.co["id"], title="KYC sent", body="b", kind="KYC")
    drain()
    left = [t["device_token"] for t in fs.data["device_tokens"].values()]
    assert left == [TOKEN]


def test_sign_out_deletes_this_phones_token(http, a, fs, pushes):
    _register(http, a.owner)
    assert len(fs.data["device_tokens"]) == 1
    r = http.post(V + "/auth/logout", headers=a.owner, json={"refresh_token": a.tokens["refresh_token"], "device_token": TOKEN})
    assert r.status_code == 200
    assert fs.data["device_tokens"] == {}


def test_a_phone_alerts_only_whoever_signed_in_on_it_last(http, a, fs, pushes):
    _register(http, a.owner)
    _, me = a.resident()
    _register(http, me)
    assert [t["user_id"] for t in fs.data["device_tokens"].values()] != [None] and len(fs.data["device_tokens"]) == 1


# ------------------------------------------------------------------ 4.9 attendance
def test_server_tells_the_app_attendance_is_not_available(http):
    features = _data(http.get(V + "/health"))["features"]
    assert features == {"attendance": False, "expenses": True}
