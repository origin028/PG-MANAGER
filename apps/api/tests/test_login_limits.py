"""Lockout keys, login-name ambiguity and the rate limiter itself (audit findings 6, 45, 61, 62)."""
import pytest
import sqlalchemy as sa
from starlette.requests import Request

from app.core import rate_limit
from app.core.config import settings
from app.core.exceptions import PGException
from app.core.rate_limit import client_ip, hit, ip_bucket, lockout_seconds_remaining, record_failure, reset_rate_limits
from app.models.user import User
from app.repositories.user_repository import UserRepository, canonical_identifier
from app.services.auth_service import AuthService
from tests.test_session_security import API, NEW_PW, PW, auth, db, login, make_user, refresh, tokens  # noqa: F401

PHONE = "9876500001"


@pytest.fixture
def limits_on(monkeypatch):
    reset_rate_limits()
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    yield
    reset_rate_limits()


def attempt(db, identifier, password, ip):
    """Outcome of one sign-in from a given address: 'ok', 'wrong' or 'locked'."""
    try:
        AuthService(db).authenticate_user(identifier, password, ip)
        return "ok"
    except PGException as exc:
        return {401: "wrong", 429: "locked"}[exc.status_code]


# ---- 6: lockout -------------------------------------------------------------
def test_phone_spellings_and_email_share_one_lockout(client, db, limits_on):
    make_user(db)
    names = [PHONE, f"+91{PHONE}", f"0{PHONE}", "98765-00001", "owner@example.com"]
    assert [attempt(db, n, "nope", "203.0.113.5") for n in names] == ["wrong"] * 5
    for name in [*names, f"91 {PHONE}", "OWNER@example.com"]:
        assert attempt(db, name, PW, "203.0.113.5") == "locked"


def test_stranger_cannot_lock_the_owner_out(client, db, limits_on):
    make_user(db)
    for _ in range(6):
        attempt(db, PHONE, "nope", "203.0.113.5")
    assert attempt(db, PHONE, PW, "203.0.113.5") == "locked"
    assert attempt(db, PHONE, PW, "198.51.100.7") == "ok"


