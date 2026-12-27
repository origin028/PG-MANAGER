"""Launch checks for the Wave 1 fixes from the user pain hunt (see "PG Manager - Fix Plan.pdf"). Each test names
the problem number from the findings report, on the same in-memory Firestore as test_firestore_security.py.

    cd apps/api
    .venv/bin/pytest launch_checks/test_pain_hunt.py -v
"""
from launch_checks.test_firestore_security import MONTH, V, _join, a, b, fs, http  # noqa: F401 -- fixtures


def _shift(month, by):
    y, m = map(int, month.split("-"))
    m += by
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def _rent_bill(http, a, res):
    rows = http.get(f"{V}/invoices?property_id={a.pg['id']}", headers=a.owner).json()["data"]
    return next(b for b in rows if b["resident_id"] == res["id"] and b["billing_month"] == MONTH and b["invoice_type"] == "RENT")


def _initiate(http, me, res):
    r = http.post(V + "/payments/upi/initiate", headers=me, json={"invoice_id": f"{res['id']}:{MONTH}"})
    assert r.status_code == 201, r.text
    return r.json()["data"]


def _cash(http, a, res, amount, due):
    return http.post(V + "/payments/cash/request", headers=a.owner, json={
        "property_id": a.pg["id"], "resident_id": res["id"], "amount": amount, "due_date": due})


# ------------------------------------------------------------------ M2: a reported payment keeps its record
def test_a_payment_the_resident_reported_cannot_be_cancelled_by_them(http, a):
    res, me = a.resident()
    p = _initiate(http, me, res)
    assert http.post(f"{V}/payments/upi/{p['payment_id']}/return", headers=me).status_code == 200  # "I've paid"
    r = http.post(f"{V}/payments/upi/{p['payment_id']}/cancel", headers=me)
    assert r.status_code == 409 and "Ask your PG" in r.text, r.text
    r = http.post(V + "/payments/upi/response", headers=me, json={"payment_id": p["payment_id"], "status": "FAILURE"})
    assert r.status_code == 409, r.text
    assert a.repo.get_payment(p["payment_id"])["status"] == "PENDING_VERIFICATION"
    # The owner can still confirm it with the bank reference.
    r = http.post(f"{V}/payments/upi/{p['payment_id']}/admin-settle", headers=a.owner, json={"bank_reference": "412345678901"})
    assert r.status_code == 200, r.text
    assert _rent_bill(http, a, res)["status"] == "PAID"


def test_an_attempt_nobody_reported_can_still_be_cancelled(http, a):
    res, me = a.resident()
    p = _initiate(http, me, res)
    assert http.post(f"{V}/payments/upi/{p['payment_id']}/cancel", headers=me).status_code == 200
    assert a.repo.get_payment(p["payment_id"])["status"] == "CANCELLED"


# ------------------------------------------------------------------ M3: opening the UPI app is not a payment
def test_opening_the_upi_app_and_coming_back_does_not_block_paying(http, a):
    res, me = a.resident()
    p = _initiate(http, me, res)
    mine = next(b for b in http.get(V + "/resident/invoices", headers=me).json()["data"] if b["invoice_type"] == "RENT")
    assert (mine["status"], mine["can_pay"]) == ("UNPAID", True)
    assert _initiate(http, me, res)["payment_id"] == p["payment_id"]  # Pay again reuses the same attempt
    listed = http.get(f"{V}/payments?property_id={a.pg['id']}", headers=a.owner).json()["data"]["items"]
    assert [x["reported_paid"] for x in listed if x["id"] == p["payment_id"]] == [False]
    http.post(f"{V}/payments/upi/{p['payment_id']}/return", headers=me)
    mine = next(b for b in http.get(V + "/resident/invoices", headers=me).json()["data"] if b["invoice_type"] == "RENT")
    assert (mine["status"], mine["can_pay"]) == ("PENDING_VERIFICATION", False)
    listed = http.get(f"{V}/payments?property_id={a.pg['id']}", headers=a.owner).json()["data"]["items"]
    assert [x["reported_paid"] for x in listed if x["id"] == p["payment_id"]] == [True]


