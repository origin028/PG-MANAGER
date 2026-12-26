"""A staging service next to production (infra/gcp/deploy_staging.sh): its own Firestore database, and mail
that is logged instead of delivered, which must never happen in production.

    cd apps/api
    .venv/bin/pytest launch_checks/test_staging.py -v
"""
import json
import logging
import os
import re
from pathlib import Path

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://unused:unused@127.0.0.1:1/unused")

import pytest  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402

from app.core.config import Settings  # noqa: E402

API = Path(__file__).resolve().parent.parent

HOSTED = dict(
    DEBUG=False, DATA_BACKEND="firestore", SECRET_KEY="x" * 40, ENCRYPTION_KEY=Fernet.generate_key().decode(),
    CORS_ORIGINS="https://origin-living-app.vercel.app", UPI_PAYEE_VPA="staging-test@upi", UPI_PAYEE_NAME="Staging Test",
    RENT_BILLING_START_MONTH="2026-12", ADMIN_REGISTRATION_SUPER_KEY="a-fresh-random-owner-key-for-this-test",
    PAYMENT_GATEWAY_PROVIDER="AUTO", MEAL_DEMO_OPEN=False, ALLOW_EMAIL_DISABLED_IN_PRODUCTION=False,
    APP_URL="https://origin-living-app.vercel.app", STAFF_APP_URL="",
)


def hosted(**over) -> Settings:
    return Settings(**{**HOSTED, **over})


# ------------------------------------------------------------------ FIRESTORE_DATABASE

def test_client_uses_firestore_database(monkeypatch):
    from google.cloud import firestore

    from app.core.config import settings
    from app.firestore_db import client

    made = []
    monkeypatch.setattr(firestore, "Client", lambda **kw: made.append(kw) or object())
    for name, want in (("staging", "staging"), ("(default)", "(default)"), ("", "(default)")):
        monkeypatch.setattr(settings, "FIRESTORE_DATABASE", name)
        client.db.cache_clear()
        try:
            client.db()
        finally:
            client.db.cache_clear()
        assert made[-1] == {"database": want}


def test_firestore_database_defaults_to_the_default_database():
    assert Settings.model_fields["FIRESTORE_DATABASE"].default == "(default)"
    assert hosted(ENVIRONMENT="production", FIRESTORE_DATABASE="anything", EMAIL_PROVIDER="BREVO",
                  BREVO_API_KEY="dummy", BREVO_FROM_EMAIL="pg@example.com").FIRESTORE_DATABASE == "anything"


def test_nothing_else_makes_its_own_firestore_client():
    """Every client comes from app/firestore_db/client.py, so FIRESTORE_DATABASE reaches all of them.
    (scripts/copy_firestore_project.py names its source and target projects itself.)"""
    allowed = {API / "app/firestore_db/client.py", API / "scripts/copy_firestore_project.py"}
    pattern = re.compile(r"\b(firestore|firestore_v1)\.(Async)?Client\(|\bAsyncClient\(|\bClient\(\s*project=")
    offenders = [str(p.relative_to(API)) for folder in ("app", "scripts") for p in (API / folder).rglob("*.py")
                 if p not in allowed and pattern.search(p.read_text(encoding="utf-8"))]
    assert offenders == []


# ------------------------------------------------------------------ mail on staging, never in production

def test_production_refuses_mock_email_without_the_allow_flag():
    with pytest.raises(ValueError, match="EMAIL_PROVIDER must be"):
        hosted(ENVIRONMENT="production", EMAIL_PROVIDER="MOCK")
    s = hosted(ENVIRONMENT="production", EMAIL_PROVIDER="MOCK", ALLOW_EMAIL_DISABLED_IN_PRODUCTION=True)
    assert not s.mock_email  # allowed to start, but mail is switched off, not mocked


@pytest.mark.parametrize("env", ["demo", "prod", "Production "])
def test_other_hosted_environments_get_no_mock_mail(env):
    with pytest.raises(ValueError, match="EMAIL_PROVIDER must be"):
        hosted(ENVIRONMENT=env, EMAIL_PROVIDER="MOCK")


def test_staging_starts_with_mock_email_and_keeps_production_hardening():
    s = hosted(ENVIRONMENT="staging", EMAIL_PROVIDER="MOCK")
    assert s.is_production and s.is_staging and s.mock_email
    with pytest.raises(ValueError, match="DEBUG must be false"):
        hosted(ENVIRONMENT="staging", EMAIL_PROVIDER="MOCK", DEBUG=True)
    with pytest.raises(ValueError, match="EMAIL_PROVIDER must be"):
        hosted(ENVIRONMENT="staging", EMAIL_PROVIDER="NONE")


def _send(monkeypatch, caplog, s: Settings):
    from app.integrations import email
    from app.services import password_links

    monkeypatch.setattr(email, "settings", s)
    monkeypatch.setattr(password_links, "settings", s)
    caplog.clear()
    provider = email.get_email_provider()
    with caplog.at_level(logging.INFO, logger="pg_management"):
        try:
            provider.send_email("Resident@Example.com", "Your sign-in code", "Your code is 482913. Open https://x.test/a?t=1")
        except Exception:
            pass
    return provider, [r.getMessage() for r in caplog.records if r.getMessage().startswith("[mock-mail] ")]


def test_mock_mail_logs_the_whole_email_on_staging(monkeypatch, caplog):
    provider, lines = _send(monkeypatch, caplog, hosted(ENVIRONMENT="staging", EMAIL_PROVIDER="MOCK"))
    assert provider.is_mock and len(lines) == 1
    assert json.loads(lines[0][len("[mock-mail] "):]) == {
        "to": "resident@example.com", "subject": "Your sign-in code",
        "body": "Your code is 482913. Open https://x.test/a?t=1"}
    from app.services import password_links
    assert password_links.email_problem() is None  # staging screens that promise an email keep working


def test_mock_mail_logs_outside_production(monkeypatch, caplog):
    _, lines = _send(monkeypatch, caplog, Settings(ENVIRONMENT="development", EMAIL_PROVIDER="MOCK"))
    assert len(lines) == 1 and "482913" in lines[0]


def test_mock_mail_never_logs_bodies_in_production(monkeypatch, caplog):
    from app.integrations import email

    s = hosted(ENVIRONMENT="production", EMAIL_PROVIDER="MOCK", ALLOW_EMAIL_DISABLED_IN_PRODUCTION=True)
    provider, lines = _send(monkeypatch, caplog, s)
    assert not provider.is_mock and lines == []
    assert not any("482913" in r.getMessage() for r in caplog.records)
    # Even the mock provider itself, if something built it directly, keeps bodies out of production logs.
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="pg_management"):
        email.DevMockEmailProvider().send_email("a@example.com", "Code", "Your code is 482913.")
    assert not any("482913" in r.getMessage() for r in caplog.records)
    assert not email.mock_mail_log_allowed()


# ------------------------------------------------------------------ push

def test_mock_push_sends_nothing(monkeypatch):
    import urllib.request

    from app.core.config import settings
    from app.integrations import push_notifications as pn

    def refuse(*_a, **_k):
        raise AssertionError("PUSH_PROVIDER=MOCK reached the network")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(settings, "PUSH_PROVIDER", "MOCK")
    monkeypatch.setattr(settings, "ENVIRONMENT", "staging")
    provider = pn.get_push_provider()
    assert isinstance(provider, pn.MockPushProvider)
    assert provider.send_many([{"to": "ExponentPushToken[x]", "title": "t", "body": "b", "data": {}}]) == [None]
    pn.MockPushProvider.sent.clear()
