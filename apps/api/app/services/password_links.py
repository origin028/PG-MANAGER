"""The "create your password" link that owners, managers and staff get by email (both data backends).

Nobody is ever told an owner's password: the account is made without a usable one and only the person who
opens the emailed link chooses it. This module holds what the two backends share: the token, the email, the
address it points to, and the checks that the server can send mail at all. Storing and using a token is in
firestore_db/staff_links.py and services/staff_password_service.py.
"""
import asyncio
import hashlib
import hmac
import os
import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional
from urllib.parse import urlparse

from app.core.config import settings
from app.core.exceptions import EmailDeliveryError, PGException
from app.core.logging import logger
from app.core.rate_limit import enforce
from app.integrations.email import mask_email
from app.services.email_service import EmailService

STAFF_ROLES = ("SUPER_ADMIN", "PROPERTY_MANAGER", "STAFF")
LINKS_PER_ACCOUNT_HOURLY = 5
LINKS_HOURLY = 60  # all accounts together: protects the mail quota
# Sample logins this product shipped with. Nobody reads those inboxes (or somebody else does).
PLACEHOLDER_EMAILS = {"admin@originliving.app", "admin@originpg.com"}

REQUESTED = "If that login belongs to an owner, manager or staff member, we've emailed a link to create a new password."
ANSWER_SECONDS = 1.0

# Shown by GET /health so a broken mail setup is visible without reading logs. Never holds an address.
last_send = {"failed": False}


# --- token --------------------------------------------------------------------

def new_token(user_id: str) -> str:
    """"<account>.<256 random bits>". The account part only says where to look; it opens nothing."""
    return f"{user_id}.{secrets.token_urlsafe(32)}"


def account_of(token: str) -> Optional[str]:
    match = re.fullmatch(r"([\w-]{1,64})\.[\w-]{43}", (token or "").strip(), re.ASCII)
    return match.group(1) if match else None


def token_hash(token: str, *bound_to: str) -> str:
    """What is stored instead of the token. A changed `bound_to` value makes every older link useless."""
    message = "\0".join(("password-link", token.strip(), *bound_to))
    return hmac.new(settings.SECRET_KEY.encode(), message.encode(), hashlib.sha256).hexdigest()


def invalid_link() -> PGException:
    return PGException(status_code=400, code="LINK_INVALID",
                       message="This link has expired or was already used. Ask for a new one below.")


# --- can this server send the email? --------------------------------------------

def email_problem() -> Optional[str]:
    """Why no email can be sent, with what to do about it. None when a mail service is set up."""
    provider = settings.EMAIL_PROVIDER.strip().upper()
    if settings.is_production and provider not in ("SMTP", "RESEND", "MAILJET", "BREVO") and not settings.mock_email:
        return ("no mail service is set up (EMAIL_PROVIDER), so codes, invites and password links cannot be sent. "
                "Set EMAIL_PROVIDER=BREVO, BREVO_API_KEY and BREVO_FROM_EMAIL (or the SMTP, RESEND or MAILJET "
                "settings) and restart")
    return None


def staff_site() -> str:
    return (settings.STAFF_APP_URL.strip() or settings.APP_URL.strip()).rstrip("/")


def site_problem() -> Optional[str]:
    url = urlparse(staff_site())
    if url.scheme not in ("http", "https") or not url.hostname:
        return "STAFF_APP_URL must be the full address of the staff web app, starting with https://"
    if settings.is_production and (url.scheme != "https" or url.hostname in ("localhost", "127.0.0.1")):
        return ("the address of the staff web app is not set. Set STAFF_APP_URL (or APP_URL) to it, starting with "
                "https://, and restart")
    return None


def setup_problem() -> Optional[str]:
    """Why a password link cannot be sent."""
    return email_problem() or site_problem()


def email_status() -> str:
    if setup_problem():
        return "not_configured"
    return "last_send_failed" if last_send["failed"] else "ok"


def log_email_setup() -> None:
    """One clear line at startup when mail cannot work."""
    if problem := email_problem():
        logger.error("EMAIL IS NOT WORKING: %s.", problem)
    elif problem := site_problem():
        logger.error("PASSWORD LINKS ARE NOT WORKING: %s.", problem)
    elif settings.EMAIL_PROVIDER.strip().upper() == "SMTP" and os.environ.get("RENDER"):
        logger.warning("EMAIL_PROVIDER=SMTP on Render: some Render plans block SMTP, and then every email times out. "
                       "If that happens use EMAIL_PROVIDER=BREVO, RESEND or MAILJET, which are not affected.")


def ensure_email_works(problem: Optional[str] = None) -> None:
    """For screens that promise an email. Depends on the server only, so it says nothing about any account."""
    if problem := problem or email_problem():
        logger.error("EMAIL IS NOT WORKING: %s.", problem)
        raise EmailDeliveryError("Email delivery service is not configured on this server. Please contact whoever set up the app for your PG.")


# --- sending --------------------------------------------------------------------

def link_url(token: str, site: Optional[str] = None) -> str:
    """In the fragment (after "#") the token stays in the browser: it is not part of any request, so it
    cannot end up in web server logs or a Referer header. The page posts it in a request body."""
    return f"{(site or staff_site()).rstrip('/')}/create-password#token={token}"


def send_link(email: str, token: str, *, name: Optional[str] = None, first_time: bool = False,
              site: Optional[str] = None) -> None:
    """Emails the link (to `site`, default the staff web app). Raises if it could not be handed to the mail service."""
    email = email.strip().lower()
    if settings.is_production and email in PLACEHOLDER_EMAILS:
        raise EmailDeliveryError("This login still has a sample email address. Set OWNER_INVITE_EMAIL to the owner's own address and restart.")
    ensure_email_works(site_problem())
    url = link_url(token, site)
    try:
        EmailService().send_password_link(to_email=email, url=url, name=name, first_time=first_time,
                                          valid_hours=settings.INVITE_CODE_HOURS)
    except Exception as exc:
        last_send["failed"] = True
        logger.error("Password link email to %s failed (%s). Check the mail settings on the server.",
                     mask_email(email), type(exc).__name__)
        raise
    last_send["failed"] = False


_background = ThreadPoolExecutor(max_workers=4, thread_name_prefix="password-link")


def in_background(work: Callable[[], object]) -> None:
    def run() -> None:
        try:
            work()
        except EmailDeliveryError as exc:
            logger.error("Password link not sent: %s", exc.message)
        except Exception:
            logger.exception("Password link not sent.")

    _background.submit(run)


async def request_link(identifier: str, work: Callable[[], object]) -> dict:
    """The reply to "email me a link". It is the same, after the same time, for every login name: whether
    there is an account, and everything that follows from that, is only found out in the background."""
    ensure_email_works(site_problem())
    enforce(f"password-link:{identifier}", 1, 60)
    in_background(work)
    await asyncio.sleep(ANSWER_SECONDS)
    return {"valid_hours": settings.INVITE_CODE_HOURS}