# ------------------------------------------------------------------ M6, M9: owner cash
def test_owner_cash_is_paid_at_once_and_never_above_what_is_owed(http, a):
    res, _ = a.resident()
    r = _cash(http, a, res, 3000, f"{MONTH}-10")
    assert r.status_code == 201, r.text
    assert r.json()["data"]["status"] == "SUCCESS" and r.json()["data"]["remaining_balance"] == 5000
    bill = _rent_bill(http, a, res)
    assert (bill["paid_amount"], bill["status"] in ("PARTIALLY_PAID", "OVERDUE")) == (3000, True)
    r = _cash(http, a, res, 50000, f"{MONTH}-10")
    assert r.status_code == 400 and "more than what's due" in r.text, r.text


def test_owner_cash_for_a_future_month_is_refused(http, a):
    res, _ = a.resident()
    r = _cash(http, a, res, 8000, f"{_shift(MONTH, 5)}-01")
    assert r.status_code == 400 and "future month" in r.text, r.text
    r = http.post(V + "/payments/collect", headers=a.owner, json={
        "resident_id": res["id"], "invoice_id": f"{res['id']}:{_shift(MONTH, 1)}", "property_id": a.pg["id"], "collect_amount": 8000})
    assert r.status_code == 400 and "future month" in r.text, r.text
    assert not [p for p in a.repo.list_payments(a.pg["id"]) if p.get("resident_id") == res["id"]]


# ------------------------------------------------------------------ M7: references that can't be real
def test_a_bank_reference_must_look_like_one(http, a):
    res, me = a.resident()
    p = _initiate(http, me, res)
    url = f"{V}/payments/upi/{p['payment_id']}/admin-settle"
    for bad in ("ok", "61234567890", "FAKE", "1234567890123"):
        r = http.post(url, headers=a.owner, json={"bank_reference": bad})
        assert r.status_code == 400, (bad, r.text)
    assert "11 digits" in http.post(url, headers=a.owner, json={"bank_reference": "61234567890"}).text
    r = http.post(V + "/payments/collect", headers=a.owner, json={
        "resident_id": res["id"], "invoice_id": f"{res['id']}:{MONTH}", "property_id": a.pg["id"], "collect_amount": 100,
        "payment_mode": "UPI", "transaction_reference": "ok"})
    assert r.status_code == 400, r.text
    assert http.post(url, headers=a.owner, json={"bank_reference": "6123 4567 8901"}).status_code == 200


# ------------------------------------------------------------------ D1: deposit at approval is held
def test_the_deposit_typed_at_approval_is_held(http, a):
    r = _join(http, a, "9123400001", "joiner@test.in")
    assert r.status_code == 200, r.text
    rid = r.json()["data"]["resident_id"]
    r = http.post(f"{V}/residents/{rid}/approve", headers=a.owner, json={
        "room_id": a.room["id"], "bed_id": a.beds[2]["id"], "monthly_rent": 9000, "rent_due_day": 5, "security_deposit": 18000})
    assert r.status_code == 200, r.text
    held = http.get(f"{V}/residents/{rid}/deposit", headers=a.owner).json()["data"]
    assert held["deposit_held"] == 18000, held


# ------------------------------------------------------------------ B2: a rent change applies from next month
def test_a_rent_change_keeps_this_months_bill(http, a, fs):
    res, _ = a.resident()
    fs.data["residents"][res["id"]]["check_in_date"] = f"{_shift(MONTH, -2)}-01"
    assert http.patch(f"{V}/residents/{res['id']}", headers=a.owner, json={"monthly_rent": 12000}).status_code == 200
    assert _rent_bill(http, a, res)["amount"] == 8000
    from app.firestore_db import ops

    assert ops.rent_for(fs.data["residents"][res["id"]], _shift(MONTH, 1)) == 12000
    # A second change in the same month still leaves this month's bill alone.
    assert http.patch(f"{V}/residents/{res['id']}", headers=a.owner, json={"monthly_rent": 9000}).status_code == 200
    assert _rent_bill(http, a, res)["amount"] == 8000


def test_correcting_the_rent_of_someone_who_just_joined_applies_now(http, a):
    res, _ = a.resident()  # joined today, nothing paid yet: the owner is fixing what they typed
    assert http.patch(f"{V}/residents/{res['id']}", headers=a.owner, json={"monthly_rent": 8500}).status_code == 200
    assert _rent_bill(http, a, res)["amount"] == 8500


def test_a_rent_change_after_paying_part_of_this_month_keeps_the_bill(http, a):
    res, _ = a.resident()
    assert _cash(http, a, res, 2000, f"{MONTH}-10").status_code == 201
    assert http.patch(f"{V}/residents/{res['id']}", headers=a.owner, json={"monthly_rent": 12000}).status_code == 200
    bill = _rent_bill(http, a, res)
    assert (bill["amount"], bill["paid_amount"]) == (8000, 2000)


