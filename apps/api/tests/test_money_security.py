"""Security audit regressions for invoices, bank webhooks, payment history and audit rows."""
import hashlib
import hmac
import json
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app.api.v1.endpoints import payments as payments_api
from app.core.config import settings
from app.integrations.whatsapp import WhatsAppCloudProvider
from app.models.audit_log import AuditLog
from app.models.invoice import Invoice
from app.models.payment import Payment
from app.models.property import Company, Property
from app.models.receipt import Receipt
from app.models.resident import Resident
from app.models.user import User, UserPropertyAccess
from app.tasks import reminder_jobs
from tests.test_payment_webhooks import WEBHOOK_SECRET, make_webhook_headers_and_body
from tests.test_phase3_payment_completion import auth, setup_test_context

BANK = "/api/v1/payments/upi/webhook/bank"
BANK_SECRET = "bank-secret"


@pytest.fixture
def ctx(client, monkeypatch):
    """Resident 1 has a 5,000 invoice with a pending UPI payment for all of it."""
    monkeypatch.setattr(settings, "UPI_BANK_WEBHOOK_SECRET", BANK_SECRET)
    tokens, ids = setup_test_context(client.app.state.testing_session)
    invoice_id = client.post("/api/v1/invoices", headers=auth(tokens["pm1"]), json={
        "property_id": str(ids["p1"]), "resident_id": str(ids["res1"]), "billing_month": "2026-11",
        "amount": 5000.0, "due_date": "2026-11-10"}).json()["data"]["id"]
    with client.app.state.testing_session() as db:
        payment = add_payment(db, ids, uuid.UUID(invoice_id), "TXNREF1")
        db.commit()
        return {"tokens": tokens, "ids": ids, "invoice": uuid.UUID(invoice_id), "payment": payment.id,
                "session": client.app.state.testing_session}


def add_payment(db, ids, invoice_id, ref, amount="5000", status="PENDING", expires_in=30, **extra):
    payment = Payment(**{
        "property_id": ids["p1"], "invoice_id": invoice_id, "resident_id": ids["res1"],
        "payment_number": f"PAY-{uuid.uuid4().hex[:12]}", "amount": Decimal(amount), "payment_mode": "UPI",
        "gateway_order_id": ref, "status": status, "idempotency_key": uuid.uuid4().hex,
        "reservation_expires_at": datetime.now(timezone.utc) + timedelta(minutes=expires_in), **extra})
    db.add(payment)
    db.flush()
    return payment


def state(ctx):
    with ctx["session"]() as db:
        invoice = db.get(Invoice, ctx["invoice"])
        return db.get(Payment, ctx["payment"]).status, invoice.status, invoice.paid_amount, db.query(Receipt).count()


def bank(client, **fields):
    return bank_raw(client, json.dumps(fields).encode())


