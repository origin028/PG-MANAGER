"""Deposits, bed assignment, lead conversion, licence keys and reports: the holes found in the 2026-12 audit."""
import csv
import io
import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.csv_safe import csv_safe
from app.core.exceptions import ConflictError
from app.core.security import create_access_token, get_password_hash, verify_password
from app.models.audit_log import AuditLog
from app.models.bed import Bed
from app.models.deposit_ledger import DepositLedgerEntry
from app.models.expense import Expense
from app.models.invoice import Invoice
from app.models.lead import Lead
from app.models.license_activation import LicenseActivation
from app.models.payment import Payment
from app.models.property import Company, Property
from app.models.resident import Resident
from app.models.role import Role
from app.models.room import Room
from app.models.user import RefreshToken, User
from app.services import license_service
from app.services.bed_allocation_service import claim_bed
from app.services.deposit_service import DepositService
from tests.test_multi_pg_alerts_license import keypair
from tests.test_phase3_payment_completion import setup_test_context

API = "/api/v1"


def auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def ctx(client: TestClient):
    tokens, ids = setup_test_context(client.app.state.testing_session)
    return client, tokens, ids, client.app.state.testing_session


def add(factory, *rows):
    with factory() as db:
        db.add_all(rows)
        db.commit()
        return [r.id for r in rows]


def other_company(factory):
    """A second company with an owner, a property, a room and a free bed."""
    with factory() as db:
        co = Company(name="Other Co", code=f"OC{uuid.uuid4().hex[:6]}")
        db.add(co)
        db.flush()
        role = db.scalar(sa.select(Role).where(Role.name == "SUPER_ADMIN"))
        owner = User(company_id=co.id, role_id=role.id, phone="9770000001", email="boss@other.example", full_name="Other Boss",
                     password_hash=get_password_hash("theirs-123"), is_active=True, approval_status="APPROVED")
        prop = Property(company_id=co.id, name="Other PG", code=f"OP{uuid.uuid4().hex[:6]}", address_line1="x", pincode="560009")
        db.add_all([owner, prop])
        db.flush()
        room = Room(property_id=prop.id, room_number="900", floor_number=1)
        db.add(room)
        db.flush()
        bed = Bed(room_id=room.id, bed_number="900-A", status="AVAILABLE")
        db.add(bed)
        db.commit()
        return {"company": co.id, "owner": owner.id, "token": create_access_token(str(owner.id), {"role": "SUPER_ADMIN"}),
                "room": room.id, "bed": bed.id}


def entries(factory, resident_id):
    with factory() as db:
        return [(e.entry_type, Decimal(str(e.amount))) for e in DepositService(db).entries(resident_id)]


# ---- deposits -------------------------------------------------------------------------------------------
def test_legacy_deposit_is_refunded_once_even_after_reactivation(ctx):
    client, tokens, ids, factory = ctx
    owner, url = auth(tokens["admin"]), f"{API}/residents/{ids['res1']}"
    # The deposit exists only on the resident record, and the owner is shown the refund they will actually give.
    assert client.get(f"{url}/deposit", headers=owner).json()["data"]["refund_if_moving_out_today"] == "5000.00"
    first = client.post(f"{url}/checkout", headers=owner, json={})
    assert first.status_code == 200 and first.json()["data"]["deposit_refund_amount"] == 5000.0
    before = entries(factory, ids["res1"])
    assert [t for t, _ in before] == ["DEPOSIT_RECEIVED", "DEPOSIT_FORFEITED", "DEPOSIT_REFUNDED"]

    assert client.patch(url, headers=owner, json={"status": "ACTIVE"}).status_code == 200
    assert client.patch(url, headers=owner, json={"security_deposit": 10000}).status_code == 409
    assert client.patch(url, headers=owner, json={"deposit": 10000}).status_code == 409
    with factory() as db:  # even a stale value already in the database must not count
        db.get(Resident, ids["res1"]).security_deposit = 10000
        db.commit()
    second = client.post(f"{url}/checkout", headers=owner, json={})
    assert second.status_code == 200 and second.json()["data"]["deposit_refund_amount"] == 0.0
    assert entries(factory, ids["res1"]) == before
    with factory() as db:
        log = db.scalars(sa.select(AuditLog).where(AuditLog.action == "RESIDENT_UPDATED")).one()
        assert log.details["old_status"] == "CHECKED_OUT" and log.details["new_status"] == "ACTIVE"


