"""Typed application settings with fail-fast validation per environment.

Design rules
------------
* ``ENVIRONMENT`` defaults to ``production`` and ``DEBUG`` to ``False`` so a deploy
  that forgets an env var is closed, never open.
* In production the process REFUSES TO BOOT with a missing/weak secret, a wildcard
  CORS list, a mock provider, or a localhost database.
* Local development and tests set ``ENVIRONMENT=development|test`` explicitly
  (see ``.env.example`` and ``tests/conftest.py``).
"""
import base64
import hashlib
import json
import re
import secrets
from pathlib import Path
from typing import List, Optional, Union

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# "demo" is deliberately NOT dev-mode here: this app has its own documented no-cost demo
# deployment path (DATA_BACKEND=firestore), and an operator could reasonably set
# ENVIRONMENT=demo for it — that must still get full production hardening (real secrets,
# no OTP bypass, no wildcard CORS), not the relaxed dev defaults below.
DEV_ENVIRONMENTS = {"development", "dev", "local", "test", "testing"}
# ENVIRONMENT=staging is a production-hardened test service next to production. Its one difference: with
# EMAIL_PROVIDER=MOCK nothing is delivered and every email is written to the log for automated tests.
STAGING_ENVIRONMENT = "staging"
REAL_EMAIL_PROVIDERS = ("SMTP", "RESEND", "MAILJET", "BREVO")
_DEV_DB_URL = "postgresql+psycopg://postgres:postgres@localhost:5432/pg_management"
_DEV_CORS = [
    "http://localhost:3000",
    "http://localhost:5173",
    "http://localhost:8080",
    "http://localhost:8081",  # Expo web dev server
    "http://127.0.0.1:5173",
    "http://127.0.0.1:8080",
]


# SHA-256 of owner-registration keys that were published in this repository (an old code default and
# the .env.example placeholder). Anyone who can read the repo knows them, so production refuses them.
_PUBLISHED_OWNER_KEY_HASHES = {
    "4a9cf98caf4de59247a8cad40229adaf500b9ef1aaedca7cad460b002fef649f",
    hashlib.sha256(b"DEV-OWNER-KEY").hexdigest(),
}


