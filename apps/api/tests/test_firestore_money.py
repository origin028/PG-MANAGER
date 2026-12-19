"""Firestore backend: payments, bills and reports (audit findings 11, 18, 19, 20, 26, 34)."""
import time
import uuid

import pytest

from app.core.config import settings
from tests.firestore_support import World, at_once, build_client, needs_emulator

pytestmark = needs_emulator


@pytest.fixture(scope="module")
def client():
    return build_client()


@pytest.fixture
def w(client, monkeypatch):
    monkeypatch.setattr(settings, "UPI_PAYEE_VPA", "pg@bank")
    return World(client)


def _db():
    from app.firestore_db.client import db
    return db()


def _ops():
    from app.firestore_db import ops
    return ops


def _fill(w, n, **fields):
    """n settled payments by other people, with ids that sort before any real one."""
    doc = w.repo.payment_doc(company_id=w.cid, property_id=w.pid, resident_id="someone-else", resident_name="X", room_number=None,
                             amount=1, status="SUCCESS", billing_month="2020-01", **fields)
    for start in range(0, n, 400):
        batch = _db().batch()
        for i in range(start, min(n, start + 400)):
            batch.set(_db().collection("payments").document(f"0000-{uuid.uuid4()}"), doc)
        batch.commit()


def _charge(w, r, amount=1000.0):
    return _ops().create_charge(company_id=w.cid, resident=r.doc, invoice_type="ELECTRICITY", amount=amount, due_date="2099-01-05",
                                billing_month=_ops().this_month(), notes=None)


def _paid(charge_id):
    return _db().collection("charges").document(charge_id).get().to_dict()["paid_amount"]


def _initiate(w, r, bill_id):
    return w.call("POST", "/payments/upi/initiate", r.headers, json={"invoice_id": bill_id})


def _successes(r):
    return [p for p in _ops().list_rent_payments(r.id, _ops().this_month()) if p["status"] == "SUCCESS"]


# --- 34 -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("role", ["RESIDENT", "KITCHEN", "STAFF"])
def test_company_reports_are_owner_only(w, role):
    who = w.resident().headers if role == "RESIDENT" else w.login(role)
    for path in ("/reports/homes", "/reports/financial", f"/reports/occupancy?property_id={w.pid}", "/reports/finance", "/company/bed-capacity",
                 "/reports/payments/export"):
        assert w.call("GET", path, who).status_code == 403, path
        assert w.call("GET", path).status_code == 200, path


def test_resident_sees_only_their_own_property(w):
    other = w.repo.create_property(company_id=w.cid, name="Other", code="OTHER")
    r = w.resident()
    assert [p["id"] for p in w.call("GET", "/properties", r.headers).json()["data"]] == [w.pid]
    assert w.call("GET", f"/properties/{other['id']}", r.headers).status_code == 404
    assert len(w.call("GET", "/properties").json()["data"]) == 2


# --- 18 / 26 ------------------------------------------------------------------------------------

def test_bill_state_and_totals_count_every_payment(w):
    r = w.resident()
    _fill(w, 1050)
    month = _ops().this_month()
    w.repo.create_payment(company_id=w.cid, property_id=w.pid, resident_id=r.id, resident_name="Asha", room_number="101",
                          amount=5000, status="SUCCESS", billing_month=month, paid_at=w.repo.now_iso())
    bill = _ops().resolve_bill(f"{r.id}:{month}")
    assert (bill["paid_amount"], bill["status"]) == (5000, "PAID")
    assert w.call("GET", f"/invoices?property_id={w.pid}").json()["data"][0]["status"] == "PAID"
    again = w.call("POST", "/payments/collect", json={"resident_id": r.id, "invoice_id": bill["id"], "property_id": w.pid, "collect_amount": 5000})
    assert again.status_code == 400
    assert w.call("GET", "/reports/homes").json()["data"]["totals"]["collected_this_month"] == 5000
    assert w.call("GET", "/reports/financial").json()["data"]["gross_collections"] == 6050
    assert w.call("GET", "/reports/finance").json()["data"]["current"]["collected"] >= 5000
    assert len(w.call("GET", "/reports/payments/export").text.strip().splitlines()) == 1052
    assert w.call("GET", f"/payments/history?property_id={w.pid}").json()["data"][0]["resident_name"] == "Asha"


def test_overview_counts_every_resident(w):
    batch = _db().batch()
    for _ in range(130):
        batch.set(_db().collection("residents").document(str(uuid.uuid4())), {"property_id": w.pid, "company_id": w.cid, "status": "ACTIVE", "monthly_rent": 10})
    batch.commit()
    assert w.call("GET", "/reports/homes").json()["data"]["totals"]["residents"] == 130
    assert len(w.call("GET", f"/invoices?property_id={w.pid}").json()["data"]) == 130


