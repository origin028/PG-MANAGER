"""Sessions end when they should: credential changes, logout, approval gate (audit findings 5, 7, 48)."""
import uuid
from datetime import date

import pytest
import sqlalchemy as sa

from app.core.security import create_access_token, decode_token, get_password_hash
from app.main import app
from app.models.device_token import DeviceToken
from app.models.property import Company, Property
from app.models.resident import Resident
from app.models.role import Role
from app.models.user import RefreshToken, User
from app.services.auth_service import revoke_all_sessions

API = "/api/v1"
PW = "OldPass#123"
NEW_PW = "Marigold-Kettle-58"


def make_user(db, role="SUPER_ADMIN", phone="9876500001", email="owner@example.com", approval="APPROVED", password=PW):
    company = db.scalar(sa.select(Company)) or Company(name="C", code="C1", email="c@example.com", phone="9000000000")
    role_row = db.scalar(sa.select(Role).where(Role.name == role)) or Role(
        name=role, display_name=role.title(), is_system_role=True, permissions=[]
    )
    db.add_all([company, role_row])
    db.flush()
    user = User(
        company_id=company.id, role_id=role_row.id, phone=phone, email=email, full_name="Test User",
        password_hash=get_password_hash(password), is_active=True, is_verified=True, approval_status=approval,
    )
    db.add(user)
    db.commit()
    return user


@pytest.fixture
def db(client):
    with app.state.testing_session() as session:
        yield session


def login(client, identifier="owner@example.com", password=PW, client_type="admin_web"):
    return client.post(f"{API}/auth/login", json={"identifier": identifier, "password": password, "client_type": client_type})


def tokens(resp):
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def auth(t):
    return {"Authorization": f"Bearer {t['access_token']}"}


def refresh(client, t, client_type="admin_web"):
    return client.post(f"{API}/auth/refresh", json={"refresh_token": t["refresh_token"], "client_type": client_type})


def me(client, t):
    return client.get(f"{API}/auth/me", headers=auth(t)).status_code


# ---- 5: credential changes --------------------------------------------------
def test_change_password_signs_out_other_devices_but_not_this_one(client, db):
    make_user(db)
    stolen, mine = tokens(login(client)), tokens(login(client))
    r = client.post(f"{API}/auth/change-password", headers=auth(mine), json={"current_password": PW, "new_password": NEW_PW})
    assert r.status_code == 200, r.text

    assert me(client, stolen) == 401  # the access token dies at once, not when it expires
    assert me(client, mine) == 200
    assert refresh(client, mine).status_code == 200
    assert refresh(client, stolen).status_code == 401
    assert me(client, mine) == 200  # a signed-out device that tries again does not sign this one out


def test_password_link_kills_access_and_refresh_tokens(client, db):
    from app.services.staff_password_service import send
    from tests.test_password_links import token_in

    user = make_user(db)
    old = tokens(login(client))
    send(db, user)
    r = client.post(f"{API}/auth/password-link/set", json={"token": token_in("owner@example.com"), "new_password": NEW_PW})
    assert r.status_code == 200, r.text
    assert me(client, old) == 401
    assert refresh(client, old).status_code == 401
    assert me(client, tokens(r)) == 200
    assert login(client, password=NEW_PW).status_code == 200


def test_revoke_all_sessions_does_not_commit(client, db):
    user = make_user(db)
    t = tokens(login(client))
    revoke_all_sessions(db, user.id)
    db.rollback()
    assert me(client, t) == 200
    revoke_all_sessions(db, user.id)
    db.commit()
    assert me(client, t) == 401


def test_session_id_survives_rotation_and_legacy_tokens_still_work(client, db):
    user = make_user(db)
    first = tokens(login(client))
    second = tokens(refresh(client, first))
    assert decode_token(first["access_token"])["sid"] == decode_token(second["access_token"])["sid"]
    assert me(client, first) == 200  # rotation is not a sign-out

    # Issued before this release: no "sid" claim, no family id on the stored row.
    assert me(client, {"access_token": create_access_token(str(user.id))}) == 200
    db.execute(sa.update(RefreshToken).values(family_id=None))
    db.commit()
    assert refresh(client, second).status_code == 200


