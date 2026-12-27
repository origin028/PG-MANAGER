"""Phase 3 launch checks (money), on the same in-memory Firestore as test_firestore_security.py.
The fake runs transactions one at a time, so the races themselves are tested on the emulator in
tests/test_firestore_money_races.py; here each rule is checked one request after another.

    cd apps/api
    .venv/bin/pytest launch_checks -v
"""
import pytest

from launch_checks.test_firestore_security import MONTH, V, World, a, b, fs, http  # noqa: F401 -- fixtures


def _shift(month, by):
    y, m = map(int, month.split("-"))
    m += by
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def _rent(http, a, res):
    return f"{res['id']}:{MONTH}"


def _collect(http, a, res, bill_id, amount, **more):
    return http.post(V + "/payments/collect", headers=a.owner, json={
        "resident_id": res["id"], "invoice_id": bill_id, "property_id": a.pg["id"], "collect_amount": amount, **more})


def _initiate(http, me, bill_id):
    r = http.post(V + "/payments/upi/initiate", headers=me, json={"invoice_id": bill_id})
    assert r.status_code == 201, r.text
    return r.json()["data"]


def _settle(http, a, pid, utr):
    return http.post(f"{V}/payments/upi/{pid}/admin-settle", headers=a.owner, json={"bank_reference": utr})


def _owner_bills(http, a, res):
    rows = http.get(f"{V}/invoices?property_id={a.pg['id']}", headers=a.owner).json()["data"]
    return {b["billing_month"]: b for b in rows if b["resident_id"] == res["id"] and b["status"] != "PAID" and b["invoice_type"] == "RENT"}


@pytest.fixture
def since(monkeypatch):
    from app.core.config import settings

    def set_start(month):
        monkeypatch.setattr(settings, "RENT_BILLING_START_MONTH", month)
    set_start("")
    return set_start


# ------------------------------------------------------------------ 3.3 arrears
def test_every_unpaid_month_since_check_in_is_owed_everywhere(http, a, fs, since):
    res, me = a.resident()
    fs.data["residents"][res["id"]]["check_in_date"] = f"{_shift(MONTH, -3)}-10"
    months = [_shift(MONTH, i) for i in (-3, -2, -1, 0)]
    # The joining month is charged in full, like every other month.
    assert sorted(_owner_bills(http, a, res)) == months
    assert {b["amount"] - b["paid_amount"] for b in _owner_bills(http, a, res).values()} == {8000}
    mine = [b for b in http.get(V + "/resident/invoices", headers=me).json()["data"] if b["invoice_type"] == "RENT"]
    assert sorted(b["billing_month"] for b in mine) == months
    assert http.get(V + "/resident/dashboard", headers=me).json()["data"]["rent_summary"]["outstanding_dues"] == 32000
    home = http.get(V + "/reports/homes", headers=a.owner).json()["data"]["totals"]
    assert home["rent_due"] == 32000
    # Paying an old month clears it, and only it.
    old = _owner_bills(http, a, res)[months[1]]
    assert _collect(http, a, res, old["id"], 8000).status_code == 201
    assert sorted(_owner_bills(http, a, res)) == [months[0], months[2], months[3]]
    # Checkout counts the same months.
    out = http.post(f"{V}/residents/{res['id']}/checkout", headers=a.owner, json={"force_checkout": True}).json()["data"]
    assert out["outstanding_dues"] == 24000


def test_months_before_the_billing_start_are_never_demanded(http, a, fs, since):
    since(_shift(MONTH, -1))
    res, me = a.resident()
    fs.data["residents"][res["id"]]["check_in_date"] = f"{_shift(MONTH, -12)}-01"
    assert sorted(_owner_bills(http, a, res)) == [_shift(MONTH, -1), MONTH]
    assert http.get(V + "/resident/dashboard", headers=me).json()["data"]["rent_summary"]["outstanding_dues"] == 16000


def test_storing_arrears_twice_makes_one_bill_per_month(http, a, fs, since):
    res, _ = a.resident()
    fs.data["residents"][res["id"]]["check_in_date"] = f"{_shift(MONTH, -2)}-01"
    for _ in range(3):
        _owner_bills(http, a, res)
        fs.data["residents"][res["id"]].pop("rent_carried", None)  # as if the marker had never been written
    stored = [c for c in fs.data["charges"].values() if c["resident_id"] == res["id"] and c["invoice_type"] == "RENT"]
    assert sorted(c["billing_month"] for c in stored) == [_shift(MONTH, -2), _shift(MONTH, -1)]
    assert set(fs.data["charges"]) >= {f"chg_rent_{res['id']}_{_shift(MONTH, -2)}", f"chg_rent_{res['id']}_{_shift(MONTH, -1)}"}


