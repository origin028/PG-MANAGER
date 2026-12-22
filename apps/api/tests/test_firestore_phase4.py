"""Firestore backend on the emulator: expenses, the daily reminder jobs and owner push alerts."""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.rate_limit import reset_rate_limits
from tests.firestore_support import World, at_once, build_client, needs_emulator

pytestmark = needs_emulator


@pytest.fixture(scope="module")
def client():
    return build_client()


@pytest.fixture
def w(client):
    reset_rate_limits()
    return World(client)


def data(r, code=200):
    assert r.status_code == code, r.text
    return r.json()["data"]


@pytest.fixture
def outbox(monkeypatch):
    sent = []

    class Box:
        def send_email(self, to, subject, body_text, body_html=None):
            sent.append((to, subject))
            return True

    monkeypatch.setattr("app.tasks.firestore_jobs.get_email_provider", lambda: Box())
    return sent


def only_mine(sent, w):
    return [s for s in sent if s[0].endswith(f"@{w.pid}.test")]


def test_expenses_round_trip_and_reach_the_finance_report(w):
    month = date.today().isoformat()[:7]
    e = data(w.call("POST", "/expenses", json={"property_id": w.pid, "title": "Gas", "amount": 1999.99,
                                               "category": "UTILITIES", "date": f"{month}-01"}), 201)
    assert e["amount_paise"] == 199999
    assert data(w.call("PATCH", f"/expenses/{e['id']}", json={"amount": 10}))["amount"] == 10.0
    listed = data(w.call("GET", f"/expenses?property_id={w.pid}"))
    assert (listed["count"], listed["total_amount"]) == (1, 10.0)
    cur = data(w.call("GET", f"/reports/finance?property_id={w.pid}"))["current"]
    assert (cur["spent"], cur["spent_by_category"]) == (10.0, {"UTILITIES": 10.0})
    data(w.call("DELETE", f"/expenses/{e['id']}"))
    assert data(w.call("GET", f"/expenses?property_id={w.pid}"))["count"] == 0


def test_same_expense_sent_at_once_twice_is_one_expense_or_two_clean_ones(w):
    out = at_once(2, lambda i: w.call("POST", "/expenses", json={"property_id": w.pid, "title": f"T{i}", "amount": 5}).status_code)
    assert out == [201, 201]
    assert data(w.call("GET", f"/expenses?property_id={w.pid}"))["total_amount"] == 10.0


def test_reminder_jobs_send_once_even_when_two_run_together(w, outbox):
    from app.tasks import firestore_jobs as jobs

    now = datetime.now(timezone.utc)
    soon = w.resident(email=f"soon@{w.pid}.test", kyc_due_at=(now + timedelta(days=1)).isoformat())
    late = w.resident(email=f"late@{w.pid}.test", phone="9876543211", kyc_due_at=(now - timedelta(hours=1)).isoformat())
    at_once(2, lambda i: (jobs.kyc_deadlines(now), jobs.kyc_reminders(now)))
    jobs.kyc_deadlines(now)
    jobs.kyc_reminders(now)
    assert sorted(to for to, _ in only_mine(outbox, w)) == [f"late@{w.pid}.test", f"soon@{w.pid}.test"]
    from app.firestore_db.client import db
    from app.firestore_db.push import drain

    drain()
    alerts = [s.to_dict() for s in db().collection("notifications").where("company_id", "==", w.cid).stream()]
    assert [a["kind"] for a in alerts] == ["ACCESS_PAUSED"]
    assert soon.id and late.id


def test_rent_reminder_on_the_due_day_once(w, outbox):
    from app.tasks import firestore_jobs as jobs

    month = date.today().isoformat()[:7]
    w.resident(email=f"rent@{w.pid}.test", check_in_date=f"{month}-01", rent_due_day=5)
    due = date.fromisoformat(f"{month}-05")
    at_once(2, lambda i: jobs.rent_reminders(due))
    jobs.rent_reminders(due)
    assert len(only_mine(outbox, w)) == 1


def test_owner_push_reaches_the_phone_and_dead_tokens_go(w):
    from app.firestore_db import ops
    from app.firestore_db.client import db
    from app.firestore_db.push import drain
    from app.integrations.push_notifications import MockPushProvider

    uid = str(uuid.uuid4())
    owner = w.login("SUPER_ADMIN", user_id=uid)
    live, dead = f"ExponentPushToken[{uuid.uuid4().hex}]", f"ExponentPushToken[{uuid.uuid4().hex}]"
    for t in (live, dead):
        data(w.call("POST", "/notifications/device-token", owner, json={"device_token": t, "platform": "android"}))
    MockPushProvider.dead_tokens.add(dead)
    try:
        ops.notify_owners(w.cid, title="Hello", body="There", kind="TEST")
        drain()
        assert {m["to"] for m in MockPushProvider.sent} >= {live, dead}
        left = {s.to_dict()["device_token"] for s in db().collection("device_tokens").where("user_id", "==", uid).stream()}
        assert left == {live}
        w.call("POST", "/auth/logout", owner, json={"device_token": live})
        assert not list(db().collection("device_tokens").where("user_id", "==", uid).stream())
    finally:
        MockPushProvider.dead_tokens.discard(dead)
