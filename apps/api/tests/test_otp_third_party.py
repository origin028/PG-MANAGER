"""A stranger who knows a phone or email cannot use up its owner's codes (audit finding 51)."""
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from app.core.exceptions import BadRequestError, TooManyRequestsError
from app.models.otp_verification import OTPVerification
from app.services.email_service import EmailService
from app.services.otp_service import OTPService
from tests.test_login_limits import limits_on  # noqa: F401
from tests.test_session_security import db, make_resident  # noqa: F401

PHONE, EMAIL = "9876500002", "res@example.com"
OWNER_IP, STRANGER_IP = "198.51.100.7", "203.0.113.5"


@pytest.fixture
def mailed(monkeypatch):
    """Codes in the order they were emailed."""
    codes = []
    monkeypatch.setattr(EmailService, "send_login_otp", lambda self, to_email, otp, full_name=None: codes.append(otp))
    monkeypatch.setattr(EmailService, "send_password_change_otp", lambda self, to_email, otp, admin_name=None: codes.append(otp))
    return codes


def skip_cooldown(db):
    db.execute(sa.update(OTPVerification).values(created_at=datetime.now(timezone.utc) - timedelta(minutes=2)))
    db.commit()


def wrong(code):
    return "100000" if code != "100000" else "100001"


FLOWS = {
    "login": (
        lambda s, ip: s.request_login_otp(PHONE, client=ip),
        lambda s, code, ip: s.verify_login_otp(PHONE, code, client=ip),
    ),
    "password": (
        lambda s, ip: s.request_password_change_otp(EMAIL, client=ip),
        lambda s, code, ip: s.verify_password_change_otp(EMAIL, code, client=ip),
    ),
}


@pytest.fixture(params=FLOWS)
def flow(request):
    return FLOWS[request.param]


def burn(service, verify, code, ip, times=3):
    for _ in range(times):
        with pytest.raises(BadRequestError):
            verify(service, wrong(code), ip)


def test_wrong_guesses_only_use_up_the_guessers_attempts(client, db, mailed, flow):
    request, verify = flow
    user = make_resident(db, "APPROVED", "ACTIVE")
    service = OTPService(db)
    request(service, OWNER_IP)
    burn(service, verify, mailed[0], STRANGER_IP)
    with pytest.raises(BadRequestError, match="Maximum"):
        verify(service, mailed[0], STRANGER_IP)  # the guesser is out, even with the right code
    assert verify(service, mailed[0], OWNER_IP).id == user.id


def test_a_code_still_dies_after_a_fixed_number_of_guesses(client, db, mailed, flow):
    request, verify = flow
    make_resident(db, "APPROVED", "ACTIVE")
    service = OTPService(db)
    request(service, OWNER_IP)
    for i in range(OTPService.MAX_CLIENTS_PER_CODE):
        burn(service, verify, mailed[0], f"203.0.113.{i}")
    with pytest.raises(BadRequestError, match="Maximum"):
        verify(service, mailed[0], OWNER_IP)


def test_someone_elses_request_does_not_cancel_a_live_code(client, db, mailed, flow):
    request, verify = flow
    user = make_resident(db, "APPROVED", "ACTIVE")
    service = OTPService(db)
    request(service, OWNER_IP)
    skip_cooldown(db)
    request(service, STRANGER_IP)
    assert len(mailed) == 2
    assert verify(service, mailed[0], OWNER_IP).id == user.id
    with pytest.raises(BadRequestError):
        verify(service, mailed[1], OWNER_IP)  # using one code retires the others


def test_code_emails_are_capped(client, db, mailed, flow, limits_on):
    request, _ = flow
    make_resident(db, "APPROVED", "ACTIVE")
    service = OTPService(db)

    def ask(ip):
        skip_cooldown(db)
        try:
            request(service, ip)
        except TooManyRequestsError:
            pass
        return len(mailed)

    assert [ask(STRANGER_IP) for _ in range(6)][-1] == OTPService.CODES_PER_HOUR_PER_CLIENT
    assert ask(OWNER_IP) == OTPService.CODES_PER_HOUR_PER_CLIENT + 1  # the owner is unaffected
    for i in range(40):
        ask(f"203.0.113.{100 + i}")
    assert len(mailed) == OTPService.CODES_PER_HOUR