def test_status_patch_cannot_skip_checkout_or_approval(ctx):
    client, tokens, ids, factory = ctx
    owner, url = auth(tokens["admin"]), f"{API}/residents/{ids['res1']}"
    assert client.patch(url, headers=owner, json={"status": "CHECKED_OUT"}).status_code == 400
    assert client.patch(url, headers=owner, json={"status": "NOTICE_PERIOD"}).status_code == 200
    with factory() as db:
        db.get(Resident, ids["res1"]).status = "PENDING_APPROVAL"
        db.commit()
    assert client.patch(url, headers=owner, json={"status": "ACTIVE"}).status_code == 400


@pytest.mark.parametrize("value", [-1, "NaN", "Infinity"])
def test_deposit_must_be_a_real_amount(ctx, value):
    client, tokens, ids, _ = ctx
    r = client.patch(f"{API}/residents/{ids['res1']}", headers=auth(tokens["admin"]), json={"security_deposit": value})
    assert r.status_code in (400, 422)


# ---- exit dues ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("status,paid", [("PENDING", 0), ("PARTIALLY_PAID", 500), ("OVERDUE", 0), ("OVERDUE", 500)])
def test_every_unpaid_bill_counts_at_checkout(ctx, status, paid):
    client, tokens, ids, factory = ctx
    add(factory, Invoice(property_id=ids["p1"], resident_id=ids["res1"], invoice_number="DUE-1", billing_month="2026-10", invoice_type="RENT",
                         amount=Decimal(8000), paid_amount=Decimal(paid), due_date=date(2026, 10, 5), status=status))
    url = f"{API}/residents/{ids['res1']}/checkout"
    assert client.post(url, headers=auth(tokens["admin"]), json={}).status_code == 409
    data = client.post(url, headers=auth(tokens["admin"]), json={"force_checkout": True}).json()["data"]
    assert data["outstanding_dues"] == 8000 - paid
    assert data["deposit_refund_amount"] == 0 and data["net_payable_by_resident"] == 3000 - paid


# ---- bed assignment -------------------------------------------------------------------------------------
def assign(client, factory, tokens, ids, how, bed_id, room_id=None):
    """Tries to put somebody of p1 in the bed by one of the four routes."""
    owner, body = auth(tokens["admin"]), {"bed_id": str(bed_id)}
    if room_id:
        body["room_id"] = str(room_id)
    if how == "transfer":
        return client.patch(f"{API}/residents/{ids['res1']}", headers=owner, json=body)
    if how == "onboard":
        return client.post(f"{API}/residents", headers=owner, json={
            **body, "full_name": "New Person", "phone": "9845066677", "property_id": str(ids["p1"])})
    if how == "lead":
        lead, = add(factory, Lead(property_id=ids["p1"], name="Lead Person", phone="9845066688"))
        return client.post(f"{API}/leads/{lead}/convert", headers=owner, json=body)
    with factory() as db:
        res = db.get(Resident, ids["res2"])
        res.property_id, res.status = ids["p1"], "PENDING_APPROVAL"
        db.commit()
    return client.post(f"{API}/residents/{ids['res2']}/approve", headers=owner, json=body)


ROUTES = ["onboard", "approve", "transfer", "lead"]


@pytest.mark.parametrize("how", ROUTES)
def test_free_bed_can_be_assigned(ctx, how):
    client, tokens, ids, factory = ctx
    r = assign(client, factory, tokens, ids, how, ids["bed2"])
    assert r.status_code in (200, 201), r.text
    with factory() as db:
        assert db.get(Bed, ids["bed2"]).status == "OCCUPIED"
        assert db.scalar(sa.select(sa.func.count(Resident.id)).where(Resident.bed_id == ids["bed2"])) == 1
        assert db.get(Bed, ids["bed1"]).status == ("AVAILABLE" if how == "transfer" else "OCCUPIED")


STATES = ["deleted", "inactive", "archived_room", "maintenance", "held", "wrong_room", "other_property", "other_company", "missing"]
# Every state through one route; the states that mattered in the audit through all of them.
CASES = [("onboard", s) for s in STATES] + [(h, s) for h in ROUTES[1:] for s in ("deleted", "other_property", "other_company", "held")]


