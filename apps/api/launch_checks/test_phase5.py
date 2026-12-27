"""Phase 5 launch checks (work at 1,000 residents), on the same in-memory Firestore as test_firestore_security.py.

The fake bills reads the way Firestore does (one per document, at least one per query, one per 1,000 index
entries for a count), so the read budgets below are what the live project would be charged.

    cd apps/api
    .venv/bin/pytest launch_checks/test_phase5.py -v -s
"""
import re
import uuid

import pytest
from google.api_core import exceptions as gexc

from launch_checks.test_firestore_security import MONTH, V, World, a, fs, http  # noqa: F401 -- fixtures


def _shift(month, by):
    y, m = map(int, month.split("-"))
    m += by
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def _data(r, code=200):
    assert r.status_code == code, r.text
    return r.json()["data"]


def _ok(http, h, path):
    return _data(http.get(V + path, headers=h))


def _no_mismatch(a):
    from app.firestore_db.summaries import rebuild_summaries

    report = rebuild_summaries(a.co["id"], apply=False)
    bad = {d["property_id"]: d["mismatches"] for d in report["details"] if d["mismatched_fields"]}
    assert not bad, f"summary documents disagree with the records: {bad}"
    return report


def _open(bills):
    return sorted((b["id"], b["status"], round(b["amount"] - b["paid_amount"], 2)) for b in bills if b["status"] != "PAID")


def _same_as_slow(a, months=6):
    """Every owner total read from the summaries equals the one worked out from the records."""
    from app.firestore_db import ops, repo, screens

    fast, slow = repo.homes_overview(a.co["id"]), repo.homes_overview_slow(a.co["id"])
    assert fast == slow, "Home differs from the records"
    prop = repo.get_property(a.pg["id"])
    assert _open(ops.property_invoices(prop)) == _open(ops.property_invoices_slow(a.pg["id"])), "Who owes differs"
    for pid in (None, a.pg["id"]):
        assert ops.finance_report(a.co["id"], pid, MONTH, months) == ops.finance_report_slow(a.co["id"], pid, MONTH, months), "Finance differs"
    return fast, screens


def _financial_slow(http, a, monkeypatch):
    from app.firestore_db import screens

    with monkeypatch.context() as m:  # (never monkeypatch.undo(): that would also undo the fake database)
        m.setattr(screens, "financial", lambda *_: None)
        return _ok(http, a.owner, "/reports/financial")


