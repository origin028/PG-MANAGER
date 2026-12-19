"""Bills, reports, meals, staff and leads on a real Postgres, with the clock at awkward moments for India."""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.core import clock
from app.core.exceptions import BadRequestError
from app.core.meal_times import parse_time, tidy_times
from app.models.expense import Expense
from app.models.invoice import Invoice
from app.models.lead import Lead
from app.models.payment import Payment
from app.services.meal_service import current_meal
from app.tasks.invoice_jobs import generate_monthly_invoices
from tests.pg_support import Resident, headers, make_world, new_phone, pg_client

IST = clock.tz()


@pytest.fixture
def w():
    with pg_client() as client:
        yield make_world(client)


# ---- bills -------------------------------------------------------------------------------------------

def test_two_runs_of_the_monthly_job_bill_everyone_once(w):
    r = w.resident(rent=8000, bed=w.beds(w.room())[0]["id"], check_in_date="2026-03-20")

    def run():
        with w.db() as db:
            return generate_monthly_invoices(db, "2026-03")["status"]

    assert w.together(run, run, run) == ["SUCCESS"] * 3
    with w.db() as db:
        bill = db.query(Invoice).filter_by(resident_id=r["id"]).one()
        assert (bill.amount, bill.due_date) == (8000, date(2026, 3, 20))  # not before they moved in


@pytest.mark.parametrize("body", [{"billing_month": "2026-13"}, {"billing_month": "Nov 2026"}, {"amount": 1e12}, {"amount": 0}, {"invoice_type": "x" * 99}])
def test_a_bill_that_makes_no_sense_is_refused(w, body):
    r = w.resident()
    good = {"property_id": w.home, "resident_id": r["id"], "billing_month": "2026-11", "invoice_type": "RENT", "amount": 1, "due_date": "2026-11-05"}
    assert w.call("POST", "/invoices", json={**good, **body}).status_code == 422


def test_a_cancelled_bill_can_be_made_again_and_is_not_payable_meanwhile(w):
    r = w.resident()
    old = w.bill(r, 8000)
    assert w.call("POST", "/invoices", json={"property_id": w.home, "resident_id": r["id"], "billing_month": "2026-11",
                                             "invoice_type": "RENT", "amount": 1, "due_date": "2026-11-05"}).status_code == 409
    w.ok("PATCH", f"/invoices/{old['id']}", json={"status": "CANCELLED"})
    assert [i["can_pay"] for i in w.ok("GET", "/resident/invoices", r["user_id"])] == [False]
    new = w.bill(r, 7500)
    assert (new["amount"], new["status"], new["paid_amount"]) == (7500, "PENDING", 0)


def test_more_time_on_a_late_bill_makes_it_not_late(w):
    bill = w.bill(w.resident())
    w.ok("PATCH", f"/invoices/{bill['id']}", json={"status": "OVERDUE"})
    later = (clock.today() + timedelta(days=5)).isoformat()
    assert w.ok("PATCH", f"/invoices/{bill['id']}", json={"due_date": later})["status"] == "PENDING"


# ---- days and months at the PG -----------------------------------------------------------------------

def paid_at(w, moment, amount):
    r = w.resident()
    bill = w.bill(r, amount)
    w.ok("POST", "/payments/manual", json={"invoice_id": bill["id"], "amount": amount, "payment_mode": "CASH"})
    with w.db() as db:
        db.query(Payment).filter_by(invoice_id=bill["id"]).one().paid_at = moment
        db.commit()


def test_money_taken_just_after_midnight_belongs_to_the_new_day_and_month(w):
    paid_at(w, datetime(2026, 10, 31, 23, 50, tzinfo=IST), 700)
    paid_at(w, datetime(2026, 11, 1, 0, 10, tzinfo=IST), 300)  # still 31 October in UTC
    for path, field in (("/reports/financial", "gross_collections"), ("/reports/payments", "total_amount")):
        assert w.ok("GET", f"{path}?date_from=2026-11-01&date_to=2026-11-30")[field] == 300
        assert w.ok("GET", f"{path}?date_from=2026-10-31&date_to=2026-10-31")[field] == 700
    csv = w.call("GET", "/reports/payments/export?date_from=2026-11-01").text
    assert "2026-11-01 00:10:00" in csv and "700.00" not in csv
    assert w.ok("GET", "/reports/finance?month=2026-11")["current"]["collected"] == 300


def test_shared_costs_count_for_the_company_not_for_one_home(w):
    with w.db() as db:
        for home, amount in ((w.home, 400), (None, 1000)):
            db.add(Expense(company_id=w.company, property_id=home, category="X", title="x", amount=Decimal(amount), method="CASH", date=date(2026, 11, 5)))
        db.commit()
    assert w.ok("GET", "/reports/finance?month=2026-11")["current"]["spent"] == 1400
    assert w.ok("GET", f"/reports/finance?month=2026-11&property_id={w.home}")["current"]["spent"] == 400