@pytest.mark.parametrize("how,state", CASES)
def test_unusable_beds_are_refused_everywhere(ctx, how, state):
    client, tokens, ids, factory = ctx
    bed_id, room_id = ids["bed2"], None
    if state == "deleted":
        assert client.delete(f"{API}/beds/{bed_id}", headers=auth(tokens["admin"])).status_code == 200
    elif state == "other_company":
        bed_id = other_company(factory)["bed"]
    elif state == "missing":
        bed_id = uuid.uuid4()
    elif state in ("other_property", "wrong_room"):
        prop = ids["p2"] if state == "other_property" else ids["p1"]
        room, = add(factory, Room(property_id=prop, room_number="201", floor_number=2))
        if state == "wrong_room":
            room_id = room
        else:
            bed_id, = add(factory, Bed(room_id=room, bed_number="201-A", status="AVAILABLE"))
    else:
        with factory() as db:
            bed = db.get(Bed, bed_id)
            if state == "inactive":
                bed.is_active = False
            elif state == "archived_room":
                db.get(Room, bed.room_id).is_active = False
            elif state == "maintenance":
                bed.status = "MAINTENANCE"
            elif state == "held":  # someone on notice still lives there although the bed was marked free
                role = db.scalar(sa.select(Role).where(Role.name == "RESIDENT"))
                u = User(company_id=db.get(Property, ids["p1"]).company_id, role_id=role.id, phone="9770000099", full_name="On Notice", password_hash="x")
                db.add(u)
                db.flush()
                db.add(Resident(user_id=u.id, property_id=ids["p1"], bed_id=bed_id, status="NOTICE_PERIOD", check_in_date=date(2026, 1, 1)))
            db.commit()
    with factory() as db:
        bed = db.get(Bed, bed_id)
        before = (bed.status if bed else None, db.scalar(sa.select(sa.func.count(Resident.id))))

    r = assign(client, factory, tokens, ids, how, bed_id, room_id)
    assert r.status_code in (400, 404, 409), (r.status_code, r.text)
    with factory() as db:
        bed = db.get(Bed, bed_id)
        assert (bed.status if bed else None, db.scalar(sa.select(sa.func.count(Resident.id)))) == before
        assert db.get(Bed, ids["bed1"]).status == "OCCUPIED" and db.get(Resident, ids["res1"]).bed_id == ids["bed1"]


def test_lead_conversion_refuses_a_room_from_another_company(ctx):
    client, tokens, ids, factory = ctx
    lead, = add(factory, Lead(property_id=ids["p1"], name="Lead Person", phone="9845066688"))
    r = client.post(f"{API}/leads/{lead}/convert", headers=auth(tokens["admin"]), json={"room_id": str(other_company(factory)["room"])})
    assert r.status_code == 400


def test_moved_out_resident_cannot_take_a_bed(ctx):
    client, tokens, ids, _ = ctx
    owner, url = auth(tokens["admin"]), f"{API}/residents/{ids['res1']}"
    assert client.post(f"{url}/checkout", headers=owner, json={}).status_code == 200
    assert client.patch(url, headers=owner, json={"bed_id": str(ids["bed2"])}).status_code == 400


# ---- lead conversion and accounts ------------------------------------------------------------------------
@pytest.mark.parametrize("victim", ["other_owner_phone", "other_owner_email", "own_owner", "own_manager", "existing_resident"])
def test_converting_a_lead_never_takes_over_an_account(ctx, victim):
    client, tokens, ids, factory = ctx
    theirs = other_company(factory)
    phone, email = {
        "other_owner_phone": ("9770000001", None), "other_owner_email": ("9845066688", "Boss@Other.example"),
        "own_owner": ("9880000001", None), "own_manager": ("9880000003", None), "existing_resident": ("9880000005", None),
    }[victim]
    with factory() as db:
        count = db.scalar(sa.select(sa.func.count(Resident.id)))
    lead, = add(factory, Lead(property_id=ids["p1"], name="Not Them", phone=phone, email=email))
    r = client.post(f"{API}/leads/{lead}/convert", headers=auth(tokens["pm1"]), json={})
    assert r.status_code == 409, r.text
    with factory() as db:
        assert db.scalar(sa.select(sa.func.count(Resident.id))) == count
        assert db.get(Lead, lead).status == "NEW"
        assert verify_password("theirs-123", db.get(User, theirs["owner"]).password_hash)


