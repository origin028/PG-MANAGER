import abc
import html
import json
import re
import smtplib
import ssl
from email.message import EmailMessage
from typing import Dict, Optional

import requests

from app.core.config import settings
from app.core.exceptions import BadRequestError, EmailDeliveryError, InternalServerError
from app.core.logging import logger

ALLOWED_DEV_ENVIRONMENTS = {"development", "dev", "demo", "test", "testing", "local"}


def mask_email(email: str) -> str:
    """Masks an email for safe logging and responses (e.g., r***h@example.com)."""
    if not email or "@" not in email:
        return "****"
    user_part, domain = email.split("@", 1)
    if len(user_part) <= 2:
        masked_user = user_part[0] + "*"
    else:
        masked_user = user_part[0] + "*" * (len(user_part) - 2) + user_part[-1]
    return f"{masked_user}@{domain}"


def header_text(value: object) -> str:
    """One safe header line: CR/LF and other control characters (header injection) become spaces."""
    return re.sub(r"[\x00-\x1f\x7f\u0085\u2028\u2029]+", " ", str(value or "")).strip()


def html_text(value: object) -> str:
    """Plain text made safe to place in HTML text or a quoted attribute."""
    return html.escape(str(value if value is not None else ""), quote=True)


def recipient_address(value: str) -> str:
    """Exactly one recipient: rejects lists and control characters that could add more."""
    address = (value or "").strip()
    if not address or re.search(r"[\x00-\x20\x7f,;<>]", address):
        raise BadRequestError("Invalid email address format.")
    return address


class EmailProvider(abc.ABC):
    is_mock: bool = False

    @abc.abstractmethod
    def send_email(
        self,
        to_email: str,
        subject: str,
        body_text: str,
        body_html: Optional[str] = None,
    ) -> bool:
        """Sends an email to the recipient."""
        pass


MOCK_MAIL_LOG_PREFIX = "[mock-mail]"


def mock_mail_log_allowed() -> bool:
    """Whole emails (codes, links) may be logged: only with mock mail, and never when ENVIRONMENT=production,
    whatever else is set (ALLOW_EMAIL_DISABLED_IN_PRODUCTION included)."""
    env = getattr(settings, "ENVIRONMENT", "")
    if not isinstance(env, str) or env.strip().lower() in ("", "production"):
        return False
    return bool(settings.mock_email)


class DevMockEmailProvider(EmailProvider):
    """
    In-memory mock email provider for development and testing.
    Records dispatched emails and OTPs for automated test assertions.
    Never exposes plain secrets in production logs.
    """
    is_mock: bool = True
    _last_sent_emails: Dict[str, dict] = {}
    _last_sent_otps: Dict[str, str] = {}

    def send_email(
        self,
        to_email: str,
        subject: str,
        body_text: str,
        body_html: Optional[str] = None,
        reply_to: Optional[str] = None,
    ) -> bool:
        subject = header_text(subject)
        normalized_email = recipient_address(to_email).lower()
        self._last_sent_emails[normalized_email] = {
            "to": normalized_email,
            "subject": subject,
            "body_text": body_text,
            "body_html": body_html,
        }

        # Extract 6-digit OTP code from body if present
        otp_match = re.search(r"\b\d{6}\b", body_text)
        if otp_match:
            self._last_sent_otps[normalized_email] = otp_match.group(0)

        env = getattr(settings, "ENVIRONMENT", "")
        clean_env = env.strip().lower() if isinstance(env, str) else ""
        masked = mask_email(normalized_email)
        is_debug = bool(getattr(settings, "DEBUG", False))

        if clean_env in ALLOWED_DEV_ENVIRONMENTS and is_debug:
            otp_val = otp_match.group(0) if otp_match else "N/A"
            logger.info(f"[DevMockEmailProvider] [DEV/DEMO MODE] Email sent to {masked} | Subject: '{subject}' | OTP: {otp_val}")
        else:
            logger.info(f"[DevMockEmailProvider] Mock email dispatched to {masked} | Subject: '{subject}'")

        if mock_mail_log_allowed():
            # One JSON line per email, so a test on staging can read codes and links from Cloud Logging.
            logger.info(MOCK_MAIL_LOG_PREFIX + " " + json.dumps(
                {"to": normalized_email, "subject": subject, "body": body_text}, ensure_ascii=False))

        return True

    @classmethod
    def get_last_otp(cls, to_email: str) -> Optional[str]:
        return cls._last_sent_otps.get(to_email.strip().lower())

    @classmethod
    def get_last_email(cls, to_email: str) -> Optional[dict]:
        return cls._last_sent_emails.get(to_email.strip().lower())

    @classmethod
    def clear(cls) -> None:
        cls._last_sent_emails.clear()
        cls._last_sent_otps.clear()