# ---- meals -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,shown", [("9:30am", "09:30 AM"), ("7.30 am", "07:30 AM"), ("7 pm", "07:00 PM"), ("13:30", "01:30 PM"),
                                        ("12 am", "12:00 AM"), ("noon", None), ("9", None), ("25:00", None), ("13 pm", None), (None, None)])
def test_reading_a_typed_time(text, shown):
    t = parse_time(text)
    assert (t.strftime("%I:%M %p") if t else None) == shown


def test_times_that_would_close_a_meal_are_refused():
    assert tidy_times("DINNER", "8 pm", "12:00 AM") == ("08:00 PM", "12:00 AM")
    for start, end in (("8 pm", "7 pm"), ("noon", None), (None, "6 pm")):
        with pytest.raises(BadRequestError):
            tidy_times("DINNER", start, end)


def test_menu_times_open_the_meal_when_the_owner_said(w):
    def menu(**body):
        return w.call("POST", "/food-menus", json={"property_id": w.home, "day_of_week": "MONDAY", "meal_type": "DINNER", "dishes": ["Dal"], **body})

    assert menu(start_time="whenever").status_code == 400
    assert menu(day_of_week="SOMEDAY").status_code == 400
    item = menu(start_time="8.30 pm", end_time="12:00 AM").json()["data"]
    assert (item["start_time"], item["end_time"]) == ("08:30 PM", "12:00 AM")
    with w.db() as db:
        meal = lambda h, m: (current_meal(db, uuid.UUID(w.home), datetime(2026, 11, 2, h, m, tzinfo=IST))[0] or None)  # noqa: E731
        assert meal(23, 50).meal == "DINNER" and meal(20, 45).meal == "DINNER" and meal(18, 0) is None
    lunch = menu(meal_type="LUNCH").json()["data"]
    assert w.call("PATCH", f"/food-menus/{lunch['id']}", json={"meal_type": "DINNER"}).status_code == 409


# ---- people ------------------------------------------------------------------------------------------

def test_staff_for_every_home_are_listed_and_shown_to_residents(w):
    w.ok("POST", "/staff", json={"name": "Ravi", "role": "MAINTENANCE", "phone": "9000000001"})
    assert [s["name"] for s in w.ok("GET", "/staff")] == ["Ravi"]
    assert "Ravi" in str(w.ok("GET", "/resident/property-contacts", w.resident()["user_id"]))


def test_an_announcement_can_go_back_to_every_home(w):
    a = w.ok("POST", "/announcements", json={"title": "Water", "content": "Off at 5", "property_id": w.home})
    assert w.ok("PUT", f"/announcements/{a['id']}", json={"title": "Water 2"})["property_id"] == w.home
    assert w.ok("PUT", f"/announcements/{a['id']}", json={"property_id": None})["property_id"] is None


def test_turning_a_lead_into_a_resident_uses_the_beds_rent(w):
    bed = w.beds(w.room(rent=9100))[0]
    lead = w.ok("POST", "/leads", json={"property_id": w.home, "name": "Asha", "phone": new_phone()})
    made = w.ok("POST", f"/leads/{lead['id']}/convert", json={"bed_id": bed["id"]})
    with w.db() as db:
        r = db.get(Resident, made["resident_id"])
        assert (float(r.monthly_rent), r.kyc_status, r.check_in_date) == (9100, "PENDING", clock.today())
        assert db.get(Lead, lead["id"]).status == "CONVERTED"
    assert w.call("PATCH", f"/leads/{lead['id']}", json={"status": "NEW"}).status_code == 409


def test_a_fingerprint_number_is_free_after_moving_out(w):
    a, b = w.resident(), w.resident()
    w.ok("PUT", f"/attendance/residents/{a['id']}/biometric-id", json={"biometric_id": "7"})
    w.ok("POST", f"/residents/{a['id']}/checkout", json={"force_checkout": True})
    w.ok("PUT", f"/attendance/residents/{b['id']}/biometric-id", json={"biometric_id": "7"})


def test_attendance_days_start_at_midnight_in_india(w):
    key = w.ok("POST", "/attendance/device-keys", json={"property_id": w.home})["device_key"]
    night = [datetime(2026, 11, 2, 23, 0, tzinfo=IST), datetime(2026, 11, 3, 0, 30, tzinfo=IST), datetime(2026, 11, 3, 9, 0, tzinfo=IST)]
    sent = w.client.post("/api/v1/attendance/punches", headers={**headers(w.owner), "X-Device-Key": key}, json={
        "property_id": w.home, "punches": [{"device_user_id": "5", "punched_at": t.astimezone(timezone.utc).isoformat()} for t in night]})
    assert sent.status_code == 200, sent.text
    day = w.ok("GET", f"/attendance?property_id={w.home}&day=2026-11-03")
    assert [p["direction"] for p in day["punches"]] == ["IN", "OUT"]
