"""Kitchen usernames share the login box with everyone's phone and email, so they must never collide."""
import sqlalchemy as sa

from app.models.role import Role
from app.models.user import RefreshToken, User
from tests.test_phase3_payment_completion import setup_test_context

STAFF = "/api/v1/kitchen/staff"


def make(client, headers, username, phone):
    return client.post(STAFF, headers=headers, json={"full_name": "Cook", "username": username, "phone": phone, "password": "cook1234"})


def test_username_cannot_equal_anyones_phone_or_email(client):
    tokens, _ = setup_test_context(client.app.state.testing_session)
    owner = {"Authorization": f"Bearer {tokens['admin']}"}
    db = client.app.state.testing_session()
    users = db.scalars(sa.select(User).order_by(User.phone)).all()
    users[0].phone = "+919880000001"  # older rows were not normalised
    users[1].phone = "odd@example.com"
    db.commit()
    taken = ["9880000005", "919880000005", "09880000005", "9880000001", "USER5@example.com", "odd@example.com"]
    for n, name in enumerate(taken):
        assert make(client, owner, name, f"98111000{n:02d}").status_code == 409, name
    assert make(client, owner, "cook.a", "9880000001").status_code == 409  # same number stored as +91...
    # A number nobody has registered yet would shut out its real owner later.
    assert make(client, owner, "9876500000", "9811100050").status_code == 400
    # Their own number, or a plain name, is fine.
    assert make(client, owner, "9811100051", "9811100051").status_code == 201
    assert make(client, owner, "cook.b", "9811100052").status_code == 201
    # ...and a new phone cannot match an existing username either.
    role = db.scalar(sa.select(Role.id).where(Role.name == "KITCHEN"))
    db.add(User(company_id=users[0].company_id, role_id=role, email="9811100060", phone="9811100061", full_name="Old", password_hash="x"))
    db.commit()
    db.close()
    assert make(client, owner, "cook.c", "9811100060").status_code == 409


def test_password_reset_and_switch_off_sign_the_user_out(client):
    tokens, _ = setup_test_context(client.app.state.testing_session)
    owner = {"Authorization": f"Bearer {tokens['admin']}"}
    assert client.put("/api/v1/kitchen/settings", headers=owner, json={"enabled": True}).status_code == 200
    uid = make(client, owner, "cook.d", "9811100070").json()["data"]["id"]
    db = client.app.state.testing_session()
    for change, password in (({"password": "newpass99"}, "cook1234"), ({"is_active": False}, "newpass99")):
        r = client.post("/api/v1/auth/login", json={"identifier": "cook.d", "password": password})
        assert r.status_code == 200, r.text
        assert client.patch(f"{STAFF}/{uid}", headers=owner, json=change).status_code == 200
        db.expire_all()
        assert db.scalars(sa.select(RefreshToken.is_revoked)).all().count(False) == 0
    db.close()