class SMTPEmailProvider(EmailProvider):
    """Production SMTP delivery (Gmail / Google Workspace / any SMTP relay).

    Port 465 uses implicit SSL; any other port uses STARTTLS when SMTP_USE_TLS is true.
    Never logs secrets or OTP codes.
    """

    is_mock: bool = False

    def __init__(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        from_email: Optional[str] = None,
        from_name: Optional[str] = None,
        use_tls: Optional[bool] = None,
    ):
        self.host = host if host is not None else settings.SMTP_HOST
        self.port = port if port is not None else settings.SMTP_PORT
        self.user = username if username is not None else settings.SMTP_USERNAME
        self.password = password if password is not None else settings.SMTP_PASSWORD
        self.from_email = from_email if from_email is not None else settings.SMTP_FROM_EMAIL
        self.from_name = from_name if from_name is not None else settings.SMTP_FROM_NAME
        self.use_tls = use_tls if use_tls is not None else settings.SMTP_USE_TLS

    def send_email(
        self,
        to_email: str,
        subject: str,
        body_text: str,
        body_html: Optional[str] = None,
        reply_to: Optional[str] = None,
    ) -> bool:
        to_email, subject = recipient_address(to_email), header_text(subject)
        reply_to = header_text(reply_to) if reply_to is not None else None
        masked = mask_email(to_email)
        if not self.host or self.host == "localhost":
            logger.error("[SMTP] SMTP_HOST is not configured.")
            raise EmailDeliveryError("Email delivery service host is not configured.")
        if not self.password:
            logger.error("[SMTP] SMTP_PASSWORD is not configured.")
            raise EmailDeliveryError("Failed to send verification email: SMTP password is not configured on the server.")

        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = f"{self.from_name} <{self.from_email}>"
        msg["To"] = to_email.strip()
        if reply_to:
            msg["Reply-To"] = reply_to
        msg.set_content(body_text)
        if body_html:
            msg.add_alternative(body_html, subtype="html")

        context = ssl.create_default_context()
        try:
            if self.port == 465:
                with smtplib.SMTP_SSL(self.host, self.port, timeout=15, context=context) as server:
                    if self.user:
                        server.login(self.user, self.password)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(self.host, self.port, timeout=15) as server:
                    if self.use_tls:
                        server.starttls(context=context)
                    if self.user:
                        server.login(self.user, self.password)
                    server.send_message(msg)
        except smtplib.SMTPAuthenticationError as exc:
            logger.error(f"[SMTP] authentication failed delivering to {masked}: {exc}")
            raise EmailDeliveryError("Failed to send verification email: SMTP authentication failed.") from exc
        except smtplib.SMTPRecipientsRefused as exc:
            logger.error(f"[SMTP] recipient refused {masked}: {exc}")
            raise BadRequestError("Invalid email address. The recipient was refused by the mail server.") from exc
        except Exception as exc:
            logger.error(f"[SMTP] delivery to {masked} via {self.host}:{self.port} failed: {exc}")
            raise EmailDeliveryError(f"Failed to send verification email. SMTP delivery error: {exc}") from exc

        logger.info(f"[SMTP] delivered to {masked} | Subject: '{subject}'")
        return True


class ResendEmailProvider(EmailProvider):
    """HTTP-API delivery via resend.com. Used instead of SMTPEmailProvider when the host blocks
    outbound SMTP ports (25/465/587) -- true of Render's free and standard web services, and most
    PaaS hosts, since raw SMTP is a common spam vector. The API call itself is a normal HTTPS
    request, so it isn't affected by that restriction."""

    is_mock: bool = False

    def __init__(self, api_key: Optional[str] = None, from_email: Optional[str] = None, from_name: Optional[str] = None,
                 reply_to: Optional[str] = None):
        self.api_key = api_key if api_key is not None else settings.RESEND_API_KEY
        self.from_email = from_email if from_email is not None else settings.RESEND_FROM_EMAIL
        self.from_name = from_name if from_name is not None else settings.RESEND_FROM_NAME
        # "From" has to be a domain verified with Resend -- a PG's own gmail.com address can
        # never be verified (nobody can prove ownership of gmail.com), so we send from Resend's
        # shared/sandbox domain and put the PG's real inbox in Reply-To instead: residents still
        # reply straight into the PG's own email.
        self.reply_to = reply_to if reply_to is not None else settings.RESEND_REPLY_TO_EMAIL

    def send_email(
        self,
        to_email: str,
        subject: str,
        body_text: str,
        body_html: Optional[str] = None,
        reply_to: Optional[str] = None,
    ) -> bool:
        to_email, subject = recipient_address(to_email), header_text(subject)
        reply_to = header_text(reply_to) if reply_to is not None else None
        masked = mask_email(to_email)
        if not self.api_key:
            logger.error("[Resend] RESEND_API_KEY is not configured.")
            raise EmailDeliveryError("Email delivery service is not configured.")

        payload = {
            "from": f"{self.from_name} <{self.from_email}>",
            "to": [to_email.strip()],
            "subject": subject,
            "text": body_text,
        }
        if body_html:
            payload["html"] = body_html
        effective_reply_to = reply_to if reply_to is not None else self.reply_to
        if effective_reply_to:
            payload["reply_to"] = [effective_reply_to]

        try:
            resp = requests.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json=payload, timeout=15,
            )
        except Exception as exc:
            logger.error(f"[Resend] delivery to {masked} failed: {exc}")
            raise EmailDeliveryError(f"Failed to send email. Resend delivery error: {exc}") from exc

        if resp.status_code >= 400:
            logger.error(f"[Resend] delivery to {masked} failed: {resp.status_code} {resp.text[:300]}")
            raise EmailDeliveryError(f"Failed to send email. Resend returned {resp.status_code}.")

        logger.info(f"[Resend] delivered to {masked} | Subject: '{subject}'")
        return True