# --- 20 -----------------------------------------------------------------------------------------

@pytest.fixture
def slow_read(w, monkeypatch):
    """Widens the gap between a route's first look at the payment and what it does next, so requests really overlap."""
    real = w.repo.get_payment

    def get_payment(payment_id):
        p = real(payment_id)
        time.sleep(0.4)
        return p

    monkeypatch.setattr(w.repo, "get_payment", get_payment)


@pytest.mark.parametrize("route", ["admin-settle", "reconcile"])
def test_overlapping_confirmations_credit_a_charge_once(w, route, slow_read):
    r = w.resident()
    c = _charge(w, r, 2000)
    pid = _initiate(w, r, c["id"]).json()["data"]["payment_id"]
    _db().collection("payments").document(pid).update({"amount": 500})  # room for a double credit to show
    codes = at_once(6, lambda i: w.call("POST", f"/payments/upi/{pid}/{route}", json={"action": "APPROVE", "bank_reference": "UTR-" + pid}).status_code)
    assert codes.count(200) == (6 if route == "admin-settle" else 1), codes
    assert _paid(c["id"]) == 500


def test_overlapping_collections_cannot_overpay(w):
    r = w.resident()
    c = _charge(w, r, 1000)
    for bill_id, due in ((c["id"], 1000), (f"{r.id}:{_ops().this_month()}", 5000)):
        body = {"resident_id": r.id, "invoice_id": bill_id, "property_id": w.pid, "collect_amount": due}
        sent = at_once(6, lambda i, body=body: w.call("POST", "/payments/collect", json=body))
        assert [x.status_code for x in sent] == [201] * 6
        assert len({x.json()["data"]["payment_id"] for x in sent}) == 1  # the same tap, one payment
        other = w.call("POST", "/payments/collect", json={**body, "payment_mode": "UPI", "transaction_reference": "UTR-9"})
        assert other.status_code == 400
    assert _paid(c["id"]) == 1000
    assert len([p for p in _successes(r) if not p.get("charge_id")]) == 1


def test_collect_and_confirm_on_one_charge_keep_both_credits(w):
    r = w.resident()
    c = _charge(w, r, 1000)
    pid = _initiate(w, r, c["id"]).json()["data"]["payment_id"]
    _db().collection("payments").document(pid).update({"amount": 400})
    calls = [("/payments/collect", {"resident_id": r.id, "invoice_id": c["id"], "property_id": w.pid, "collect_amount": 300}),
             (f"/payments/upi/{pid}/admin-settle", {"bank_reference": "UTR-" + pid})]
    assert all(x < 300 for x in at_once(2, lambda i: w.call("POST", calls[i][0], json=calls[i][1]).status_code))
    assert _paid(c["id"]) == 700


def test_cancel_racing_a_confirmation_never_undoes_it(w, slow_read):
    r = w.resident()
    c = _charge(w, r)
    pid = _initiate(w, r, c["id"]).json()["data"]["payment_id"]

    def go(i):
        if i:
            return w.call("POST", f"/payments/upi/{pid}/cancel", r.headers, json={}).status_code
        return w.call("POST", f"/payments/upi/{pid}/admin-settle", json={"bank_reference": "UTR-" + pid}).status_code

    settled = at_once(2, go)[0] == 200
    assert w.repo.get_payment(pid)["status"] == ("SUCCESS" if settled else "CANCELLED")
    assert _paid(c["id"]) == (1000 if settled else 0)


def test_confirming_after_cash_was_collected_is_refused(w):
    r = w.resident()
    for bill_id, due in ((_charge(w, r)["id"], 1000), (f"{r.id}:{_ops().this_month()}", 5000)):
        pid = _initiate(w, r, bill_id).json()["data"]["payment_id"]
        paid = w.call("POST", "/payments/collect", json={"resident_id": r.id, "invoice_id": bill_id, "property_id": w.pid, "collect_amount": due})
        assert paid.status_code == 201
        assert w.call("POST", f"/payments/upi/{pid}/admin-settle", json={"bank_reference": "UTR-" + pid}).status_code == 409
        assert w.repo.get_payment(pid)["status"] == "PENDING_VERIFICATION"


def test_one_bank_reference_confirms_one_payment(w):
    a, b = w.resident(), w.resident()
    ids = [_initiate(w, r, f"{r.id}:{_ops().this_month()}").json()["data"]["payment_id"] for r in (a, b)]
    codes = at_once(2, lambda i: w.call("POST", f"/payments/upi/{ids[i]}/admin-settle", json={"bank_reference": "SAME-UTR"}).status_code)
    assert sorted(codes) == [200, 409]