def test_converting_a_lead_may_use_the_persons_own_unused_login(ctx):
    client, tokens, ids, factory = ctx
    with factory() as db:
        role = db.scalar(sa.select(Role).where(Role.name == "RESIDENT"))
        u = User(company_id=db.get(Property, ids["p1"]).company_id, role_id=role.id, phone="9845066688", full_name="Real One",
                 password_hash=get_password_hash("mine-123"), is_active=True, approval_status="APPROVED")
        db.add(u)
        db.commit()
        uid = u.id
    lead, = add(factory, Lead(property_id=ids["p1"], name="Real One", phone="98450 66688"))
    r = client.post(f"{API}/leads/{lead}/convert", headers=auth(tokens["pm1"]), json={})
    assert r.status_code == 200 and r.json()["data"]["user_id"] == str(uid)
    with factory() as db:
        assert verify_password("mine-123", db.get(User, uid).password_hash)


def test_a_record_already_linked_to_an_owner_cannot_be_used_against_them(ctx):
    client, tokens, ids, factory = ctx
    theirs = other_company(factory)
    bad, = add(factory, Resident(user_id=theirs["owner"], property_id=ids["p1"], status="ACTIVE", check_in_date=date(2026, 1, 1)))
    h, url = auth(tokens["pm1"]), f"{API}/residents/{bad}"
    assert client.post(f"{url}/set-password", headers=h, json={"password": "Hijack2026"}).status_code == 409
    assert client.post(f"{url}/send-invite", headers=h).status_code == 409
    assert client.patch(url, headers=h, json={"email": "thief@example.com"}).status_code == 409
    assert client.post(f"{url}/checkout", headers=h, json={}).status_code == 200  # clearing it up is allowed
    with factory() as db:
        boss = db.get(User, theirs["owner"])
        assert boss.is_active and boss.email == "boss@other.example" and verify_password("theirs-123", boss.password_hash)


def test_setting_a_residents_password_signs_them_out(ctx):
    client, tokens, ids, factory = ctx
    login = client.post(f"{API}/auth/login", json={"identifier": "9880000005", "password": "pass123", "client_type": "resident_mobile"})
    old = login.json()["data"]["refresh_token"]
    other = RefreshToken(user_id=ids["res_user2"], token_hash="h", client_type="resident_mobile", expires_at=datetime.now(timezone.utc) + timedelta(days=1))
    other_id, = add(factory, other)
    assert client.post(f"{API}/residents/{ids['res1']}/set-password", headers=auth(tokens["pm1"]), json={"password": "Fresh2026"}).status_code == 200
    assert client.post(f"{API}/auth/refresh", json={"refresh_token": old}).status_code == 401
    with factory() as db:
        assert db.get(RefreshToken, other_id).is_revoked is False


# ---- licence keys ---------------------------------------------------------------------------------------
@pytest.fixture
def lic(ctx, monkeypatch):
    client, tokens, ids, factory = ctx
    priv, pub = keypair()
    monkeypatch.setattr(settings, "LICENSE_PUBLIC_KEY", pub)
    monkeypatch.setattr(settings, "LICENSE_ENFORCED", True)

    def key(beds, **extra):
        return license_service.sign({"v": 1, "lid": str(uuid.uuid4()), "beds": beds, "exp": None, "to": "x", **extra}, priv)

    def activate(token, k):
        return client.post(f"{API}/settings/license/activate", headers=auth(token), json={"key": k})

    return key, activate


def test_bound_key_works_only_for_its_company(ctx, lic):
    client, tokens, ids, factory = ctx
    key, activate = lic
    theirs = other_company(factory)
    mine = client.get(f"{API}/settings/license", headers=auth(tokens["admin"])).json()["data"]["company_id"]
    k = key(50, cid=mine, iat=1000)
    assert activate(theirs["token"], k).status_code == 409
    assert activate(tokens["admin"], k).status_code == 200
    assert activate(tokens["admin"], k + "=").status_code in (200, 400)  # same key, re-encoded: never a second activation
    with factory() as db:
        assert db.scalar(sa.select(sa.func.count(LicenseActivation.id))) == 1