class Settings(BaseSettings):
    PROJECT_NAME: str = "Smart Group PGs Management System API"
    VERSION: str = "2.0.0"
    API_V1_STR: str = "/api/v1"
    ENVIRONMENT: str = "production"
    DEBUG: bool = False

    # ---- Secrets -----------------------------------------------------------
    SECRET_KEY: str = ""  # JWT signing key (>= 32 chars in production)
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt KYC files at rest.
    ENCRYPTION_KEY: str = ""

    # Owner registration gate. Provide EITHER the plain key or its SHA-256 hex hash.
    ADMIN_REGISTRATION_SUPER_KEY: str = ""
    ADMIN_REGISTRATION_SUPER_KEY_HASH: str = ""

    # ---- Database ----------------------------------------------------------
    DATABASE_URL: str = ""
    # "postgres" (default, full feature set) or "firestore" (no-cost mode: skips Postgres/Cloud SQL
    # entirely; only the auth/residents/payments/kitchen demo path is served, from Firestore).
    DATA_BACKEND: str = "postgres"
    # DATA_BACKEND=firestore: which Firestore database of GOOGLE_CLOUD_PROJECT to use. "(default)" is the
    # project's default database; a staging service next to production uses its own (e.g. "staging").
    FIRESTORE_DATABASE: str = "(default)"

    # ---- Payments (unchanged behaviour; mock is blocked in production) -----
    PAYMENT_GATEWAY_PROVIDER: str = "AUTO"
    RAZORPAY_KEY_ID: str = ""
    RAZORPAY_KEY_SECRET: str = ""
    RAZORPAY_WEBHOOK_SECRET: str = ""
    PAYMENT_LINK_BASE_URL: str = "http://localhost:3000/pay"
    APP_URL: str = "http://localhost:8081"  # owner/resident web app; used in emails
    # Web address of the staff build (EXPO_PUBLIC_APP_VARIANT=admin), used in "create your password" emails
    # to owners and staff. Empty: APP_URL, whose /create-password page works too.
    STAFF_APP_URL: str = ""
    INVITE_CODE_HOURS: int = 48
    # DATA_BACKEND=firestore. The owner's own email address: at startup the owner login is moved to it and
    # a "create your password" link is sent there, once per address (see app/firestore_db/owner_invite.py).
    OWNER_INVITE_EMAIL: str = ""
    OWNER_INVITE_USER_ID: str = ""  # which login, only needed when there are several owners
    OWNER_INVITE_RESEND: str = ""  # any new value (today's date, say) sends the email again
    # Phone alerts to owners through Expo's push service ("EXPO") or nowhere ("MOCK").
    PUSH_PROVIDER: str = "EXPO"
    # Where uploaded files (encrypted KYC photos, menu and complaint photos) live:
    # "local" = the server's disk (dev); "gcs" = a Google Cloud / Firebase Storage bucket (Cloud Run).
    STORAGE_BACKEND: str = "local"
    GCS_BUCKET: str = ""
    # Licence ("super key"). Off while testing: keys can be activated and stored, nothing is blocked.
    LICENSE_ENFORCED: bool = False
    LICENSE_PUBLIC_KEY: str = ""  # Ed25519 public key (base64) that licence keys must be signed with  # how long the "set your password" code in a welcome email stays valid

    WHATSAPP_PROVIDER: str = ""
    WHATSAPP_PHONE_NUMBER_ID: str = ""
    WHATSAPP_ACCESS_TOKEN: str = ""
    WHATSAPP_PAYMENT_TEMPLATE: str = ""
    WHATSAPP_RECEIPT_TEMPLATE: str = ""

    # The one UPI account residents pay rent to. No built-in default: production refuses to start without it,
    # and the app shows whatever the server sends, so money can never go to an ID left in the code.
    UPI_PAYEE_VPA: str = ""
    UPI_PAYEE_NAME: str = ""
    UPI_MERCHANT_VPA: Optional[str] = None
    UPI_MERCHANT_NAME: Optional[str] = None
    UPI_MERCHANT_CODE: Optional[str] = None
    UPI_BANK_NAME: Optional[str] = None
    UPI_BANK_TERMINAL_ID: Optional[str] = None
    UPI_BANK_WEBHOOK_SECRET: str = ""
    UPI_VERIFICATION_PROVIDER_URL: str = ""
    UPI_BANK_API_KEY: str = ""

    # ---- Email (SMTP, RESEND, or "MOCK" outside production) -----------------
    EMAIL_PROVIDER: str = "SMTP"
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM_EMAIL: str = ""
    SMTP_FROM_NAME: str = "Smart Group PGs"
    SMTP_USE_TLS: bool = True
    # HTTP-API alternative to raw SMTP -- needed because most PaaS hosts (Render included) block
    # outbound SMTP ports (25/465/587) on free/standard plans. https://resend.com
    RESEND_API_KEY: str = ""
    RESEND_FROM_EMAIL: str = ""
    RESEND_FROM_NAME: str = "Smart Group PGs"
    # Resend only sends "From" a domain you've verified by DNS -- a PG's own gmail.com address can
    # never be verified that way, so we send from Resend's shared/sandbox domain and set this as
    # Reply-To instead: residents' replies still land straight in the PG's real inbox.
    RESEND_REPLY_TO_EMAIL: str = ""
    # Mailjet (https://mailjet.com) verifies a single sender *address* via a confirmation link --
    # no DNS/domain ownership needed -- so a PG's own gmail.com address can be the real "From".
    MAILJET_API_KEY: str = ""
    MAILJET_SECRET_KEY: str = ""
    MAILJET_FROM_EMAIL: str = ""
    MAILJET_FROM_NAME: str = "Smart Group PGs"
    MAILJET_REPLY_TO_EMAIL: str = ""
    # Brevo (https://brevo.com, formerly Sendinblue) -- same single-sender-address model as Mailjet.
    BREVO_API_KEY: str = ""
    BREVO_FROM_EMAIL: str = ""
    BREVO_FROM_NAME: str = "Smart Group PGs"
    BREVO_REPLY_TO_EMAIL: str = ""
    # Explicit, deliberate opt-out of real email delivery in production — e.g. a rollout where
    # SMTP isn't set up yet. Must be set on purpose; leaving SMTP unconfigured by accident still
    # fails to boot. With this on, OTPService still refuses (at request time, not at boot) to
    # dispatch any OTP/invite email in production — owners use the direct set-password endpoint
    # (POST /residents/{id}/set-password) instead of email-based onboarding/recovery. The owner's own
    # "create your password" link cannot be sent either; the startup log and GET /health say so.
    ALLOW_EMAIL_DISABLED_IN_PRODUCTION: bool = False

    # ---- HTTP hardening ----------------------------------------------------
    CORS_ORIGINS: Union[List[str], str] = []
    TRUSTED_PROXY_IPS: str = "127.0.0.1"  # comma separated; "*" only behind a trusted LB
    DOCS_ENABLED: Optional[bool] = None  # default: enabled outside production only
    RATE_LIMIT_ENABLED: bool = True
    LOGIN_MAX_ATTEMPTS: int = 5
    LOGIN_LOCKOUT_MINUTES: int = 15
    # Sign-up code emails: per inbox, and for everyone together (protects the mail provider's quota).
    SIGNUP_EMAILS_PER_INBOX_HOURLY: int = 5
    SIGNUP_EMAILS_PER_INBOX_DAILY: int = 10
    SIGNUP_EMAILS_HOURLY: int = 60
    SIGNUP_EMAILS_DAILY: int = 200
    # DATA_BACKEND=firestore: sign-in and password-reset code emails per day, counted apart from sign-ups so an
    # abused sign-up form can't stop residents signing in. Keep the two together below the provider's daily quota.
    LOGIN_CODE_EMAILS_DAILY: int = 1000
    # Rent reminder emails per day, all PGs together (the rest of the provider's daily quota). Past it, residents
    # still get the phone and in-app reminder.
    RENT_REMINDER_EMAILS_DAILY: int = 300
    # DATA_BACKEND=firestore: the shared secret Cloud Scheduler sends (X-Jobs-Secret header) to start the daily
    # jobs over HTTP (POST /api/v1/jobs/rent-reminders). Empty: those endpoints are switched off (404).
    JOBS_SECRET: str = ""
    # Refuse ID photos sent without the "I agree" consent. Off until every phone runs an app that sends it.
    REQUIRE_ID_PHOTO_CONSENT: bool = False
    # LOGIN_MAX_ATTEMPTS counts per account and address; this is the ceiling across all addresses.
    LOGIN_MAX_ATTEMPTS_PER_ACCOUNT: int = 30

    # ---- Business rules ----------------------------------------------------
    DEPOSIT_REFUND_PERCENT: int = 50  # share of the held deposit returned at move-out, before dues and damage
    # DATA_BACKEND=firestore: the first month ("YYYY-MM") whose unpaid rent is kept as owed. Empty: every month
    # since each resident's check-in. Production must set it, so a deploy never invents arrears for months that
    # were settled outside the app. Months before it are treated as settled.
    RENT_BILLING_START_MONTH: str = ""
    ATTENDANCE_DEVICE_KEY: str = ""  # shared secret the fingerprint bridge sends as X-Device-Key
    # Company or property ids (comma separated) the shared key above may write for. Empty: it only works while
    # the deployment has exactly one company. Per-property keys (POST /attendance/device-keys) replace it.
    ATTENDANCE_DEVICE_KEY_SCOPE: str = ""
    RENT_DUE_DAY: int = 5
    PG_TIMEZONE: str = "Asia/Kolkata"  # meal times and 'today' are evaluated in this zone
    MEAL_PASS_TTL_SECONDS: int = 90  # resident QR rotates; a screenshot expires quickly
    MEAL_GRACE_MINUTES: int = 30
    MEAL_DEMO_OPEN: bool = False  # development only: some meal is always "being served" so scanning can be demoed at any hour  # scanning allowed this long before/after the menu's serving window  # rent is due on this day of the billing month

    LOG_LEVEL: str = "INFO"
    # Optional crash reporting. Off unless set, and only if the sentry-sdk package is installed (it is not in
    # requirements.txt by default). No request bodies, headers, cookies or user details are ever sent.
    SENTRY_DSN: str = ""
    # GET /api/v1/health/deep (reads Firestore once) accepts this in an X-Health-Key header, for an uptime
    # monitor. Empty: only a signed-in owner can call it. Use 32+ random characters.
    HEALTH_CHECK_KEY: str = ""

    # ---- Derived helpers ---------------------------------------------------
    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.strip().lower() not in DEV_ENVIRONMENTS

    @property
    def is_staging(self) -> bool:
        return self.ENVIRONMENT.strip().lower() == STAGING_ENVIRONMENT

    @property
    def mock_email(self) -> bool:
        """Emails are recorded and logged, never delivered: outside production when no real mail service is
        chosen, and on staging with EMAIL_PROVIDER=MOCK. Never in production or any other hosted environment."""
        provider = (self.EMAIL_PROVIDER or "").strip().upper()
        if provider in REAL_EMAIL_PROVIDERS:
            return False
        if not self.is_production:
            return True
        return self.is_staging and provider == "MOCK"

    @property
    def docs_enabled(self) -> bool:
        return self.DOCS_ENABLED if self.DOCS_ENABLED is not None else not self.is_production

    @property
    def trusted_proxies(self) -> List[str]:
        return [p.strip() for p in self.TRUSTED_PROXY_IPS.split(",") if p.strip()]

    @property
    def upi_payee(self) -> tuple[str, str]:
        """(UPI ID, payee name) residents pay to; ("", "") when not set up."""
        vpa = (self.UPI_MERCHANT_VPA or self.UPI_PAYEE_VPA or "").strip()
        name = (self.UPI_MERCHANT_NAME or self.UPI_PAYEE_NAME or "").strip()
        return vpa, name

    # ---- Validators --------------------------------------------------------
    @field_validator("RENT_BILLING_START_MONTH", mode="before")
    @classmethod
    def check_billing_start(cls, v):
        v = (v or "").strip()
        if v and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", v):
            raise ValueError("RENT_BILLING_START_MONTH must look like 2026-12 (or be empty)")
        return v

    @field_validator("DEPOSIT_REFUND_PERCENT")
    @classmethod
    def check_refund_percent(cls, v: int) -> int:
        if not 0 <= v <= 100:
            raise ValueError("DEPOSIT_REFUND_PERCENT must be between 0 and 100")
        return v

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def assemble_database_url(cls, v: str) -> str:
        """Adapts cloud-provided PostgreSQL URLs to the psycopg 3 driver."""
        if isinstance(v, str):
            if v.startswith("postgres://"):
                return v.replace("postgres://", "postgresql+psycopg://", 1)
            if v.startswith("postgresql://") and "+psycopg" not in v:
                return v.replace("postgresql://", "postgresql+psycopg://", 1)
        return v

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("["):
                try:
                    return [str(i) for i in json.loads(v)]
                except Exception as exc:
                    raise ValueError("CORS_ORIGINS must be valid JSON or comma separated") from exc
            return [i.strip() for i in v.split(",") if i.strip()]
        return [str(i) for i in v]

    @model_validator(mode="after")
    def apply_environment_rules(self) -> "Settings":
        if not self.is_production:
            # Developer conveniences. These can never apply in production.
            if not self.SECRET_KEY:
                self.SECRET_KEY = secrets.token_urlsafe(48)
            if not self.ENCRYPTION_KEY:
                digest = hashlib.sha256(self.SECRET_KEY.encode()).digest()
                self.ENCRYPTION_KEY = base64.urlsafe_b64encode(digest).decode()
            if not self.DATABASE_URL:
                self.DATABASE_URL = _DEV_DB_URL
            if not self.CORS_ORIGINS:
                self.CORS_ORIGINS = list(_DEV_CORS)
            return self

        if self.DATA_BACKEND.strip().lower() == "firestore" and not self.DATABASE_URL:
            # Never connected to (DATA_BACKEND=firestore): a syntactically valid placeholder so
            # SQLAlchemy's create_engine(), called eagerly at import time by the not-yet-ported
            # endpoint modules, doesn't raise on an empty string and crash the whole app at boot.
            self.DATABASE_URL = "postgresql+psycopg://unused:unused@localhost/unused"

        problems: List[str] = []
        if self.DEBUG:
            problems.append("DEBUG must be false in production")
        if len(self.SECRET_KEY) < 32:
            problems.append("SECRET_KEY must be set and at least 32 characters")
        if not self.ENCRYPTION_KEY:
            problems.append("ENCRYPTION_KEY must be set (Fernet key)")
        else:
            try:
                from cryptography.fernet import Fernet

                Fernet(self.ENCRYPTION_KEY.encode())
            except Exception:
                problems.append("ENCRYPTION_KEY is not a valid Fernet key")
        if self.DATA_BACKEND.strip().lower() != "firestore":
            if not self.DATABASE_URL or "localhost" in self.DATABASE_URL or "127.0.0.1" in self.DATABASE_URL:
                problems.append("DATABASE_URL must point to the production database")
        if not self.CORS_ORIGINS or "*" in self.CORS_ORIGINS:
            problems.append("CORS_ORIGINS must be an explicit allow-list (no '*')")
        if self.PAYMENT_GATEWAY_PROVIDER.strip().upper() == "MOCK":
            problems.append("PAYMENT_GATEWAY_PROVIDER=MOCK is not allowed in production")
        email_provider = self.EMAIL_PROVIDER.strip().upper()
        if email_provider == "SMTP" and not (self.SMTP_USERNAME and self.SMTP_PASSWORD and self.SMTP_FROM_EMAIL):
            problems.append("SMTP_USERNAME, SMTP_PASSWORD and SMTP_FROM_EMAIL are required when EMAIL_PROVIDER=SMTP")
        elif email_provider == "RESEND" and not (self.RESEND_API_KEY and self.RESEND_FROM_EMAIL):
            problems.append("RESEND_API_KEY and RESEND_FROM_EMAIL are required when EMAIL_PROVIDER=RESEND")
        elif email_provider == "MAILJET" and not (self.MAILJET_API_KEY and self.MAILJET_SECRET_KEY and self.MAILJET_FROM_EMAIL):
            problems.append("MAILJET_API_KEY, MAILJET_SECRET_KEY and MAILJET_FROM_EMAIL are required when EMAIL_PROVIDER=MAILJET")
        elif email_provider == "BREVO" and not (self.BREVO_API_KEY and self.BREVO_FROM_EMAIL):
            problems.append("BREVO_API_KEY and BREVO_FROM_EMAIL are required when EMAIL_PROVIDER=BREVO")
        elif (email_provider not in REAL_EMAIL_PROVIDERS and not self.ALLOW_EMAIL_DISABLED_IN_PRODUCTION
              and not self.mock_email):
            problems.append("EMAIL_PROVIDER must be SMTP, RESEND, MAILJET, or BREVO in production, unless ALLOW_EMAIL_DISABLED_IN_PRODUCTION=true is explicitly set")
        if self.MEAL_DEMO_OPEN:
            problems.append("MEAL_DEMO_OPEN must be false in production")
        vpa, name = self.upi_payee
        if not re.fullmatch(r"[\w.\-]{2,256}@[A-Za-z][\w.\-]{1,64}", vpa):
            problems.append("UPI_PAYEE_VPA must be set to the business's UPI ID (e.g. name@bank)")
        if not name:
            problems.append("UPI_PAYEE_NAME must be set to the name residents see when paying")
        if self.DATA_BACKEND.strip().lower() == "firestore" and not self.RENT_BILLING_START_MONTH:
            problems.append("RENT_BILLING_START_MONTH must be set (YYYY-MM): the first month whose unpaid rent is owed")
        if not (self.ADMIN_REGISTRATION_SUPER_KEY or self.ADMIN_REGISTRATION_SUPER_KEY_HASH):
            problems.append("ADMIN_REGISTRATION_SUPER_KEY or its hash must be set")
        configured_hashes = {
            hashlib.sha256(self.ADMIN_REGISTRATION_SUPER_KEY.strip().upper().encode("utf-8")).hexdigest(),
            self.ADMIN_REGISTRATION_SUPER_KEY_HASH.strip().lower(),
        }
        if configured_hashes & _PUBLISHED_OWNER_KEY_HASHES:
            problems.append("ADMIN_REGISTRATION_SUPER_KEY is a value published in the source repository; generate a new random one")
        if problems:
            raise ValueError("Refusing to start with insecure production configuration: " + "; ".join(problems))
        return self

    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).resolve().parent.parent.parent / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


settings = Settings()
