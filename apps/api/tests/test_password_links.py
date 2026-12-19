"""The "create your password" link for owners and staff: rules, email, and the Postgres backend."""
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from app.core.config import settings
from app.core.exceptions import EmailDeliveryError
from app.core.password_policy import staff_password_problem
from app.core.rate_limit import reset_rate_limits
from app.integrations import email as mail
from app.integrations.email import DevMockEmailProvider
from app.main import app
from app.models.otp_verification import OTPVerification
from app.models.user import User
from app.services import password_links
from app.services.staff_password_service import PURPOSE, send, send_if_staff
from tests.test_session_security import API, NEW_PW, PW, auth, login, make_user, me, tokens


def token_in(email):
    """The token from the last mail, after checking that both versions of it carry the same link."""
    sent = DevMockEmailProvider.get_last_email(email)
    assert sent, f"no email to {email}"
    url = re.search(r"https?://\S+/create-password#token=\S+", sent["body_text"]).group(0)
    assert f'href="{url}"' in sent["body_html"]
    return url.split("#token=")[1]


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    reset_rate_limits()
    DevMockEmailProvider.clear()
    monkeypatch.setattr(password_links, "ANSWER_SECONDS", 0)
    monkeypatch.setattr(password_links, "in_background", lambda work: work())  # no waiting for a thread
    monkeypatch.setitem(password_links.last_send, "failed", False)


@pytest.fixture
def db(client):
    with app.state.testing_session() as session:
        yield session


def ask(client, who="owner@example.com"):
    return client.post(f"{API}/auth/password-link/request", json={"identifier": who})


def check(client, token):
    return client.post(f"{API}/auth/password-link/check", json={"token": token})


def use(client, token, password=NEW_PW):
    return client.post(f"{API}/auth/password-link/set", json={"token": token, "new_password": password})


def refused(res):
    return (res.status_code, res.json()["error"]["code"]) == (400, "LINK_INVALID")


# --- rules ----------------------------------------------------------------------

@pytest.mark.parametrize("password", [
    "short-1", "Admin@123456", "P@ssw0rd123!", "password2026", "1234567890", "aaaaaaaaaaaa", "qwerty12345", "Welcome@2026",
    "SmartGroup2026", "originliving1", "rajesh1234", "Rajesh@98765", "9876500001", "iloveyou123", "owner.kumar", "abababababab"])
def test_easy_staff_passwords_are_refused(password):
    assert staff_password_problem(password, ("Rajesh Kumar", "owner.kumar@example.com", "9876500001"))


@pytest.mark.parametrize("password", ["Marigold-Kettle-58", "correct horse battery", "xT9#qLm2!vRz", "ಮಳೆಗಾಲದ-ಹೂವು-ಬೆಟ್ಟ"])
def test_good_staff_passwords_are_accepted(password):
    assert staff_password_problem(password, ("Rajesh Kumar", "owner.kumar@example.com", None)) is None


# --- postgres flow ----------------------------------------------------------------

def test_forgot_password_link_sets_the_password_once(client, db):
    make_user(db)
    old = tokens(login(client))
    assert ask(client).status_code == 200
    token = token_in("owner@example.com")
    stored = db.scalar(sa.select(OTPVerification).where(OTPVerification.purpose == PURPOSE))
    assert token not in stored.otp_hash and token.split(".")[1] not in str(stored.__dict__)

    assert check(client, token).json()["data"] == {"email": "owner@example.com"}
    weak = use(client, token, "Admin@123456")
    assert weak.status_code == 400 and not refused(weak)  # a refused password does not use the link up

    new = use(client, token)
    assert me(client, tokens(new)) == 200 and me(client, old) == 401
    assert login(client).status_code == 401 and login(client, password=NEW_PW).status_code == 200
    assert refused(use(client, token)) and refused(check(client, token))


@pytest.mark.parametrize("who", ["9876500001", "+91 98765 00001", " OWNER@Example.com "])
def test_any_spelling_of_the_login_works(client, db, who):
    make_user(db)
    assert ask(client, who).status_code == 200
    assert token_in("owner@example.com")


def test_reply_is_the_same_for_staff_residents_and_strangers(client, db):
    make_user(db)
    make_user(db, role="RESIDENT", phone="9876500002", email="r@example.com")
    make_user(db, role="KITCHEN", phone="9876500003", email="cook")
    replies = [ask(client, who) for who in ("owner@example.com", "r@example.com", "cook", "nobody@example.com")]
    assert {r.status_code for r in replies} == {200} and len({str((r.json()["message"], r.json()["data"])) for r in replies}) == 1
    assert set(DevMockEmailProvider._last_sent_emails) == {"owner@example.com"}


def test_reply_does_not_wait_for_the_lookup_or_the_mail(client, monkeypatch):
    queued = []
    monkeypatch.setattr(password_links, "in_background", queued.append)
    assert ask(client).status_code == 200
    assert len(queued) == 1