def test_arrears_keep_the_rent_of_their_month(http, a, fs, since):
    res, _ = a.resident()
    fs.data["residents"][res["id"]]["check_in_date"] = f"{_shift(MONTH, -1)}-01"
    assert http.patch(f"{V}/residents/{res['id']}", headers=a.owner, json={"monthly_rent": 9500}).status_code == 200
    bills = _owner_bills(http, a, res)
    # A rent change applies from next month: the month it is made in keeps the rent it was billed at.
    assert (bills[_shift(MONTH, -1)]["amount"], bills[MONTH]["amount"]) == (8000, 8000)
    from app.firestore_db import ops

    assert ops.rent_for(fs.data["residents"][res["id"]], _shift(MONTH, 1)) == 9500


def test_migration_can_list_arrears_without_writing(a, since):
    from app.firestore_db import ops

    r = {"id": "r1", "status": "ACTIVE", "monthly_rent": 5000, "check_in_date": "2026-01-15", "rent_due_day": 5}
    paid = [{"resident_id": "r1", "billing_month": "2026-02", "amount": 5000, "status": "SUCCESS"},
            {"resident_id": "r1", "billing_month": "2026-03", "amount": 2000, "status": "SUCCESS"}]
    stored = [{"resident_id": "r1", "billing_month": "2026-04", "invoice_type": "RENT"}]
    got = ops.unpaid_rent_months(r, paid, stored, through="2026-05")
    assert [(b["billing_month"], b["amount"] - b["paid_amount"]) for b in got] == [("2026-01", 5000), ("2026-03", 3000), ("2026-05", 5000)]
    assert [b["billing_month"] for b in ops.unpaid_rent_months(r, paid, stored, through="2026-05", start="2026-03")] == ["2026-03", "2026-05"]
    assert ops.unpaid_rent_months({**r, "status": "CHECKED_OUT"}, [], [], through="2026-05") == []


# ------------------------------------------------------------------ 3.1, 3.2, 3.4, 3.5, 3.6
def test_rent_link_ignores_other_bills_and_asks_for_the_balance(http, a):
    res, me = a.resident()
    bill = http.post(V + "/invoices", headers=a.owner, json={
        "property_id": a.pg["id"], "resident_id": res["id"], "invoice_type": "ELECTRICITY", "amount": 700, "due_date": f"{MONTH}-28"}).json()["data"]
    assert _collect(http, a, res, bill["id"], 700).status_code == 201
    first = _initiate(http, me, _rent(http, a, res))
    assert first["amount"] == 8000
    assert _collect(http, a, res, _rent(http, a, res), 3000).status_code == 201
    again = _initiate(http, me, _rent(http, a, res))  # the waiting payment follows what is still due
    assert (again["payment_id"], again["amount"]) == (first["payment_id"], 5000)


def test_cash_then_upi_or_manual_never_overpays(http, a):
    res, me = a.resident()
    p = _initiate(http, me, _rent(http, a, res))
    assert _collect(http, a, res, _rent(http, a, res), 8000).status_code == 201
    r = _settle(http, a, p["payment_id"], "UTR-CASH-0001")
    assert r.status_code == 409 and "already recorded" in r.text, r.text
    assert http.post(V + "/payments/manual", headers=a.owner, json={"resident_id": res["id"], "amount": 1}).status_code == 400
    assert _collect(http, a, res, _rent(http, a, res), 1).status_code == 400


def test_a_confirmed_payment_never_changes_again(http, a):
    res, me = a.resident()
    p = _initiate(http, me, _rent(http, a, res))
    assert _settle(http, a, p["payment_id"], "UTR-A-0001").status_code == 200
    assert _settle(http, a, p["payment_id"], "UTR-A-0001").status_code == 200  # the same request again is harmless
    assert http.post(f"{V}/payments/upi/{p['payment_id']}/reconcile", headers=a.owner,
                     json={"action": "REJECT", "notes": "x"}).status_code == 400
    got = a.repo.get_payment(p["payment_id"])
    assert (got["status"], got["bank_reference"]) == ("SUCCESS", "UTR-A-0001")


def test_one_utr_settles_one_payment_however_it_is_typed(http, a, fs):
    r1, m1 = a.resident()
    r2, m2 = a.resident(phone="9876500002", bed=1)
    r3, _ = a.resident(phone="9876500003", bed=2)
    p1, p2 = _initiate(http, m1, _rent(http, a, r1)), _initiate(http, m2, _rent(http, a, r2))
    assert _settle(http, a, p1["payment_id"], " utr 4471 ").status_code == 200
    assert a.repo.get_payment(p1["payment_id"])["bank_reference"] == "UTR4471"
    assert _settle(http, a, p2["payment_id"], "UTR4471").status_code == 409
    assert _collect(http, a, r3, _rent(http, a, r3), 100, payment_mode="BANK_TRANSFER", transaction_reference="Utr4471").status_code == 409
    claims = [c for c in fs.data["bank_references"].values() if c["bank_reference"] == "UTR4471"]
    assert [c["payment_id"] for c in claims] == [p1["payment_id"]]


