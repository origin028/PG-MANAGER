"""Email templates escape what people type, owner keys published in git are refused, request bodies are capped."""
import hashlib
from pathlib import Path

import pytest

from app.core import http as http_module
from app.core.exceptions import BadRequestError
from app.integrations.email import DevMockEmailProvider, SMTPEmailProvider, branded_email_html
from app.services.email_service import EmailService
from tests.test_security_hardening import prod

LINK = '<a href="https://evil.example">Verify</a>'


# ---- 13: HTML escaping and header injection
def test_branded_template_escapes_every_field():
    out = branded_email_html(heading=LINK, lines=[LINK, "<b>Phone:</b> 98", '<b onclick="x">no</b>'], pg_name=LINK,
                             cta=("<i>go</i>", 'https://ok.example/?a=1&b="2'))
    assert "evil.example\"" not in out and "<a href=\"https://evil" not in out
    assert out.count("&lt;a href=&quot;https://evil.example&quot;&gt;") == 4  # heading, line, header, footer
    assert "<b>Phone:</b> 98" in out and "<b onclick" not in out
    assert "<i>" not in out and 'href="https://ok.example/?a=1&amp;b=&quot;2"' in out


def test_branded_template_drops_buttons_that_are_not_web_links():
    assert "javascript:" not in branded_email_html(heading="h", lines=[], pg_name="p", cta=("go", "javascript:alert(1)"))


@pytest.mark.parametrize("send", [
    lambda s: s.send_login_otp("x@example.com", "123456", LINK),
    lambda s: s.send_resident_approval_notification("x@example.com", LINK, LINK, LINK, LINK),
    lambda s: s.send_resident_rejection_notification("x@example.com", LINK, LINK, LINK),
    lambda s: s.send_notice("x@example.com", "s", LINK, LINK, LINK, LINK),
    lambda s: s.send_account_invite("x@example.com", "123456", LINK, LINK, LINK, "https://ok.example", 48),
    lambda s: s.send_admin_registration_super_key("x@example.com", "123456", LINK),
])
def test_service_templates_escape_html_but_not_plain_text(send):
    send(EmailService(DevMockEmailProvider()))
    mail = DevMockEmailProvider.get_last_email("x@example.com")
    assert "<a " not in mail["body_html"] and "&lt;a " in mail["body_html"]
    assert LINK in mail["body_text"] and "&lt;" not in mail["body_text"]


@pytest.mark.parametrize("name,shown", [("Asha D'Souza", True), ("K. Ramesh", True), ("आशा", True),
                                        (LINK, False), ("win at evil.example", False), ("https://evil.example", False)])
def test_registration_code_mail_only_greets_real_names(name, shown):
    EmailService(DevMockEmailProvider()).send_registration_otp("x@example.com", "123456", name)
    mail = DevMockEmailProvider.get_last_email("x@example.com")
    assert (name in mail["body_text"]) is shown
    assert "evil" not in mail["body_text"] + mail["body_html"]


def test_subject_and_recipient_cannot_inject_headers(monkeypatch):
    sent = []

    class Server:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self, **k): pass
        def login(self, *a): pass
        def send_message(self, msg): sent.append(msg)

    monkeypatch.setattr("smtplib.SMTP", Server)
    smtp = SMTPEmailProvider(host="smtp.example.com", port=587)
    smtp.send_email("a@example.com", "New sign-up at X\r\nBcc: v@example.com", "hi")
    assert sent[0]["Subject"] == "New sign-up at X Bcc: v@example.com" and sent[0]["Bcc"] is None
    for bad in ("a@example.com,b@example.com", "a@example.com\r\nBcc: b@example.com"):
        with pytest.raises(BadRequestError):
            smtp.send_email(bad, "s", "hi")
    assert len(sent) == 1


# ---- 70: published owner key
LEAKED_HASH = "4a9cf98caf4de59247a8cad40229adaf500b9ef1aaedca7cad460b002fef649f"


def test_production_refuses_published_owner_keys(monkeypatch):
    for override in ({"ADMIN_REGISTRATION_SUPER_KEY": "dev-owner-key"},
                     {"ADMIN_REGISTRATION_SUPER_KEY": " Dev-Owner-Key "},
                     {"ADMIN_REGISTRATION_SUPER_KEY": "", "ADMIN_REGISTRATION_SUPER_KEY_HASH": LEAKED_HASH.upper()},
                     {"ADMIN_REGISTRATION_SUPER_KEY": "fine-key", "ADMIN_REGISTRATION_SUPER_KEY_HASH": LEAKED_HASH}):
        with pytest.raises(Exception, match="published in the source repository"):
            prod(monkeypatch, **override)
    assert prod(monkeypatch, ADMIN_REGISTRATION_SUPER_KEY="fine-key", ADMIN_REGISTRATION_SUPER_KEY_HASH="").is_production


def test_old_default_key_is_not_in_the_tests():
    for path in Path(__file__).parent.glob("*.py"):
        for word in path.read_text().replace('"', " ").replace("'", " ").split():
            assert hashlib.sha256(word.upper().encode()).hexdigest() != LEAKED_HASH, path.name


# ---- 72: body cap
def test_declared_oversize_is_refused_with_the_usual_error_shape(client):
    r = client.post("/api/v1/auth/login", content=b"x" * (http_module.DEFAULT_MAX_BODY + 1),
                    headers={"Content-Type": "application/json", "Origin": "http://localhost:8081"})
    assert r.status_code == 413 and r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert r.headers["x-request-id"] and r.headers["access-control-allow-origin"] == "http://localhost:8081"


@pytest.mark.parametrize("path,ctype,limit", [
    ("/api/v1/auth/login", "application/json", http_module.DEFAULT_MAX_BODY),
    ("/api/v1/auth/resident/register/otp/request", "application/json", http_module.DEFAULT_MAX_BODY),
    ("/api/v1/auth/resident/register/otp/request", "multipart/form-data; boundary=b", 21 * http_module.MB),
])
def test_streamed_bytes_are_counted_without_content_length(client, path, ctype, limit):

    def chunks():
        yield b'--b\r\nContent-Disposition: form-data; name="resident_selfie_file"; filename="a.jpg"\r\n\r\n'
        for _ in range(60):
            yield b"x" * http_module.MB

    r = client.post(path, content=chunks(), headers={"Content-Type": ctype})
    assert r.status_code == 413, r.text
    assert r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_upload_routes_get_a_larger_allowance_on_both_backends():
    multipart = "multipart/form-data; boundary=b"
    assert http_module.max_body_bytes("/api/v1/resident/kyc", multipart) == 21 * http_module.MB
    assert http_module.max_body_bytes("/api/v1/resident/complaints/upload-photo", multipart) == 6 * http_module.MB
    assert http_module.max_body_bytes("/api/v1/food-menus/abc/image", multipart) == 6 * http_module.MB
    assert http_module.max_body_bytes("/api/v1/payments", multipart) == http_module.DEFAULT_MAX_BODY