class MailjetEmailProvider(EmailProvider):
    """HTTP-API delivery via mailjet.com. Verifies a single sender *address* via a confirmation
    link -- no DNS/domain ownership needed -- so a PG's own gmail.com address can be the real
    "From", unlike Resend which needs a verified domain."""

    is_mock: bool = False

    def __init__(self, api_key: Optional[str] = None, secret_key: Optional[str] = None,
                 from_email: Optional[str] = None, from_name: Optional[str] = None,
                 reply_to: Optional[str] = None):
        self.api_key = api_key if api_key is not None else settings.MAILJET_API_KEY
        self.secret_key = secret_key if secret_key is not None else settings.MAILJET_SECRET_KEY
        self.from_email = from_email if from_email is not None else settings.MAILJET_FROM_EMAIL
        self.from_name = from_name if from_name is not None else settings.MAILJET_FROM_NAME
        self.reply_to = reply_to if reply_to is not None else settings.MAILJET_REPLY_TO_EMAIL

    def send_email(
        self,
        to_email: str,
        subject: str,
        body_text: str,
        body_html: Optional[str] = None,
        reply_to: Optional[str] = None,
    ) -> bool:
        to_email, subject = recipient_address(to_email), header_text(subject)
        reply_to = header_text(reply_to) if reply_to is not None else None
        masked = mask_email(to_email)
        if not self.api_key or not self.secret_key:
            logger.error("[Mailjet] MAILJET_API_KEY/MAILJET_SECRET_KEY are not configured.")
            raise EmailDeliveryError("Email delivery service is not configured.")

        message = {
            "From": {"Email": self.from_email, "Name": self.from_name},
            "To": [{"Email": to_email.strip()}],
            "Subject": subject,
            "TextPart": body_text,
        }
        if body_html:
            message["HTMLPart"] = body_html
        effective_reply_to = reply_to if reply_to is not None else self.reply_to
        if effective_reply_to:
            message["ReplyTo"] = {"Email": effective_reply_to}

        try:
            resp = requests.post(
                "https://api.mailjet.com/v3.1/send",
                auth=(self.api_key, self.secret_key),
                json={"Messages": [message]}, timeout=15,
            )
        except Exception as exc:
            logger.error(f"[Mailjet] delivery to {masked} failed: {exc}")
            raise EmailDeliveryError(f"Failed to send email. Mailjet delivery error: {exc}") from exc

        if resp.status_code >= 400:
            logger.error(f"[Mailjet] delivery to {masked} failed: {resp.status_code} {resp.text[:300]}")
            raise EmailDeliveryError(f"Failed to send email. Mailjet returned {resp.status_code}.")

        logger.info(f"[Mailjet] delivered to {masked} | Subject: '{subject}'")
        return True


