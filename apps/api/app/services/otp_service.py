import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional, Sequence
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import (
    AccountPendingApprovalError,
    AccountRejectedError,
    AuthenticationError,
    BadRequestError,
    ConflictError,
    EmailDeliveryError,
    NotFoundError,
    TooManyRequestsError,
)
from app.core.logging import logger
from app.core.rate_limit import hit
from app.integrations.email import get_email_provider, mask_email
from app.integrations.sms import get_sms_provider
from app.models.otp_verification import OTPVerification
from app.models.user import User
from app.services import password_links, staff_password_service
from app.services.email_service import EmailService
from app.services.phone_claim_service import holders, is_provisional


def normalize_phone(phone: str) -> str:
    """Normalizes phone number to clean string. Accepts 10-digit Indian numbers or E.164 format."""
    cleaned = re.sub(r"[^\d+]", "", phone.strip())
    if cleaned.startswith("+91") and len(cleaned) == 13:
        cleaned = cleaned[3:]
    elif cleaned.startswith("91") and len(cleaned) == 12:
        cleaned = cleaned[2:]
    elif cleaned.startswith("0") and len(cleaned) == 11:
        cleaned = cleaned[1:]

    if not re.match(r"^[6-9]\d{9}$", cleaned):
        raise BadRequestError("Invalid mobile number format. A valid 10-digit Indian phone number is required.")
    return cleaned


def hash_otp(salt: str, otp: str) -> str:
    """Computes HMAC-SHA256 digest of OTP using cryptographic salt."""
    return hmac.new(salt.encode("utf-8"), otp.encode("utf-8"), hashlib.sha256).hexdigest()