def test_a_utr_confirmed_before_the_claim_documents_still_counts(http, a, fs):
    r1, m1 = a.resident()
    r2, m2 = a.resident(phone="9876500002", bed=1)
    p1, p2 = _initiate(http, m1, _rent(http, a, r1)), _initiate(http, m2, _rent(http, a, r2))
    fs.data["payments"][p1["payment_id"]].update(status="SUCCESS", bank_reference="OLD-7700")  # settled by an older version
    assert _settle(http, a, p2["payment_id"], "old-7700").status_code == 409


# ------------------------------------------------------------------ 3.7 deposits
def test_deposit_from_add_resident_counts_once(http, a):
    r = http.post(V + "/residents/onboard", headers=a.owner, json={
        "full_name": "Neha", "phone": "9876544441", "email": "neha@test.in", "property_id": a.pg["id"], "room_id": a.room["id"],
        "bed_id": a.beds[0]["id"], "monthly_rent": 8000, "security_deposit": 6000})
    rid = r.json()["data"]["id"]
    assert http.get(f"{V}/residents/{rid}/deposit", headers=a.owner).json()["data"]["deposit_held"] == 0
    http.post(f"{V}/residents/{rid}/deposit", headers=a.owner, json={"amount": "6000.00", "note": "Deposit received at joining"})
    dep = http.get(f"{V}/residents/{rid}/deposit", headers=a.owner).json()["data"]
    assert dep["deposit_held"] == 6000 and [e["amount"] for e in dep["entries"]] == [6000]


def test_refund_share_follows_the_setting_everywhere(http, a, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "DEPOSIT_REFUND_PERCENT", 70)
    res, me = a.resident()
    http.post(f"{V}/residents/{res['id']}/deposit", headers=a.owner, json={"amount": 10000})
    assert http.get(V + "/settings/company", headers=a.owner).json()["data"]["deposit_refund_percent"] == 70
    owner = http.get(f"{V}/residents/{res['id']}/deposit", headers=a.owner).json()["data"]
    assert (owner["refund_if_moving_out_today"], owner["retained_by_policy"], owner["refund_percent"]) == (7000, 3000, 70)
    mine = http.get(V + "/resident/deposit", headers=me).json()["data"]
    assert (mine["refund_on_exit"], mine["refund_percent"]) == (7000, 70)
    _collect(http, a, res, _rent(http, a, res), 8000)
    out = http.post(f"{V}/residents/{res['id']}/checkout", headers=a.owner, json={"damage_charges": 1000, "damage_reason": "Broken chair"}).json()["data"]
    assert (out["deposit_refund_amount"], out["net_payable_by_resident"]) == (6000, 0)


# ------------------------------------------------------------------ 3.8 checkout
def test_checkout_keeps_a_settlement_and_the_balance_stays_owed(http, a):
    res, _ = a.resident()
    http.post(f"{V}/residents/{res['id']}/deposit", headers=a.owner, json={"amount": 6000})
    _collect(http, a, res, _rent(http, a, res), 5000)
    r = http.post(f"{V}/residents/{res['id']}/checkout", headers=a.owner, json={"damage_charges": 500, "damage_reason": "Broken chair", "force_checkout": True})
    assert r.status_code == 200, r.text
    # 50% of 6000 is refundable; 3000 still due + 500 damage take all of it and leave 500 owed.
    assert (r.json()["data"]["deposit_refund_amount"], r.json()["data"]["net_payable_by_resident"]) == (0, 500)
    s = http.get(f"{V}/residents/{res['id']}/deposit", headers=a.owner).json()["data"]["settlement"]
    assert {k: s[k] for k in ("deposit_held", "unpaid_dues", "damage_charges", "kept_by_policy", "deducted_from_deposit", "refund", "balance_owed")} == {
        "deposit_held": 6000, "unpaid_dues": 3000, "damage_charges": 500, "kept_by_policy": 3000, "deducted_from_deposit": 3000,
        "refund": 0, "balance_owed": 500}
    owed = [b for b in http.get(f"{V}/invoices?property_id={a.pg['id']}", headers=a.owner).json()["data"]
            if b["resident_id"] == res["id"] and b["status"] != "PAID"]
    assert [(b["invoice_type"], b["amount"]) for b in owed] == [("MOVE_OUT_BALANCE", 500)]
    assert http.get(V + "/reports/homes", headers=a.owner).json()["data"]["totals"]["rent_due"] == 500
    gone = a.repo.get_resident(res["id"])
    assert (gone["bed_id"], gone["room_id"]) == (None, None)