def test_unbound_key_belongs_to_the_first_company(ctx, lic):
    client, tokens, ids, factory = ctx
    key, activate = lic
    theirs = other_company(factory)
    k = key(50)
    assert activate(tokens["admin"], k).status_code == 200
    assert activate(tokens["admin"], k).status_code == 200  # entering the current key again is harmless
    assert activate(theirs["token"], k).status_code == 409


def test_older_keys_cannot_be_replayed(ctx, lic):
    client, tokens, ids, factory = ctx
    key, activate = lic
    mine = client.get(f"{API}/settings/license", headers=auth(tokens["admin"])).json()["data"]["company_id"]
    big, unused_old, unused_legacy, small = key(900), key(800, cid=mine, iat=1000), key(700), key(10, cid=mine, iat=2000)
    assert activate(tokens["admin"], big).status_code == 200
    assert activate(tokens["admin"], small).status_code == 200
    for old in (big, unused_old, unused_legacy):
        assert activate(tokens["admin"], old).status_code == 409
    renewed = activate(tokens["admin"], key(20, cid=mine, iat=3000))
    assert renewed.status_code == 200 and renewed.json()["data"]["bed_limit_in_force"] == 20


def test_company_already_on_a_key_keeps_it(ctx, lic):
    """Activated before keys were tracked: no activation row exists."""
    client, tokens, ids, factory = ctx
    key, activate = lic
    k = key(50)
    with factory() as db:
        co = db.get(Company, db.get(Property, ids["p1"]).company_id)
        co.license_key, co.license_max_beds = k, 50
        db.commit()
    assert client.get(f"{API}/reports/homes", headers=auth(tokens["admin"])).status_code == 200
    assert activate(tokens["admin"], k).status_code == 200


def test_key_tool_issues_bound_keys(monkeypatch, capsys):
    import sys

    from scripts import license_keys

    priv, pub = keypair()
    cid = uuid.uuid4()
    monkeypatch.setenv("LICENSE_PRIVATE_KEY", priv)
    monkeypatch.setattr(sys, "argv", ["license_keys.py", "issue", "--beds", "5", "--company-id", str(cid)])
    license_keys.main()
    parsed = license_service.parse(capsys.readouterr().out.strip(), pub)
    assert parsed.company_id == cid and parsed.issued_at
    monkeypatch.setattr(sys, "argv", ["license_keys.py", "issue", "--beds", "5"])
    with pytest.raises(SystemExit):
        license_keys.main()


# ---- reports --------------------------------------------------------------------------------------------
def test_finance_report_is_limited_to_assigned_homes(ctx):
    client, tokens, ids, factory = ctx
    today = datetime.now(timezone.utc)
    with factory() as db:
        company = db.get(Property, ids["p1"]).company_id
    for prop, res, amount in ((ids["p1"], ids["res1"], 100), (ids["p2"], ids["res2"], 7000)):
        inv, = add(factory, Invoice(property_id=prop, resident_id=res, invoice_number=f"F-{amount}", billing_month=today.strftime("%Y-%m"),
                                    invoice_type="RENT", amount=amount, paid_amount=amount, due_date=today.date(), status="PAID"))
        add(factory, Payment(property_id=prop, resident_id=res, invoice_id=inv, payment_number=f"F-{amount}", amount=amount,
                             payment_mode="CASH", status="SUCCESS", paid_at=today))
    for prop, amount in ((ids["p1"], 10), (ids["p2"], 500), (None, 3000)):
        add(factory, Expense(company_id=company, property_id=prop, category="OTHER", title="x", amount=amount, method="CASH", date=today.date()))

    def current(who, q=""):
        r = client.get(f"{API}/reports/finance{q}", headers=auth(tokens[who]))
        assert r.status_code == 200, r.text
        return r.json()["data"]["current"]

    for seen in (current("pm1"), current("pm1", f"?property_id={ids['p1']}")):
        assert (seen["collected"], seen["spent"], seen["billed"], seen["residents"]) == (100, 10, 100, 1)
    everything = current("admin")
    assert (everything["collected"], everything["spent"]) == (7100, 3510)
    assert client.get(f"{API}/reports/finance?property_id={ids['p2']}", headers=auth(tokens["pm1"])).status_code == 403


