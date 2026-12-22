"""Firestore backend: two requests arriving at the same moment, on the emulator, where transactions really
overlap (the launch-check fake runs them one at a time). One bed, one payment confirmed twice, one UTR,
cash plus UPI on one bill, and month-end arrears built by several screens at once."""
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
    from app.core.rate_limit import reset_rate_limits

    reset_rate_limits()
    monkeypatch.setattr(settings, "UPI_PAYEE_VPA", "pg@bank")
    return World(client)


def _db():
    from app.firestore_db.client import db
    return db()


def _ops():
    from app.firestore_db import ops
    return ops


def _rent(r):
    return f"{r.id}:{_ops().this_month()}"


def _initiate(w, r, bill_id):
    res = w.call("POST", "/payments/upi/initiate", r.headers, json={"invoice_id": bill_id})
    assert res.status_code == 201, res.text
    return res.json()["data"]["payment_id"]


def _successes(r):
    return [p for p in _ops().list_rent_payments(r.id, _ops().this_month()) if p["status"] == "SUCCESS"]


def _phone():
    return "9" + str(uuid.uuid4().int)[:9]


def _bed(w):
    room = w.repo.create_room(property_id=w.pid, room_number=uuid.uuid4().hex[:4], total_beds=1)
    return w.repo.create_bed(property_id=w.pid, room_id=room["id"], room_number=room["room_number"], bed_number="A", monthly_rent=5000)


def test_one_bed_offered_four_ways_at_once_goes_to_one_person(w):
    bed = _bed(w)
    mover = w.resident(phone=_phone(), security_deposit=0.0)
    pending = w.resident(phone=_phone(), status="PENDING_APPROVAL", approval_status="PENDING", user_id=None, security_deposit=0.0)
    lead = w.call("POST", "/leads", json={"property_id": w.pid, "name": "Ravi", "phone": _phone(), "source": "WALK_IN"}).json()["data"]
    calls = [
        ("POST", "/residents/onboard", {"full_name": "New One", "phone": _phone(), "property_id": w.pid, "bed_id": bed["id"], "monthly_rent": 5000}),
        ("POST", f"/residents/{pending.id}/approve", {"bed_id": bed["id"], "monthly_rent": 5000}),
        ("POST", f"/leads/{lead['id']}/convert", {"bed_id": bed["id"], "monthly_rent": 5000}),
        ("PATCH", f"/residents/{mover.id}", {"bed_id": bed["id"]}),
    ]
    codes = at_once(4, lambda i: w.call(calls[i][0], calls[i][1], json=calls[i][2]).status_code)
    assert sum(c < 300 for c in codes) == 1 and all(c in (200, 201, 400, 409) for c in codes), codes
    living = [s.id for s in _db().collection("residents").where("bed_id", "==", bed["id"]).stream()
              if s.to_dict().get("status") in ("ACTIVE", "NOTICE_PERIOD")]
    assert len(living) == 1
    assert w.repo.get_bed(bed["id"])["status"] == "OCCUPIED"


def test_one_payment_confirmed_twice_at_once_is_credited_once(w):
    r = w.resident()
    pid = _initiate(w, r, _rent(r))
    codes = at_once(4, lambda i: w.call("POST", f"/payments/upi/{pid}/admin-settle", json={"bank_reference": f"UTR-{pid[:6]}-{i}"}).status_code)
    assert codes == [200] * 4
    assert len(_successes(r)) == 1
    utr = w.repo.get_payment(pid)["bank_reference"]
    claims = [c.to_dict() for c in _db().collection("bank_references").where("payment_id", "==", pid).stream()]
    assert [c["bank_reference"] for c in claims] == [utr]  # the other references stay free for other payments


def test_one_utr_on_two_payments_at_once_settles_one(w):
    a, b = w.resident(), w.resident()
    ids = [_initiate(w, r, _rent(r)) for r in (a, b)]
    utr = uuid.uuid4().hex[:10]
    spellings = [f" {utr.lower()} ", utr.upper()]
    codes = at_once(2, lambda i: w.call("POST", f"/payments/upi/{ids[i]}/admin-settle", json={"bank_reference": spellings[i]}).status_code)
    assert sorted(codes) == [200, 409]
    assert len(_successes(a)) + len(_successes(b)) == 1


def test_one_utr_as_upi_and_as_a_bank_transfer_at_once_settles_one(w):
    a, b = w.resident(), w.resident()
    pid = _initiate(w, a, _rent(a))
    utr = "BT" + uuid.uuid4().hex[:10].upper()
    calls = [(f"/payments/upi/{pid}/admin-settle", {"bank_reference": utr}),
             ("/payments/collect", {"resident_id": b.id, "invoice_id": _rent(b), "property_id": w.pid, "collect_amount": 5000,
                                    "payment_mode": "BANK_TRANSFER", "transaction_reference": utr.lower()})]
    codes = at_once(2, lambda i: w.call("POST", calls[i][0], json=calls[i][1]).status_code)
    assert sorted(codes) in ([200, 409], [201, 409]), codes
    assert len(_successes(a)) + len(_successes(b)) == 1


@pytest.mark.parametrize("bill", ["rent", "charge"])
def test_cash_and_upi_on_one_bill_at_once_never_overpay(w, bill):
    r = w.resident()
    if bill == "rent":
        bill_id, due = _rent(r), 5000
    else:
        c = _ops().create_charge(company_id=w.cid, resident=r.doc, invoice_type="ELECTRICITY", amount=1200.0, due_date="2099-01-05",
                                 billing_month=_ops().this_month(), notes=None)
        bill_id, due = c["id"], 1200
    pid = _initiate(w, r, bill_id)
    calls = [(f"/payments/upi/{pid}/admin-settle", {"bank_reference": "U" + uuid.uuid4().hex[:10]}),
             ("/payments/collect", {"resident_id": r.id, "invoice_id": bill_id, "property_id": w.pid, "collect_amount": due})]
    codes = at_once(2, lambda i: w.call("POST", calls[i][0], json=calls[i][1]).status_code)
    assert sum(c < 300 for c in codes) == 1 and all(c in (200, 201, 400, 409) for c in codes), codes
    paid = [p for p in _ops().list_payments_for_resident(r.id) if p["status"] == "SUCCESS"]
    assert sum(float(p["amount"]) for p in paid) == due
    if bill == "charge":
        assert _db().collection("charges").document(bill_id).get().to_dict()["paid_amount"] == due


def test_arrears_built_by_several_screens_at_once_are_stored_once(w, monkeypatch):
    monkeypatch.setattr(settings, "RENT_BILLING_START_MONTH", "")
    ops = _ops()
    joined = ops._shift(ops.this_month(), -5)
    r = w.resident(monthly_rent=5000.0, check_in_date=f"{joined}-20")
    screens = [("GET", f"/invoices?property_id={w.pid}", w.owner), ("GET", "/resident/dashboard", r.headers),
               ("GET", "/resident/invoices", r.headers), ("GET", "/reports/homes", w.owner)]
    codes = at_once(4, lambda i: w.call(screens[i][0], screens[i][1], screens[i][2]).status_code)
    assert codes == [200] * 4
    stored = [c.to_dict() for c in _db().collection("charges").where("resident_id", "==", r.id).stream()]
    assert sorted(c["billing_month"] for c in stored) == [ops._shift(joined, i) for i in range(5)]
    dues = w.call("GET", "/resident/dashboard", r.headers).json()["data"]["rent_summary"]["outstanding_dues"]
    assert dues == 6 * 5000  # five ended months, each in full (the joining month too), and this one