def bank_raw(client, body):
    signature = hmac.new(BANK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return client.post(BANK, content=body, headers={"X-Bank-Signature": signature, "Content-Type": "application/json"})


GOOD = {"transaction_ref": "TXNREF1", "bank_reference": "UTR1", "status": "SUCCESS", "amount": 5000}


# --- finding 8: bank webhook ---------------------------------------------------------------

@pytest.mark.parametrize("change,code", [
    ({"amount": None}, 422), ({"amount": 0}, 422), ({"amount": -5000}, 422), ({"amount": ""}, 422),
    ({"amount": "NaN"}, 422), ({"amount": 4999.99}, 422), ({"amount": 500000}, 422), ({"am": 1}, 422),
    ({"status": None}, 422), ({"status": "FAILED"}, 200), ({"status": "PENDING"}, 200),
    ({"status": "UNSUCCESSFUL"}, 200), ({"event_type": "REFUND"}, 200), ({"txnStatus": "FAILURE"}, 200),
    ({"bank_reference": None}, 422), ({"currency": "USD"}, 422),
])
def test_bank_webhook_settles_nothing_it_cannot_confirm(client, ctx, change, code):
    for _ in range(2):  # a resend is recorded once
        r = bank(client, **{**GOOD, **change})
        assert r.status_code == code, r.text
    _, invoice_status, paid, receipts = state(ctx)
    assert (invoice_status, paid, receipts) == ("PENDING", 0, 0)
    with ctx["session"]() as db:
        row = db.query(AuditLog).filter_by(action="UPI_BANK_NOTIFICATION_REVIEW").one()
        assert row.company_id == db.get(Property, ctx["ids"]["p1"]).company_id
        assert row.resource_id == str(ctx["payment"]) and row.details["reason"]

    # The genuine confirmation that follows still settles.
    assert bank(client, **GOOD).status_code == 200
    assert state(ctx) == ("PAID", "PAID", Decimal("5000.00"), 1)


def test_bank_webhook_refuses_the_bare_secret_as_a_signature(client, ctx):
    for signature in (BANK_SECRET, b"\xff"):
        assert client.post(BANK, json=GOOD, headers={"X-Bank-Signature": signature}).status_code == 401
    assert state(ctx)[0] != "PAID"


@pytest.mark.parametrize("payload", [
    GOOD,
    {"tr": "TXNREF1", "utr": "UTR1", "am": "5000.00", "cu": "INR", "status": "success"},
    {"transaction_ref": "TXNREF1", "rrn": 635412345678, "amount": "5000", "txn_status": "CREDITED", "event_id": "e1"},
])
def test_genuine_bank_confirmations_settle_once(client, ctx, payload):
    for _ in range(2):
        assert bank(client, **payload).status_code == 200
    assert state(ctx) == ("PAID", "PAID", Decimal("5000.00"), 1)


def test_bank_credit_that_cannot_be_applied_is_kept_for_review(client, ctx):
    with ctx["session"]() as db:
        db.get(Invoice, ctx["invoice"]).status = "CANCELLED"
        db.commit()
    assert bank(client, **GOOD).status_code == 409
    assert bank(client, **{**GOOD, "transaction_ref": "UNKNOWN"}).status_code == 404
    assert bank(client, status="SUCCESS", amount=1).status_code == 422
    assert bank_raw(client, b"[]").status_code == 400
    with ctx["session"]() as db:
        reasons = {r.details["reason"] for r in db.query(AuditLog).filter_by(action="UPI_BANK_NOTIFICATION_REVIEW")}
    assert len(reasons) == 3 and any("cancelled invoice" in r for r in reasons)


def test_second_credit_for_a_settled_payment_is_flagged(client, ctx):
    bank(client, **GOOD)
    assert bank(client, **{**GOOD, "bank_reference": "UTR2"}).status_code == 200
    assert state(ctx) == ("PAID", "PAID", Decimal("5000.00"), 1)
    with ctx["session"]() as db:
        assert "already settled" in db.query(AuditLog).filter_by(action="UPI_BANK_NOTIFICATION_REVIEW").one().details["reason"]


def test_notification_for_another_terminal_is_refused(client, ctx, monkeypatch):
    monkeypatch.setattr(settings, "UPI_BANK_TERMINAL_ID", "T1")
    assert bank(client, **GOOD, terminal_id="T2").status_code == 422
    assert bank(client, **GOOD, terminal_id="t1").status_code == 200


# --- finding 40: invoice status ------------------------------------------------------------

def patch_status(client, ctx, value):
    return client.patch(f"/api/v1/invoices/{ctx['invoice']}", headers=auth(ctx["tokens"]["pm1"]), json={"status": value})


@pytest.mark.parametrize("payment_status,expires_in,allowed", [
    ("PENDING", 30, False), ("PENDING", -1, True), ("PENDING_VERIFICATION", -1, False), ("PAID", -1, False),
    ("SUCCESS", -1, False), ("FAILED", 30, True), ("CANCELLED", 30, True),
])
def test_invoice_cancel_respects_payments(client, ctx, payment_status, expires_in, allowed):
    with ctx["session"]() as db:
        payment = db.get(Payment, ctx["payment"])
        payment.status = payment_status
        payment.reservation_expires_at = datetime.now(timezone.utc) + timedelta(minutes=expires_in)
        db.commit()
    assert patch_status(client, ctx, "CANCELLED").status_code == (200 if allowed else 409)
    assert state(ctx)[1] == ("CANCELLED" if allowed else "PENDING")
    if allowed:
        assert patch_status(client, ctx, "PENDING").status_code == 200  # reopening an unpaid bill is fine


@pytest.mark.parametrize("current,paid,new,allowed", [
    ("PAID", "5000", "PENDING", False), ("PAID", "5000", "OVERDUE", False), ("PAID", "5000", "CANCELLED", False),
    ("PARTIALLY_PAID", "2000", "PENDING", False), ("PARTIALLY_PAID", "2000", "CANCELLED", False),
    ("PARTIALLY_PAID", "2000", "OVERDUE", True), ("OVERDUE", "2000", "PENDING", False), ("OVERDUE", "0", "PENDING", True),
])
def test_invoice_status_cannot_contradict_recorded_money(client, ctx, current, paid, new, allowed):
    with ctx["session"]() as db:
        invoice = db.get(Invoice, ctx["invoice"])
        invoice.status, invoice.paid_amount = current, Decimal(paid)
        db.get(Payment, ctx["payment"]).status = "FAILED"
        db.commit()
    assert patch_status(client, ctx, new).status_code == (200 if allowed else 409)
    assert state(ctx)[1] == (new if allowed else current)


def test_no_reminder_for_a_zero_balance(client, ctx, monkeypatch):
    sent = []
    monkeypatch.setattr(reminder_jobs, "get_email_provider", lambda: type("P", (), {"send_email": lambda s, *a: sent.append(a)})())
    with ctx["session"]() as db:
        invoice = db.get(Invoice, ctx["invoice"])
        invoice.paid_amount = invoice.amount
        db.commit()
        reminder_jobs.run_payment_reminders(db, today=date(2026, 12, 1))
        db.refresh(invoice)
        assert invoice.status == "PENDING" and not sent


# --- findings 39 and 68: residents see only their own invoices -----------------------------

def test_resident_invoice_list_is_limited_to_their_own(client, ctx):
    ids, tokens = ctx["ids"], ctx["tokens"]
    with ctx["session"]() as db:
        db.get(Resident, ids["res2"]).property_id = ids["p1"]  # neighbours in one home
        other = Invoice(property_id=ids["p1"], resident_id=ids["res2"], invoice_number="INV-OTHER", billing_month="2026-11",
                        amount=Decimal("6000"), paid_amount=0, due_date=date(2026, 11, 10), notes="private")
        db.add(other)
        db.commit()
        other_id = other.id
    url = f"/api/v1/invoices?property_id={ids['p1']}"
    for extra in ("", f"&resident_id={ids['res2']}", "&status=PENDING"):
        r = client.get(url + extra, headers=auth(tokens["res1"]))
        assert r.status_code == 200 and [i["id"] for i in r.json()["data"]] == [str(ctx["invoice"])]
    assert client.get(f"/api/v1/invoices?property_id={ids['p2']}", headers=auth(tokens["res1"])).status_code == 403
    for path in (f"/{other_id}", f"/{other_id}/pdf"):
        assert client.get(f"/api/v1/invoices{path}", headers=auth(tokens["res1"])).status_code == 403
    for who in ("admin", "pm1", "staff"):
        assert len(client.get(url, headers=auth(tokens[who])).json()["data"]) == 2


# --- finding 54: payment history stays inside the company ----------------------------------

def test_history_ignores_assignments_to_another_company(client, ctx):
    ids, tokens = ctx["ids"], ctx["tokens"]
    history = "/api/v1/payments/history"
    assert len(client.get(history, headers=auth(tokens["pm1"])).json()["data"]) == 1
    with ctx["session"]() as db:
        rival = Company(name="Rival", code="RIVAL")
        db.add(rival)
        db.flush()
        rival_home = Property(company_id=rival.id, name="Rival home", code="RH", address_line1="x", pincode="560001")
        db.add(rival_home)
        db.flush()
        invoice = Invoice(property_id=rival_home.id, resident_id=ids["res2"], invoice_number="INV-RIVAL",
                          billing_month="2026-11", amount=Decimal("10"), due_date=date(2026, 11, 10))
        db.add(invoice)
        db.flush()
        add_payment(db, ids, invoice.id, "RIVALREF", property_id=rival_home.id, resident_id=ids["res2"])
        pm1 = db.scalar(sa.select(UserPropertyAccess.user_id).join(User, User.id == UserPropertyAccess.user_id)
                        .where(UserPropertyAccess.property_id == ids["p1"]).limit(1))
        db.add_all([UserPropertyAccess(user_id=u, property_id=rival_home.id)
                    for u in db.scalars(sa.select(User.id).join(UserPropertyAccess, UserPropertyAccess.user_id == User.id))])
        db.commit()
        assert pm1
    for who, expected in (("pm1", 1), ("staff", 1), ("pm2", 0), ("admin", 1)):
        r = client.get(history, headers=auth(tokens[who]))
        assert r.status_code == 200 and len(r.json()["data"]) == expected, who
        assert "INV-RIVAL" not in r.text


# --- finding 4: audit rows belong to a company ---------------------------------------------

def test_money_changes_are_visible_in_the_owners_audit_log(client, ctx):
    ids, pm, admin = ctx["ids"], auth(ctx["tokens"]["pm1"]), auth(ctx["tokens"]["admin"])
    expense = client.post("/api/v1/expenses", headers=pm, json={
        "property_id": str(ids["p1"]), "category": "GROCERIES", "title": "Veg", "amount": 100, "method": "UPI",
        "date": "2026-11-02"}).json()["data"]["id"]
    assert client.patch(f"/api/v1/expenses/{expense}", headers=pm, json={"amount": 900}).status_code == 200
    assert client.delete(f"/api/v1/expenses/{expense}", headers=admin).status_code == 200
    assert patch_status(client, ctx, "OVERDUE").status_code == 200
    assert client.post("/api/v1/payments/manual", headers=pm, json={
        "invoice_id": str(ctx["invoice"]), "amount": 100, "payment_mode": "CASH"}).status_code == 201

    logs = {i["action"]: i for i in client.get("/api/v1/audit-logs", headers=admin).json()["data"]["items"]}
    assert {"CREATE_EXPENSE", "UPDATE_EXPENSE", "DELETE_EXPENSE", "CREATE_INVOICE", "UPDATE_INVOICE",
            "MANUAL_PAYMENT_RECORDED"} <= set(logs)
    assert Decimal(logs["UPDATE_EXPENSE"]["details"]["changes"]["amount"]["old"]) == 100
    assert Decimal(logs["UPDATE_EXPENSE"]["details"]["changes"]["amount"]["new"]) == 900
    assert logs["UPDATE_INVOICE"]["details"]["changes"]["status"] == {"old": "PENDING", "new": "OVERDUE"}


# --- findings 53 and 73: a slow WhatsApp must not hold up the API --------------------------

def send_razorpay(client, ctx):
    headers, body, _ = make_webhook_headers_and_body("payment.captured", "TXNREF1", "pay_1", 500000)
    return client.post("/api/v1/payments/webhook/razorpay", content=body, headers=headers)


@pytest.mark.parametrize("deliver", [send_razorpay, lambda client, ctx: bank(client, **GOOD)], ids=["razorpay", "bank"])
def test_webhook_answers_before_whatsapp_and_off_the_event_loop(client, ctx, monkeypatch, deliver):
    monkeypatch.setattr(settings, "RAZORPAY_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "1")
    monkeypatch.setattr(settings, "WHATSAPP_ACCESS_TOKEN", "t")
    order, threads = [], {}

    real = payments_api.schedule_receipt_delivery

    def schedule(*args):
        threads["handler"] = threading.current_thread()
        real(*args)
        order.append("scheduled")

    def slow_send(self, *args):
        order.append("sending")
        sending.set()
        assert release.wait(10)
        return "wamid"

    sending, release = threading.Event(), threading.Event()
    monkeypatch.setattr(payments_api, "schedule_receipt_delivery", schedule)
    monkeypatch.setattr(WhatsAppCloudProvider, "send_template", slow_send)

    result = {}
    worker = threading.Thread(target=lambda: result.update(r=deliver(client, ctx)))
    worker.start()
    try:
        assert sending.wait(10)
        started = time.monotonic()
        assert client.get("/api/v1/health/live").status_code == 200  # same event loop, still answering
        assert time.monotonic() - started < 5
        assert order == ["scheduled", "sending"]
    finally:
        release.set()
        worker.join(15)
    assert result["r"].status_code == 200
    assert "AnyIO worker" in threads["handler"].name
    with ctx["session"]() as db:
        assert db.query(Receipt).one().whatsapp_status == "SENT"


def test_failed_whatsapp_send_leaves_the_receipt_queued(client, ctx, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "1")
    monkeypatch.setattr(settings, "WHATSAPP_ACCESS_TOKEN", "t")

    def fail(self, *args):
        raise ConnectionError("timeout")

    monkeypatch.setattr(WhatsAppCloudProvider, "send_template", fail)
    assert bank(client, **GOOD).status_code == 200
    with ctx["session"]() as db:
        receipt = db.query(Receipt).one()
        assert receipt.whatsapp_status == "PENDING" and receipt.next_retry_at
    assert state(ctx)[0] == "PAID"