def test_csv_safe():
    for bad in ("=1+1", "+1", "-1", "@SUM(1,1)", "\t=1", "\r=1"):
        assert csv_safe(bad) == "'" + bad
    for fine in ("Asha Nair", "", "A=1", None, -5, -5.5, Decimal("-5.00")):
        assert csv_safe(fine) is fine


def test_exports_do_not_contain_formulas(ctx):
    client, tokens, ids, factory = ctx
    evil = '=HYPERLINK("http://x","y")'
    with factory() as db:
        db.get(User, ids["res_user1"]).full_name = evil
        db.get(Property, ids["p1"]).name = "@Home"
        inv = Invoice(property_id=ids["p1"], resident_id=ids["res1"], invoice_number="C-1", billing_month="2026-10", invoice_type="RENT",
                      amount=500, paid_amount=500, due_date=date(2026, 10, 5), status="PAID")
        db.add(inv)
        db.flush()
        db.add(Payment(property_id=ids["p1"], resident_id=ids["res1"], invoice_id=inv.id, payment_number="C-1", amount=500, payment_mode="UPI",
                       status="SUCCESS", paid_at=datetime(2026, 10, 5, tzinfo=timezone.utc)))
        db.commit()
    pay = client.get(f"{API}/reports/payments/export", headers=auth(tokens["admin"]))
    row = list(csv.reader(io.StringIO(pay.text)))[1]
    assert row[1:4] == ["'@Home", "'" + evil, "500.00"]
    occ = client.get(f"{API}/reports/occupancy/export?property_id={ids['p1']}", headers=auth(tokens["admin"]))
    row = list(csv.reader(io.StringIO(occ.text)))[1]
    assert row[0] == "'@Home" and row[4] == "'" + evil


# ---- who sees whom --------------------------------------------------------------------------------------
def test_residents_do_not_see_who_else_lives_there(ctx):
    client, tokens, ids, factory = ctx
    with factory() as db:
        other = db.get(Resident, ids["res2"])
        other.property_id, other.bed_id = ids["p1"], ids["bed2"]
        db.get(Bed, ids["bed2"]).status = "OCCUPIED"
        room = db.get(Bed, ids["bed2"]).room_id
        db.commit()

    def look(who):
        h = auth(tokens[who])
        beds = {b["id"]: b for b in client.get(f"{API}/rooms/{room}", headers=h).json()["data"]["beds"]}
        one = client.get(f"{API}/beds/{ids['bed2']}", headers=h).json()["data"]
        return beds[str(ids["bed1"])], beds[str(ids["bed2"])], one

    mine, theirs, bed = look("res1")
    assert mine["resident_name"] == "Test User 5"  # their own
    assert theirs["resident_name"] is None and theirs["resident_id"] is None and theirs["status"] == "OCCUPIED"
    assert bed["current_resident_name"] is None and bed["current_resident_id"] is None and bed["status"] == "OCCUPIED"
    for who in ("admin", "pm1", "staff"):
        _, theirs, bed = look(who)
        assert theirs["resident_name"] == bed["current_resident_name"] == "Test User 6"
    for path in (f"/rooms/floor-wise?property_id={ids['p1']}", f"/beds/rooms/{room}/beds"):
        assert "Test User 6" not in client.get(f"{API}{path}", headers=auth(tokens["res1"])).text


