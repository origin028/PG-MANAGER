"""POST /payments/verify settles only what Razorpay itself reports as captured."""
import hashlib
import hmac
from types import SimpleNamespace

import pytest

from app.core.config import settings
from tests.test_phase3_payment_completion import auth, setup_test_context

API = "/api/v1"


@pytest.fixture
def checkout(client, monkeypatch):
    monkeypatch.setattr(settings, "PAYMENT_GATEWAY_PROVIDER", "MOCK")
    tokens, ids = setup_test_context(client.app.state.testing_session)
    inv = client.post(f"{API}/invoices", headers=auth(tokens["pm1"]), json={
        "property_id": str(ids["p1"]), "resident_id": str(ids["res1"]), "billing_month": "2026-12",
        "invoice_type": "RENT", "amount": 5000.0, "due_date": "2026-12-10"}).json()["data"]["id"]
    pay = client.post(f"{API}/payments/requests", headers=auth(tokens["res1"]), json={
        "invoice_id": inv, "amount": 5000.0, "idempotency_key": "capture-check-1"}).json()["data"]
    monkeypatch.setattr(settings, "PAYMENT_GATEWAY_PROVIDER", "RAZORPAY")
    monkeypatch.setattr(settings, "RAZORPAY_KEY_ID", "rzp_test_x")
    monkeypatch.setattr(settings, "RAZORPAY_KEY_SECRET", "not-a-real-secret")
    order = pay["gateway_order_id"]

    def verify(fetch):
        monkeypatch.setattr("razorpay.Client", lambda **_: SimpleNamespace(payment=SimpleNamespace(fetch=fetch)))
        sig = hmac.new(b"not-a-real-secret", f"{order}|pay_1".encode(), hashlib.sha256).hexdigest()
        res = client.post(f"{API}/payments/verify", headers=auth(tokens["res1"]), json={
            "payment_id": pay["payment_id"], "razorpay_order_id": order, "razorpay_payment_id": "pay_1", "razorpay_signature": sig})
        assert res.status_code == 200, res.text
        return res.json()["data"]["is_settled"]

    return SimpleNamespace(verify=verify, reply=lambda status: lambda _id: {"order_id": order, "status": status, "amount": 500000})


def test_payment_waits_when_razorpay_cannot_be_reached(checkout):
    def down(_id):
        raise ConnectionError("razorpay is down")

    assert checkout.verify(down) is False
    assert checkout.verify(checkout.reply("captured")) is True  # trying again later settles it


def test_authorized_money_is_not_yet_paid(checkout):
    assert checkout.verify(checkout.reply("authorized")) is False
    assert checkout.verify(checkout.reply("captured")) is True