def test_newer_link_password_change_and_expiry_end_a_link(client, db):
    user = make_user(db)
    send(db, user)
    first = token_in(user.email)
    send(db, user)
    second = token_in(user.email)
    assert refused(check(client, first)) and check(client, second).status_code == 200

    body = {"current_password": PW, "new_password": NEW_PW}
    assert client.post(f"{API}/auth/change-password", headers=auth(tokens(login(client))), json=body).status_code == 200
    assert refused(check(client, second))

    db.refresh(user)
    send(db, user)
    db.execute(sa.update(OTPVerification).values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
    db.commit()
    assert refused(check(client, token_in(user.email)))


def test_links_are_bound_to_their_account(client, db):
    a, b = make_user(db), make_user(db, phone="9876500002", email="b@example.com")
    send(db, a)
    secret = token_in(a.email).split(".")[1]
    for token in (f"{b.id}.{secret}", f"{a.id}.{'x' * 43}", "", ".", f"{uuid.uuid4()}.{secret}", "not-a-uuid." + secret):
        assert refused(check(client, token)), token


@pytest.mark.parametrize("change", [{"is_active": False}, {"email": "new@example.com"}])
def test_link_dies_with_the_account_or_the_address_it_was_sent_to(client, db, change):
    user = make_user(db)
    send(db, user)
    token = token_in("owner@example.com")
    db.execute(sa.update(User).values(**change))
    db.commit()
    assert refused(use(client, token))


def test_failed_email_keeps_the_previous_link_and_shows_in_health(client, db, monkeypatch):
    user = make_user(db)
    send(db, user)
    good = token_in(user.email)

    def broken(*a, **k):
        raise EmailDeliveryError("down")

    monkeypatch.setattr(DevMockEmailProvider, "send_email", broken)
    with pytest.raises(EmailDeliveryError):
        send(db, user)
    assert check(client, good).status_code == 200
    assert client.get(f"{API}/health").json()["data"]["email"] == "last_send_failed"


def test_links_per_account_are_limited(client, db, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    user = make_user(db)
    for _ in range(password_links.LINKS_PER_ACCOUNT_HOURLY):
        DevMockEmailProvider.clear()
        send_if_staff(db.get_bind(), user.email)
        last = token_in(user.email)
    DevMockEmailProvider.clear()
    send_if_staff(db.get_bind(), user.email)
    assert DevMockEmailProvider.get_last_email(user.email) is None
    assert check(client, last).status_code == 200  # a flood never takes the owner's newest link away


def test_asking_twice_at_once_is_refused_alike_for_everyone(client, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    assert [ask(client, who).status_code for who in ("x@example.com", "X@example.com ", "y@example.com")] == [200, 429, 200]


def test_older_apps_asking_for_a_code_get_the_link(client, db):
    make_user(db)
    make_user(db, role="RESIDENT", phone="9876500002", email="r@example.com")
    url = f"{API}/auth/change-password/request-otp"
    known, unknown = (client.post(url, json={"email": e}).json()["data"] for e in ("owner@example.com", "other@example.com"))
    assert set(known) == set(unknown)
    assert token_in("owner@example.com")
    client.post(url, json={"email": "r@example.com"})
    assert "create-password" not in DevMockEmailProvider.get_last_email("r@example.com")["body_text"]


def test_a_new_password_works_at_once_after_too_many_wrong_ones(client, db, monkeypatch):
    user = make_user(db)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    for _ in range(settings.LOGIN_MAX_ATTEMPTS):
        login(client, password="wrong-one")
    assert login(client).status_code == 429
    send(db, user)
    assert use(client, token_in(user.email)).status_code == 200
    reset_rate_limits_except_failures()
    assert login(client, password=NEW_PW).status_code == 200


def reset_rate_limits_except_failures():
    from app.core import rate_limit

    rate_limit._hits.clear()


# --- the server's own mail set-up ---------------------------------------------------

def test_production_without_mail_says_so_instead_of_pretending(client, db, monkeypatch, caplog):
    make_user(db)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "MOCK")
    monkeypatch.setattr(settings, "APP_URL", "https://app.example.com")
    with pytest.raises(EmailDeliveryError):
        mail.get_email_provider().send_email("a@example.com", "s", "b")
    assert [ask(client, who).status_code for who in ("owner@example.com", "nobody@example.com")] == [500, 500]
    password_links.log_email_setup()
    assert "EMAIL IS NOT WORKING" in caplog.text and "BREVO_API_KEY" in caplog.text
    assert client.get(f"{API}/health").json()["data"]["email"] == "not_configured"


@pytest.mark.parametrize("app_url,staff_url,ok", [
    ("http://localhost:8081", "", False), ("https://app.example.com", "", True),
    ("http://localhost:8081", "https://staff.example.com/", True), ("https://app.example.com", "staff.example.com", False)])
def test_links_need_a_real_staff_address_in_production(monkeypatch, app_url, staff_url, ok):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "BREVO")
    monkeypatch.setattr(settings, "APP_URL", app_url)
    monkeypatch.setattr(settings, "STAFF_APP_URL", staff_url)
    assert (password_links.site_problem() is None) is ok
    password_links.ensure_email_works()  # residents' codes don't depend on the staff site


def test_links_are_never_sent_to_the_sample_address_in_production(monkeypatch):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "APP_URL", "https://app.example.com")
    with pytest.raises(EmailDeliveryError, match="OWNER_INVITE_EMAIL"):
        password_links.send_link("Admin@OriginLiving.app", "t")
