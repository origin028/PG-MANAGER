"""More launch checks, one per fix, on the same in-memory Firestore as test_firestore_security.py.

    cd apps/api
    .venv/bin/pytest launch_checks -v
"""
import re

import pytest

from launch_checks.test_firestore_security import MONTH, V, World, a, b, fs, http  # noqa: F401 -- fixtures


def _welcome_link(email):
    from app.integrations.email import DevMockEmailProvider

    mail = DevMockEmailProvider.get_last_email(email)
    assert mail, "no welcome email was sent"
    return mail, re.search(r"https?://\S+/create-password#token=([\w.-]+)", mail["body_text"]).group(1)


def _add(http, a, phone="9876544441", email="neha@test.in", bed=0):
    r = http.post(V + "/residents/onboard", headers=a.owner, json={
        "full_name": "Neha", "phone": phone, "email": email, "property_id": a.pg["id"], "room_id": a.room["id"],
        "bed_id": a.beds[bed]["id"], "monthly_rent": 8000, "security_deposit": 0})
    assert r.status_code == 201, r.text
    return r.json()["data"]


# ------------------------------------------------------------------ Phase 1: accounts and sign-in
def test_welcome_email_has_a_single_use_link_and_no_code(http, a):
    _add(http, a)
    mail, token = _welcome_link("neha@test.in")
    assert not re.search(r"(?<![#\w])\d{6}\b", mail["body_text"] + (mail["body_html"] or "")), "a code is still in the email"
    assert "9876544441" not in mail["body_text"], "the email should not carry the login's phone number as a hint"
    assert http.post(V + "/auth/password-link/check", json={"token": token}).json()["data"]["role"] == "RESIDENT"
    assert http.post(V + "/auth/password-link/set", json={"token": token, "new_password": "9876544441"}).status_code == 400
    r = http.post(V + "/auth/password-link/set", json={"token": token, "new_password": "my-own-pass-1"})
    assert r.status_code == 200, r.text
    assert http.post(V + "/auth/password-link/set", json={"token": token, "new_password": "my-own-pass-2"}).status_code == 400
    assert http.post(V + "/auth/login", json={"identifier": "9876544441", "password": "my-own-pass-1"}).status_code == 200


def test_welcome_link_stops_working_after_check_out(http, a):
    res = _add(http, a)
    _, token = _welcome_link("neha@test.in")
    assert http.post(f"{V}/residents/{res['id']}/checkout", headers=a.owner, json={"force_checkout": True}).status_code == 200
    assert http.post(V + "/auth/password-link/set", json={"token": token, "new_password": "my-own-pass-1"}).status_code in (400, 401, 403)


def test_signup_name_markup_is_dropped(http, a, fs):
    from app.integrations.email import DevMockEmailProvider

    r = http.post(V + "/auth/resident/register/otp/request", files={"x": (None, "y")}, data={
        "primary_phone": "9876512121", "email": "tag@test.in", "full_name": "<b>Ravi</b>", "property_id": a.pg["id"]})
    assert r.status_code == 200, r.text
    otp = DevMockEmailProvider.get_last_otp("tag@test.in")
    r = http.post(V + "/auth/resident/register/otp/verify", json={"phone": "9876512121", "otp": otp})
    assert r.status_code == 200, r.text
    names = [d.get("full_name") for d in fs.data["residents"].values()]
    assert all("<" not in (n or "") and ">" not in (n or "") for n in names), names


def test_daily_code_email_cap_stops_mail_and_tells_the_owner(http, a, fs, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "SIGNUP_EMAILS_DAILY", 2)
    codes = []
    for i in range(3):
        codes.append(http.post(V + "/auth/resident/register/otp/request", files={"x": (None, "y")}, data={
            "primary_phone": f"98765{i:05d}", "email": f"new{i}@test.in", "full_name": "New Person",
            "property_id": a.pg["id"]}).status_code)
    assert codes == [200, 200, 429], codes
    alerts = [n for n in fs.data.get("notifications", {}).values() if "paused" in (n.get("title") or "")]
    assert len(alerts) == 1


@pytest.mark.parametrize("forwarded, real", [("203.0.113.9", "203.0.113.9"), ("6.6.6.6, 203.0.113.9", "203.0.113.9"),
                                             ("6.6.6.6, 7.7.7.7, 203.0.113.9", "203.0.113.9")])
def test_rate_limits_see_the_real_visitor_behind_renders_proxy(forwarded, real):
    """With the FORWARDED_ALLOW_IPS that render.yaml sets, a made-up X-Forwarded-For cannot change who we think the visitor is."""
    import asyncio

    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    seen = {}

    async def app(scope, receive, send):
        seen["client"] = scope["client"][0]

    mw = ProxyHeadersMiddleware(app, trusted_hosts="10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.1")
    scope = {"type": "http", "client": ("10.20.30.40", 5000), "headers": [(b"x-forwarded-for", forwarded.encode())]}
    asyncio.run(mw(scope, None, None))
    assert seen["client"] == real
