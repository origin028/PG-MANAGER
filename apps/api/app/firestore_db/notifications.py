"""DATA_BACKEND=firestore: resident/admin email notifications for onboarding, self-registration,
and first login. Every send here is best-effort -- a bounced or unconfigured email must never
fail the underlying onboarding/approval/login request, so every call site wraps these in a plain
except-and-log, not a propagated error (unlike the OTP email, which legitimately blocks its flow)."""
from typing import Optional

from app.core.config import settings
from app.core.logging import logger
from app.firestore_db import repo
from app.integrations.email import branded_email_html, get_email_provider


def _build_set_password_link(resident: dict) -> Optional[str]:
    """A single-use link (48 hours) to the page where the resident picks their own password. The token sits
    after "#", so it never reaches a server log. None when the resident has no login yet."""
    from app.firestore_db import staff_links

    user = repo.get_user(resident["user_id"]) if resident.get("user_id") else None
    if not user or not user.get("email"):
        return None
    return staff_links.issue(user, settings.APP_URL)


def _pg_name(resident: dict) -> str:
    return resident.get("property_name") or "your PG"


def _admin_email(company_id: str) -> Optional[str]:
    company = repo.get_company(company_id)
    email = (company or {}).get("email")
    return email.strip() if email else None


def send_resident_welcome_email(resident: dict) -> bool:
    """Login is ready; the resident picks their own password with the code in this email -- sent right
    after onboard_resident or approve_resident links the login. Returns whether it actually sent,
    so the caller can report an accurate invite_sent status back to the owner (matching the
    Postgres path's data.invite_sent, which the add-resident screen reads to show sent/failed)."""
    email = resident.get("email")
    if not email:
        return False
    pg_name = _pg_name(resident)
    try:
        set_password_url = _build_set_password_link(resident)
        if not set_password_url:
            return False
        hours = settings.INVITE_CODE_HOURS
        html = branded_email_html(
            heading=f"Welcome to {pg_name}!",
            lines=[
                f"Hi {resident.get('full_name', 'there')}, your account at {pg_name} is ready.",
                "Use the Smart Group PGs app to view your rent, raise complaints, check the food menu, and more.",
                f"Tap the button below to choose your own password. The link works once, for {hours} hours. "
                "After that, sign in with your mobile number and that password.",
            ],
            pg_name=pg_name,
            cta=("Choose your password", set_password_url),
        )
        get_email_provider().send_email(
            email, f"Welcome to {pg_name} -- your login is ready",
            f"Welcome to {pg_name}! Choose your password here (works once, for {hours} hours): {set_password_url} "
            "Then sign in with your mobile number and that password.",
            body_html=html,
        )
        return True
    except Exception as exc:
        logger.error(f"[notifications] resident welcome email failed for resident {resident.get('id')}: {exc}")
        return False


def send_registration_received_email(resident: dict) -> None:
    """Self-registration submitted -- confirms receipt, pending owner approval."""
    email = resident.get("email")
    if not email:
        return
    pg_name = _pg_name(resident)
    try:
        html = branded_email_html(
            heading="Request received",
            lines=[
                f"Hi {resident.get('full_name', 'there')}, we've received your request to join {pg_name}.",
                "The owner will review it shortly. You'll get another email the moment you're approved, with your login details.",
            ],
            pg_name=pg_name,
        )
        get_email_provider().send_email(
            email, f"Your request to join {pg_name} is received",
            f"We've received your request to join {pg_name}. The owner will review it shortly.",
            body_html=html,
        )
    except Exception as exc:
        logger.error(f"[notifications] registration-received email failed for resident {resident.get('id')}: {exc}")


