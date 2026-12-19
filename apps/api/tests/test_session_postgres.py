"""Session handling against real Postgres: row locks, and the race between refresh and revocation."""
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app.db.session import SessionLocal
from app.main import app
from app.models.property import Company
from app.models.user import User
from app.services.auth_service import revoke_all_sessions
from tests.test_session_security import API, NEW_PW, PW, auth, login, make_user, me, refresh, register_phone, tokens


@pytest.fixture
def owner():
    email = f"{uuid.uuid4().hex}@example.com"
    with SessionLocal() as session:
        if not session.scalar(sa.select(Company)):
            session.add(Company(name="Race", code=uuid.uuid4().hex[:8], email="race@example.com", phone="9000000000"))
            session.commit()
        user = make_user(session, phone=f"9{uuid.uuid4().int % 10**9:09d}", email=email)
        user_id = user.id
    yield user_id, email
    with SessionLocal() as session:
        session.execute(sa.delete(User).where(User.id == user_id))
        session.commit()


def test_refresh_cannot_outrun_a_revocation(owner):
    user_id, email = owner
    with TestClient(app) as client, SessionLocal() as changing, ThreadPoolExecutor(1) as pool:
        t = tokens(login(client, email))
        revoke_all_sessions(changing, user_id)  # password change in progress, not yet committed
        pending = pool.submit(refresh, client, t)
        with pytest.raises(TimeoutError):
            pending.result(timeout=1)  # the refresh waits for it
        changing.commit()
        assert pending.result(timeout=10).status_code == 401
        assert me(client, t) == 401


def test_full_session_life_on_postgres(owner):
    _, email = owner
    with TestClient(app) as client:
        other, mine = tokens(login(client, email)), tokens(login(client, email))
        register_phone(client, mine, f"ExponentPushToken[{uuid.uuid4().hex}]")
        mine = tokens(refresh(client, mine))
        body = {"current_password": PW, "new_password": NEW_PW}
        assert client.post(f"{API}/auth/change-password", headers=auth(mine), json=body).status_code == 200
        assert (me(client, other), me(client, mine)) == (401, 200)
        assert client.post(f"{API}/auth/logout", headers=auth(mine), json={"refresh_token": mine["refresh_token"]}).status_code == 200
        assert me(client, mine) == 401