# ---- real row locks (Postgres) ----------------------------------------------------------------------------
@pytest.fixture
def pg():
    engine = sa.create_engine(settings.DATABASE_URL)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        co = Company(name="Lock Co", code=f"LK{uuid.uuid4().hex[:8]}")
        role = db.scalar(sa.select(Role).where(Role.name == "RESIDENT")) or Role(name="RESIDENT", display_name="Resident")
        db.add_all([co, role])
        db.flush()
        prop = Property(company_id=co.id, name="Lock PG", code=f"LP{uuid.uuid4().hex[:8]}", address_line1="x", pincode="1")
        user = User(company_id=co.id, role_id=role.id, phone=uuid.uuid4().hex[:12], full_name="L", password_hash="x")
        db.add_all([prop, user])
        db.flush()
        room = Room(property_id=prop.id, room_number="1", floor_number=1)
        res = Resident(user_id=user.id, property_id=prop.id, security_deposit=10000, status="ACTIVE", check_in_date=date(2026, 1, 1))
        db.add_all([room, res])
        db.flush()
        bed = Bed(room_id=room.id, property_id=prop.id, bed_number="1-A", status="AVAILABLE")
        db.add(bed)
        db.commit()
        made = {"company": co.id, "property": prop.id, "resident": res.id, "bed": bed.id, "room": room.id, "user": user.id}
    yield factory, made
    with factory() as db:
        db.execute(sa.delete(DepositLedgerEntry).where(DepositLedgerEntry.resident_id == made["resident"]))
        db.execute(sa.delete(Resident).where(Resident.id == made["resident"]))
        db.execute(sa.delete(Bed).where(Bed.id == made["bed"]))
        db.execute(sa.delete(Room).where(Room.id == made["room"]))
        db.execute(sa.delete(User).where(User.id == made["user"]))
        db.execute(sa.delete(Property).where(Property.id == made["property"]))
        db.execute(sa.delete(Company).where(Company.id == made["company"]))
        db.commit()
    engine.dispose()


def overlap(first, second):
    """Runs `second` in a thread while `first`'s transaction is still open, then commits `first`."""
    factory, work, then = first
    result = {}

    def run():
        try:
            result["value"] = second()
        except Exception as exc:
            result["error"] = exc

    with factory() as db:
        work(db)
        t = threading.Thread(target=run)
        t.start()
        t.join(1.0)
        assert t.is_alive(), "the second request must wait for the first"
        then(db)
        db.commit()
    t.join(10)
    assert not t.is_alive()
    return result


def test_two_overlapping_settlements_refund_once(pg):
    factory, made = pg

    def settle(db):
        return DepositService(db).settle_exit(db.get(Resident, made["resident"]), made["company"], 0, 0, None)

    def second():
        with factory() as db:
            s = settle(db)
            db.commit()
            return s

    out = overlap((factory, settle, lambda db: db.flush()), second)
    assert out["value"].refund == 0, out
    assert [t for t, _ in entries(factory, made["resident"])] == ["DEPOSIT_RECEIVED", "DEPOSIT_FORFEITED", "DEPOSIT_REFUNDED"]


def test_two_overlapping_claims_give_the_bed_once(pg):
    factory, made = pg

    def second():
        with factory() as db:
            claim_bed(db, made["bed"], made["property"])

    out = overlap((factory, lambda db: claim_bed(db, made["bed"], made["property"]), lambda db: db.flush()), second)
    assert isinstance(out.get("error"), ConflictError)


def test_migration_gives_a_shared_key_to_its_first_company(migrated_test_database):
    from alembic import command

    priv, pub = keypair()
    key = license_service.sign({"v": 1, "lid": "L1", "beds": 9, "exp": None, "to": "x"}, priv)
    engine = sa.create_engine(settings.DATABASE_URL)
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    command.downgrade(migrated_test_database, "bd96230cdab9")
    try:
        with engine.begin() as conn:
            for cid, k, day in ((a, key, 2), (b, key, 1), (c, "garbage", 1)):
                conn.execute(sa.text(
                    "INSERT INTO companies (id, name, code, is_active, subscription_plan, subscription_status, license_key, license_activated_at)"
                    " VALUES (:i, 'M', :c, true, 'STANDARD', 'ACTIVE', :k, :t)"
                ), {"i": cid, "c": cid.hex, "k": k, "t": datetime(2026, 1, day, tzinfo=timezone.utc)})
        command.upgrade(migrated_test_database, "head")
        with engine.begin() as conn:
            rows = conn.execute(sa.text("SELECT company_id, key_hash, license_id FROM license_activations")).all()
            assert rows == [(b, license_service.parse(key, pub).key_hash, "L1")]
            # Deleting the company must not free its key for somebody else.
            conn.execute(sa.text("DELETE FROM companies WHERE id = :i"), {"i": b})
            assert conn.execute(sa.text("SELECT company_id FROM license_activations")).all() == [(None,)]
    finally:
        command.upgrade(migrated_test_database, "head")
        with engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM license_activations"))
            conn.execute(sa.text("DELETE FROM companies WHERE id IN (:a, :b, :c)"), {"a": a, "b": b, "c": c})
        engine.dispose()