# ------------------------------------------------------------------ B4: honest message for another PG's bed
def test_moving_to_a_bed_in_another_pg_says_so(http, a, b):
    res, _ = a.resident()
    pg2 = a.repo.create_property(company_id=a.co["id"], name="PG1 second", code="P1B")
    room2 = a.repo.create_room(property_id=pg2["id"], room_number="G1", total_beds=1)
    bed2 = a.repo.create_bed(property_id=pg2["id"], room_id=room2["id"], room_number="G1", bed_number="A", monthly_rent=8000)
    r = http.patch(f"{V}/residents/{res['id']}", headers=a.owner, json={"bed_id": bed2["id"]})
    assert r.status_code == 400 and "another PG" in r.text, r.text
    # Another company's bed is never described.
    r = http.patch(f"{V}/residents/{res['id']}", headers=a.owner, json={"bed_id": b.beds[0]["id"]})
    assert r.status_code == 400 and "another PG" not in r.text, r.text


# ------------------------------------------------------------------ M14: rent paid ahead is credited at move-out
def _advance(a, res, month, amount):
    p = a.repo.create_payment(company_id=a.co["id"], property_id=a.pg["id"], resident_id=res["id"], resident_name="Asha",
                              room_number="101", amount=amount, method="CASH", status="SUCCESS", billing_month=month)
    a.repo.update_payment(p["id"], {"paid_at": p["created_at"]})
    return p


def test_rent_paid_in_advance_pays_the_dues_at_move_out(http, a):
    res, _ = a.resident(rent=6500)
    _advance(a, res, _shift(MONTH, 1), 6500)  # next month paid ahead; this month's ₹6,500 is unpaid
    out = http.post(f"{V}/residents/{res['id']}/checkout", headers=a.owner, json={}).json()["data"]
    assert (out["advance_credit"], out["net_payable_by_resident"], out["deposit_refund_amount"]) == (6500, 0, 0), out


def test_rent_paid_in_advance_beyond_the_dues_is_refunded(http, a):
    res, _ = a.resident(rent=6500)
    assert _cash(http, a, res, 6500, f"{MONTH}-10").status_code == 201  # this month paid
    _advance(a, res, _shift(MONTH, 1), 6500)
    out = http.post(f"{V}/residents/{res['id']}/checkout", headers=a.owner, json={"damage_charges": 500, "damage_reason": "Broken chair"}).json()["data"]
    assert (out["net_payable_by_resident"], out["deposit_refund_amount"]) == (0, 6000), out
    assert a.repo.get_settlement(res["id"])["advance_refund"] == 6000


# ------------------------------------------------------------------ M11: statement lines name the room and person
def test_the_upi_note_names_the_room_and_resident(http, a):
    res, me = a.resident(name="Asha Rao")
    a.repo.update_resident(res["id"], {"room_number": "101"})
    p = _initiate(http, me, res)
    assert p["note"] == f"Rent {MONTH} Room 101 Asha", p["note"]
    assert "tn=" + f"Rent%20{MONTH}%20Room%20101%20Asha" in p["upi_uri"], p["upi_uri"]


# ------------------------------------------------------------------ A4: no homes assigned means no homes
def test_a_manager_with_no_homes_sees_none(http, a):
    a.repo.create_user(company_id=a.co["id"], role_name="PROPERTY_MANAGER", full_name="New Manager",
                       password="Manager-Pass-9", email="mgr@test.in")
    me = a.login("mgr@test.in", "Manager-Pass-9")
    r = http.get(f"{V}/residents?property_id={a.pg['id']}", headers=me)
    assert r.status_code in (403, 404), r.text


# ------------------------------------------------------------------ A5: the name is locked once KYC is verified
def test_a_verified_resident_cannot_rename_themselves(http, a, fs):
    res, me = a.resident()
    fs.data["residents"][res["id"]]["kyc_status"] = "VERIFIED"
    r = http.patch(V + "/resident/profile", headers=me, json={"full_name": "Arjun Hacker"})
    assert r.status_code == 400 and "only your PG" in r.text, r.text
    assert fs.data["residents"][res["id"]]["full_name"] == "Asha"
    assert http.patch(V + "/resident/profile", headers=me, json={"full_name": "Asha", "occupation": "Student"}).status_code == 200


