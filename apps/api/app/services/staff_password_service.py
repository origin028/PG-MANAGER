"""Postgres backend: storing and using the "create your password" link of a staff login.

Links share the otp_verifications table. The stored hash also covers the account's current password and
email, so changing either makes every link sent before useless without having to look for it.
"""
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import logger
from app.core.password_policy import ensure_staff_password
from app.core.rate_limit import clear_account_failures
from app.core.security import get_password_hash
from app.models.otp_verification import OTPVerification
from app.models.user import User
from app.repositories.user_repository import UserRepository
from app.services import password_links as links

PURPOSE = "STAFF_PASSWORD_LINK"


def is_staff(user: Optional[User]) -> bool:
    return bool(user and user.is_active and user.role and user.role.name in links.STAFF_ROLES)


def _hash(user: User, token: str) -> str:
    return links.token_hash(token, str(user.id), (user.email or "").lower(), user.password_hash)


def _open_links(user: User):
    """This account's unused links. Accounts are told apart by phone, which every account has and nobody shares."""
    return (OTPVerification.purpose == PURPOSE, OTPVerification.phone == user.phone, OTPVerification.is_verified.is_(False))


def send(db: Session, user: User, *, first_time: bool = False) -> None:
    """Emails the user a new link and commits. Raises if it could not be sent, and then the link they had still works."""
    token = links.new_token(str(user.id))
    record = OTPVerification(
        phone=user.phone, email=user.email.strip().lower(), otp_hash=_hash(user, token), salt="", purpose=PURPOSE, max_attempts=1,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=settings.INVITE_CODE_HOURS))
    db.add(record)
    db.commit()
    try:
        links.send_link(user.email, token, name=user.full_name, first_time=first_time)
    except Exception:
        db.delete(record)
        db.commit()
        raise
    db.execute(sa.update(OTPVerification).where(*_open_links(user), OTPVerification.id != record.id,
                                                OTPVerification.created_at <= record.created_at).values(is_verified=True))
    db.commit()


def send_if_staff(bind, identifier: str) -> None:
    """Forgot password. Says nothing about what it found, except in the log. Runs after the reply, so it
    opens its own database session."""
    with Session(bind=bind) as db:
        user = UserRepository(db).get_by_identifier(identifier)
        if not is_staff(user):
            return
        if not user.email or "@" not in user.email:
            logger.error("Staff login %s asked for a password link but has no email address.", user.id)
            return
        if settings.RATE_LIMIT_ENABLED and _too_many(db, user):
            logger.warning("Password link limit reached for staff login %s; not sent.", user.id)
            return
        send(db, user)


def _too_many(db: Session, user: User) -> bool:
    # One request at a time is counted (until the link is stored), so parallel ones can't all pass.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(sa.text("SELECT pg_advisory_xact_lock(7205202)"))
    recent = sa.select(sa.func.count()).select_from(OTPVerification).where(
        OTPVerification.purpose == PURPOSE, OTPVerification.created_at >= datetime.now(timezone.utc) - timedelta(hours=1))
    return (db.scalar(recent) or 0) >= links.LINKS_HOURLY or (
        db.scalar(recent.where(OTPVerification.phone == user.phone)) or 0) >= links.LINKS_PER_ACCOUNT_HOURLY


def _find(db: Session, token: str, lock: bool = False) -> User:
    try:
        user_id = uuid.UUID(links.account_of(token) or "")
    except ValueError:
        raise links.invalid_link() from None
    query = sa.select(User).where(User.id == user_id)
    user = db.scalar(query.with_for_update(of=User).execution_options(populate_existing=True) if lock else query)
    if not is_staff(user) or not db.scalar(sa.select(OTPVerification.id).where(
            *_open_links(user), OTPVerification.otp_hash == _hash(user, token),
            OTPVerification.expires_at > datetime.now(timezone.utc))):
        raise links.invalid_link()
    return user


def user_for(db: Session, token: str) -> User:
    """Whose link this is. Raises LINK_INVALID when it is expired, used, replaced or made up."""
    return _find(db, token)


def use(db: Session, token: str, password: str) -> User:
    """Sets the password once and signs the account out everywhere. Does not commit."""
    from app.services.auth_service import revoke_all_sessions

    user = _find(db, token, lock=True)
    ensure_staff_password(password, (user.full_name, user.email, user.phone))
    db.execute(sa.update(OTPVerification).where(*_open_links(user)).values(is_verified=True))
    user.password_hash = get_password_hash(password)
    user.is_verified = True
    revoke_all_sessions(db, user.id)
    clear_account_failures(f"login:{user.id}")
    return user
