"""Residents, beds and rooms on a real Postgres: life on notice, move-out money, coming back, bad values, races."""
from collections import Counter
from decimal import Decimal

import pytest

from app.models.payment import Payment
from app.models.receipt import Receipt
from tests.pg_support import Resident, make_world, new_phone, pg_client


@pytest.fixture
def w():
    with pg_client() as client:
        yield make_world(client)


def codes(responses):
    return Counter(r.status_code for r in responses)


def test_someone_on_notice_keeps_their_app_until_they_move_out(w):
    bed = w.beds(w.room())[0]
    r = w.resident(bed=bed["id"])
    w.bill(r)
    w.ok("POST", "/resident/exit-request", r["user_id"])
    for path in ("/resident/dashboard", "/resident/invoices", "/resident/payments", "/resident/deposit", "/resident/food-menu",
                 "/resident/meal-pass", "/resident/complaints", "/resident/property-contacts", "/payments/history", "/announcements/resident"):
        w.ok("GET", path, r["user_id"])
    assert w.call("DELETE", f"/properties/{w.home}").status_code in (400, 409)  # somebody still lives there
    alerts = w.ok("GET", "/notifications")
    alerts = alerts if isinstance(alerts, list) else alerts["items"]
    assert len([a for a in alerts if a.get("kind") == "RESIDENT_EXIT_REQUESTED"]) == 1


def test_move_out_dues_taken_from_the_deposit_are_marked_paid(w):
    r = w.resident(rent=8000, deposit=10000, bed=w.beds(w.room())[0]["id"])
    bill = w.bill(r, 8000)
    w.ok("POST", f"/residents/{r['id']}/checkout", json={"force_checkout": True})
    # Half of 10,000 is refundable; the 8,000 owed takes all 5,000 of it and leaves 3,000.
    after = w.ok("GET", f"/invoices/{bill['id']}")
    assert (after["paid_amount"], after["remaining_amount"], after["status"]) == (5000, 3000, "PARTIALLY_PAID")
    with w.db() as db:
        paid = db.query(Payment).filter_by(invoice_id=bill["id"]).one()
        assert (paid.payment_mode, Decimal(str(paid.amount))) == ("DEPOSIT", Decimal("5000.00"))
        assert db.query(Receipt).filter_by(payment_id=paid.id).count() == 1


def test_move_out_waits_for_a_upi_payment_the_owner_has_not_checked(w):
    r = w.resident(deposit=10000)
    bill = w.bill(r, 8000)
    with w.db() as db:
        db.add(Payment(property_id=w.home, invoice_id=bill["id"], resident_id=r["id"], payment_number=f"PAY-{new_phone()}",
                       amount=8000, payment_mode="UPI", status="PENDING_VERIFICATION", utr_number="412345678901"))
        db.commit()
    assert w.call("POST", f"/residents/{r['id']}/checkout", json={"force_checkout": True}).status_code == 409


def test_someone_who_moved_out_can_be_added_again(w):
    r = w.resident()
    w.ok("POST", f"/residents/{r['id']}/checkout", json={"force_checkout": True})
    again = w.resident(phone=r["phone"])
    assert again["id"] != r["id"]
    assert w.ok("GET", f"/residents/{r['id']}")["phone"] == r["phone"]  # the old record can still be called
    assert w.call("PATCH", f"/residents/{r['id']}", json={"status": "ACTIVE"}).status_code == 409


def test_undoing_a_move_out_gives_the_login_back(w):
    r = w.resident()
    w.ok("POST", f"/residents/{r['id']}/checkout", json={"force_checkout": True})
    w.ok("PATCH", f"/residents/{r['id']}", json={"status": "ACTIVE"})
    w.ok("GET", "/resident/dashboard", r["user_id"])
    with w.db() as db:
        assert db.get(Resident, r["id"]).actual_check_out_date is None


@pytest.mark.parametrize("field,value", [
    ("monthly_rent", -5), ("monthly_rent", 1e12), ("occupation", "x" * 3000), ("full_name", "x" * 3000), ("gender", "x" * 3000)])
def test_values_that_cannot_be_saved_are_refused_not_crashed_on(w, field, value):
    r = w.resident()
    assert w.call("PATCH", f"/residents/{r['id']}", json={field: value}).status_code == 422


def test_an_empty_value_leaves_a_required_field_alone(w):
    room = w.room(rent=8000)
    r = w.resident(rent=7000)
    w.ok("PATCH", f"/residents/{r['id']}", json={"monthly_rent": None})
    w.ok("PATCH", f"/rooms/{room['id']}", json={"room_number": None, "base_monthly_rent": None, "room_type": None})
    with w.db() as db:
        assert db.get(Resident, r["id"]).monthly_rent == 7000


def test_bad_bed_details_are_refused(w):
    room = w.room()
    bed = w.beds(room)[0]
    for body in ({"status": "BANANA"}, {"bed_number": " "}, {"monthly_rent": -1}):
        assert w.call("PATCH", f"/beds/{bed['id']}", json=body).status_code == 422, body


def test_two_people_adding_the_same_thing_at_once(w):
    phone = new_phone()
    add = {"full_name": "Twin", "phone": phone, "property_id": w.home, "monthly_rent": 1}
    assert codes(w.together(*[lambda: w.call("POST", "/residents/onboard", json=add)] * 4)) == {201: 1, 409: 3}
    room = {"property_id": w.home, "room_number": "R1", "room_type": "DOUBLE_SHARING", "base_monthly_rent": 5000}
    assert codes(w.together(*[lambda: w.call("POST", "/rooms", json=room)] * 4)) == {201: 1, 409: 3}


def test_one_bed_never_gets_two_people(w):
    bed = w.beds(w.room())[0]["id"]
    got = w.together(*[lambda: w.call("POST", "/residents/onboard", json={
        "full_name": "Racer", "phone": new_phone(), "property_id": w.home, "monthly_rent": 1, "bed_id": bed})] * 4)
    assert codes(got)[201] == 1 and max(codes(got)) < 500


def test_a_removed_rooms_number_can_be_used_again(w):
    room = w.room(room_number="A1")
    w.ok("DELETE", f"/rooms/{room['id']}")
    w.room(room_number="A1")