# ------------------------------------------------------------------ J5: one waiting sign-up per phone
def test_a_second_sign_up_for_the_same_phone_is_refused(http, a):
    assert _join(http, a, "9123400002", "first@test.in").status_code == 200
    # Refused when the second code is asked for, before the whole form is filled in again.
    r = http.post(V + "/auth/resident/register/otp/request", files={"x": (None, "y")},
                  data={"primary_phone": "9123400002", "email": "someone-else@test.in", "full_name": "Other", "property_id": a.pg["id"]})
    assert r.status_code == 409 and "already waiting" in r.text, r.text


# ------------------------------------------------------------------ T9: the sign-in code reply is the same for all
def test_the_sign_in_code_reply_does_not_reveal_who_lives_here(http, a):
    a.resident(email="asha@test.in")
    known = http.post(V + "/auth/resident/login/otp/request", json={"phone": "9876500001"}).json()
    unknown = http.post(V + "/auth/resident/login/otp/request", json={"phone": "9876599999"}).json()
    assert known["data"] == unknown["data"] and known["message"] == unknown["message"]


# ------------------------------------------------------------------ T10: weak passwords are refused for everyone
def test_weak_passwords_are_refused(http, a):
    from app.core.exceptions import BadRequestError
    from app.firestore_db import repo

    for pw in ("123456", "12345678", "priya123", "password1", "short1"):
        try:
            repo.ensure_password_allowed({"full_name": "Priya Sharma", "phone": "9876500001"}, pw)
        except BadRequestError:
            continue
        raise AssertionError(f"{pw!r} was accepted")
    repo.ensure_password_allowed({"full_name": "Priya Sharma"}, "Blue-Kettle-42")
    r = http.post(V + "/kitchen/staff", headers=a.owner, json={"full_name": "Lakshmi Cook", "username": "lakshmi", "phone": "9876511111", "password": "123456"})
    assert r.status_code in (400, 422), r.text


# ------------------------------------------------------------------ A6: wrong guesses lock one address first
def test_wrong_passwords_from_one_address_do_not_lock_everyone_out(http, a):
    from fastapi.testclient import TestClient

    from app.main import app

    a.resident(phone="9876500001")
    stranger = TestClient(app, raise_server_exceptions=False, client=("203.0.113.7", 5000))
    kitchen = TestClient(app, raise_server_exceptions=False, client=("198.51.100.9", 5000))
    replies = [stranger.post(V + "/auth/login", json={"identifier": "9876500001", "password": f"Wrong-Pass-{i}"}) for i in range(6)]
    assert [r.status_code for r in replies] == [401, 401, 401, 401, 401, 429], [r.text for r in replies]
    assert "2 more wrong tries" in replies[2].text and "1 more wrong try" in replies[3].text
    # The real person, elsewhere, still gets in.
    assert kitchen.post(V + "/auth/login", json={"identifier": "9876500001", "password": "Private-Pass-7"}).status_code == 200


# ------------------------------------------------------------------ D3: a damage charge says what it is for
def test_a_damage_charge_needs_a_reason(http, a):
    res, _ = a.resident()
    r = http.post(f"{V}/residents/{res['id']}/checkout", headers=a.owner, json={"damage_charges": 500, "force_checkout": True})
    assert r.status_code == 400 and "damage charge is for" in r.text, r.text
    r = http.post(f"{V}/residents/{res['id']}/checkout", headers=a.owner,
                  json={"damage_charges": 500, "damage_reason": "Broken wardrobe door", "force_checkout": True})
    assert r.status_code == 200, r.text
    assert a.repo.get_settlement(res["id"])["damage_reason"] == "Broken wardrobe door"


# ------------------------------------------------------------------ T5: the approval screen loads by id
def test_one_sign_up_can_be_loaded_by_id_and_only_by_its_owner(http, a, b):
    rid = _join(http, a, "9123400003", "byid@test.in").json()["data"]["resident_id"]
    r = http.get(f"{V}/residents/pending-approvals/{rid}", headers=a.owner)
    assert r.status_code == 200 and r.json()["data"]["phone"] == "9123400003", r.text
    assert http.get(f"{V}/residents/pending-approvals/{rid}", headers=b.owner).status_code == 404