class OTPService:
    COOLDOWN_SECONDS = 60
    EXPIRY_MINUTES = 10
    MAX_ATTEMPTS = 3
    # Login and password codes can be requested and guessed at by strangers; see _match_code.
    MAX_CLIENTS_PER_CODE = 3
    CODES_PER_HOUR_PER_CLIENT = 4
    CODES_PER_HOUR = 12

    def __init__(self, db: Session):
        self.db = db
        self.email_service = EmailService()

    def _code_request_allowed(self, purpose: str, target: str, client: Optional[str]) -> bool:
        """Caps how many codes one stranger, and everyone together, can have mailed to one account."""
        if not settings.RATE_LIMIT_ENABLED:
            return True
        if client and hit(f"otp:{purpose}:{target}|{client}", self.CODES_PER_HOUR_PER_CLIENT, 3600):
            return False
        return not hit(f"otp:{purpose}:{target}", self.CODES_PER_HOUR, 3600)

    def request_registration_otp(
        self,
        phone: str,
        email: str,
        full_name: Optional[str] = None,
    ) -> Dict[str, any]:
        """
        Validates mobile number and email, enforces cooldown rate-limiting,
        generates cryptographically secure salted OTP, and sends OTP to the provided email.
        """
        norm_phone = normalize_phone(phone)
        norm_email = email.strip().lower()

        self.check_registration_allowed(norm_phone, norm_email)
        now = datetime.now(timezone.utc)

        # Generate 6-digit secure OTP & cryptographic salt
        raw_otp = str(secrets.randbelow(900000) + 100000)
        salt = secrets.token_hex(16)
        digest = hash_otp(salt, raw_otp)
        expires_at = now + timedelta(minutes=self.EXPIRY_MINUTES)

        otp_record = OTPVerification(
            phone=norm_phone,
            email=norm_email,
            otp_hash=digest,
            salt=salt,
            purpose="RESIDENT_REGISTRATION",
            attempts=0,
            max_attempts=self.MAX_ATTEMPTS,
            expires_at=expires_at,
            is_verified=False,
        )

        # Dispatch OTP strictly via email
        provider = get_email_provider()
        clean_env = getattr(settings, "ENVIRONMENT", "").strip().lower()
        if getattr(provider, "is_mock", False) and clean_env == "production":
            logger.error(
                "[OTPService] Registration OTP delivery attempted in production environment "
                "but EMAIL_PROVIDER is set to MOCK or SMTP credentials are missing."
            )
            raise EmailDeliveryError(
                "Email delivery service is not configured on this server. "
                "Please configure EMAIL_PROVIDER=SMTP and SMTP credentials in the deployment environment."
            )

        # Reserve the send first, so parallel requests cannot all pass the caps. A failed send gives
        # the slot back and leaves no unusable code behind.
        self._lock_registration_sends()
        self._check_registration_email_caps(norm_email, now)
        self.db.add(otp_record)
        self.db.commit()
        try:
            self.email_service.send_registration_otp(
                to_email=norm_email,
                otp=raw_otp,
                full_name=full_name,
            )
        except Exception:
            self.db.rollback()
            self.db.delete(otp_record)
            self.db.commit()
            raise

        # Invalidate this applicant's earlier codes (never those sent to somebody else's email)
        self.db.execute(
            sa.update(OTPVerification)
            .where(
                OTPVerification.phone == norm_phone,
                OTPVerification.email == norm_email,
                OTPVerification.purpose == "RESIDENT_REGISTRATION",
                OTPVerification.is_verified == False,
                OTPVerification.id != otp_record.id,
            )
            .values(is_verified=True)
        )
        self.db.commit()

        provider = get_email_provider()
        return {
            "phone": norm_phone,
            "email_masked": mask_email(norm_email),
            "expires_in_seconds": self.EXPIRY_MINUTES * 60,
            "cooldown_seconds": self.COOLDOWN_SECONDS,
            "is_mock": getattr(provider, "is_mock", False),
        }

    def check_registration_allowed(self, norm_phone: str, norm_email: str) -> None:
        """Cheap checks to run before any file is stored or email is sent."""
        if not re.match(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$", norm_email):
            raise BadRequestError("Invalid email address format.")
        for user in holders(self.db, norm_phone, norm_email):
            if is_provisional(user):
                continue
            if user.phone == norm_phone:
                raise ConflictError("This mobile number is already registered. Please log in instead.")
            raise ConflictError("This email address is already registered.")
        self._check_registration_email_caps(norm_email, datetime.now(timezone.utc))

    def _lock_registration_sends(self) -> None:
        """One sign-up email is counted at a time (until commit), across every API process."""
        if self.db.get_bind().dialect.name == "postgresql":
            self.db.execute(sa.text("SELECT pg_advisory_xact_lock(7205201)"))

    def _check_registration_email_caps(self, norm_email: str, now: datetime) -> None:
        """Limits sign-up codes per inbox and overall. Counted in the database: no memory growth,
        and restarts do not reset it. The overall cap keeps mail quota for logins and resets."""
        sent = sa.select(OTPVerification.created_at).where(
            OTPVerification.purpose == "RESIDENT_REGISTRATION", OTPVerification.email.is_not(None))

        # name+anything@ is the same inbox, and Gmail also ignores dots.
        local, domain = norm_email.split("@", 1)
        local, address = local.split("+", 1)[0], OTPVerification.email
        if domain in ("gmail.com", "googlemail.com"):
            local, domain = local.replace(".", ""), domain.replace(".", "")
            address = sa.func.replace(address, ".", "")
        same_inbox = sent.where(sa.or_(
            address == f"{local}@{domain}",
            sa.and_(address.startswith(f"{local}+", autoescape=True), address.endswith(f"@{domain}", autoescape=True)),
        ))

        latest = self.db.scalar(same_inbox.where(
            OTPVerification.created_at >= now - timedelta(seconds=self.COOLDOWN_SECONDS)
        ).order_by(OTPVerification.created_at.desc()).limit(1))
        if latest:
            elapsed = (now - (latest if latest.tzinfo else latest.replace(tzinfo=timezone.utc))).total_seconds()
            retry_after = max(1, int(self.COOLDOWN_SECONDS - elapsed))
            raise TooManyRequestsError(f"Please wait {retry_after} seconds before requesting a new OTP.")

        def count(query, hours: int) -> int:
            recent = query.where(OTPVerification.created_at >= now - timedelta(hours=hours)).subquery()
            return self.db.scalar(sa.select(sa.func.count()).select_from(recent)) or 0

        if (count(same_inbox, 1) >= settings.SIGNUP_EMAILS_PER_INBOX_HOURLY
                or count(same_inbox, 24) >= settings.SIGNUP_EMAILS_PER_INBOX_DAILY):
            raise TooManyRequestsError("Too many codes were sent to this email address. Please try again later.")
        if count(sent, 1) >= settings.SIGNUP_EMAILS_HOURLY or count(sent, 24) >= settings.SIGNUP_EMAILS_DAILY:
            logger.error("[OTPService] The overall sign-up email limit was reached; new sign-ups are paused.")
            raise TooManyRequestsError("Too many sign-ups right now. Please try again in an hour.")

    def verify_registration_otp(self, phone: str, otp: str, consume: bool = True) -> bool:
        """Legacy phone-only sign-up: accepts only a code sent to the phone, never one that was emailed
        (an emailed code proves nothing about the phone or email given to the legacy route)."""
        self._match_registration_otp(phone, otp, OTPVerification.email.is_(None), consume)
        return True

    def verify_registration_email_otp(self, phone: str, otp: str, email: Optional[str] = None) -> str:
        """Consumes an emailed sign-up code and returns the email address it was sent to.

        Several people may have a sign-up waiting for the same phone; the code itself tells whose it
        is. Passing the email limits the check, and the attempt counter, to that person's code."""
        owner = OTPVerification.email == email.strip().lower() if email else OTPVerification.email.is_not(None)
        return self._match_registration_otp(phone, otp, owner, consume=True).email

    def _match_registration_otp(self, phone: str, otp: str, owner, consume: bool) -> OTPVerification:
        now = datetime.now(timezone.utc)
        records = self.db.scalars(
            sa.select(OTPVerification)
            .where(
                OTPVerification.phone == normalize_phone(phone),
                OTPVerification.purpose == "RESIDENT_REGISTRATION",
                OTPVerification.is_verified == False,  # noqa: E712
                owner,
            )
            .order_by(OTPVerification.created_at.desc())
            .with_for_update()
        ).all()
        if not records:
            raise BadRequestError("OTP has expired or does not exist. Please request a new verification code.")
        live = [r for r in records
                if (r.expires_at if r.expires_at.tzinfo else r.expires_at.replace(tzinfo=timezone.utc)) >= now]
        if not live:
            raise BadRequestError("OTP has expired. Please request a new verification code.")
        usable = [r for r in live if r.attempts < r.max_attempts]
        if not usable:
            raise BadRequestError("Maximum verification attempts exceeded. Please request a new verification code.")

        code = otp.strip()
        match = next((r for r in usable if hmac.compare_digest(hash_otp(r.salt, code), r.otp_hash)), None)
        if match is None and bool(getattr(settings, "DEBUG", False)) and code == "123456":  # same rule as _verify_otp
            match = usable[0]
        if match is None:
            for r in usable:
                r.attempts += 1
            remaining = max(r.max_attempts - r.attempts for r in usable)
            self.db.commit()
            if remaining <= 0:
                raise BadRequestError("Maximum verification attempts exceeded. This OTP has been invalidated.")
            raise BadRequestError(f"Invalid verification code. {remaining} attempt(s) remaining.")
        if consume:
            match.is_verified = True
            self.db.commit()
        return match

    def request_login_otp(self, phone: str, client: Optional[str] = None) -> Dict[str, any]:
        """
        Finds registered resident by mobile number, retrieves registered email,
        enforces cooldown, generates OTP, and dispatches OTP strictly via email.
        """
        norm_phone = normalize_phone(phone)

        # 1. Find registered resident user
        user = self.db.scalar(
            sa.select(User).where(User.phone == norm_phone)
        )
        if not user or user.role.name != "RESIDENT":
            raise NotFoundError("No registered resident found with this mobile number. Please register first.")

        if not user.email:
            raise BadRequestError("No email address registered for this resident. Please contact PG administrator.")

        # Check approval status on both User and Resident models
        resident = user.resident_profile
        app_status = getattr(user, "approval_status", "APPROVED")
        res_status = resident.status if resident else "ACTIVE"

        if app_status == "PENDING_APPROVAL" or res_status == "PENDING_APPROVAL":
            raise AccountPendingApprovalError(
                "Your registration is awaiting admin approval. Please wait for approval before logging in."
            )

        if app_status == "REJECTED" or res_status == "REJECTED":
            rejection_reason = resident.kyc_notes if resident and resident.kyc_notes else None
            msg = (
                f"Your resident registration was rejected: {rejection_reason}"
                if rejection_reason
                else "Your resident registration has been rejected. Please contact PG administrator."
            )
            raise AccountRejectedError(msg)

        if not user.is_active:
            raise AuthenticationError("Account is inactive. Please contact PG administrator.")

        now = datetime.now(timezone.utc)

        # 2. Enforce cooldown rate-limiting
        recent_otp = self.db.scalar(
            sa.select(OTPVerification)
            .where(
                OTPVerification.phone == norm_phone,
                OTPVerification.purpose == "RESIDENT_LOGIN",
                OTPVerification.created_at >= now - timedelta(seconds=self.COOLDOWN_SECONDS),
            )
            .order_by(OTPVerification.created_at.desc())
        )
        if recent_otp:
            time_passed = (now - recent_otp.created_at.replace(tzinfo=timezone.utc)).total_seconds()
            retry_after = max(1, int(self.COOLDOWN_SECONDS - time_passed))
            raise TooManyRequestsError(
                f"Please wait {retry_after} seconds before requesting a new login OTP."
            )
        if not self._code_request_allowed("RESIDENT_LOGIN", norm_phone, client):
            raise TooManyRequestsError("Too many codes requested. Use the last code we emailed you, or try again later.")

        # 3. Generate 6-digit secure OTP & salt
        raw_otp = str(secrets.randbelow(900000) + 100000)
        salt = secrets.token_hex(16)
        digest = hash_otp(salt, raw_otp)
        expires_at = now + timedelta(minutes=self.EXPIRY_MINUTES)

        otp_record = OTPVerification(
            phone=norm_phone,
            email=user.email.strip().lower(),
            otp_hash=digest,
            salt=salt,
            purpose="RESIDENT_LOGIN",
            attempts=0,
            max_attempts=self.MAX_ATTEMPTS,
            expires_at=expires_at,
            is_verified=False,
        )

        # 4. Dispatch strictly via email BEFORE saving to database
        provider = get_email_provider()
        clean_env = getattr(settings, "ENVIRONMENT", "").strip().lower()
        if getattr(provider, "is_mock", False) and clean_env == "production":
            logger.error(
                "[OTPService] Login OTP delivery attempted in production environment "
                "but EMAIL_PROVIDER is set to MOCK or SMTP credentials are missing."
            )
            raise EmailDeliveryError(
                "Email delivery service is not configured on this server. "
                "Please configure EMAIL_PROVIDER=SMTP and SMTP credentials in the deployment environment."
            )

        try:
            self.email_service.send_login_otp(
                to_email=user.email,
                otp=raw_otp,
                full_name=user.full_name,
            )
        except Exception:
            self.db.rollback()
            raise

        # 5. Retire expired login OTPs. A live one stays valid: this request may not be the resident's.
        self.db.execute(
            sa.update(OTPVerification)
            .where(
                OTPVerification.phone == norm_phone,
                OTPVerification.purpose == "RESIDENT_LOGIN",
                OTPVerification.is_verified == False,
                OTPVerification.expires_at < now,
            )
            .values(is_verified=True)
            .execution_options(synchronize_session=False)
        )

        self.db.add(otp_record)
        self.db.commit()

        provider = get_email_provider()
        return {
            "phone": norm_phone,
            "email_masked": mask_email(user.email),
            "expires_in_seconds": self.EXPIRY_MINUTES * 60,
            "cooldown_seconds": self.COOLDOWN_SECONDS,
            "is_mock": getattr(provider, "is_mock", False),
        }

    def verify_login_otp(self, phone: str, otp: str, consume: bool = True, client: Optional[str] = None) -> User:
        """
        Validates login OTP against stored hash, consumes OTP, and returns authenticated resident User.
        """
        norm_phone = normalize_phone(phone)
        self._verify_otp(phone=norm_phone, otp=otp, purpose="RESIDENT_LOGIN", consume=consume, client=client)

        user = self.db.scalar(
            sa.select(User).where(User.phone == norm_phone)
        )
        if not user or user.role.name != "RESIDENT":
            raise NotFoundError("Resident account not found.")

        resident = user.resident_profile
        app_status = getattr(user, "approval_status", "APPROVED")
        res_status = resident.status if resident else "ACTIVE"

        if app_status == "PENDING_APPROVAL" or res_status == "PENDING_APPROVAL":
            raise AccountPendingApprovalError(
                "Your registration is awaiting admin approval. Please wait for approval before logging in."
            )

        if app_status == "REJECTED" or res_status == "REJECTED":
            rejection_reason = resident.kyc_notes if resident and resident.kyc_notes else None
            msg = (
                f"Your resident registration was rejected: {rejection_reason}"
                if rejection_reason
                else "Your resident registration has been rejected. Please contact PG administrator."
            )
            raise AccountRejectedError(msg)

        if not user.is_active:
            raise AuthenticationError("Account is inactive. Please contact PG administrator.")

        return user

    def _verify_otp(self, phone: str, otp: str, purpose: str, consume: bool = True, client: Optional[str] = None) -> bool:
        """Core verification logic with attempt limits and constant-time HMAC check."""
        norm_phone = normalize_phone(phone)

        records = self.db.scalars(
            sa.select(OTPVerification)
            .where(
                OTPVerification.phone == norm_phone,
                OTPVerification.purpose == purpose,
                OTPVerification.is_verified == False,
            )
            .order_by(OTPVerification.created_at.desc())
            .with_for_update()
        ).all()
        return self._match_code(records, otp, consume, client, noun="OTP", request_noun="verification code", wrong="verification code")

    def _verify_email_otp(self, email: str, otp: str, purpose: str, consume: bool = True, client: Optional[str] = None) -> bool:
        """Email-based OTP verification with attempt limits and constant-time HMAC check."""
        norm_email = email.strip().lower()

        records = self.db.scalars(
            sa.select(OTPVerification)
            .where(
                OTPVerification.email == norm_email,
                OTPVerification.purpose == purpose,
                OTPVerification.is_verified == False,
            )
            .order_by(OTPVerification.created_at.desc())
            .with_for_update()
        ).all()
        return self._match_code(records, otp, consume, client, noun="Super Key", request_noun="Super Key", wrong="Super Key")

    def _match_code(
        self, records: Sequence[OTPVerification], otp: str, consume: bool, client: Optional[str],
        noun: str, request_noun: str, wrong: str,
    ) -> bool:
        """Checks a code against every live one, with a separate attempt budget for each client.

        Anyone who knows a phone or email can send wrong guesses and request new codes. So a wrong
        guess only uses up the sender's own ``max_attempts`` (a code still dies after
        ``max_attempts * MAX_CLIENTS_PER_CODE`` wrong guesses in total, which bounds brute force),
        and a newer code does not cancel the one the real owner is typing in.
        """
        now = datetime.now(timezone.utc)
        if not records:
            raise BadRequestError(f"{noun} has expired or does not exist. Please request a new verification code.")
        live = [r for r in records if (r.expires_at.replace(tzinfo=timezone.utc) if r.expires_at.tzinfo is None else r.expires_at) >= now]
        if not live:
            raise BadRequestError(f"{noun} has expired. Please request a new verification code.")

        who = hashlib.sha256((client or "").encode("utf-8")).hexdigest()[:16]

        def left(r: OTPVerification) -> int:
            if not client:  # callers that do not identify the client share the code's single budget
                return r.max_attempts - r.attempts
            mine = r.max_attempts - (r.client_attempts or {}).get(who, 0)
            return min(mine, r.max_attempts * self.MAX_CLIENTS_PER_CODE - r.attempts)

        usable = [r for r in live if left(r) > 0]
        if not usable:
            raise BadRequestError(f"Maximum verification attempts exceeded. Please request a new {request_noun}.")

        is_dev = bool(getattr(settings, "DEBUG", False))  # DEBUG alone: it already fails closed in production (see config.py), unlike matching ENVIRONMENT strings such as "demo".
        matches = [hmac.compare_digest(hash_otp(r.salt, otp.strip()), r.otp_hash) for r in usable]
        if not any(matches) and not (is_dev and otp.strip() == "123456"):
            for r in usable:
                r.attempts += 1
                if client:
                    counts = dict(r.client_attempts or {})
                    counts[who] = counts.get(who, 0) + 1
                    r.client_attempts = counts
            remaining = max(0, *(left(r) for r in usable))
            self.db.commit()
            if remaining == 0:
                raise BadRequestError(f"Maximum verification attempts exceeded. This {noun} has been invalidated.")
            raise BadRequestError(f"Invalid {wrong}. {remaining} attempt(s) remaining.")

        if consume:
            for r in records:
                r.is_verified = True
            self.db.commit()

        return True

    def request_admin_registration_super_key(self, email: str, business_name: str) -> Dict[str, any]:
        """Dispatches registration Super Key to admin email with rate limiting and secure hashing."""
        norm_email = email.strip().lower()
        now = datetime.now(timezone.utc)

        # 1. Rate-limiting: Cooldown check
        recent_otp = self.db.scalar(
            sa.select(OTPVerification)
            .where(
                OTPVerification.email == norm_email,
                OTPVerification.purpose == "ADMIN_REGISTRATION",
                OTPVerification.is_verified == False,
            )
            .order_by(OTPVerification.created_at.desc())
        )
        if recent_otp:
            rec_created = recent_otp.created_at.replace(tzinfo=timezone.utc) if recent_otp.created_at.tzinfo is None else recent_otp.created_at
            elapsed = (now - rec_created).total_seconds()
            if elapsed < self.COOLDOWN_SECONDS:
                wait_sec = int(self.COOLDOWN_SECONDS - elapsed)
                raise TooManyRequestsError(f"Please wait {wait_sec} seconds before requesting a new Super Key.")

        # 2. Generate 6-digit secure code & salt
        raw_otp = str(secrets.randbelow(900000) + 100000)
        salt = secrets.token_hex(16)
        digest = hash_otp(salt, raw_otp)
        expires_at = now + timedelta(minutes=self.EXPIRY_MINUTES)

        otp_record = OTPVerification(
            email=norm_email,
            phone=None,
            otp_hash=digest,
            salt=salt,
            purpose="ADMIN_REGISTRATION",
            attempts=0,
            max_attempts=self.MAX_ATTEMPTS,
            expires_at=expires_at,
            is_verified=False,
        )

        # 3. Dispatch via email
        try:
            self.email_service.send_admin_registration_super_key(
                to_email=norm_email,
                super_key=raw_otp,
                business_name=business_name,
            )
        except Exception:
            self.db.rollback()
            raise

        # 4. Invalidate prior unverified registration OTPs for this email
        self.db.execute(
            sa.update(OTPVerification)
            .where(
                OTPVerification.email == norm_email,
                OTPVerification.purpose == "ADMIN_REGISTRATION",
                OTPVerification.is_verified == False,
            )
            .values(is_verified=True)
        )

        self.db.add(otp_record)
        self.db.commit()

        provider = get_email_provider()
        return {
            "email": norm_email,
            "email_masked": mask_email(norm_email),
            "expires_in_seconds": self.EXPIRY_MINUTES * 60,
            "cooldown_seconds": self.COOLDOWN_SECONDS,
            "is_mock": getattr(provider, "is_mock", False),
        }

    def verify_admin_registration_super_key(self, email: str, super_key: str, consume: bool = True) -> bool:
        """Validates admin registration Super Key against configured common Super Key or stored OTP."""
        submitted_key = (super_key or "").strip().upper()
        configured_key = (settings.ADMIN_REGISTRATION_SUPER_KEY or "").strip().upper()
        configured_hash = (getattr(settings, "ADMIN_REGISTRATION_SUPER_KEY_HASH", "") or "").strip().lower()
        submitted_hash = hashlib.sha256(submitted_key.encode("utf-8")).hexdigest()

        if configured_hash and secrets.compare_digest(submitted_hash, configured_hash):
            return True
        if configured_key and secrets.compare_digest(submitted_key, configured_key):
            return True

        # Fallback to OTPVerification table if exists
        try:
            return self._verify_email_otp(email=email, otp=super_key, purpose="ADMIN_REGISTRATION", consume=consume)
        except Exception:
            raise BadRequestError("Invalid registration Super Key. Please verify the common key provided by Origin Company.")

    def request_admin_login_super_key(self, user: User) -> Dict[str, any]:
        """Dispatches login 2FA Super Key to admin registered email with cooldown and secure hashing."""
        norm_email = user.email.strip().lower()
        now = datetime.now(timezone.utc)

        # Cooldown check
        recent_otp = self.db.scalar(
            sa.select(OTPVerification)
            .where(
                OTPVerification.email == norm_email,
                OTPVerification.purpose == "ADMIN_LOGIN",
                OTPVerification.is_verified == False,
            )
            .order_by(OTPVerification.created_at.desc())
        )
        if recent_otp:
            rec_created = recent_otp.created_at.replace(tzinfo=timezone.utc) if recent_otp.created_at.tzinfo is None else recent_otp.created_at
            elapsed = (now - rec_created).total_seconds()
            if elapsed < self.COOLDOWN_SECONDS:
                wait_sec = int(self.COOLDOWN_SECONDS - elapsed)
                raise TooManyRequestsError(f"Please wait {wait_sec} seconds before requesting a new Super Key.")

        raw_otp = str(secrets.randbelow(900000) + 100000)
        salt = secrets.token_hex(16)
        digest = hash_otp(salt, raw_otp)
        expires_at = now + timedelta(minutes=self.EXPIRY_MINUTES)

        otp_record = OTPVerification(
            email=norm_email,
            phone=user.phone,
            otp_hash=digest,
            salt=salt,
            purpose="ADMIN_LOGIN",
            attempts=0,
            max_attempts=self.MAX_ATTEMPTS,
            expires_at=expires_at,
            is_verified=False,
        )

        try:
            self.email_service.send_admin_login_super_key(
                to_email=norm_email,
                super_key=raw_otp,
                admin_name=user.full_name,
            )
        except Exception:
            self.db.rollback()
            raise

        # Invalidate prior unverified login OTPs
        self.db.execute(
            sa.update(OTPVerification)
            .where(
                OTPVerification.email == norm_email,
                OTPVerification.purpose == "ADMIN_LOGIN",
                OTPVerification.is_verified == False,
            )
            .values(is_verified=True)
        )

        self.db.add(otp_record)
        self.db.commit()

        provider = get_email_provider()
        return {
            "email": norm_email,
            "email_masked": mask_email(norm_email),
            "expires_in_seconds": self.EXPIRY_MINUTES * 60,
            "cooldown_seconds": self.COOLDOWN_SECONDS,
            "is_mock": getattr(provider, "is_mock", False),
        }

    def verify_admin_login_super_key(self, email: str, super_key: str, consume: bool = True) -> User:
        """Validates login 2FA Super Key, consumes code, and returns authenticated admin User."""
        norm_email = email.strip().lower()
        self._verify_email_otp(email=norm_email, otp=super_key, purpose="ADMIN_LOGIN", consume=consume)

        user = self.db.scalar(
            sa.select(User).where(User.email == norm_email)
        )
        if not user:
            raise NotFoundError("Administrator account not found.")

        return user

    def request_password_change_otp(self, email: str, admin_name: Optional[str] = None, client: Optional[str] = None) -> Dict[str, any]:
        """Emails a resident a 6-digit code to set a new password. Owners, managers and staff get a one-time
        link instead (services/password_links.py): six digits are not enough for a login that opens
        everybody's data."""
        norm_email = email.strip().lower()
        now = datetime.now(timezone.utc)

        password_links.ensure_email_works()

        # Same answer whether or not the email has an account, so nobody can use this
        # screen to find out who lives in the PG.
        generic = {
            "email": norm_email,
            "email_masked": mask_email(norm_email),
            "expires_in_seconds": self.EXPIRY_MINUTES * 60,
            "cooldown_seconds": self.COOLDOWN_SECONDS,
            "is_mock": getattr(get_email_provider(), "is_mock", False),
        }

        # 1. Verify user exists and may sign in
        user = self.db.scalar(sa.select(User).where(sa.func.lower(User.email) == norm_email))
        if not user or not user.is_active:
            return generic
        if staff_password_service.is_staff(user):
            if not settings.RATE_LIMIT_ENABLED or not hit(f"password-link:{norm_email}", 1, 60):
                bind = self.db.get_bind()
                password_links.in_background(lambda: staff_password_service.send_if_staff(bind, norm_email))
            return generic

        # 2. Rate-limiting: Cooldown check
        recent_otp = self.db.scalar(
            sa.select(OTPVerification)
            .where(
                OTPVerification.email == norm_email,
                OTPVerification.purpose == "PASSWORD_CHANGE",
                OTPVerification.is_verified == False,
            )
            .order_by(OTPVerification.created_at.desc())
        )
        if recent_otp:
            rec_created = recent_otp.created_at.replace(tzinfo=timezone.utc) if recent_otp.created_at.tzinfo is None else recent_otp.created_at
            elapsed = (now - rec_created).total_seconds()
            if elapsed < self.COOLDOWN_SECONDS:
                return generic  # a code was just sent; answer the same way as for unknown emails
        if not self._code_request_allowed("PASSWORD_CHANGE", norm_email, client):
            return generic

        # 3. Generate 6-digit secure code & salt
        raw_otp = str(secrets.randbelow(900000) + 100000)
        salt = secrets.token_hex(16)
        digest = hash_otp(salt, raw_otp)
        expires_at = now + timedelta(minutes=self.EXPIRY_MINUTES)

        otp_record = OTPVerification(
            email=norm_email,
            phone=user.phone,
            otp_hash=digest,
            salt=salt,
            purpose="PASSWORD_CHANGE",
            attempts=0,
            max_attempts=self.MAX_ATTEMPTS,
            expires_at=expires_at,
            is_verified=False,
        )

        # 4. Dispatch via email
        try:
            self.email_service.send_password_change_otp(
                to_email=norm_email,
                otp=raw_otp,
                admin_name=admin_name or user.full_name,
            )
        except Exception:
            self.db.rollback()
            raise

        # 5. Retire expired codes. Live ones (an invite, say) stay valid: anyone can make this request.
        self.db.execute(
            sa.update(OTPVerification)
            .where(
                OTPVerification.email == norm_email,
                OTPVerification.purpose == "PASSWORD_CHANGE",
                OTPVerification.is_verified == False,
                OTPVerification.expires_at < now,
            )
            .values(is_verified=True)
            .execution_options(synchronize_session=False)
        )

        self.db.add(otp_record)
        self.db.commit()

        provider = get_email_provider()
        return {
            "email": norm_email,
            "email_masked": mask_email(norm_email),
            "expires_in_seconds": self.EXPIRY_MINUTES * 60,
            "cooldown_seconds": self.COOLDOWN_SECONDS,
            "is_mock": getattr(provider, "is_mock", False),
        }

    def send_account_invite(self, user: User, pg_name: str) -> bool:
        """Emails a new resident a long-lived one-time code to set their own password.

        Uses the same PASSWORD_CHANGE code as "forgot password", so one screen handles both.
        Never raises: the resident is already saved, and the owner can resend the invite.
        """
        from app.core.config import settings

        if not user.email or not user.is_active:
            return False
        norm_email = user.email.strip().lower()
        now = datetime.now(timezone.utc)
        raw_otp = str(secrets.randbelow(900000) + 100000)
        salt = secrets.token_hex(16)
        try:
            self.email_service.send_account_invite(
                to_email=norm_email, otp=raw_otp, name=user.full_name, pg_name=pg_name, phone=user.phone,
                set_password_url=f"{settings.APP_URL.rstrip('/')}/set-password", valid_hours=settings.INVITE_CODE_HOURS,
            )
            self.db.execute(
                sa.update(OTPVerification)
                .where(OTPVerification.email == norm_email, OTPVerification.purpose == "PASSWORD_CHANGE", OTPVerification.is_verified == False)  # noqa: E712
                .values(is_verified=True)
            )
            self.db.add(OTPVerification(
                email=norm_email, phone=user.phone, otp_hash=hash_otp(salt, raw_otp), salt=salt, purpose="PASSWORD_CHANGE",
                attempts=0, max_attempts=self.MAX_ATTEMPTS, expires_at=now + timedelta(hours=settings.INVITE_CODE_HOURS), is_verified=False,
            ))
            self.db.commit()
            return True
        except Exception:
            self.db.rollback()
            logger.exception("Could not send the login invite email.")
            return False

    def verify_password_change_otp(self, email: str, otp: str, consume: bool = True, client: Optional[str] = None) -> User:
        """Validates Password Change OTP, consumes code, and returns verified User."""
        norm_email = email.strip().lower()
        self._verify_email_otp(email=norm_email, otp=otp, purpose="PASSWORD_CHANGE", consume=consume, client=client)

        user = self.db.scalar(sa.select(User).where(sa.func.lower(User.email) == norm_email))
        if not user:
            raise NotFoundError("Administrator account not found.")

        return user