# ------------------------------------------------------------------ 5.3 summaries stay right through every change
def test_summaries_follow_every_change_and_match_the_records(http, a, fs, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "RENT_BILLING_START_MONTH", "")
    assert _ok(http, a.owner, "/reports/homes")["totals"]["residents"] == 0  # builds the (empty) summaries
    # a resident who joined three months ago and never paid: earlier months become stored bills
    old, me_old = a.resident(phone="9876500011", bed=0, rent=7000, name="Old Timer")
    from app.firestore_db import repo

    repo.update_resident(old["id"], {"check_in_date": f"{_shift(MONTH, -3)}-10"})
    new = _data(http.post(V + "/residents/onboard", headers=a.owner, json={
        "full_name": "Neha Rao", "phone": "9876500012", "email": "neha@test.in", "property_id": a.pg["id"], "room_id": a.room["id"],
        "bed_id": a.beds[1]["id"], "monthly_rent": 8000, "security_deposit": 0}), 201)
    _data(http.post(f"{V}/residents/{new['id']}/deposit", headers=a.owner, json={"amount": "16000.00", "note": "joining"}))
    _data(http.post(V + "/payments/collect", headers=a.owner, json={
        "resident_id": new["id"], "invoice_id": f"{new['id']}:{MONTH}", "property_id": a.pg["id"], "collect_amount": "3000.50",
        "payment_mode": "CASH"}), 201)
    bills = {b["billing_month"]: b for b in _ok(http, a.owner, f"/invoices?property_id={a.pg['id']}") if b["resident_id"] == old["id"]}
    assert sorted(bills) == [_shift(MONTH, i) for i in (-3, -2, -1, 0)]
    carried = bills[_shift(MONTH, -2)]
    _data(http.post(V + "/payments/collect", headers=a.owner, json={
        "resident_id": old["id"], "invoice_id": carried["id"], "property_id": a.pg["id"], "collect_amount": "7000",
        "payment_mode": "UPI", "transaction_reference": "UTR0000001"}), 201)
    # the old timer pays this month's rent by UPI and the owner confirms it
    p = _data(http.post(V + "/payments/upi/initiate", headers=me_old, json={"invoice_id": f"{old['id']}:{MONTH}"}), 201)
    http.post(V + "/payments/upi/response", headers=me_old, json={"payment_id": p["payment_id"], "status": "SUCCESS"})
    assert _ok(http, a.owner, "/reports/homes")["totals"]["upi_to_confirm"] == 1
    _data(http.post(f"{V}/payments/upi/{p['payment_id']}/admin-settle", headers=a.owner, json={"bank_reference": "UTR0000002"}))
    extra = _data(http.post(V + "/invoices", headers=a.owner, json={
        "property_id": a.pg["id"], "resident_id": new["id"], "invoice_type": "ELECTRICITY", "amount": 450.25,
        "due_date": f"{MONTH}-20", "billing_month": MONTH}), 201)
    assert extra["status"] != "PAID"
    _data(http.post(V + "/expenses", headers=a.owner, json={"property_id": a.pg["id"], "title": "Veg", "amount": 1234.56,
                                                           "category": "groceries", "method": "cash", "date": f"{MONTH}-03"}), 201)
    e2 = _data(http.post(V + "/expenses", headers=a.owner, json={"property_id": a.pg["id"], "title": "Wifi", "amount": 999,
                                                                "category": "internet", "method": "upi", "date": f"{_shift(MONTH, -1)}-03"}), 201)
    _data(http.patch(f"{V}/expenses/{e2['id']}", headers=a.owner, json={"amount": 1099.99, "date": f"{MONTH}-04"}))
    third, me3 = a.resident(phone="9876500013", bed=2, rent=9000, name="Third One")
    http.post(V + "/resident/exit-request", headers=me3, json={})
    _data(http.post(f"{V}/residents/{third['id']}/kyc/verify", headers=a.owner, json={}))
    _data(http.patch(f"{V}/residents/{new['id']}", headers=a.owner, json={"bed_id": a.beds[3]["id"], "room_id": a.room["id"],
                                                                         "monthly_rent": 8500}))
    _data(http.post(f"{V}/residents/{new['id']}/checkout", headers=a.owner, json={"damage_charges": 500, "damage_reason": "Broken chair", "force_checkout": True}))
    _no_mismatch(a)
    home, _ = _same_as_slow(a)
    t = home["totals"]
    assert (t["residents"], t["on_notice"], t["occupied_beds"], t["free_beds"]) == (2, 1, 2, 2)
    assert t["collected_this_month"] == 3000.50 + 7000 + 7000
    fin = _ok(http, a.owner, "/reports/financial")
    assert fin == _financial_slow(http, a, monkeypatch)
    assert fin["gross_collections"] == 17000.50 and fin["total_expenses"] == 2334.55


def test_homes_without_summaries_still_show_the_right_totals_and_get_them(http, a, fs):
    """Data from before the summaries (or a deploy before the migration): the first look builds them."""
    res, _ = a.resident()
    from app.firestore_db import repo

    fs.data.setdefault("payments", {})["old1"] = {
        "company_id": a.co["id"], "property_id": a.pg["id"], "resident_id": res["id"], "amount": 5000.0, "status": "SUCCESS",
        "method": "CASH", "billing_month": MONTH, "paid_at": f"{MONTH}-02T06:00:00+00:00", "created_at": f"{MONTH}-02T06:00:00+00:00"}
    fs.data.pop("summaries", None)
    assert not fs.data.get("summaries")
    t = _ok(http, a.owner, "/reports/homes")["totals"]
    assert (t["residents"], t["collected_this_month"], t["rent_due"]) == (1, 5000, 3000)
    assert fs.data["summaries"][f"home_{a.pg['id']}"]["built_at"]
    assert repo.homes_overview(a.co["id"]) == repo.homes_overview_slow(a.co["id"])