# ---- 7: approval gate -------------------------------------------------------
def make_resident(db, approval, status):
    user = make_user(db, "RESIDENT", "9876500002", "res@example.com", approval)
    prop = Property(
        company_id=user.company_id, name="P", code="P1", property_type="PG", address_line1="1 Road", city="Pune",
        state="MH", pincode="411001",
    )
    db.add(prop)
    db.flush()
    db.add(Resident(user_id=user.id, property_id=prop.id, check_in_date=date.today(), monthly_rent=0, security_deposit=0, status=status))
    db.commit()
    return user


@pytest.mark.parametrize("approval,status,code", [
    ("PENDING_APPROVAL", "PENDING_APPROVAL", "PENDING_APPROVAL"),
    ("APPROVED", "PENDING_APPROVAL", "PENDING_APPROVAL"),
    ("REJECTED", "REJECTED", "ACCOUNT_REJECTED"),
])
def test_unapproved_resident_cannot_sign_in_with_password(client, db, approval, status, code):
    make_resident(db, approval, status)
    r = login(client, "res@example.com", client_type="resident_mobile")
    assert r.status_code == 403
    assert r.json()["error"]["code"] == code
    # The state of the account is not revealed to someone without the password.
    assert login(client, "res@example.com", "wrong-pass", "resident_mobile").status_code == 401


def test_unapproved_resident_cannot_refresh(client, db):
    user = make_resident(db, "APPROVED", "ACTIVE")
    t = tokens(login(client, "res@example.com", client_type="resident_mobile"))
    db.execute(sa.update(User).where(User.id == user.id).values(approval_status="PENDING_APPROVAL"))
    db.commit()
    assert refresh(client, t, "resident_mobile").status_code == 403


# ---- 48: push tokens --------------------------------------------------------
PUSH = "ExponentPushToken[dummy]"


def register_phone(client, t, token=PUSH):
    r = client.post(f"{API}/notifications/device-token", headers=auth(t), json={"device_token": token, "platform": "ios"})
    assert r.status_code == 200, r.text


def active_phones(db, user):
    db.expire_all()
    return set(db.scalars(sa.select(DeviceToken.device_token).where(DeviceToken.user_id == user.id, DeviceToken.is_active.is_(True))))


def test_logout_stops_alerts_on_that_phone_only_and_ends_the_session(client, db):
    user = make_user(db)
    phone, tablet = tokens(login(client)), tokens(login(client))
    register_phone(client, phone)
    register_phone(client, tablet, "ExponentPushToken[tablet]")
    r = client.post(f"{API}/auth/logout", headers=auth(phone), json={"refresh_token": phone["refresh_token"]})
    assert r.status_code == 200, r.text
    assert active_phones(db, user) == {"ExponentPushToken[tablet]"}
    assert me(client, phone) == 401
    assert me(client, tablet) == 200


def test_logout_stops_phones_registered_before_sessions_had_ids(client, db):
    user = make_user(db)
    db.add(DeviceToken(user_id=user.id, device_token=PUSH, platform="ios", is_active=True))
    db.commit()
    t = tokens(login(client))
    client.post(f"{API}/auth/logout", headers=auth(t), json={"refresh_token": t["refresh_token"]})
    assert active_phones(db, user) == set()


def test_password_change_stops_alerts_on_signed_out_phones(client, db):
    user = make_user(db)
    lost, mine = tokens(login(client)), tokens(login(client))
    register_phone(client, lost, "ExponentPushToken[lost]")
    register_phone(client, mine)
    client.post(f"{API}/auth/change-password", headers=auth(mine), json={"current_password": PW, "new_password": NEW_PW})
    assert active_phones(db, user) == {PUSH}


def test_phone_moves_to_whoever_signs_in_on_it(client, db):
    a = make_user(db)
    b = make_user(db, "PROPERTY_MANAGER", "9876500003", f"{uuid.uuid4().hex[:6]}@example.com")
    register_phone(client, tokens(login(client)))
    register_phone(client, tokens(login(client, b.email)))
    assert active_phones(db, a) == set()
    assert active_phones(db, b) == {PUSH}