class BrevoEmailProvider(EmailProvider):
    """HTTP-API delivery via brevo.com (formerly Sendinblue). Free tier: 300 emails/day."""

    is_mock: bool = False

    def __init__(self, api_key: Optional[str] = None, from_email: Optional[str] = None,
                 from_name: Optional[str] = None, reply_to: Optional[str] = None):
        self.api_key = api_key if api_key is not None else settings.BREVO_API_KEY
        self.from_email = from_email if from_email is not None else settings.BREVO_FROM_EMAIL
        self.from_name = from_name if from_name is not None else settings.BREVO_FROM_NAME
        self.reply_to = reply_to if reply_to is not None else settings.BREVO_REPLY_TO_EMAIL

    def send_email(
        self,
        to_email: str,
        subject: str,
        body_text: str,
        body_html: Optional[str] = None,
        reply_to: Optional[str] = None,
    ) -> bool:
        to_email, subject = recipient_address(to_email), header_text(subject)
        reply_to = header_text(reply_to) if reply_to is not None else None
        masked = mask_email(to_email)
        if not self.api_key:
            logger.error("[Brevo] BREVO_API_KEY is not configured.")
            raise EmailDeliveryError("Email delivery service is not configured.")

        payload = {
            "sender": {"email": self.from_email, "name": self.from_name},
            "to": [{"email": to_email.strip()}],
            "subject": subject,
            "textContent": body_text,
        }
        if body_html:
            payload["htmlContent"] = body_html
        effective_reply_to = reply_to if reply_to is not None else self.reply_to
        if effective_reply_to:
            payload["replyTo"] = {"email": effective_reply_to}

        try:
            resp = requests.post(
                "https://api.brevo.com/v3/smtp/email",
                headers={"api-key": self.api_key, "Content-Type": "application/json"},
                json=payload, timeout=15,
            )
        except Exception as exc:
            logger.error(f"[Brevo] delivery to {masked} failed: {exc}")
            raise EmailDeliveryError(f"Failed to send email. Brevo delivery error: {exc}") from exc

        if resp.status_code >= 400:
            logger.error(f"[Brevo] delivery to {masked} failed: {resp.status_code} {resp.text[:300]}")
            raise EmailDeliveryError(f"Failed to send email. Brevo returned {resp.status_code}.")

        logger.info(f"[Brevo] delivered to {masked} | Subject: '{subject}'")
        return True


class NoEmailProvider(EmailProvider):
    """Production without a mail service (ALLOW_EMAIL_DISABLED_IN_PRODUCTION): every send fails out loud,
    so nobody is told that a code or an invite is on its way."""

    def send_email(self, to_email: str, subject: str, body_text: str, body_html: Optional[str] = None,
                   reply_to: Optional[str] = None) -> bool:
        logger.error("Email NOT sent: no mail service is set up. Set EMAIL_PROVIDER and its settings, then restart.")
        raise EmailDeliveryError("Email delivery service is not configured on this server. Please contact whoever set up the app for your PG.")


def get_email_provider() -> EmailProvider:
    """Returns the configured real provider, or the in-memory mock outside production."""
    provider = (settings.EMAIL_PROVIDER or "").strip().upper()
    if provider == "SMTP":
        return SMTPEmailProvider()
    if provider == "RESEND":
        return ResendEmailProvider()
    if provider == "MAILJET":
        return MailjetEmailProvider()
    if provider == "BREVO":
        return BrevoEmailProvider()
    return DevMockEmailProvider() if settings.mock_email else NoEmailProvider()


def branded_email_html(*, heading: str, lines: list[str], pg_name: str, cta: Optional[tuple] = None) -> str:
    """A clean, email-client-safe HTML template branded with the PG's name. `lines` are rendered
    as paragraphs in order; `cta` is an optional (label, url) button.

    Every value is plain text and is escaped here, so callers must not escape. The one exception is
    the attribute-free pair <b>...</b> in `lines`, which is kept as bold."""
    heading, pg_name = html_text(heading), html_text(pg_name)
    safe_lines = [re.sub(r"&lt;b&gt;(.*?)&lt;/b&gt;", r"<b>\1</b>", html_text(line), flags=re.S) for line in lines]
    body_parts = "".join(f'<p style="margin:0 0 16px;color:#3a3a3a;font-size:15px;line-height:1.6;">{line}</p>' for line in safe_lines)
    cta_html = ""
    if cta and re.match(r"https?://", str(cta[1]), re.I):  # never javascript:, data:, ...
        label, url = html_text(cta[0]), html_text(cta[1])
        cta_html = (
            f'<p style="margin:28px 0 0;"><a href="{url}" '
            f'style="background:#141414;color:#ffffff;text-decoration:none;padding:12px 24px;'
            f'border-radius:8px;font-size:14px;font-weight:600;display:inline-block;">{label}</a></p>'
        )
    return f"""\
<!DOCTYPE html>
<html>
<body style="margin:0;padding:0;background:#f4f1ec;font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f1ec;padding:32px 0;">
    <tr><td align="center">
      <table role="presentation" width="480" cellpadding="0" cellspacing="0" style="background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid #e8e4db;">
        <tr><td style="background:#141414;padding:24px 32px;">
          <p style="margin:0;color:#ffffff;font-size:18px;font-weight:700;letter-spacing:-0.2px;">{pg_name}</p>
        </td></tr>
        <tr><td style="padding:32px;">
          <h1 style="margin:0 0 20px;color:#141414;font-size:21px;font-weight:700;">{heading}</h1>
          {body_parts}
          {cta_html}
        </td></tr>
        <tr><td style="padding:20px 32px;border-top:1px solid #efece5;">
          <p style="margin:0;color:#9a9a9a;font-size:12px;">Sent by {pg_name}. Deployed by Origin.</p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>"""