# ------------------------------------------------------------------ J13: a rejected ID says why and restarts the clock
def test_a_kyc_rejection_is_emailed_and_does_not_lock_them_out(http, a, fs):
    from app.integrations.email import DevMockEmailProvider

    res, me = a.resident(email="kyc@test.in")
    fs.data["residents"][res["id"]]["kyc_due_at"] = "2000-01-01T00:00:00+00:00"  # their deadline had passed
    r = http.post(f"{V}/residents/{res['id']}/kyc/reject", headers=a.owner, json={"notes": "PAN photo is blurry"})
    assert r.status_code == 200, r.text
    assert fs.data["residents"][res["id"]]["kyc_due_at"] > "2001"
    assert "PAN photo is blurry" in str(DevMockEmailProvider._last_sent_emails.get("kyc@test.in"))
    assert http.post(f"{V}/residents/{res['id']}/kyc/reject", headers=a.owner, json={"notes": ""}).status_code == 400
    # Waiting for the owner to check new photos never pauses their access.
    fs.data["residents"][res["id"]].update(kyc_status="SUBMITTED", kyc_due_at="2000-01-01T00:00:00+00:00")
    assert a.repo.get_resident(res["id"])["portal_enabled"] is True


# ------------------------------------------------------------------ K7: meals of one day may not overlap
def test_overlapping_meals_are_refused(http, a):
    base = {"property_id": a.pg["id"], "day_of_week": "MONDAY"}
    r = http.post(V + "/food-menus", headers=a.owner, json={**base, "meal_type": "BREAKFAST", "start_time": "07:00 AM", "end_time": "10:00 AM"})
    assert r.status_code == 201, r.text
    r = http.post(V + "/food-menus", headers=a.owner, json={**base, "meal_type": "LUNCH", "start_time": "09:30 AM", "end_time": "02:00 PM"})
    assert r.status_code == 400 and "overlaps" in r.text, r.text
    r = http.post(V + "/food-menus", headers=a.owner, json={**base, "meal_type": "LUNCH", "start_time": "12:00 PM", "end_time": "02:00 PM"})
    assert r.status_code == 201, r.text


# ------------------------------------------------------------------ T11: sign out every other device
def test_sign_out_everywhere_keeps_only_this_device(http, a):
    res, phone_a = a.resident(email="lost@test.in")
    phone_b = a.login("lost@test.in", "Private-Pass-7")
    r = http.post(V + "/auth/sign-out-everywhere", headers=phone_a)
    assert r.status_code == 200, r.text
    assert http.get(V + "/auth/me", headers=phone_b).status_code == 401
    assert http.get(V + "/auth/me", headers=phone_a).status_code == 401  # the old token is gone too
    fresh = {"Authorization": f"Bearer {r.json()['data']['access_token']}"}
    assert http.get(V + "/auth/me", headers=fresh).status_code == 200


# ------------------------------------------------------------------ D4: owner can undo a mistake
def test_undoing_a_confirmed_payment_makes_the_bill_owed_and_keeps_totals_exact(http, a):
    from app.firestore_db.summaries import rebuild_summaries

    rebuild_summaries(a.co["id"], apply=True)
    res, me = a.resident()
    r = http.post(V + "/payments/collect", headers=a.owner, json={
        "resident_id": res["id"], "invoice_id": f"{res['id']}:{MONTH}", "property_id": a.pg["id"], "collect_amount": 8000,
        "payment_mode": "UPI", "transaction_reference": "412345678901"})
    assert r.status_code == 201, r.text
    pay_id = r.json()["data"]["payment_id"]
    url = f"{V}/payments/{pay_id}/undo"
    assert http.post(url, headers=a.owner, json={"reason": "no"}).status_code == 422  # a reason is needed
    assert http.post(url, headers=me, json={"reason": "I want my money back"}).status_code == 403
    r = http.post(url, headers=a.owner, json={"reason": "Typed for the wrong resident"})
    assert r.status_code == 200, r.text
    assert a.repo.get_payment(pay_id)["status"] == "REVERSED"
    assert http.post(url, headers=a.owner, json={"reason": "Typed for the wrong resident"}).status_code == 400
    assert rebuild_summaries(a.co["id"])["mismatched_fields"] == 0, "the fast totals must equal a full recount"
    # The UTR is free again, and the bill can be paid for real.
    r = http.post(V + "/payments/collect", headers=a.owner, json={
        "resident_id": res["id"], "invoice_id": f"{res['id']}:{MONTH}", "property_id": a.pg["id"], "collect_amount": 8000,
        "payment_mode": "UPI", "transaction_reference": "412345678901"})
    assert r.status_code == 201, r.text
    assert rebuild_summaries(a.co["id"])["mismatched_fields"] == 0