def test_guessing_from_many_addresses_hits_the_account_ceiling(client, db, limits_on, monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_MAX_ATTEMPTS_PER_ACCOUNT", 8)
    make_user(db)
    assert [attempt(db, PHONE, "nope", f"203.0.113.{i}") for i in range(8)] == ["wrong"] * 8
    assert attempt(db, PHONE, "nope", "203.0.113.99") == "locked"


def test_current_password_cannot_be_guessed_with_a_stolen_access_token(client, db, limits_on):
    make_user(db)
    t = tokens(login(client))
    body = {"current_password": "nope", "new_password": NEW_PW}
    codes = [client.post(f"{API}/auth/change-password", headers=auth(t), json=body).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]


# ---- 45: ambiguous login names ----------------------------------------------
@pytest.mark.parametrize("typed,expected", [
    (" +91 98765-00001 ", PHONE), ("0" + PHONE, PHONE), ("A@Example.com ", "a@example.com"),
    ("ravi" + PHONE, "ravi" + PHONE), ("12345", "12345"), ("", ""),
])
def test_canonical_identifier(typed, expected):
    assert canonical_identifier(typed) == expected


def test_lookalike_rows_never_shadow_the_real_owner(client, db):
    # The lookalikes are created first, so "first row wins" would pick them.
    make_user(db, "KITCHEN", "9000000011", PHONE, password="Other#111")
    make_user(db, "STAFF", f"+91{PHONE}", "b@example.com", password="Other#222")
    make_user(db, "STAFF", "owner@example.com", "c@example.com", password="Other#333")
    real = make_user(db)
    repo = UserRepository(db)
    for name in (PHONE, f"+91{PHONE}", f"0{PHONE}", "owner@example.com"):
        assert repo.get_by_identifier(name).id == real.id
        assert login(client, name).status_code == 200


def test_old_unnormalised_numbers_can_still_sign_in(client, db):
    user = make_user(db, phone="+91 98765 00001")
    make_user(db, "STAFF", "+919876500002", "b@example.com")
    repo = UserRepository(db)
    assert repo.get_by_identifier("+91 98765 00001").id == user.id
    assert repo.get_by_identifier("9876500002").phone == "+919876500002"


def test_profile_phone_is_normalised_and_unique(client, db):
    make_user(db)
    make_user(db, "KITCHEN", "9000000011", "9876500009")
    other = make_user(db, "STAFF", "9876500003", "b@example.com")
    headers = auth(tokens(login(client, "b@example.com")))

    def patch(phone):
        return client.patch(f"{API}/users/me", headers=headers, json={"phone": phone}).status_code

    assert patch("owner@example.com") == 400
    assert patch(f"+91{PHONE}") == 409
    assert patch("9876500009") == 409  # another account's username
    assert patch("+91 98765 00004") == 200
    db.expire_all()
    assert db.scalar(sa.select(User.phone).where(User.id == other.id)) == "9876500004"


# ---- 61: shared addresses ---------------------------------------------------
def test_neighbour_cannot_block_a_valid_refresh(client, db, limits_on):
    make_user(db)
    t = tokens(login(client))
    junk = [refresh(client, {"refresh_token": "junk"}).status_code for _ in range(40)]
    assert junk[0] == 401 and junk[-1] == 429
    assert refresh(client, t).status_code == 200


def test_one_session_cannot_refresh_without_limit(limits_on):
    request = Request({"type": "http", "client": ("203.0.113.5", 1), "headers": []})
    for _ in range(30):
        rate_limit.throttle_refresh("session-a", request)
    with pytest.raises(PGException):
        rate_limit.throttle_refresh("session-a", request)
    rate_limit.throttle_refresh("session-b", request)


def test_ipv6_is_counted_per_64():
    assert ip_bucket("2001:db8:1:2::1") == ip_bucket("2001:db8:1:2:ffff::9")
    assert ip_bucket("2001:db8:1:2::1") != ip_bucket("2001:db8:1:3::1")
    assert ip_bucket("::ffff:203.0.113.5") == "203.0.113.5" == ip_bucket("203.0.113.5")
    assert ip_bucket("::1") and ip_bucket(None) == "unknown" and ip_bucket("testclient") == "testclient"
    assert client_ip(Request({"type": "http", "client": ("2001:db8::5", 1)})) == ip_bucket("2001:db8::6")


# ---- 62: bounded storage ----------------------------------------------------
def test_limiter_forgets_idle_keys_and_caps_the_rest(monkeypatch):
    reset_rate_limits()
    clock = [1000.0]
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(rate_limit._Windows, "MAX_KEYS", 100)

    assert lockout_seconds_remaining("never-failed") == 0
    assert len(rate_limit._failures) == 0  # asking must not store anything

    for i in range(80):
        hit(f"k{i}", 5, 60)
    clock[0] += 120
    hit("fresh", 5, 60)
    assert len(rate_limit._hits) == 1

    for i in range(500):
        hit(f"flood{i}", 5, 60)
        record_failure("x" * 100_000 + str(i))
    assert len(rate_limit._hits) == 100
    assert len(rate_limit._failures) == 100
    assert max(len(k) for k in rate_limit._failures._data) <= rate_limit._Windows.MAX_KEY_LENGTH
    reset_rate_limits()


def test_oversized_login_fields_are_refused(client):
    assert login(client, "a" * 256).status_code == 422
    assert login(client, "a@example.com", "p" * 1025).status_code == 422
    assert refresh(client, {"refresh_token": "t" * 4097}).status_code == 422


def test_number_pasted_with_invisible_marks_still_signs_in(client, db):
    make_user(db)
    for typed in ("\u202a+91 98765 00001\u202c", "9876500001\u200b", "\ufeffowner@example.com"):
        assert login(client, typed).status_code == 200, repr(typed)
