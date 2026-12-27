"""T8: automatic rent reminders (3 days before the due day, on it, 3 days after), the owner's on/off switch,
and the job endpoint Cloud Scheduler calls. Same in-memory Firestore as test_firestore_security.py.

    cd apps/api
    .venv/bin/pytest launch_checks/test_rent_reminders.py -v
"""
from datetime import date, timedelta

import pytest

from launch_checks.test_firestore_security import MONTH, V, World, a, fs, http  # noqa: F401 -- fixtures

DUE = date.fromisoformat(f"{MONTH}-10")
SECRET = "test-only-jobs-secret"


@pytest.fixture
def outbox(monkeypatch):
    sent = []

    class Box:
        def send_email(self, to, subject, body_text, body_html=None):
            sent.append((to, subject, body_text))
            return True

    monkeypatch.setattr("app.tasks.firestore_jobs.get_email_provider", lambda: Box())
    return sent


@pytest.fixture
def pushes():
    from app.integrations.push_notifications import MockPushProvider

    MockPushProvider.sent.clear()
    yield MockPushProvider.sent
    MockPushProvider.sent.clear()


def _resident(a, fs, phone="9876500001", bed=0, name="Asha", email="asha@test.in"):
    r, me = a.resident(phone=phone, bed=bed, name=name, email=email)
    fs.data["residents"][r["id"]].update(rent_due_day=DUE.day, check_in_date=f"{MONTH}-01")
    return r, me


def _pay(fs, a, r, amount, status="SUCCESS", pid="p1"):
    fs.data.setdefault("payments", {})[pid] = {
        "company_id": a.co["id"], "property_id": a.pg["id"], "resident_id": r["id"], "amount": float(amount), "status": status,
        "billing_month": MONTH, "method": "UPI", "paid_at": f"{MONTH}-02T00:00:00+00:00", "created_at": f"{MONTH}-02T00:00:00+00:00"}


def _run(day):
    from app.tasks import firestore_jobs as jobs

    return jobs.rent_reminders(day)


def _alerts(fs, kind):
    return [n for n in fs.data.get("notifications", {}).values() if n["kind"] == kind]


def test_reminders_go_before_on_and_after_the_due_day_and_never_twice(http, a, fs, outbox, pushes):
    r, me = _resident(a, fs)
    assert http.post(V + "/notifications/device-token", headers=me,
                     json={"device_token": "ExponentPushToken[resident-1]", "platform": "android"}).status_code == 200
    sent = {}
    for offset in range(-5, 8):
        sent[offset] = _run(DUE + timedelta(days=offset))["reminded"]
    assert {k: v for k, v in sent.items() if v} == {-3: 1, 0: 1, 3: 1}
    assert [s for _, s, _ in outbox] == ["PG1: rent due soon", "PG1: rent due today", "PG1: rent overdue"]
    assert "INR 8,000.00" in outbox[0][2]
    assert [n["title"] for n in _alerts(fs, "RENT_REMINDER")] and all(n["user_id"] == r["user_id"] for n in _alerts(fs, "RENT_REMINDER"))
    assert len(_alerts(fs, "RENT_REMINDER")) == 3
    assert [p["title"] for p in pushes if p["to"] == "ExponentPushToken[resident-1]"] == ["Rent due soon", "Rent due today", "Rent overdue"]
    mine = http.get(V + "/notifications", headers=me).json()["data"]
    assert {n["kind"] for n in mine} == {"RENT_REMINDER"}  # the resident sees them in their own inbox


def test_second_run_the_same_day_sends_nothing(http, a, fs, outbox):
    _resident(a, fs)
    assert _run(DUE)["reminded"] == 1
    assert _run(DUE)["reminded"] == 0
    assert len(outbox) == 1
    assert len(_alerts(fs, "RENT_REMINDER")) == 1
    summary = _alerts(fs, "RENT_REMINDERS")
    assert len(summary) == 1 and summary[0]["body"] == "Reminders sent to 1 resident today."


def test_paid_resident_gets_nothing_and_partial_payment_is_reminded_of_the_rest(http, a, fs, outbox):
    paid, _ = _resident(a, fs)
    part, _ = _resident(a, fs, phone="9876500002", bed=1, name="Bina", email="bina@test.in")
    _pay(fs, a, paid, 8000, pid="p1")
    _pay(fs, a, part, 3000, pid="p2")
    assert _run(DUE)["reminded"] == 1
    assert [to for to, _, _ in outbox] == ["bina@test.in"]
    assert "INR 5,000.00" in outbox[0][2]


def test_payment_waiting_for_the_owner_gets_no_reminder(http, a, fs, outbox):
    r, _ = _resident(a, fs)
    _pay(fs, a, r, 8000, status="PENDING_VERIFICATION")
    out = _run(DUE)
    assert (out["reminded"], out["waiting"]) == (0, 1)
    assert outbox == [] and _alerts(fs, "RENT_REMINDER") == [] and _alerts(fs, "RENT_REMINDERS") == []


def test_owner_can_turn_reminders_off(http, a, fs, outbox):
    _resident(a, fs)
    r = http.get(V + "/settings/company", headers=a.owner)
    assert r.json()["data"]["rent_reminders_enabled"] is True
    r = http.patch(V + "/settings/company", headers=a.owner, json={"rent_reminders_enabled": False})
    assert r.status_code == 200 and r.json()["data"]["rent_reminders_enabled"] is False
    assert _run(DUE)["reminded"] == 0
    assert outbox == []
    assert http.patch(V + "/settings/company", headers=a.owner, json={"rent_reminders_enabled": True}).status_code == 200
    assert _run(DUE)["reminded"] == 1


def test_resident_who_turned_rent_notifications_off_gets_nothing(http, a, fs, outbox):
    r, _ = _resident(a, fs)
    fs.data["residents"][r["id"]]["rent_notifications"] = False
    assert _run(DUE)["reminded"] == 0 and outbox == []


def test_daily_email_budget_is_kept_but_the_app_reminder_still_goes(http, a, fs, outbox, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "RENT_REMINDER_EMAILS_DAILY", 1)
    _resident(a, fs)
    _resident(a, fs, phone="9876500002", bed=1, name="Bina", email="bina@test.in")
    out = _run(DUE)
    assert (out["reminded"], out["reminders_sent"], out["emails_capped"]) == (2, 1, 1)
    assert len(outbox) == 1 and len(_alerts(fs, "RENT_REMINDER")) == 2


def test_job_endpoint_needs_the_secret(http, a, monkeypatch):
    from app.core.config import settings

    path = V + "/jobs/rent-reminders"
    monkeypatch.setattr(settings, "JOBS_SECRET", "")
    assert http.post(path, headers={"X-Jobs-Secret": ""}).status_code == 404  # switched off
    assert http.post(path, headers={"X-Jobs-Secret": "anything"}).status_code == 404
    monkeypatch.setattr(settings, "JOBS_SECRET", SECRET)
    assert http.post(path).status_code == 403
    assert http.post(path, headers={"X-Jobs-Secret": "wrong"}).status_code == 403
    assert http.post(path, headers={"Authorization": f"Bearer {SECRET}"}).status_code == 403
    r = http.post(path, headers={"X-Jobs-Secret": SECRET})
    assert r.status_code == 200, r.text
    assert set(r.json()["data"]) >= {"reminded", "reminders_sent", "waiting"}
    assert SECRET not in r.text