# ------------------------------------------------------------------ 5.3 the rebuild command
def test_rebuild_is_a_dry_run_by_default_and_reports_mismatches(http, a, fs, capsys):
    from app.firestore_db.summaries import rebuild_summaries
    from app.tasks import firestore_summaries

    a.resident()
    dry = rebuild_summaries(a.co["id"])
    assert dry["homes_without_summaries"] == 1 and dry["applied"] == 0 and not fs.data.get("summaries", {}).get(f"home_{a.pg['id']}", {}).get("built_at")
    assert firestore_summaries.main(["rebuild", "--company", a.co["id"]]) == 1  # mismatches found, nothing changed
    assert firestore_summaries.main(["rebuild", "--company", a.co["id"], "--apply"]) == 0
    assert firestore_summaries.main(["rebuild", "--company", a.co["id"]]) == 0
    out = capsys.readouterr().out
    assert "Asha" not in out and "9876500001" not in out, "the report must not show names or phone numbers"
    fs.data["summaries"][f"home_{a.pg['id']}"]["life_collected"] = 123  # damaged by hand
    report = rebuild_summaries(a.co["id"])
    assert report["mismatched_fields"] == 1 and report["details"][0]["mismatches"] == {f"home_{a.pg['id']}": ["life_collected"]}
    assert rebuild_summaries(a.co["id"], apply=True)["applied"] == 1
    assert rebuild_summaries(a.co["id"])["mismatched_fields"] == 0


def test_rebuild_gives_up_rather_than_store_figures_that_changed_while_it_read(http, a, fs, monkeypatch):
    from app.firestore_db import summaries

    a.resident()
    real = summaries.compute

    def busy(prop):  # someone records a change on this home each time the rebuild reads it
        out = real(prop)
        fs.data.setdefault("summaries", {}).setdefault(f"home_{prop['id']}", {})["gen"] = \
            fs.data["summaries"][f"home_{prop['id']}"].get("gen", 0) + 1
        return out

    with monkeypatch.context() as m:
        m.setattr(summaries, "compute", busy)
        assert summaries.rebuild_summaries(a.co["id"], apply=True)["applied"] == 0
    from app.firestore_db import repo

    assert repo.homes_overview(a.co["id"])["totals"]["residents"] == 1  # and screens still answer


