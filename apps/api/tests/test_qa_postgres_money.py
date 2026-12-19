"""Recording money, payment links and Razorpay webhooks on a real Postgres. No call leaves the machine."""
import hashlib
import hmac
import json
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.models.invoice import Invoice
from app.models.notification import Notification
from app.models.payment import Payment
from app.models.receipt import Receipt
from tests.pg_support import API, make_world, pg_client

SECRET = "mock_webhook_secret"


@pytest.fixture
def w(monkeypatch):
    from app.core.config import settings
    from app.integrations.payment_gateway import RazorpayGateway

    for name, value in (("KEY_ID", "rzp_test_mock"), ("KEY_SECRET", "not-real"), ("WEBHOOK_SECRET", SECRET)):
        monkeypatch.setattr(settings, f"RAZORPAY_{name}", value)
    monkeypatch.setattr(RazorpayGateway, "create_order", lambda self, amount, *a, **k: {"order_id": f"order_{uuid.uuid4().hex[:12]}"})
    with pg_client() as client:
        world = make_world(client)
        world.r = world.resident()
        world.inv = world.bill(world.r, 8000)
        yield world


def manual(w, amount, inv=None, **extra):
    return w.call("POST", "/payments/manual", json={"invoice_id": (inv or w.inv)["id"], "amount": amount, "payment_mode": "CASH", **extra})


def link(w, amount, key=None):
    return w.call("POST", "/payments/links", json={"invoice_id": w.inv["id"], "amount": amount, "idempotency_key": key or uuid.uuid4().hex})


def webhook(w, body, signature=None):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    signature = signature or hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return w.client.post(f"{API}/payments/webhook/razorpay", content=raw, headers={b"X-Razorpay-Signature": signature.encode()})


def event(order, amount, kind="captured", pay=None, event_id=None):
    return {"event": f"payment.{kind}", "event_id": event_id or uuid.uuid4().hex, "payload": {"payment": {"entity": {
        "id": pay or f"pay_{uuid.uuid4().hex[:12]}", "order_id": order, "amount": amount, "currency": "INR", "method": "upi"}}}}


def order_of(w, response):
    with w.db() as db:
        return db.get(Payment, response.json()["data"]["payment_id"]).gateway_order_id


def books(w):
    """(paid on the bill, sum of settled payments, receipts): the first two must always agree."""
    with w.db() as db:
        inv = db.get(Invoice, w.inv["id"])
        done = db.query(Payment).filter(Payment.invoice_id == inv.id, Payment.status.in_(("PAID", "SUCCESS"))).all()
        receipts = db.query(Receipt).filter_by(invoice_id=inv.id).count()
        return Decimal(str(inv.paid_amount)), sum((Decimal(str(p.amount)) for p in done), Decimal(0)), receipts


def test_a_double_tap_records_the_money_once(w):
    got = Counter(r.status_code for r in w.together(*[lambda: manual(w, 3000)] * 4))
    assert got == {201: 1, 409: 3}
    assert books(w) == (3000, 3000, 1)


def test_different_part_payments_together_never_exceed_the_bill(w):
    got = [r.status_code for r in w.together(*[lambda a=a: manual(w, a) for a in (3000, 4000, 2500, 1000)])]
    paid, settled, receipts = books(w)
    assert max(got) < 500 and paid == settled <= 8000 and receipts == got.count(201)


def test_one_transfer_may_pay_two_bills_but_not_one_bill_twice(w):
    other = w.bill(w.r, 500, kind="ELECTRICITY")
    assert manual(w, 1000, reference_number="UTR998877665").status_code == 201
    assert manual(w, 1200, reference_number="UTR998877665").status_code == 409
    assert manual(w, 500, other, reference_number="UTR998877665").status_code == 201


def test_collecting_for_someone_then_paying_the_rest_closes_the_bill(w):
    body = {"resident_id": w.r["id"], "invoice_id": w.inv["id"], "property_id": w.home, "payment_mode": "CASH"}
    w.ok("POST", "/payments/collect", json={**body, "collect_amount": 2999.5})
    w.ok("POST", "/payments/collect", json={**body, "collect_amount": 5000.5})
    assert books(w) == (8000, 8000, 2)
    assert w.ok("GET", f"/invoices/{w.inv['id']}")["status"] == "PAID"


def test_a_link_that_ran_out_is_payable_again_when_reopened(w):
    first = link(w, 8000, "same-key-123")
    assert first.status_code == 201, first.text
    with w.db() as db:
        db.get(Payment, first.json()["data"]["payment_id"]).reservation_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    again = link(w, 8000, "same-key-123")
    token = again.json()["data"]["payment_url"].split("/")[-1]
    assert w.client.get(f"{API}/payments/links/{token}/checkout").status_code == 200
    assert link(w, 100).status_code == 409  # the whole bill is being paid


def test_a_failed_try_can_be_followed_by_a_successful_one(w):
    made = link(w, 8000)
    order, token = order_of(w, made), made.json()["data"]["payment_url"].split("/")[-1]
    assert webhook(w, event(order, 800000, "failed")).status_code == 200
    assert w.client.get(f"{API}/payments/links/{token}/checkout").status_code == 200
    assert webhook(w, event(order, 800000)).status_code == 200
    assert books(w) == (8000, 8000, 1)


def test_the_same_webhook_many_times_at_once_settles_once(w):
    body = event(order_of(w, link(w, 2500)), 250000)
    assert {r.status_code for r in w.together(*[lambda: webhook(w, body)] * 5)} == {200}
    assert books(w) == (2500, 2500, 1)


def test_money_that_cannot_be_applied_is_reported_to_the_owner_once(w):
    order = order_of(w, link(w, 8000))
    assert manual(w, 8000).status_code == 201  # paid in cash while the link was open
    late = event(order, 800000)
    assert [webhook(w, late).status_code for _ in range(3)] == [400] * 3
    with w.db() as db:
        assert db.query(Notification).filter_by(user_id=w.owner, kind="PAYMENT_REVIEW").count() == 1
    assert books(w) == (8000, 8000, 1)


@pytest.mark.parametrize("body", [
    b"[]", b"null", b"not json", {"event": "payment.captured"}, {"event": "payment.captured", "payload": []},
    {"event": "payment.captured", "payload": {"payment": {"entity": "x"}}}, event("order_unknown", "100"), event("order_unknown", 100)])
def test_strange_webhooks_never_crash(w, body):
    assert webhook(w, body).status_code in (400, 422)


def test_a_signature_that_is_not_plain_text_is_refused(w):
    assert webhook(w, {"event": "payment.captured"}, signature="\u00e9" * 64).status_code == 400