# --- 19 -----------------------------------------------------------------------------------------

def test_initiate_accepts_only_current_bills_and_one_pending_each(w):
    r = w.resident()
    for month in ("2000-01", "9999-12", "2026-99"):
        assert _initiate(w, r, f"{r.id}:{month}").status_code == 400
    bill = f"{r.id}:{_ops().this_month()}"
    ids = {x.json()["data"]["payment_id"] for x in at_once(5, lambda i: _initiate(w, r, bill))}
    assert len(ids) == 1


def test_attempts_and_open_payments_are_capped(w, monkeypatch):
    r = w.resident()
    monkeypatch.setattr(_ops(), "MAX_OPEN_PENDING", 2)
    charges = [_charge(w, r) for _ in range(3)]
    assert [_initiate(w, r, c["id"]).status_code for c in charges] == [201, 201, 429]
    r2 = w.resident()
    monkeypatch.setattr(_ops(), "MAX_ATTEMPTS_PER_DAY", 3)
    codes, ids = [], []
    for _ in range(4):
        x = _initiate(w, r2, f"{r2.id}:{_ops().this_month()}")
        codes.append(x.status_code)
        if x.status_code == 201:
            ids.append(x.json()["data"]["payment_id"])
            w.call("POST", f"/payments/upi/{ids[-1]}/cancel", r2.headers, json={})
    assert codes == [201, 201, 201, 429]
    # Cancelled attempts cannot all be brought back as waiting payments.
    back = [w.call("POST", "/payments/upi/response", r2.headers, json={"payment_id": i, "status": "SUCCESS"}).status_code for i in ids]
    assert back == [200, 409, 409]


def test_rejected_payment_cannot_be_reopened_by_the_resident(w):
    r = w.resident()
    pid = _initiate(w, r, f"{r.id}:{_ops().this_month()}").json()["data"]["payment_id"]
    assert w.call("POST", f"/payments/upi/{pid}/reconcile", json={"action": "REJECT"}).status_code == 200
    w.call("POST", "/payments/upi/response", r.headers, json={"payment_id": pid, "status": "SUCCESS"})
    assert w.repo.get_payment(pid)["status"] == "FAILED"


def test_owner_sees_claimed_payments_first_and_the_real_total(w):
    r = w.resident()
    pid = _initiate(w, r, f"{r.id}:{_ops().this_month()}").json()["data"]["payment_id"]
    w.call("POST", f"/payments/upi/{pid}/return", r.headers, json={})
    for _ in range(120):
        w.repo.create_payment(company_id=w.cid, property_id=w.pid, resident_id="x", resident_name="X", room_number=None, amount=1)
    data = w.call("GET", f"/payments?property_id={w.pid}&page_size=100").json()["data"]
    assert (data["total"], data["total_pages"], len(data["items"]), data["items"][0]["id"]) == (121, 2, 100, pid)
    assert len(w.call("GET", f"/payments?property_id={w.pid}&page_size=100&page=2").json()["data"]["items"]) == 21


def test_former_or_paused_residents_cannot_start_payments(w):
    for fields in ({"status": "CHECKED_OUT"}, {"status": "PENDING_APPROVAL"}, {"portal_enabled": False}):
        r = w.resident(**fields)
        assert _initiate(w, r, f"{r.id}:{_ops().this_month()}").status_code in (401, 403)
        assert w.call("POST", "/resident/exit-request", r.headers).status_code in (401, 403)


# --- 11 -----------------------------------------------------------------------------------------

def test_csv_exports_neutralise_formulas(w):
    from app.core.csv_safe import csv_safe

    assert [csv_safe(v) for v in ("=1", "+1", "-1", "@x", "\tx", "\rx", "ok", -5, None)] == ["'=1", "'+1", "'-1", "'@x", "'\tx", "'\rx", "ok", -5, None]
    bed = w.repo.create_bed(property_id=w.pid, room_id="r", room_number="101", bed_number="A", monthly_rent=1)
    r = w.resident(full_name='=HYPERLINK("http://x","y")', bed_id=bed["id"])
    w.repo.create_payment(company_id=w.cid, property_id=w.pid, resident_id=r.id, resident_name=r.doc["full_name"], room_number="101", amount=10)
    for path in ("/reports/payments/export", f"/reports/occupancy/export?property_id={w.pid}"):
        assert "\"'=HYPERLINK(" in w.call("GET", path).text
