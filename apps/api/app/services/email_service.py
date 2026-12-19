import re
import unicodedata
from typing import Optional
from app.integrations.email import EmailProvider, get_email_provider, html_text


def _greeting_name(name: Optional[str]) -> str:
    """The name to greet an UNPROVEN address with. Mail apps turn bare domains into links even in
    plain text, so anything that is not simply a person's name is left out."""
    clean = " ".join((name or "").split())
    is_name = all(c in " .'’()-" or unicodedata.category(c)[0] in "LM" for c in clean)
    if len(clean) > 60 or not is_name or re.search(r"[^\s.]{2,}\.[^\s.]", clean):
        return ""
    return clean


class EmailService:
    def __init__(self, provider: Optional[EmailProvider] = None):
        self.provider = provider or get_email_provider()

    @staticmethod
    def _render_email_html(
        title: str,
        greeting: str,
        purpose_desc: str,
        otp: str,
        security_warning: str,
        footer_note: str,
        validity: str = "Valid for 10 minutes only",
        button: Optional[tuple[str, str]] = None,
    ) -> str:
        """Renders responsive branded HTML email template for SMART GROUP PG'S OTP delivery.

        Arguments are plain text; everything is escaped here, so callers must not escape."""
        title, greeting, purpose_desc, otp, security_warning, footer_note, validity = (
            html_text(v) for v in (title, greeting, purpose_desc, otp, security_warning, footer_note, validity)
        )
        # The code box and the warning only appear when there is a code / warning (plain notices have neither).
        code_box = f"""              <div style="background-color: #f8fafc; border: 2px dashed #93c5fd; border-radius: 8px; padding: 24px 16px; text-align: center; margin: 0 0 24px 0;">
                <div style="font-size: 11px; text-transform: uppercase; letter-spacing: 1.5px; color: #64748b; margin-bottom: 8px; font-weight: 600;">Your Verification Code</div>
                <div style="font-size: 38px; font-weight: 800; letter-spacing: 8px; color: #1e3a8a; font-family: 'Courier New', Courier, monospace;">{otp}</div>
                <div style="margin-top: 10px; font-size: 13px; font-weight: 600; color: #dc2626;">⏱ {validity}</div>
              </div>
""" if otp else ""
        warn_box = f"""              <div style="background-color: #fef2f2; border-left: 4px solid #ef4444; border-radius: 4px; padding: 14px 16px; margin: 0 0 24px 0;">
                <p style="margin: 0; color: #991b1b; font-size: 13px; line-height: 1.5; font-weight: 500;">
                  <strong>⚠️ Security Warning:</strong> {security_warning}
                </p>
              </div>
""" if security_warning else ""
        button_box = ""
        if button:
            label, url = (html_text(v) for v in button)
            button_box = f"""              <p style="margin: 0 0 20px 0; text-align: center;">
                <a href="{url}" style="display: inline-block; background-color: #0B6B63; color: #ffffff; text-decoration: none; padding: 14px 28px; border-radius: 8px; font-size: 16px; font-weight: 600;">{label}</a>
              </p>
              <p style="margin: 0 0 24px 0; color: #64748b; font-size: 12px; line-height: 1.5;">If the button doesn't work, copy this address into your browser:<br><span style="word-break: break-all;">{url}</span></p>
"""
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{title}</title>
</head>
<body style="margin: 0; padding: 0; background-color: #f1f5f9; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color: #f1f5f9; padding: 40px 15px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" style="max-width: 540px; background-color: #ffffff; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.1), 0 2px 4px -1px rgba(0, 0, 0, 0.06); border: 1px solid #e2e8f0;" cellspacing="0" cellpadding="0">
          <tr>
            <td style="background: linear-gradient(135deg, #0B6B63 0%, #14998B 100%); padding: 30px 24px; text-align: center;">
              <h1 style="margin: 0; color: #ffffff; font-size: 22px; font-weight: 700; letter-spacing: 0.5px;">SMART GROUP PG'S</h1>
              <p style="margin: 6px 0 0 0; color: #ccfbf1; font-size: 13px; font-weight: 500; text-transform: uppercase; letter-spacing: 1px;">Smart Living &amp; Residence Management</p>
            </td>
          </tr>
          <tr>
            <td style="padding: 32px 28px;">
              <h2 style="margin: 0 0 16px 0; color: #0f172a; font-size: 18px; font-weight: 600;">{title}</h2>
              <p style="margin: 0 0 14px 0; color: #334155; font-size: 15px; line-height: 1.5;">{greeting}</p>
              <p style="margin: 0 0 24px 0; color: #475569; font-size: 14px; line-height: 1.6;">{purpose_desc}</p>
{code_box}{button_box}{warn_box}              <p style="margin: 0; color: #64748b; font-size: 13px; line-height: 1.5;">{footer_note}</p>
            </td>
          </tr>
          <tr>
            <td style="background-color: #f8fafc; border-top: 1px solid #e2e8f0; padding: 20px 24px; text-align: center;">
              <p style="margin: 0 0 4px 0; color: #64748b; font-size: 12px; font-weight: 500;">SMART GROUP PG'S</p>
              <p style="margin: 0; color: #94a3b8; font-size: 11px;">This is an automated system notification. Please do not reply to this email.</p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

    def send_registration_otp(
        self,
        to_email: str,
        otp: str,
        full_name: Optional[str] = None,
    ) -> bool:
        """Dispatches 6-digit registration verification OTP via email."""
        full_name = _greeting_name(full_name)
        name_greeting = f"Hello {full_name}," if full_name else "Hello,"
        title = "Resident Registration Verification Code"
        subject = "SMART GROUP PG'S — Resident Registration Verification Code"
        purpose_desc = (
            "Thank you for registering with Smart Group PGs. "
            "Please use the one-time verification code (OTP) below to verify your email address and submit your registration application."
        )
        security_warning = (
            "Never share this OTP with anyone, including PG managers, caretakers, or staff. "
            "Smart Group PGs team members will NEVER ask for your verification code."
        )
        footer_note = "If you did not initiate this resident registration, please disregard this email safely."

        body_text = (
            f"=================================================================\n"
            f"                    SMART GROUP PG'S\n"
            f"           Smart Living & Residence Management\n"
            f"=================================================================\n\n"
            f"{title}\n\n"
            f"{name_greeting}\n\n"
            f"{purpose_desc}\n\n"
            f"-----------------------------------------------------------------\n"
            f"YOUR VERIFICATION CODE:  {otp}\n"
            f"-----------------------------------------------------------------\n"
            f"(Valid for 10 minutes only)\n\n"
            f"SECURITY WARNING:\n"
            f"{security_warning}\n\n"
            f"{footer_note}\n\n"
            f"-----------------------------------------------------------------\n"
            f"SMART GROUP PG'S\n"
            f"This is an automated system notification. Please do not reply.\n"
            f"=================================================================\n"
        )

        body_html = self._render_email_html(
            title=title,
            greeting=name_greeting,
            purpose_desc=purpose_desc,
            otp=otp,
            security_warning=security_warning,
            footer_note=footer_note,
        )

        return self.provider.send_email(
            to_email=to_email,
            subject=subject,
            body_text=body_text,
            body_html=body_html,
        )

    def send_login_otp(
        self,
        to_email: str,
        otp: str,
        full_name: Optional[str] = None,
    ) -> bool:
        """Dispatches 6-digit mobile login OTP via email."""
        name_greeting = f"Hello {full_name}," if full_name else "Hello,"
        title = "Resident Login Verification Code"
        subject = "SMART GROUP PG'S — Resident Login Verification Code"
        purpose_desc = (
            "A login request was initiated for your Smart Group PGs resident account. "
            "Please use the one-time verification code (OTP) below to securely authenticate into your resident portal."
        )
        security_warning = (
            "Never share this OTP with anyone, including PG managers, caretakers, or staff. "
            "Smart Group PGs team members will NEVER ask for your verification code."
        )
        footer_note = (
            "If you did not request this verification code, please secure your account immediately "
            "and inform your PG administrator."
        )

        body_text = (
            f"=================================================================\n"
            f"                    SMART GROUP PG'S\n"
            f"           Smart Living & Residence Management\n"
            f"=================================================================\n\n"
            f"{title}\n\n"
            f"{name_greeting}\n\n"
            f"{purpose_desc}\n\n"
            f"-----------------------------------------------------------------\n"
            f"YOUR VERIFICATION CODE:  {otp}\n"
            f"-----------------------------------------------------------------\n"
            f"(Valid for 10 minutes only)\n\n"
            f"SECURITY WARNING:\n"
            f"{security_warning}\n\n"
            f"{footer_note}\n\n"
            f"-----------------------------------------------------------------\n"
            f"SMART GROUP PG'S\n"
            f"This is an automated system notification. Please do not reply.\n"
            f"=================================================================\n"
        )

        body_html = self._render_email_html(
            title=title,
            greeting=name_greeting,
            purpose_desc=purpose_desc,
            otp=otp,
            security_warning=security_warning,
            footer_note=footer_note,
        )

        return self.provider.send_email(
            to_email=to_email,
            subject=subject,
            body_text=body_text,
            body_html=body_html,
        )

    def send_admin_registration_super_key(
        self,
        to_email: str,
        super_key: str,
        business_name: Optional[str] = None,
    ) -> bool:
        """Dispatches 6-digit Admin Registration Super Key via email."""
        name_greeting = f"Hello Administrator ({business_name})," if business_name else "Hello Administrator,"
        title = "Admin Registration Super Key"
        subject = "SMART GROUP PG'S — Admin Registration Super Key"
        purpose_desc = (
            "Thank you for registering your property business on SMART GROUP PG'S Admin & Owner Portal. "
            "Please use the 6-digit Super Key below to verify your administrative ownership and activate your organization account."
        )
        security_warning = (
            "This Super Key grants full administrative control over properties, tenant records, and financials. "
            "Never disclose this code to anyone. Our support staff will never ask for your Super Key."
        )
        footer_note = "If you did not register this business account, please contact security immediately."

        body_text = (
            f"=================================================================\n"
            f"                    SMART GROUP PG'S\n"
            f"           Admin & Owner Management Console\n"
            f"=================================================================\n\n"
            f"{title}\n\n"
            f"{name_greeting}\n\n"
            f"{purpose_desc}\n\n"
            f"-----------------------------------------------------------------\n"
            f"YOUR SUPER KEY:  {super_key}\n"
            f"-----------------------------------------------------------------\n"
            f"(Valid for 10 minutes only)\n\n"
            f"SECURITY WARNING:\n"
            f"{security_warning}\n\n"
            f"{footer_note}\n\n"
            f"-----------------------------------------------------------------\n"
            f"SMART GROUP PG'S\n"
            f"This is an automated system notification. Please do not reply.\n"
            f"=================================================================\n"
        )

        body_html = self._render_email_html(
            title=title,
            greeting=name_greeting,
            purpose_desc=purpose_desc,
            otp=super_key,
            security_warning=security_warning,
            footer_note=footer_note,
        )

        return self.provider.send_email(
            to_email=to_email,
            subject=subject,
            body_text=body_text,
            body_html=body_html,
        )

    def send_admin_login_super_key(
        self,
        to_email: str,
        super_key: str,
        admin_name: Optional[str] = None,
    ) -> bool:
        """Dispatches 6-digit Admin Login Super Key 2FA via email."""
        name_greeting = f"Hello {admin_name}," if admin_name else "Hello Administrator,"
        title = "Admin Login 2FA — Super Key"
        subject = "SMART GROUP PG'S — Admin Login 2FA Super Key"
        purpose_desc = (
            "A login request was initiated for your SMART GROUP PG'S Admin / Owner account. "
            "Please enter the mandatory two-factor authentication Super Key below to complete your sign-in."
        )
        security_warning = (
            "This Super Key authorizes administrative session access to your PG management system. "
            "Never share this code with anyone. If you did not attempt to log in, please reset your password immediately."
        )
        footer_note = "If you did not request this login verification, your password may be compromised."

        body_text = (
            f"=================================================================\n"
            f"                    SMART GROUP PG'S\n"
            f"           Admin & Owner Management Console\n"
            f"=================================================================\n\n"
            f"{title}\n\n"
            f"{name_greeting}\n\n"
            f"{purpose_desc}\n\n"
            f"-----------------------------------------------------------------\n"
            f"YOUR SUPER KEY 2FA:  {super_key}\n"
            f"-----------------------------------------------------------------\n"
            f"(Valid for 10 minutes only)\n\n"
            f"SECURITY WARNING:\n"
            f"{security_warning}\n\n"
            f"{footer_note}\n\n"
            f"-----------------------------------------------------------------\n"
            f"SMART GROUP PG'S\n"
            f"This is an automated system notification. Please do not reply.\n"
            f"=================================================================\n"
        )

        body_html = self._render_email_html(
            title=title,
            greeting=name_greeting,
            purpose_desc=purpose_desc,
            otp=super_key,
            security_warning=security_warning,
            footer_note=footer_note,
        )

        return self.provider.send_email(
            to_email=to_email,
            subject=subject,
            body_text=body_text,
            body_html=body_html,
        )


    def send_resident_approval_notification(
        self,
        to_email: str,
        resident_name: str,
        property_name: str,
        room_number: Optional[str] = None,
        bed_number: Optional[str] = None,
    ) -> bool:
        """Dispatches an email notification when a resident's registration is approved."""
        name_greeting = f"Hello {resident_name},"
        title = "Registration Approved!"
        subject = f"Registration Approved — Welcome to {property_name}!"
        room_info = f"Room {room_number}" if room_number else "Your room allocation is confirmed."
        if bed_number:
            room_info += f", Bed {bed_number}"
        purpose_desc = (
            f"Great news! Your registration application for {property_name} has been approved by the property administrator. "
            f"{room_info} You can now log in to the Resident Mobile App using your registered phone number and email OTP."
        )
        security_warning = (
            "Open the Resident Mobile App, enter your registered phone number, and log in using the email OTP sent to your inbox."
        )
        footer_note = "If you have any questions, please contact the PG management team."

        body_text = (
            f"=================================================================\n"
            f"                    {property_name}\n"
            f"=================================================================\n\n"
            f"{title}\n\n"
            f"{name_greeting}\n\n"
            f"{purpose_desc}\n\n"
            f"NEXT STEPS:\n"
            f"{security_warning}\n\n"
            f"{footer_note}\n\n"
            f"=================================================================\n"
        )
        body_html = self._render_email_html(
            title=title,
            greeting=name_greeting,
            purpose_desc=purpose_desc,
            otp="APPROVED",
            security_warning=security_warning,
            footer_note=footer_note,
        )
        return self.provider.send_email(
            to_email=to_email,
            subject=subject,
            body_text=body_text,
            body_html=body_html,
        )

    def send_resident_rejection_notification(
        self,
        to_email: str,
        resident_name: str,
        property_name: str,
        reason: str,
    ) -> bool:
        """Dispatches an email notification when a resident's registration is rejected."""
        name_greeting = f"Hello {resident_name},"
        title = "Registration Update"
        subject = f"Registration Update — {property_name}"
        purpose_desc = (
            f"Thank you for your interest in {property_name}. After review, your registration could not be approved at this time.\n\n"
            f"Reason: {reason}"
        )
        security_warning = (
            "If you believe this decision was made in error or would like to submit corrected documentation, "
            "please contact the property administrator."
        )
        footer_note = "PG Management Administration"

        body_text = (
            f"=================================================================\n"
            f"                    {property_name}\n"
            f"=================================================================\n\n"
            f"{title}\n\n"
            f"{name_greeting}\n\n"
            f"{purpose_desc}\n\n"
            f"NOTE:\n"
            f"{security_warning}\n\n"
            f"{footer_note}\n\n"
            f"=================================================================\n"
        )
        body_html = self._render_email_html(
            title=title,
            greeting=name_greeting,
            purpose_desc=purpose_desc,
            otp="REJECTED",
            security_warning=security_warning,
            footer_note=footer_note,
        )
        return self.provider.send_email(
            to_email=to_email,
            subject=subject,
            body_text=body_text,
            body_html=body_html,
        )

    def send_notice(self, to_email: str, subject: str, title: str, name: Optional[str], message: str, footer_note: str = "") -> bool:
        """Plain notice (no code): reminders, access changes."""
        greeting = f"Hello {name}," if name else "Hello,"
        body_text = f"{title}\n\n{greeting}\n\n{message}\n\n{footer_note}\n"
        body_html = self._render_email_html(title=title, greeting=greeting, purpose_desc=message, otp="",
                                            security_warning="", footer_note=footer_note)
        return self.provider.send_email(to_email=to_email, subject=subject, body_text=body_text, body_html=body_html)

    def send_account_invite(
        self,
        to_email: str,
        otp: str,
        name: Optional[str],
        pg_name: str,
        phone: Optional[str],
        set_password_url: str,
        valid_hours: int,
    ) -> bool:
        """Welcome email for a resident added by the owner: a one-time code to set their own password."""
        greeting = f"Hello {name}," if name else "Hello,"
        title = f"Welcome to {pg_name}"
        subject = f"Welcome to {pg_name}: set your password"
        login_ids = f"this email address or your phone number ({phone})" if phone else "this email address"
        purpose_desc = (
            f"Your account at {pg_name} is ready. To sign in for the first time, open {set_password_url} "
            f"(or tap 'Set or forgot password' in the app), enter this email address and the code below, "
            f"then choose your own password. After that, sign in with {login_ids} and your password."
        )
        security_warning = "Never share this code. The PG staff will never ask you for it."
        footer_note = f"The code works for {valid_hours} hours. If it has expired, ask for a new one on the same screen."
        body_text = (
            f"{title}\n\n{greeting}\n\n{purpose_desc}\n\n"
            f"YOUR CODE: {otp}\n(valid for {valid_hours} hours)\n\n{security_warning}\n{footer_note}\n"
        )
        body_html = self._render_email_html(
            title=title, greeting=greeting, purpose_desc=purpose_desc, otp=otp,
            security_warning=security_warning, footer_note=footer_note, validity=f"Valid for {valid_hours} hours",
        )
        return self.provider.send_email(to_email=to_email, subject=subject, body_text=body_text, body_html=body_html)

    def send_password_link(self, to_email: str, url: str, name: Optional[str], first_time: bool, valid_hours: int) -> bool:
        """To an owner, manager or staff member: the one-time link to choose their password."""
        name = _greeting_name(name)
        greeting = f"Hello {name}," if name and not first_time else "Hello,"
        if first_time:
            title = subject = "Create your password"
            purpose_desc = (
                "Your owner account is ready. Choose your own password to open it: nobody else knows it or can see it, "
                f"and any password the account had before stops working. You will sign in with {to_email}."
            )
        else:
            title = subject = "Set a new password"
            purpose_desc = (f"Someone asked for a new password for the login {to_email}. Use the button below to choose one. "
                            "You will be signed out on all devices.")
        security_warning = "This link opens your account. Don't forward this email to anyone; nobody from our team will ask for it."
        footer_note = (f"The link works once, for {valid_hours} hours, and only the newest email works. If it has expired, open "
                       "it anyway and ask for a new one there.")
        if not first_time:
            footer_note += " If you didn't ask for this, ignore this email: your password stays the same."
        body_text = (
            f"SMART GROUP PG'S\n\n{title}\n\n{greeting}\n\n{purpose_desc}\n\n"
            f"Open this link to choose your password:\n{url}\n\n{security_warning}\n\n{footer_note}\n"
        )
        body_html = self._render_email_html(
            title=title, greeting=greeting, purpose_desc=purpose_desc, otp="", security_warning=security_warning,
            footer_note=footer_note, button=("Create my password", url),
        )
        return self.provider.send_email(to_email=to_email, subject=f"SMART GROUP PG'S: {subject}",
                                        body_text=body_text, body_html=body_html)

    def send_password_change_otp(
        self,
        to_email: str,
        otp: str,
        admin_name: Optional[str] = None,
    ) -> bool:
        """Dispatches 6-digit Admin Password Change Verification OTP via email."""
        name_greeting = f"Hello {admin_name}," if admin_name else "Hello,"
        title = "Your code to set a new password"
        subject = "Your code to set a new password"
        purpose_desc = (
            "Someone asked to set a new password for your account. "
            "Enter the 6-digit code below in the app, then choose your new password."
        )
        security_warning = "Never share this code with anyone. Staff will never ask you for it."
        footer_note = "If you did not request a password change, please ignore this email. Your current password remains secure."

        body_text = (
            f"=================================================================\n"
            f"                    PG MANAGEMENT CONSOLE\n"
            f"=================================================================\n\n"
            f"{title}\n\n"
            f"{name_greeting}\n\n"
            f"{purpose_desc}\n\n"
            f"-----------------------------------------------------------------\n"
            f"YOUR VERIFICATION CODE:  {otp}\n"
            f"-----------------------------------------------------------------\n"
            f"(Valid for 10 minutes only)\n\n"
            f"SECURITY WARNING:\n"
            f"{security_warning}\n\n"
            f"{footer_note}\n\n"
            f"-----------------------------------------------------------------\n"
            f"This is an automated system notification. Please do not reply.\n"
            f"=================================================================\n"
        )

        body_html = self._render_email_html(
            title=title,
            greeting=name_greeting,
            purpose_desc=purpose_desc,
            otp=otp,
            security_warning=security_warning,
            footer_note=footer_note,
        )

        return self.provider.send_email(
            to_email=to_email,
            subject=subject,
            body_text=body_text,
            body_html=body_html,
        )