def test_update_resident_can_clear_the_bed(a):
    res, _ = a.resident()
    out = a.repo.update_resident(res["id"], {"bed_id": None, "room_id": None, "full_name": None})
    assert (out["bed_id"], out["room_id"], out["full_name"]) == (None, None, "Asha")


# ------------------------------------------------------------------ 3.9, 3.10 beds and phones
def test_approving_twice_or_an_active_resident_changes_nothing(http, a, fs):
    res, _ = a.resident()
    before = (dict(fs.data["residents"][res["id"]]), {k: dict(v) for k, v in fs.data["beds"].items()}, len(fs.data["users"]))
    r = http.post(f"{V}/residents/{res['id']}/approve", headers=a.owner, json={"bed_id": a.beds[1]["id"], "monthly_rent": 1})
    assert r.status_code in (400, 409)
    assert (fs.data["residents"][res["id"]], fs.data["beds"], len(fs.data["users"])) == before


def test_moving_into_a_taken_bed_is_refused(http, a):
    r1, _ = a.resident()
    r2, _ = a.resident(phone="9876500002", bed=1)
    assert http.patch(f"{V}/residents/{r2['id']}", headers=a.owner, json={"bed_id": a.beds[0]["id"]}).status_code == 400
    assert a.repo.get_resident(r2["id"])["bed_id"] == a.beds[1]["id"]


def test_lead_conversion_into_a_taken_bed_is_refused(http, a):
    a.resident()
    lead = http.post(V + "/leads", headers=a.owner, json={"property_id": a.pg["id"], "name": "Ravi", "phone": "9876511112",
                                                          "source": "WALK_IN"})
    assert lead.status_code in (200, 201), lead.text
    r = http.post(f"{V}/leads/{lead.json()['data']['id']}/convert", headers=a.owner, json={"bed_id": a.beds[0]["id"], "monthly_rent": 8000})
    assert r.status_code == 400


def test_same_phone_twice_is_a_conflict(http, a):
    body = {"full_name": "Test Person", "phone": "9876533331", "property_id": a.pg["id"], "monthly_rent": 8000}
    assert http.post(V + "/residents/onboard", headers=a.owner, json=body).status_code == 201
    assert http.post(V + "/residents/onboard", headers=a.owner, json=body).status_code == 409


# ------------------------------------------------------------------ 3.11 UPI payee
def test_the_payee_comes_only_from_the_server(http, a, monkeypatch):
    from app.core.config import settings

    res, me = a.resident()
    for k in ("UPI_MERCHANT_VPA", "UPI_PAYEE_VPA", "UPI_MERCHANT_NAME", "UPI_PAYEE_NAME"):
        monkeypatch.setattr(settings, k, "")
    assert http.get(V + "/payments/upi/config", headers=me).status_code == 503
    assert http.post(V + "/payments/upi/initiate", headers=me, json={"invoice_id": _rent(http, a, res)}).status_code == 503
    monkeypatch.setattr(settings, "UPI_PAYEE_VPA", "rent@okaxis")
    monkeypatch.setattr(settings, "UPI_PAYEE_NAME", "Rent Account")
    p = _initiate(http, me, _rent(http, a, res))
    assert (p["payee_vpa"], p["payee_name"]) == ("rent@okaxis", "Rent Account")
    assert p["upi_uri"].startswith("upi://pay?pa=rent%40okaxis&pn=Rent%20Account&am=8000.00")


def test_no_upi_id_is_built_into_the_code():
    from pathlib import Path

    from app.core.config import Settings

    assert Settings.model_fields["UPI_PAYEE_VPA"].default == "" and not Settings.model_fields["UPI_MERCHANT_VPA"].default
    upi_ts = Path(__file__).resolve().parents[2] / "mobile/src/lib/upi.ts"
    if upi_ts.exists():
        assert "@" not in "".join(line for line in upi_ts.read_text().splitlines() if "payeeVpa" in line or "EXPO_PUBLIC_UPI" in line)
        assert "EXPO_PUBLIC_UPI" not in upi_ts.read_text()


# ------------------------------------------------------------------ 3.12 time zone
def test_the_billing_month_is_the_pgs(http, a, monkeypatch):
    from datetime import datetime, timezone

    from app.firestore_db import fsutil

    class JustAfterMidnightInIndia(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 1, 31, 19, 0, tzinfo=timezone.utc).astimezone(tz)  # 00:30 on 1 February in India

    monkeypatch.setattr(fsutil, "datetime", JustAfterMidnightInIndia)
    assert (fsutil.this_month(), fsutil.today_iso()) == ("2027-02", "2027-02-01")
