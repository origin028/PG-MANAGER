"""Firestore backend on the emulator: the summary documents (app/firestore_db/summaries.py) written by real
transactions (merged writes, Increment, DELETE_FIELD, ids with dashes) agree with a rebuild from the records,
also when many payments land at the same moment."""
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


def _people(w, n):
    import random

    from app.firestore_db import repo

    base = random.randrange(10**8, 9 * 10**8)  # sign-in numbers are unique across the whole emulator
    room = repo.create_room(property_id=w.pid, room_number="101", total_beds=n)
    beds = [repo.create_bed(property_id=w.pid, room_id=room["id"], room_number="101", bed_number=str(i), monthly_rent=6000)
            for i in range(n)]
    return [repo.onboard_resident(company_id=w.cid, property_id=w.pid, property_name=w.prop["name"], full_name=f"Person {i}",
                                  phone=f"9{base + i:09d}", email=None,
                                  extra={"monthly_rent": 6000, "room_id": room["id"], "bed_id": beds[i]["id"]}) for i in range(n)]


def _clean(w):
    from app.firestore_db.summaries import rebuild_summaries

    report = rebuild_summaries(w.cid)
    assert report["mismatched_fields"] == 0, report["details"]


def test_summaries_written_by_real_transactions_match_a_rebuild(w):
    from app.firestore_db import repo, summaries
    from app.firestore_db.fsutil import this_month

    assert data(w.call("GET", "/reports/homes"))["totals"]["residents"] == 0  # builds them
    people = _people(w, 3)
    month = this_month()
    data(w.call("POST", "/payments/collect", json={"resident_id": people[0]["id"], "invoice_id": f"{people[0]['id']}:{month}",
                                                   "property_id": w.pid, "collect_amount": "2500.25", "payment_mode": "CASH"}), 201)
    bill = data(w.call("POST", "/invoices", json={"property_id": w.pid, "resident_id": people[1]["id"], "invoice_type": "ELECTRICITY",
                                                  "amount": 300, "due_date": f"{month}-20", "billing_month": month}), 201)
    data(w.call("POST", "/payments/collect", json={"resident_id": people[1]["id"], "invoice_id": bill["id"], "property_id": w.pid,
                                                   "collect_amount": "300", "payment_mode": "UPI", "transaction_reference": "UTRSUM0001"}), 201)
    data(w.call("POST", "/expenses", json={"property_id": w.pid, "title": "Veg", "amount": 99.99, "category": "groceries",
                                           "method": "cash", "date": f"{month}-02"}), 201)
    data(w.call("POST", f"/residents/{people[2]['id']}/deposit", json={"amount": "12000", "note": "joining"}))
    data(w.call("POST", f"/residents/{people[2]['id']}/checkout", json={"force_checkout": True}))
    _clean(w)
    home = summaries.load(repo.get_property(w.pid), [month])
    assert {r["id"] for r in home.residents} == {p["id"] for p in people}  # ids with dashes kept as one field each
    assert not home.bills, "the paid bill and the bills closed at move-out are no longer shown as owed"
    assert home.month(month).collected == 250025 + 30000
    t = data(w.call("GET", "/reports/homes"))["totals"]
    assert (t["residents"], t["occupied_beds"], t["collected_this_month"]) == (2, 2, 2800.25)
    assert t == repo.homes_overview_slow(w.cid)["totals"]


def test_payments_at_the_same_moment_all_count_once(w):
    from app.firestore_db.fsutil import this_month

    data(w.call("GET", "/reports/homes"))
    people = _people(w, 6)
    month = this_month()
    codes = at_once(6, lambda i: w.call("POST", "/payments/collect", json={
        "resident_id": people[i]["id"], "invoice_id": f"{people[i]['id']}:{month}", "property_id": w.pid,
        "collect_amount": "1000", "payment_mode": "CASH"}).status_code)
    assert codes == [201] * 6
    assert data(w.call("GET", "/reports/homes"))["totals"]["collected_this_month"] == 6000
    _clean(w)