def test_undoing_a_kyc_approval(http, a):
    res, _ = a.resident()
    assert http.post(f"{V}/residents/{res['id']}/kyc/verify", headers=a.owner, json={}).status_code == 200
    r = http.post(f"{V}/residents/{res['id']}/kyc/undo", headers=a.owner, json={"reason": "Approved the wrong person"})
    assert r.status_code == 200, r.text
    doc = a.repo.get_resident(res["id"])
    assert doc["kyc_status"] == "SUBMITTED" and doc["portal_enabled"] is True
    assert http.post(f"{V}/residents/{res['id']}/kyc/undo", headers=a.owner, json={"reason": "Approved the wrong person"}).status_code == 400


def test_undoing_a_move_out_puts_everything_back(http, a, fs):
    from app.firestore_db.summaries import rebuild_summaries

    res, _ = a.resident(rent=8000, email="back@test.in")
    assert http.post(f"{V}/residents/{res['id']}/deposit", headers=a.owner, json={"amount": 10000}).status_code in (200, 201)
    rebuild_summaries(a.co["id"], apply=True)
    bed_id = a.repo.get_resident(res["id"])["bed_id"]
    r = http.post(f"{V}/residents/{res['id']}/checkout", headers=a.owner,
                  json={"damage_charges": 9000, "damage_reason": "Broken window", "force_checkout": True})
    assert r.status_code == 200, r.text
    assert f"chg_moveout_{res['id']}" in fs.data.get("charges", {}), "the test needs a move-out balance to undo"
    assert a.repo.get_resident(res["id"])["status"] == "CHECKED_OUT"
    url = f"{V}/residents/{res['id']}/checkout/undo"
    assert http.post(url, headers=a.owner, json={"reason": "no"}).status_code == 422
    r = http.post(url, headers=a.owner, json={"reason": "Moved out the wrong Asha"})
    assert r.status_code == 200, r.text
    back = a.repo.get_resident(res["id"])
    assert back["status"] == "ACTIVE" and back["bed_id"] == bed_id and float(back["security_deposit"]) == 10000
    assert a.repo.get_settlement(res["id"]) is None
    assert f"chg_moveout_{res['id']}" not in fs.data.get("charges", {})
    a.login("back@test.in", "Private-Pass-7")  # they can sign in again
    assert rebuild_summaries(a.co["id"])["mismatched_fields"] == 0, "the fast totals must equal a full recount"
    assert http.post(url, headers=a.owner, json={"reason": "Moved out the wrong Asha"}).status_code == 400


def test_a_move_out_cannot_be_undone_once_the_bed_is_taken(http, a):
    res, _ = a.resident(phone="9876500011", email="gone@test.in")
    bed_id = a.repo.get_resident(res["id"])["bed_id"]
    assert http.post(f"{V}/residents/{res['id']}/checkout", headers=a.owner, json={"force_checkout": True}).status_code == 200
    other, _ = a.resident(phone="9876500012", email="new@test.in", bed=[b["id"] for b in a.beds].index(bed_id))
    r = http.post(f"{V}/residents/{res['id']}/checkout/undo", headers=a.owner, json={"reason": "Clicked by mistake"})
    assert r.status_code == 400 and "given to someone else" in r.text, r.text
    assert a.repo.get_resident(res["id"])["status"] == "CHECKED_OUT"


# ------------------------------------------------------------------ codes only ever go to the email
def test_sign_in_code_is_asked_for_by_email_and_sent_to_it(http, a):
    from app.integrations.email import DevMockEmailProvider

    a.resident(email="codes@test.in")
    r = http.post(V + "/auth/resident/login/otp/request", json={"email": "Codes@Test.in"})
    assert r.status_code == 200, r.text
    known = r.json()["data"]
    mail = DevMockEmailProvider._last_sent_emails.get("codes@test.in")
    assert mail and "sign-in code" in str(mail).lower()
    code = next(w for w in str(mail).replace(".", " ").split() if w.isdigit() and len(w) == 6)
    r = http.post(V + "/auth/resident/login/otp/verify", json={"email": "codes@test.in", "otp": code})
    assert r.status_code == 200, r.text
    assert http.post(V + "/auth/resident/login/otp/request", json={}).status_code == 400
    # The same reply for an unknown email, so the form can't be used to find out who lives here.
    assert http.post(V + "/auth/resident/login/otp/request", json={"email": "nobody@test.in"}).json()["data"] == known
