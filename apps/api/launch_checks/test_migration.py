"""Phase 7: scripts/migrate_launch_hardening.py on the in-memory Firestore, with messy old data.

    cd apps/api
    .venv/bin/pytest launch_checks/test_migration.py -v
"""
import base64
import copy
import importlib.util
import os
from pathlib import Path

import pytest

from launch_checks.test_firestore_security import V, World, a, fs, http  # noqa: F401 -- fixtures

START_BACK = 3  # RENT_BILLING_START_MONTH is three months ago


def _script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "migrate_launch_hardening.py"
    spec = importlib.util.spec_from_file_location("migrate_launch_hardening", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def mig(fs, monkeypatch):
    from app.core.config import settings
    from app.firestore_db import ops
    from app.firestore_db.fsutil import this_month

    monkeypatch.setattr(settings, "RENT_BILLING_START_MONTH", ops._shift(this_month(), -START_BACK))
    return _script()


JPEG = b"\xff\xd8\xff" + os.urandom(2000)


class Messy:
    """Data as older versions left it."""

    def __init__(self, fs, a):
        from app.firestore_db import ops, repo
        from app.firestore_db.fsutil import this_month

        self.fs, self.a, self.repo = fs, a, repo
        d = fs.data
        cid, pid = a.co["id"], a.pg["id"]
        start = ops._shift(this_month(), -START_BACK)
        self.start, self.last = start, ops._shift(this_month(), -1)

        def user(uid, *, role="RESIDENT", phone=None, password=None, email=None, **extra):
            doc = repo._user_doc(company_id=cid, role_name=role, full_name="Person " + uid, password=password or "Some-Secret-1",
                                 phone=phone, email=email, property_ids=[pid])
            doc.update(extra)
            d.setdefault("users", {})[uid] = doc
            return doc

        def resident(rid, uid, *, phone, bed=None, status="ACTIVE", **extra):
            doc = {"company_id": cid, "property_id": pid, "property_name": a.pg["name"], "user_id": uid,
                   "full_name": "Resident " + rid, "phone": phone, "status": status, "monthly_rent": 6000.0,
                   "rent_due_day": 5, "bed_id": bed, "check_in_date": f"{start}-01", "created_at": repo.now_iso(),
                   "security_deposit": 0.0, **extra}
            d.setdefault("residents", {})[rid] = doc
            return doc

        beds = [b["id"] for b in a.beds]
        # 1. passwords: two residents and a staff login still on their phone number, one already fine
        user("u-weak1", phone="+91 98765 11111", password="+91 98765 11111", email="weak1@test.in")
        user("u-weak2", phone="9876522222", password="9876522222", email="weak2@test.in")
        user("u-staff", role="STAFF", phone="9876533333", password="9876533333")  # no email
        user("u-fine", phone="9876544444", password="Own-Choice-44", email="fine@test.in")
        user("u-nophone", password="whatever-1")  # missing phone
        d.setdefault("kitchen_staff", {})["k-old"] = {"company_id": cid, "name": "Cook", "username": "cook1",
                                                      "phone": "9876555555", "password_hash": repo.get_password_hash("9876555555"),
                                                      "is_active": True}
        # 2. login index: a duplicate phone, a missing entry, an entry for a removed account
        user("u-dup1", phone="9876566666", email="dup1@test.in")
        user("u-dup2", phone="98765 66666", email="dup2@test.in")
        d.setdefault("login_index", {})["9876511111"] = {"user_id": "u-gone"}
        d["login_index"]["fine@test.in"] = {"user_id": "u-dup1"}  # someone else's, and that account exists
        # residents: deposit held from before the ledger, bed problems, unpaid past rent
        resident("r1", "u-weak1", phone="9876511111", bed=beds[0], security_deposit=5000.0)
        resident("r2", "u-weak2", phone="9876522222", bed=beds[1], security_deposit=7500.5)
        resident("r3", "u-dup1", phone="9876566666", bed=beds[1])  # second person in bed B
        resident("r4", "u-fine", phone="9876544444", bed=None, security_deposit=3000.0, deposit_ledger_started=True)
        resident("r5", "u-nophone", phone="9876577777", bed=beds[2], status="CHECKED_OUT", security_deposit=2000.0)
        resident("r6", None, phone="9876588888", bed=None, monthly_rent=None, check_in_date=None)  # missing fields
        d["beds"][beds[0]]["status"] = "AVAILABLE"  # r1 lives here
        d["beds"][beds[2]]["status"] = "OCCUPIED"  # r5 has left
        d["beds"][beds[3]].pop("status")  # missing field, nobody there
        # r1 paid the start month in full; r2 paid half of it
        for rid, amount in (("r1", 6000.0), ("r2", 3000.0)):
            d.setdefault("payments", {})["p-" + rid] = {
                "company_id": cid, "property_id": pid, "resident_id": rid, "billing_month": start, "amount": amount,
                "status": "SUCCESS", "created_at": repo.now_iso()}
        # 3. ID photos: plain, already sealed, both, unreadable; held sign-up photos old and new
        plain = base64.b64encode(JPEG).decode()
        kyc = d.setdefault("kyc_documents", {})
        kyc["r1_aadhaar_front"] = {"resident_id": "r1", "doc_type": "aadhaar_front", "content_type": "image/jpeg", "data_b64": plain}
        kyc["r1_aadhaar_back"] = {"resident_id": "r1", "doc_type": "aadhaar_back", "content_type": "image/jpeg", "data_b64": plain}
        kyc["r2_pan_card"] = {"resident_id": "r2", "doc_type": "pan_card", "content_type": "image/jpeg",
                              "data_enc": repo.seal_photo(JPEG)}
        kyc["r2_passport"] = {"resident_id": "r2", "doc_type": "passport", "content_type": "image/jpeg",
                              "data_enc": repo.seal_photo(JPEG), "data_b64": plain}
        kyc["r3_passport"] = {"resident_id": "r3", "doc_type": "passport", "content_type": "image/jpeg", "data_b64": "%%not base64%%"}
        held = d.setdefault("pending_registration_photos", {})
        held["old_selfie"] = {"key": "old", "doc_type": "resident_selfie", "content_type": "image/jpeg", "data_b64": plain,
                              "created_at": "2025-01-01T00:00:00+00:00"}
        held["new_selfie"] = {"key": "new", "doc_type": "resident_selfie", "content_type": "image/jpeg", "data_b64": plain,
                              "created_at": repo.now_iso()}
        # 6. codes: one expired, one live, one from before expires_at; sign-ups old and fresh
        d.setdefault("password_otps", {}).update({
            "old@test.in": {"otp_hash": "x", "attempts": 0, "created_at": "2025-01-01T00:00:00+00:00",
                            "expires_at": "2025-01-01T00:15:00+00:00"},
            "live@test.in": {"otp_hash": "x", "attempts": 0, "created_at": repo.now_iso(), "expires_at": "2999-01-01T00:00:00+00:00"},
            "legacy@test.in": {"otp": "123456", "created_at": "2025-01-01T00:00:00+00:00"}})
        d.setdefault("pending_registrations", {}).update({
            "9876500009": {"otp_hash": "x", "attempts": 0, "data": {}, "created_at": "2025-01-01T00:00:00+00:00"},
            "9876500010": {"otp_hash": "x", "attempts": 0, "data": {}, "created_at": repo.now_iso()},
            "9876500011": {"otp_hash": "x", "data": {}}})  # no created_at at all

    def weak_hashes(self):
        return {u: self.fs.data["users"][u]["password_hash"] for u in ("u-weak1", "u-weak2", "u-staff")}


def _ledger(fs, rid):
    return [e for e in fs.data.get("deposit_ledger", {}).values() if e["resident_id"] == rid]


def _rent_bills(fs, rid):
    return sorted(c["billing_month"] for c in fs.data.get("charges", {}).values()
                  if c["resident_id"] == rid and c["invoice_type"] == "RENT")


def _check_end_state(fs, m, repo):
    d = fs.data
    # 1. phone passwords replaced, sessions ended, nothing else touched
    from app.core.security import verify_password
    for uid, phone in (("u-weak1", "+91 98765 11111"), ("u-weak2", "9876522222"), ("u-staff", "9876533333")):
        u = d["users"][uid]
        assert not verify_password(phone, u["password_hash"]) and not verify_password(repo.normalize_phone(phone), u["password_hash"])
        assert u["token_version"] == 1 and u["sessions"] == {}
    assert verify_password("Own-Choice-44", d["users"]["u-fine"]["password_hash"])
    assert d["users"]["u-fine"]["token_version"] == 0
    assert not verify_password("9876555555", d["kitchen_staff"]["k-old"]["password_hash"])
    # 2. index rebuilt; duplicates and someone else's entry left alone
    idx = d["login_index"]
    assert idx["9876511111"] == {"user_id": "u-weak1"}  # was pointing at a removed account
    assert idx["weak2@test.in"] == {"user_id": "u-weak2"}
    assert idx["cook1"] == {"kitchen_staff_id": "k-old"}
    assert "9876566666" not in idx  # the duplicate: no winner chosen
    assert idx["fine@test.in"] == {"user_id": "u-dup1"}
    # 3. photos: every readable one encrypted and still the same photo
    kyc = d["kyc_documents"]
    for key in ("r1_aadhaar_front", "r1_aadhaar_back", "r2_pan_card", "r2_passport"):
        assert "data_b64" not in kyc[key] and repo.open_photo(kyc[key]) == JPEG, key
    assert kyc["r3_passport"]["data_b64"] == "%%not base64%%" and "data_enc" not in kyc["r3_passport"]
    held = d["pending_registration_photos"]
    assert set(held) == {"new_selfie"} and "data_b64" not in held["new_selfie"] and repo.open_photo(held["new_selfie"]) == JPEG
    # 6. codes
    assert set(d["password_otps"]) == {"live@test.in"}
    assert set(d["pending_registrations"]) == {"9876500010"}
    # 4. deposits: one opening entry each, only for current residents without a history
    for rid, amount in (("r1", 5000.0), ("r2", 7500.5)):
        (entry,) = _ledger(fs, rid)
        assert entry["type"] == "DEPOSIT_OPENING" and entry["amount"] == amount and entry["balance_after"] == amount
        assert d["residents"][rid]["security_deposit"] == amount and d["residents"][rid]["deposit_ledger_started"]
    assert not _ledger(fs, "r4") and not _ledger(fs, "r5") and not _ledger(fs, "r6")
    # 7. beds
    beds = [b["id"] for b in m.a.beds]
    assert d["beds"][beds[0]]["status"] == "OCCUPIED"
    assert d["beds"][beds[1]]["status"] == "AVAILABLE"  # two people: reported, not changed
    assert d["beds"][beds[2]]["status"] == "AVAILABLE"
    assert d["beds"][beds[3]]["status"] == "AVAILABLE"
    # 5. rent: every past unpaid month stored once, at the unpaid balance; paid months not billed
    months = [m.start]
    while months[-1] < m.last:
        from app.firestore_db import ops
        months.append(ops._shift(months[-1], 1))
    assert _rent_bills(fs, "r1") == months[1:]
    assert _rent_bills(fs, "r2") == months
    assert d["charges"][f"chg_rent_r2_{m.start}"]["paid_amount"] == 3000.0
    assert _rent_bills(fs, "r3") == months and _rent_bills(fs, "r4") == months
    assert _rent_bills(fs, "r5") == [] and _rent_bills(fs, "r6") == []


def test_dry_run_changes_nothing_and_prints_no_personal_data(mig, fs, a):
    m = Messy(fs, a)
    before, writes = copy.deepcopy(fs.data), fs.writes
    lines = []
    report = mig.run(out=lines.append)
    assert fs.data == before and fs.writes == writes, "a dry run wrote something"
    assert report.get("passwords", "logins whose password is their mobile number: replaced, signed out") == 4  # + kitchen
    assert report.get("passwords", "of those, without an email (owner sets a new password for them)") == 1
    assert report.get("login-index", "identifiers shared by 2 accounts, by phone") == 1
    assert report.get("photos", "unencrypted photos encrypted") == 4
    assert report.get("photos", "unencrypted photos that are not readable (left alone)") == 1
    assert report.get("deposits", "opening deposit entries created") == 2
    assert report.get("beds", "beds held by two or more current residents (left alone, resolve by hand)") == 1
    assert report.paise("rent", "past months' unpaid rent stored as bills") == (4 * START_BACK - 1) * 600000 - 300000  # r1-r4
    text = "\n".join(lines)
    assert a.pg["code"] in text and "Rs " in text
    secrets = ["Person", "Resident", "@test.in", "98765", "u-weak", "r1", a.co["id"], a.pg["id"], a.beds[0]["id"]]
    assert not [s for s in secrets if s in text], text


def test_apply_fixes_messy_data_and_a_second_run_changes_nothing(mig, fs, a):
    from app.firestore_db import repo

    m = Messy(fs, a)
    mig.run(apply=True, project="demo-launch-checks", out=lambda _: None)
    _check_end_state(fs, m, repo)
    after, writes = copy.deepcopy(fs.data), fs.writes
    report = mig.run(apply=True, project="demo-launch-checks", out=lambda _: None)
    assert fs.data == after and fs.writes == writes, "the second run changed something"
    assert report.get("rent", "rent bills already stored and unpaid") == 4 * START_BACK - 1  # arrears still shown


def test_a_run_that_stops_halfway_finishes_on_the_next_run_without_doubling(mig, fs, a, monkeypatch):
    from app.firestore_db import ops, repo

    m = Messy(fs, a)
    real_store, stored = ops._store_rent_bill, []

    def store_then_crash(resident, bill):
        if len(stored) == 2:
            raise RuntimeError("connection lost")
        stored.append(bill["billing_month"])
        real_store(resident, bill)

    monkeypatch.setattr(ops, "_store_rent_bill", store_then_crash)
    with pytest.raises(RuntimeError):
        mig.run(apply=True, project="demo-launch-checks", out=lambda _: None)
    assert len(fs.data["charges"]) == 2
    hashes = m.weak_hashes()
    monkeypatch.setattr(ops, "_store_rent_bill", real_store)
    mig.run(apply=True, project="demo-launch-checks", out=lambda _: None)
    _check_end_state(fs, m, repo)
    assert m.weak_hashes() == hashes, "a password was replaced twice"
    assert all(fs.data["users"][u]["token_version"] == 1 for u in hashes)


def test_a_run_that_stops_while_encrypting_photos_keeps_every_photo(mig, fs, a, monkeypatch):
    from app.firestore_db import repo

    m = Messy(fs, a)
    real_seal, calls = repo.seal_photo, []

    def seal_then_crash(data):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("killed")
        return real_seal(data)

    monkeypatch.setattr(repo, "seal_photo", seal_then_crash)
    with pytest.raises(RuntimeError):
        mig.run(apply=True, project="demo-launch-checks", out=lambda _: None)
    assert all(repo.open_photo(doc) == JPEG for k, doc in fs.data["kyc_documents"].items() if k != "r3_passport")
    monkeypatch.setattr(repo, "seal_photo", real_seal)
    mig.run(apply=True, project="demo-launch-checks", out=lambda _: None)
    _check_end_state(fs, m, repo)


def test_replaced_password_no_longer_signs_in_and_old_sessions_end(mig, fs, a, http):
    from app.firestore_db import repo

    r, headers = a.resident(phone="9876512345", bed=3)
    uid = fs.data["residents"][r["id"]]["user_id"]
    fs.data["users"][uid]["password_hash"] = repo.get_password_hash("9876512345")
    assert http.get(V + "/auth/me", headers=headers).status_code == 200
    mig.run(apply=True, project="demo-launch-checks", only=["passwords"], out=lambda _: None)
    assert http.get(V + "/auth/me", headers=headers).status_code == 401
    assert http.post(V + "/auth/login", json={"identifier": "9876512345", "password": "9876512345"}).status_code == 401


def test_send_links_is_separate_limited_and_not_repeated(mig, fs, a, monkeypatch):
    from app.core.config import settings
    from app.integrations.email import DevMockEmailProvider
    from app.services import password_links as links

    Messy(fs, a)
    monkeypatch.setattr(settings, "APP_URL", "https://app.example.test")
    mig.run(apply=True, project="demo-launch-checks", only=["passwords"], out=lambda _: None)
    assert not DevMockEmailProvider.get_last_email("weak1@test.in"), "emails went out without --send-links"
    dry = mig.run(only=["passwords"], send_links=True, out=lambda _: None)
    assert dry.get("passwords", "set-password emails to send (with --send-links)") == 2
    report = mig.run(apply=True, project="demo-launch-checks", only=["passwords"], send_links=True, max_links=1, out=lambda _: None)
    assert report.get("passwords", "set-password emails sent") == 1
    assert report.get("passwords", "set-password emails left for a later run (hourly limit)") == 1
    report = mig.run(apply=True, project="demo-launch-checks", only=["passwords"], send_links=True, out=lambda _: None)
    assert report.get("passwords", "set-password emails sent") == 1  # only the one still waiting
    mail = DevMockEmailProvider.get_last_email("weak2@test.in") or DevMockEmailProvider.get_last_email("weak1@test.in")
    assert "https://app.example.test/create-password#token=" in mail["body_text"]
    again = mig.run(apply=True, project="demo-launch-checks", only=["passwords"], send_links=True, out=lambda _: None)
    assert again.get("passwords", "set-password emails sent") == 0, "a link was sent twice"
    assert links.LINKS_HOURLY >= 2


def test_send_links_stops_at_the_hourly_limit(mig, fs, a, monkeypatch):
    from app.services import password_links as links

    Messy(fs, a)
    mig.run(apply=True, project="demo-launch-checks", only=["passwords"], out=lambda _: None)
    monkeypatch.setattr(links, "LINKS_HOURLY", 1)
    report = mig.run(apply=True, project="demo-launch-checks", only=["passwords"], send_links=True, out=lambda _: None)
    assert report.get("passwords", "set-password emails sent") == 1
    assert report.get("passwords", "set-password emails left for a later run (hourly limit)") == 1


def test_refuses_without_the_right_project_or_billing_start(mig, fs, a, monkeypatch):
    from app.core.config import settings

    Messy(fs, a)
    before = copy.deepcopy(fs.data)
    for project in (None, "", "originpg", "demo-other"):
        with pytest.raises(SystemExit):
            mig.run(apply=True, project=project, out=lambda _: None)
    with pytest.raises(SystemExit):
        mig.main(["--apply"])
    monkeypatch.setattr(settings, "RENT_BILLING_START_MONTH", "")
    with pytest.raises(SystemExit):
        mig.run(out=lambda _: None)
    mig.run(only=["beds"], out=lambda _: None)  # other steps do not need it
    assert fs.data == before


def test_help_lists_the_options(mig, capsys):
    with pytest.raises(SystemExit):
        mig.main(["--help"])
    text = capsys.readouterr().out
    for option in ("--apply", "--project", "--only", "--send-links", "--max-links", "login-index", "rent"):
        assert option in text