# ------------------------------------------------------------------ 5.1 + 5.4 1,000 residents, 12 months of payments
def _big_business(a, fs):
    """1,000 residents in one home, each paying rent every month for a year, some late, some short, with
    bills, deposits, expenses and UPI payments waiting. Written straight into the database, like data
    from before the summaries."""
    co, pg = a.co["id"], a.pg["id"]
    months = [_shift(MONTH, -i) for i in range(11, -1, -1)]
    fs.data.setdefault("rooms", {})
    for k in range(500):
        fs.data["rooms"][f"room{k:03d}"] = {"property_id": pg, "room_number": str(100 + k), "is_active": True}
    rids = []
    for i in range(1000):
        rid = str(uuid.UUID(int=i + 1))
        rids.append(rid)
        fs.data["beds"][f"bed{i:04d}"] = {"property_id": pg, "room_id": f"room{i // 2:03d}", "room_number": str(100 + i // 2),
                                          "bed_number": "AB"[i % 2], "status": "OCCUPIED", "is_active": True}
        fs.data.setdefault("residents", {})[rid] = {
            "company_id": co, "property_id": pg, "property_name": a.pg["name"], "full_name": f"Resident {i:04d}",
            "phone": f"98{i:08d}", "status": "NOTICE_PERIOD" if i % 50 == 0 else "ACTIVE", "monthly_rent": 8000.0,
            "rent_due_day": 5, "user_id": f"u{i}", "check_in_date": f"{months[0]}-01", "room_id": f"room{i // 2:03d}",
            "room_number": str(100 + i // 2), "bed_id": f"bed{i:04d}", "bed_number": "AB"[i % 2], "kyc_status": "VERIFIED",
            "portal_enabled": True, "created_at": f"{months[0]}-01T05:00:00+00:00"}
        for j, m in enumerate(months):
            if i % 40 == 7 and j in (8, 9):  # 25 people skipped two months: those become stored bills
                continue
            amount = 5000.0 if (m == MONTH and i % 10 == 3) else 8000.0  # some paid only part of this month
            day = "03" if m == MONTH else "06"
            fs.data.setdefault("payments", {})[f"pay-{i:04d}-{j:02d}"] = {
                "company_id": co, "property_id": pg, "resident_id": rid, "resident_name": f"Resident {i:04d}", "amount": amount,
                "method": "UPI" if i % 3 else "CASH", "status": "SUCCESS", "billing_month": m,
                "paid_at": f"{m}-{day}T06:00:00+00:00", "created_at": f"{m}-{day}T06:00:00+00:00"}
        if i % 100 == 9:
            fs.data.setdefault("payments", {})[f"wait-{i:04d}"] = {
                "company_id": co, "property_id": pg, "resident_id": rid, "resident_name": f"Resident {i:04d}", "amount": 3000.0,
                "method": "UPI", "status": "PENDING_VERIFICATION", "billing_month": MONTH, "alerted": True,
                "created_at": f"{MONTH}-04T06:00:00+00:00"}
        if i % 25 == 0:
            fs.data.setdefault("deposit_ledger", {})[f"dep{i:04d}"] = {
                "resident_id": rid, "company_id": co, "property_id": pg, "type": "DEPOSIT_RECEIVED", "amount": 16000.0,
                "created_at": f"{months[0]}-01T06:00:00+00:00"}
    fs.data.setdefault("charges", {})
    for i in range(0, 1000, 20):
        fs.data["charges"][f"chg_e{i:04d}"] = {
            "company_id": co, "property_id": pg, "resident_id": rids[i], "resident_name": f"Resident {i:04d}", "room_number": "1",
            "invoice_number": f"BILL-{i}", "invoice_type": "ELECTRICITY", "amount": 750.5, "paid_amount": 250.0 if i % 40 else 750.5,
            "due_date": f"{MONTH}-15", "billing_month": MONTH, "notes": None, "created_at": f"{MONTH}-01T00:00:00+00:00"}
    fs.data.setdefault("expenses", {})
    for j, m in enumerate(months):
        for c, cat in enumerate(("GROCERIES", "SALARY", "UTILITIES")):
            fs.data["expenses"][f"-exp{j:02d}{c}"] = {"company_id": co, "property_id": pg, "category": cat, "title": cat,
                                                     "amount_paise": 1_234_567 + j + c, "date": f"{m}-10", "created_at": f"{m}-10T00:00:00"}
    for k in range(30):
        fs.data.setdefault("complaints", {})[f"-cmp{k:03d}"] = {
            "company_id": co, "property_id": pg, "resident_id": rids[k], "status": "OPEN" if k % 2 else "RESOLVED",
            "title": "Fan", "created_at": f"{MONTH}-0{1 + k % 9}T00:00:00+00:00"}
    return rids


def test_owner_and_resident_screens_stay_cheap_and_exact_at_1000_residents(http, a, fs, monkeypatch, capsys):
    from app.core.config import settings
    from app.core.security import create_access_token

    monkeypatch.setattr(settings, "RENT_BILLING_START_MONTH", "")
    rids = _big_business(a, fs)
    me_id = rids[9]  # pays every month, has a UPI payment waiting
    fs.data["users"]["u9"] = {"company_id": a.co["id"], "role_name": "RESIDENT", "full_name": "R9", "is_active": True}
    me = {"Authorization": f"Bearer {create_access_token('u9')}"}
    owner_screens = [("/reports/homes", 50), (f"/invoices?property_id={a.pg['id']}", 150), ("/reports/finance", 100),
                     (f"/reports/finance?property_id={a.pg['id']}&months=12", 100), ("/reports/financial", 100),
                     (f"/residents?property_id={a.pg['id']}&status=ACTIVE&page=1&page_size=50", 150),
                     (f"/payments/history?property_id={a.pg['id']}&paged=true&page_size=50", 150)]
    resident_screens = ["/resident/dashboard", "/resident/invoices", "/resident/payments", "/resident/portal",
                        "/resident/complaints", "/resident/profile", "/resident/deposit"]
    first = {}
    for path, _ in owner_screens:  # the first look of the month builds the summaries and stores last month's unpaid rent
        fs.reads = 0
        assert http.get(V + path, headers=a.owner).status_code == 200, path
        first[path] = fs.reads
    out, over = [], []
    for who, h, path, budget in [("owner", a.owner, p, b) for p, b in owner_screens] + [("resident", me, p, 15) for p in resident_screens]:
        fs.reads = 0
        r = http.get(V + path, headers=h)
        assert r.status_code == 200, (path, r.text)
        out.append(f"{who:9}{re.sub('property_id=[^&]*', 'property_id=…', path):70} {fs.reads:>5} reads (budget {budget})"
                   + (f", first look {first[path]}" if path in first else ""))
        if fs.reads >= budget:
            over.append(path)
    with capsys.disabled():
        print("\n" + "\n".join(out))
    assert not over, f"over the read budget: {over}"

    # 5.1: nothing dropped, every figure equal to the slow computation from all the records
    _no_mismatch(a)
    home, _ = _same_as_slow(a, months=12)
    t = home["totals"]
    assert t["residents"] == 1000 and t["on_notice"] == 20 and t["occupied_beds"] == 1000 and t["upi_to_confirm"] == 10
    assert t["collected_this_month"] == 900 * 8000 + 100 * 5000
    assert t["rent_due"] == 100 * 3000 + 25 * 2 * 8000 + 25 * 500.5 + 25 * 0
    assert t["open_complaints"] == 15
    fin = _ok(http, a.owner, "/reports/financial")
    assert fin == _financial_slow(http, a, monkeypatch)
    paid = sum(p["amount"] for p in fs.data["payments"].values() if p["status"] == "SUCCESS")
    assert fin["payment_count"] == 1000 * 12 - 50 and fin["gross_collections"] == paid
    invoices = _ok(http, a.owner, f"/invoices?property_id={a.pg['id']}")
    owed = [b for b in invoices if b["status"] != "PAID"]
    assert len([b for b in owed if b["invoice_type"] == "RENT" and b["billing_month"] != MONTH]) == 50, "a skipped month went missing"


# ------------------------------------------------------------------ 5.2 paging
def test_resident_list_pages_newest_first_and_searches_the_whole_home(http, a, fs):
    from app.firestore_db import repo

    for i in range(120):
        rid = str(uuid.UUID(int=10_000 + i))
        fs.data.setdefault("residents", {})[rid] = {
            "company_id": a.co["id"], "property_id": a.pg["id"], "full_name": f"Person {i:03d}", "phone": f"97{i:08d}",
            "status": "ACTIVE", "monthly_rent": 8000, "created_at": f"2026-01-01T00:00:{i // 2:02d}.{i % 2}+00:00"}
    base = f"/residents?property_id={a.pg['id']}&status=ACTIVE&page_size=50"
    seen, after, totals = [], None, set()
    while True:
        page = _ok(http, a.owner, base + (f"&after={after}" if after else "&page=1"))
        seen += [r["full_name"] for r in page["items"]]
        totals.add(page["total"])
        after = page["next_cursor"]
        if not after:
            break
    assert totals == {120} and len(seen) == 120 and len(set(seen)) == 120
    assert seen[0] == "Person 119" and seen[-1] == "Person 000", "newest first"
    hit = _ok(http, a.owner, base + "&page=1&q=person 007")
    assert [r["full_name"] for r in hit["items"]] == ["Person 007"] and hit["total"] == 1, "search must cover every resident"
    assert _ok(http, a.owner, base + "&page=1&q=9700000042")["items"][0]["full_name"] == "Person 042"
    assert len(_ok(http, a.owner, f"/residents?property_id={a.pg['id']}&status=ACTIVE")["items"]) == 120  # older apps: everyone
    assert repo.list_residents(a.pg["id"], "ACTIVE")  # still there for other callers


def test_payment_history_complaints_leads_and_approvals_page_with_true_totals(http, a, fs):
    pg = a.pg["id"]
    res, _ = a.resident()
    for i in range(7):
        _data(http.post(V + "/invoices", headers=a.owner, json={
            "property_id": pg, "resident_id": res["id"], "invoice_type": "ELECTRICITY", "amount": 100 + i,
            "due_date": f"{MONTH}-20", "billing_month": MONTH, "idempotency_key": f"k{i}"}), 201)
    for b in [b for b in _ok(http, a.owner, f"/invoices?property_id={pg}") if b["invoice_type"] == "ELECTRICITY"]:
        _data(http.post(V + "/payments/collect", headers=a.owner, json={
            "resident_id": res["id"], "invoice_id": b["id"], "property_id": pg, "collect_amount": str(b["amount"]), "payment_mode": "CASH"}), 201)

    def walk(path, size):
        items, after, total = [], None, None
        while True:
            d = _ok(http, a.owner, f"{path}&paged=true&page_size={size}" + (f"&after={after}" if after else ""))
            items += d["items"]
            total, after = d["total"], d["next_cursor"]
            if not after:
                return items, total

    hist, total = walk(f"/payments/history?property_id={pg}", 3)
    assert total == 7 and len({p["id"] for p in hist}) == 7
    assert [p["created_at"] for p in hist] == sorted((p["created_at"] for p in hist), reverse=True)
    assert len(_ok(http, a.owner, f"/payments/history?property_id={pg}")) == 7  # older apps: a plain list
    for i in range(5):
        _data(http.post(V + "/leads", headers=a.owner, json={"property_id": pg, "name": f"Lead {i}", "phone": f"98765{i:05d}", "source": "WALK_IN"}), 201)
    leads = _ok(http, a.owner, "/leads?limit=2&paged=true")
    assert leads["total"] == 5 and len(leads["items"]) == 2 and leads["next_cursor"]
    rest = _ok(http, a.owner, f"/leads?limit=10&paged=true&after={leads['next_cursor']}")
    assert len(rest["items"]) == 3 and not rest["next_cursor"]
    for k in range(4):
        fs.data.setdefault("complaints", {})[f"-{k:017d}-c"] = {"company_id": a.co["id"], "property_id": pg, "status": "OPEN",
                                                                "title": "x", "created_at": f"2026-01-0{k + 1}"}
    c = _ok(http, a.owner, "/complaints?page_size=3&paged=true")
    assert c["total"] == 4 and len(c["items"]) == 3 and c["next_cursor"]
    assert len(_ok(http, a.owner, f"/complaints?page_size=3&paged=true&after={c['next_cursor']}")["items"]) == 1
    for i in range(3):
        fs.data.setdefault("residents", {})[str(uuid.UUID(int=500 + i))] = {
            "company_id": a.co["id"], "property_id": pg, "full_name": f"Signup {i}", "phone": f"96{i:08d}", "status": "PENDING_APPROVAL",
            "created_at": f"2026-02-0{i + 1}T00:00:00+00:00", "city": "Pune"}
    fs.data.pop("summaries", None)  # sign-ups written straight to the database: rebuilt on the next look
    p1 = _ok(http, a.owner, f"/residents/pending-approvals?property_id={pg}&paged=true&page_size=2")
    assert p1["total"] == 3 and [x["full_name"] for x in p1["items"]] == ["Signup 2", "Signup 1"] and p1["items"][0]["city"] == "Pune"
    p2 = _ok(http, a.owner, f"/residents/pending-approvals?property_id={pg}&paged=true&page_size=2&after={p1['next_cursor']}")
    assert [x["full_name"] for x in p2["items"]] == ["Signup 0"] and not p2["next_cursor"]
    assert len(_ok(http, a.owner, f"/residents/pending-approvals?property_id={pg}")) == 3  # older apps: a plain list


# ------------------------------------------------------------------ 5.5 over quota or down: a clear 503
@pytest.mark.parametrize("error", [gexc.ResourceExhausted("Quota exceeded."), gexc.ServiceUnavailable("unavailable"),
                                   gexc.DeadlineExceeded("deadline"), gexc.RetryError("gave up", cause=None)])
@pytest.mark.parametrize("path", ["/reports/homes", "/notifications/unread-count", "/resident/dashboard", "/audit-logs"])
def test_firestore_over_quota_or_down_is_a_503_with_a_retry_message(http, a, fs, monkeypatch, error, path):
    from launch_checks import test_firestore_security as fake

    res, me = a.resident()
    who = me if path.startswith("/resident") else a.owner
    assert http.get(V + path, headers=who).status_code == 200

    def down(*_a, **_k):
        raise error

    for cls, name in ((fake.Query, "stream"), (fake.Ref, "get"), (fake.Agg, "get")):
        monkeypatch.setattr(cls, name, down)
    r = http.get(V + path, headers=who)
    assert r.status_code == 503, (path, r.status_code, r.text)
    assert r.headers.get("Retry-After") == "60"
    body = r.json()
    assert body["success"] is False and body["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert "try again" in body["error"]["message"].lower()


def test_a_count_that_hits_the_quota_is_not_shown_as_zero(http, a, fs, monkeypatch):
    from launch_checks import test_firestore_security as fake

    def over(*_a, **_k):
        raise gexc.ResourceExhausted("Quota exceeded.")

    monkeypatch.setattr(fake.Agg, "get", over)  # only the count fails: no falling back to "0 unread"
    r = http.get(V + "/notifications/unread-count", headers=a.owner)
    assert r.status_code == 503, r.text


def test_writes_are_refused_cleanly_when_firestore_is_over_quota(http, a, fs, monkeypatch):
    from launch_checks import test_firestore_security as fake

    res, _ = a.resident()

    def over(*_a, **_k):
        raise gexc.ResourceExhausted("Quota exceeded.")

    monkeypatch.setattr(fake.FakeFirestore, "run_transaction", over)
    from app.firestore_db import client, fsutil  # noqa: F401
    import sys

    for mod in [m for name, m in list(sys.modules.items()) if name.startswith("app.") and m is not None]:
        if getattr(mod, "run_transaction", None) is not None and getattr(mod.run_transaction, "__self__", None) is fs:
            monkeypatch.setattr(mod, "run_transaction", over)
    r = http.post(V + "/payments/collect", headers=a.owner, json={
        "resident_id": res["id"], "invoice_id": f"{res['id']}:{MONTH}", "property_id": a.pg["id"], "collect_amount": "100",
        "payment_mode": "CASH"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "DATABASE_UNAVAILABLE", r.text
    assert not [p for p in fs.data.get("payments", {}).values() if p.get("resident_id") == res["id"]]
