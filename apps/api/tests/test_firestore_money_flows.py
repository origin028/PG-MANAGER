"""Firestore backend: money over time (month ends, time zone, joining and leaving) and repeated requests.

Every expected figure is worked out by hand in the test, not with the code under test.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from tests.firestore_support import World, at_once, build_client, needs_emulator

pytestmark = needs_emulator
DEC_20 = "2026-12-20T06:30:00+00:00"  # noon in India


@pytest.fixture(scope="module")
def client():
    return build_client()


class Clock:
    """Business time (month, due dates) and stored timestamps move together."""

    def __init__(self, monkeypatch):
        from app.firestore_db import fsutil, ops, repo

        self.at = datetime.now(timezone.utc)
        zone = fsutil.ZoneInfo(settings.PG_TIMEZONE)
        monkeypatch.setattr(fsutil, "now_local", lambda: self.at.astimezone(zone))
        monkeypatch.setattr(repo, "now_iso", lambda: self.at.isoformat())
        monkeypatch.setattr(ops, "now_iso", lambda: self.at.isoformat())

    def set(self, iso):
        self.at = datetime.fromisoformat(iso)


@pytest.fixture
def clock(monkeypatch):
    c = Clock(monkeypatch)
    c.set(DEC_20)
    return c


@pytest.fixture
def w(client, clock, monkeypatch):
    monkeypatch.setattr(settings, "UPI_PAYEE_VPA", "pg@bank")
    return World(client)


def _join(w, rent=5000.0, joined="2026-12-01", **fields):
    return w.resident(monthly_rent=rent, check_in_date=joined, **fields)


def _bills(w):
    return [b for b in w.call("GET", f"/invoices?property_id={w.pid}").json()["data"] if b["status"] != "PAID"]


def _dues(w):
    return sorted((b["resident_id"], b["billing_month"], b["invoice_type"], b["amount"] - b["paid_amount"]) for b in _bills(w))


def _collect(w, r, bill_id, amount, **more):
    return w.call("POST", "/payments/collect", json={"resident_id": r.id, "invoice_id": bill_id, "property_id": w.pid, "collect_amount": amount, **more})


def _bill(w, r, amount, kind="ELECTRICITY", due="2026-12-25", **more):
    return w.call("POST", "/invoices", json={"property_id": w.pid, "resident_id": r.id, "invoice_type": kind, "amount": amount, "due_date": due, **more})


def _finance(w, month=None):
    return w.call("GET", "/reports/finance" + (f"?month={month}" if month else "")).json()["data"]["current"]


def _agree(w, due, collected):
    """Home, Payments, Finance and Reports must all show the same two figures."""
    home = w.call("GET", "/reports/homes").json()["data"]
    assert (home["totals"]["rent_due"], home["totals"]["collected_this_month"]) == (due, collected)
    assert (home["homes"][0]["rent_due"], home["homes"][0]["collected_this_month"]) == (due, collected)
    assert round(sum(b["amount"] - b["paid_amount"] for b in _bills(w)), 2) == due
    assert (_finance(w)["unpaid_now"], _finance(w)["collected"]) == (due, collected)
    assert w.call("GET", "/reports/financial").json()["data"]["pending_rent"] == due


# --- the same figure everywhere -----------------------------------------------------------------

def test_every_screen_shows_the_same_dues_and_collections(w):
    a, b = _join(w, 5000), _join(w, 7250.5)
    bill = _bill(w, a, 333.33).json()["data"]["id"]
    _agree(w, 12583.83, 0)
    assert _collect(w, a, f"{a.id}:2026-12", 1999.99).json()["data"]["remaining_balance"] == 3000.01
    assert _collect(w, a, bill, 0.33).json()["data"]["remaining_balance"] == 333
    _agree(w, 10583.51, 2000.32)
    # Money a resident says they sent stays due until the owner confirms it.
    pid = w.call("POST", "/payments/upi/initiate", b.headers, json={"invoice_id": f"{b.id}:2026-12"}).json()["data"]["payment_id"]
    w.call("POST", f"/payments/upi/{pid}/return", b.headers, json={})
    _agree(w, 10583.51, 2000.32)
    assert w.call("POST", f"/payments/upi/{pid}/admin-settle", json={"bank_reference": "UTR1"}).status_code == 200
    _agree(w, 3333.01, 9250.82)
    rows = w.call("GET", f"/reports/payments/export?property_id={w.pid}").text.strip().splitlines()[1:]
    assert round(sum(float(x.split(",")[4]) for x in rows), 2) == 9250.82
    f = _finance(w)
    assert (f["billed"], f["billed_paid"], f["collected_by_mode"]) == (12583.83, 9250.82, {"CASH": 2000.32, "UPI": 7250.5})


# --- months end ---------------------------------------------------------------------------------

def test_unpaid_rent_stays_owed_after_the_month_ends(w, clock):
    paid, part, none = _join(w), _join(w), _join(w, 6000)
    assert _collect(w, paid, f"{paid.id}:2026-12", 5000).status_code == 201
    assert _collect(w, part, f"{part.id}:2026-12", 2000).status_code == 201
    clock.set("2027-01-03T06:30:00+00:00")
    assert _dues(w) == sorted([(paid.id, "2027-01", "RENT", 5000), (part.id, "2027-01", "RENT", 5000), (none.id, "2027-01", "RENT", 6000),
                               (part.id, "2026-12", "RENT", 3000), (none.id, "2026-12", "RENT", 6000)])
    _agree(w, 25000, 0)
    # A later rent rise leaves the old month as it was.
    w.call("PATCH", f"/residents/{none.id}", json={"monthly_rent": 9000})
    mine = {b["billing_month"]: b for b in w.call("GET", "/resident/invoices", none.headers).json()["data"]}
    assert {m: b["outstanding_balance"] for m, b in mine.items()} == {"2026-12": 6000, "2027-01": 9000}
    home = w.call("GET", "/resident/dashboard", none.headers).json()["data"]["rent_summary"]
    assert (home["outstanding_dues"], home["rent_due_date"]) == (15000, "2026-12-05")
    # The resident can pay the old month in the app, and the owner can take cash for it.
    pid = w.call("POST", "/payments/upi/initiate", none.headers, json={"invoice_id": mine["2026-12"]["id"]}).json()["data"]["payment_id"]
    assert w.call("POST", f"/payments/upi/{pid}/admin-settle", json={"bank_reference": "U1"}).status_code == 200
    old = next(b for b in _bills(w) if b["resident_id"] == part.id and b["billing_month"] == "2026-12")
    assert _collect(w, part, old["id"], 3001).status_code == 400
    assert _collect(w, part, old["id"], 3000).status_code == 201
    _agree(w, 5000 + 5000 + 9000, 9000)
    dec = _finance(w, "2026-12")
    assert (dec["billed"], dec["billed_paid"], dec["unpaid_now"], dec["collected"]) == (16000, 16000, 0, 7000)


def test_several_months_without_anyone_opening_the_app(w, clock):
    r = _join(w)
    clock.set("2027-03-02T06:30:00+00:00")
    assert len(at_once(5, lambda i: w.call("GET", f"/invoices?property_id={w.pid}").json()["data"])) == 5
    assert [(m, x) for _, m, _, x in _dues(w)] == [("2026-12", 5000), ("2027-01", 5000), ("2027-02", 5000), ("2027-03", 5000)]
    later = _join(w, joined="2027-03-01", created_at="2027-03-01T00:00:00+00:00")
    assert [m for rid, m, _, _ in _dues(w) if rid == later.id] == ["2027-03"]


def test_a_payment_started_before_midnight_lands_on_the_old_month_once(w, clock):
    r = _join(w)
    clock.set("2026-12-31T18:20:00+00:00")  # 23:50 in India
    pid = w.call("POST", "/payments/upi/initiate", r.headers, json={"invoice_id": f"{r.id}:2026-12"}).json()["data"]["payment_id"]
    clock.set("2026-12-31T18:40:00+00:00")  # 00:10 on 1 January
    assert len(_dues(w)) == 2
    mine = {b["billing_month"]: b for b in w.call("GET", "/resident/invoices", r.headers).json()["data"]}
    assert (mine["2026-12"]["can_pay"], mine["2027-01"]["can_pay"]) == (False, True)  # already waiting: no second payment
    again = w.call("POST", "/payments/upi/initiate", r.headers, json={"invoice_id": f"{r.id}:2026-12"}).json()["data"]
    assert again["payment_id"] == pid
    assert w.call("POST", f"/payments/upi/{pid}/admin-settle", json={"bank_reference": "U2"}).status_code == 200
    assert [(m, x) for _, m, _, x in _dues(w)] == [("2027-01", 5000)]
    assert _collect(w, r, f"{r.id}:2026-12", 100).status_code == 400  # an old screen still showing December


def test_months_before_dues_were_kept_are_not_suddenly_demanded(w):
    r = _join(w, joined="2026-06-01", created_at="2026-09-01T00:00:00+00:00")
    assert _dues(w) == [(r.id, "2026-12", "RENT", 5000)]


# --- the PG's own clock -------------------------------------------------------------------------

def test_the_month_and_day_follow_the_pgs_time_zone(w, clock):
    r = _join(w)
    clock.set("2026-12-31T20:00:00+00:00")  # 01:30 on 1 January in India
    bill = next(b for b in _bills(w) if b["billing_month"] == "2027-01")
    assert (bill["due_date"], bill["status"]) == ("2027-01-05", "PENDING")
    paid = _collect(w, r, bill["id"], 5000)
    assert paid.status_code == 201
    home = w.call("GET", "/reports/homes").json()["data"]["totals"]
    assert (home["collected_this_month"], home["rent_due"]) == (5000, 5000)
    assert (_finance(w)["month"], _finance(w)["collected"], _finance(w, "2026-12")["collected"]) == ("2027-01", 5000, 0)
    assert "2027-01-01 01:30:00" in w.call("GET", "/reports/payments/export").text
    clock.set("2027-01-05T19:00:00+00:00")  # 00:30 on the 6th: yesterday's due date has passed
    other = _join(w, joined="2027-01-01", created_at="2027-01-01T00:00:00+00:00")
    assert next(b for b in _bills(w) if b["resident_id"] == other.id)["status"] == "OVERDUE"


def test_joining_mid_month_or_later(w, clock):
    r = _join(w, joined="2026-12-20")
    bill = _bills(w)[0]
    assert (bill["due_date"], bill["status"]) == ("2026-12-20", "PENDING")  # not 15 days late on the first day
    later = _join(w, joined="2027-01-10")
    assert [b["resident_id"] for b in _bills(w)] == [r.id]
    clock.set("2027-01-02T06:30:00+00:00")
    assert next(b for b in _bills(w) if b["resident_id"] == later.id)["due_date"] == "2027-01-10"


# --- the same request twice ---------------------------------------------------------------------

@pytest.mark.parametrize("key", [None, "form-1"])
@pytest.mark.parametrize("kind", ["rent", "charge"])
def test_a_part_payment_sent_twice_is_recorded_once(w, kind, key, clock):
    clock.at = datetime.now(timezone.utc)
    r = _join(w, joined=None)
    month = clock.at.astimezone(timezone(timedelta(hours=5, minutes=30))).strftime("%Y-%m")
    bill = f"{r.id}:{month}" if kind == "rent" else _bill(w, r, 5000).json()["data"]["id"]
    more = {"idempotency_key": key} if key else {}
    sent = at_once(5, lambda i: _collect(w, r, bill, 1000, **more))
    assert [x.status_code for x in sent] == [201] * 5
    assert len({x.json()["data"]["receipt_id"] for x in sent}) == 1 and {x.json()["data"]["remaining_balance"] for x in sent} == {4000}
    assert len(w.call("GET", f"/payments/history?property_id={w.pid}").json()["data"]) == 1
    # Different money is different: another amount, another form, or the same amount later on.
    assert _collect(w, r, bill, 500, **more).json()["data"]["remaining_balance"] == 3500
    if key:
        assert _collect(w, r, bill, 1000, idempotency_key="form-2").json()["data"]["remaining_balance"] == 2500
        clock.at += timedelta(hours=1)
        assert _collect(w, r, bill, 1000, **more).json()["data"]["remaining_balance"] == 2500  # a late retry
    else:
        from app.firestore_db.client import db
        for p in db().collection("payments").where("resident_id", "==", r.id).stream():
            p.reference.update({"created_at": (clock.at - timedelta(minutes=1)).isoformat()})
        assert _collect(w, r, bill, 1000).json()["data"]["remaining_balance"] == 2500


def test_bills_and_deposits_sent_twice_count_once(w, clock):
    clock.at = datetime.now(timezone.utc)
    r = _join(w, joined=None)
    assert {x.status_code for x in at_once(4, lambda i: _bill(w, r, 700))} == {201}
    assert [x[3] for x in _dues(w) if x[2] == "ELECTRICITY"] == [700]
    assert _bill(w, r, 700, idempotency_key="a").status_code == _bill(w, r, 700, idempotency_key="b").status_code == 201
    assert len([x for x in _dues(w) if x[2] == "ELECTRICITY"]) == 3
    sent = at_once(4, lambda i: w.call("POST", f"/residents/{r.id}/deposit", json={"amount": "2500.00"}))
    assert [(x.status_code, x.json()["data"]["deposit_held"]) for x in sent] == [(200, 2500)] * 4
    for key, held in (("x", 5000), ("x", 5000), ("y", 7500)):
        assert w.call("POST", f"/residents/{r.id}/deposit", json={"amount": "2500.00", "idempotency_key": key}).json()["data"]["deposit_held"] == held


def test_one_bank_transfer_is_not_recorded_twice_on_a_bill(w):
    r = _join(w)
    bill = f"{r.id}:2026-12"
    ref = {"payment_mode": "UPI", "transaction_reference": "UTR77", "idempotency_key": "a"}
    assert _collect(w, r, bill, 1000, **ref).status_code == 201
    assert _collect(w, r, bill, 1000, **{**ref, "idempotency_key": "b"}).status_code == 409
    assert _dues(w)[0][3] == 4000


# --- bad input ----------------------------------------------------------------------------------

def test_odd_amounts_and_months(w):
    r = _join(w)
    bill = f"{r.id}:2026-12"
    for amount in (0, -1, 0.004, 1e300, 5000.01, "abc"):
        assert _collect(w, r, bill, amount).status_code in (400, 422), amount
    assert _collect(w, r, bill, 5000.004).status_code == 201  # less than half a paisa over
    assert w.call("GET", f"/payments/history?property_id={w.pid}").json()["data"][0]["amount"] == 5000
    for month in ("2026-13", "december", "0000-01"):
        assert _bill(w, r, 10, billing_month=month).status_code == 422
        assert w.call("GET", f"/reports/finance?month={month}").status_code == 422
    assert _bill(w, r, 0.001).status_code == 422
    # Rent is billed by itself, so a rent bill for this month or a later one would charge it twice.
    for due in ("2026-12-25", "2027-01-05"):
        assert _bill(w, r, 5000, kind="RENT", due=due).status_code == 400
    assert _bill(w, r, 4500, kind="RENT", due="2026-11-05").status_code == 201
    assert _bill(w, r, 4600, kind="RENT", due="2026-11-06").status_code == 400


def test_manual_endpoint_cannot_overpay_the_rent(w):
    r = _join(w)
    assert w.call("POST", "/payments/manual", json={"resident_id": r.id, "amount": 4000}).status_code == 201
    assert w.call("POST", "/payments/manual", json={"resident_id": r.id, "amount": 4001}).status_code == 400
    _agree(w, 1000, 4000)


# --- leaving ------------------------------------------------------------------------------------

@pytest.mark.parametrize("deposit, refund, owed", [(20000, 4000, 0), (12000, 0, 0), (4000, 0, 4000), (0, 0, 6000)])
def test_moving_out_settles_every_bill_once(w, clock, deposit, refund, owed):
    """Unpaid: rent 5000 and electricity 700, plus damage 300 = 6000. Half the deposit can be used."""
    r = _join(w)
    electricity = _bill(w, r, 700).json()["data"]["id"]
    if deposit:
        assert w.call("POST", f"/residents/{r.id}/deposit", json={"amount": deposit}).status_code == 200
    url, body = f"/residents/{r.id}/checkout", {"damage_charges": 300}
    if owed:
        assert "exceeding" in w.call("POST", url, json=body).json()["error"]["message"]
    out = w.call("POST", url, json={**body, "force_checkout": True}).json()["data"]
    assert (out["outstanding_dues"], out["deposit_refund_amount"], out["net_payable_by_resident"]) == (5700, refund, owed)
    _agree(w, owed, 0)
    assert _collect(w, r, electricity, 700).status_code == 400
    f = _finance(w)
    assert (f["residents"], f["left"], f["billed"]) == (0, 1, 5700)
    assert (f["deposits_received"], f["deposits_refunded"]) == (deposit, refund)
    if owed:
        bill = _bills(w)[0]
        assert bill["invoice_type"] == "MOVE_OUT_BALANCE"
        assert _collect(w, r, bill["id"], owed).status_code == 201
        _agree(w, 0, owed)
    clock.set("2027-01-10T06:30:00+00:00")
    assert _dues(w) == []


def test_moving_out_waits_for_a_upi_payment_to_be_checked(w):
    r = _join(w)
    pid = w.call("POST", "/payments/upi/initiate", r.headers, json={"invoice_id": f"{r.id}:2026-12"}).json()["data"]["payment_id"]
    w.call("POST", f"/payments/upi/{pid}/return", r.headers, json={})
    url = f"/residents/{r.id}/checkout"
    blocked = w.call("POST", url, json={"force_checkout": True})
    assert blocked.status_code == 409 and "₹5,000 paid by UPI" in blocked.json()["error"]["message"]
    assert w.call("POST", f"/payments/upi/{pid}/admin-settle", json={"bank_reference": "U9"}).status_code == 200
    assert w.call("POST", url, json={}).json()["data"]["outstanding_dues"] == 0


def test_rent_paid_while_moving_out_is_never_taken_twice(w):
    r = _join(w)
    w.call("POST", f"/residents/{r.id}/deposit", json={"amount": 20000})

    def go(i):
        return (w.call("POST", f"/residents/{r.id}/checkout", json={}) if i else _collect(w, r, f"{r.id}:2026-12", 5000))

    cash, out = at_once(2, go)
    taken = out.json()["data"]["outstanding_dues"]
    assert (cash.status_code == 201, taken) in ((True, 0), (False, 5000))


def test_finance_counts_people_like_home_does(w, clock):
    _join(w)
    gone = _join(w)
    w.call("POST", f"/residents/{gone.id}/checkout", json={"force_checkout": True})
    assert _finance(w)["residents"] == w.call("GET", "/reports/homes").json()["data"]["totals"]["residents"] == 1


def test_receipt_shows_the_bill_number(w):
    r = _join(w)
    bill = _bill(w, r, 700).json()["data"]
    paid = _collect(w, r, bill["id"], 700).json()["data"]
    assert w.call("GET", f"/payments/{paid['payment_id']}/status").json()["data"]["invoice_number"] == bill["invoice_number"]
    pdf = w.call("GET", f"/receipts/{paid['receipt_id']}/pdf", r.headers)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_a_burst_of_identical_confirmations_all_succeed(w):
    """Requests that lock the same records used to exhaust their retries, and some got a 409 for a payment that went through."""
    r = _join(w)
    pid = w.call("POST", "/payments/upi/initiate", r.headers, json={"invoice_id": f"{r.id}:2026-12"}).json()["data"]["payment_id"]
    codes = at_once(20, lambda i: w.call("POST", f"/payments/upi/{pid}/admin-settle", json={"bank_reference": "U20"}).status_code)
    assert codes == [200] * 20
    _agree(w, 0, 5000)


def test_a_rejected_or_cancelled_payment_leaves_the_bill_due_and_can_be_retried(w):
    r = _join(w)
    for how in ("reject", "cancel", "FAILURE"):
        pid = w.call("POST", "/payments/upi/initiate", r.headers, json={"invoice_id": f"{r.id}:2026-12"}).json()["data"]["payment_id"]
        if how == "reject":
            w.call("POST", f"/payments/upi/{pid}/reconcile", json={"action": "REJECT"})
        elif how == "cancel":
            w.call("POST", f"/payments/upi/{pid}/cancel", r.headers, json={})
        else:
            w.call("POST", "/payments/upi/response", r.headers, json={"payment_id": pid, "status": how})
        assert w.call("POST", f"/payments/upi/{pid}/admin-settle", json={"bank_reference": "U" + how}).status_code == 400
        _agree(w, 5000, 0)


def test_two_homes_never_mix(w):
    other = w.repo.create_property(company_id=w.cid, name="Second", code="SEC")
    a, b = _join(w, 5000), _join(w, 8000, property_id=other["id"])
    assert _collect(w, b, f"{b.id}:2026-12", 1000).status_code == 404  # b does not live in the first home
    body = {"resident_id": b.id, "invoice_id": f"{b.id}:2026-12", "property_id": other["id"], "collect_amount": 1000}
    assert w.call("POST", "/payments/collect", json=body).status_code == 201
    homes = {h["id"]: (h["rent_due"], h["collected_this_month"]) for h in w.call("GET", "/reports/homes").json()["data"]["homes"]}
    assert homes == {w.pid: (5000, 0), other["id"]: (7000, 1000)}
    assert [x[0] for x in _dues(w)] == [a.id]
    one = w.call("GET", f"/reports/finance?property_id={other['id']}").json()["data"]["current"]
    assert (one["unpaid_now"], one["collected"], _finance(w)["unpaid_now"]) == (7000, 1000, 12000)