def send_signup_rejected_email(resident: dict, reason: str) -> None:
    """The owner turned a sign-up down; the app promises them the reason is sent."""
    email = resident.get("email")
    if not email:
        return
    pg_name = _pg_name(resident)
    again = "If you think this is a mistake, contact the PG, or sign up again in the app with the corrected details."
    try:
        html = branded_email_html(
            heading="About your request to join",
            lines=[f"Hi {resident.get('full_name', 'there')}, {pg_name} could not approve your request to join.",
                   f"<b>Reason:</b> {reason}", again],
            pg_name=pg_name,
        )
        get_email_provider().send_email(
            email, f"Your request to join {pg_name}",
            f"{pg_name} could not approve your request to join. Reason: {reason}. {again}", body_html=html,
        )
    except Exception as exc:
        logger.error(f"[notifications] sign-up rejected email failed for resident {resident.get('id')}: {exc}")


def send_kyc_rejected_email(resident: dict, reason: str) -> None:
    """The owner could not accept the ID photos: say why and what to do, so the resident isn't left guessing."""
    email = resident.get("email")
    if not email:
        return
    pg_name = _pg_name(resident)
    todo = "Open the app and send new photos from Complete your KYC. You have a few more days before access is paused."
    try:
        html = branded_email_html(
            heading="Please send your ID photos again",
            lines=[f"Hi {resident.get('full_name', 'there')}, {pg_name} could not accept the ID photos you sent.",
                   f"<b>Reason:</b> {reason}", todo],
            pg_name=pg_name,
        )
        get_email_provider().send_email(
            email, f"{pg_name}: please send your ID photos again",
            f"{pg_name} could not accept the ID photos you sent. Reason: {reason}. {todo}", body_html=html,
        )
    except Exception as exc:
        logger.error(f"[notifications] KYC rejected email failed for resident {resident.get('id')}: {exc}")


def notify_admin_new_signup(resident: dict) -> None:
    """A prospective resident just self-registered and is waiting for approval."""
    from app.firestore_db import ops

    ops.notify_owners(resident.get("company_id", ""), title=f"New sign-up at {_pg_name(resident)}",
                      body=f"{resident.get('full_name', 'Someone')} ({resident.get('phone', '')}) wants to join. Review and approve.",
                      kind="NEW_SIGNUP", link="/manage/approvals", dedupe_key=f"NEW_SIGNUP:{resident.get('property_id')}",
                      property_id=resident.get("property_id"))
    admin_email = _admin_email(resident.get("company_id", ""))
    if not admin_email:
        return
    pg_name = _pg_name(resident)
    try:
        html = branded_email_html(
            heading="New resident request",
            lines=[
                f"<b>{resident.get('full_name', 'Someone')}</b> wants to join <b>{pg_name}</b>.",
                f"<b>Phone:</b> {resident.get('phone', '')}",
                f"<b>Email:</b> {resident.get('email') or '—'}",
                "Open the app's Resident Approvals screen to review and approve or reject this request.",
            ],
            pg_name=pg_name,
        )
        get_email_provider().send_email(
            admin_email, f"New resident request -- {resident.get('full_name', 'Someone')} at {pg_name}",
            f"{resident.get('full_name', 'Someone')} wants to join {pg_name}. Phone: {resident.get('phone', '')}.",
            body_html=html,
        )
    except Exception as exc:
        logger.error(f"[notifications] admin new-signup email failed for resident {resident.get('id')}: {exc}")


def notify_admin_first_login(resident: dict) -> None:
    """One-time: the resident has activated their account (first successful login)."""
    admin_email = _admin_email(resident.get("company_id", ""))
    if not admin_email:
        return
    pg_name = _pg_name(resident)
    try:
        html = branded_email_html(
            heading="Resident activated",
            lines=[
                f"<b>{resident.get('full_name', 'A resident')}</b> has signed in to {pg_name} for the first time.",
                f"<b>Room:</b> {resident.get('room_number') or 'Not assigned yet'}",
            ],
            pg_name=pg_name,
        )
        get_email_provider().send_email(
            admin_email, f"{resident.get('full_name', 'A resident')} has activated their account",
            f"{resident.get('full_name', 'A resident')} has signed in to {pg_name} for the first time.",
            body_html=html,
        )
    except Exception as exc:
        logger.error(f"[notifications] admin first-login email failed for resident {resident.get('id')}: {exc}")
