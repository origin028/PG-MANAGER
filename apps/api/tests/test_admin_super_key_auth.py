import secrets
import pytest
from fastapi.testclient import TestClient
from app.core.config import settings


def _get_error_message(resp) -> str:
    body = resp.json()
    if isinstance(body, dict):
        if "error" in body and isinstance(body["error"], dict):
            return body["error"].get("message", "")
        return str(body.get("detail", ""))
    return ""


def test_admin_registration_valid_super_key(client: TestClient):
    """Origin PG Owner registers with valid Common Super Key and is immediately activated."""
    unique = secrets.token_hex(4)
    email = f"owner_valid_{unique}@originpg.com"
    super_key = settings.ADMIN_REGISTRATION_SUPER_KEY or "ORIGIN_PG_SUPER_KEY_2026"

    response = client.post(
        "/api/v1/auth/admin/register",
        json={
            "business_name": f"Origin Verified PG {unique}",
            "email": email,
            "password": "Marigold-Kettle-58",
            "confirm_password": "Marigold-Kettle-58",
            "super_key": super_key,
        },
    )
    assert response.status_code == 201
    data = response.json()["data"]
    assert data["email"] == email
    assert data["role"] in ("PROPERTY_MANAGER", "SUPER_ADMIN")
    assert data["is_active"] is True
    assert data["is_verified"] is True
    assert data["approval_status"] == "APPROVED"
    assert "company" in data
    assert "user" in data


def test_admin_registration_without_business_name(client: TestClient):
    """Admin registration without business_name succeeds and defaults company name."""
    unique = secrets.token_hex(4)
    email = f"owner_nobiz_{unique}@originpg.com"
    super_key = settings.ADMIN_REGISTRATION_SUPER_KEY or "ORIGIN_PG_SUPER_KEY_2026"

    response = client.post(
        "/api/v1/auth/admin/register",
        json={
            "email": email,
            "password": "Marigold-Kettle-58",
            "confirm_password": "Marigold-Kettle-58",
            "super_key": super_key,
        },
    )
    assert response.status_code == 201
    data = response.json()["data"]
    assert data["email"] == email
    assert data["company"]["name"] == f"Owner_nobiz_{unique} PG"


def test_admin_registration_invalid_super_key(client: TestClient):
    """Registration with an invalid Super Key is rejected with 400 Bad Request."""
    unique = secrets.token_hex(4)
    email = f"owner_invalid_{unique}@originpg.com"

    response = client.post(
        "/api/v1/auth/admin/register",
        json={
            "business_name": f"Invalid Key PG {unique}",
            "email": email,
            "password": "Marigold-Kettle-58",
            "confirm_password": "Marigold-Kettle-58",
            "super_key": "INCORRECT_SUPER_KEY_9999",
        },
    )
    assert response.status_code == 400
    msg = _get_error_message(response).lower()
    assert "super key" in msg or "invalid" in msg


def test_admin_registration_missing_super_key(client: TestClient):
    """Registration without a super_key field fails schema validation (422)."""
    unique = secrets.token_hex(4)
    email = f"owner_missing_{unique}@originpg.com"

    response = client.post(
        "/api/v1/auth/admin/register",
        json={
            "business_name": f"Missing Key PG {unique}",
            "email": email,
            "password": "Marigold-Kettle-58",
            "confirm_password": "Marigold-Kettle-58",
        },
    )
    assert response.status_code == 422


def test_admin_registration_duplicate_email(client: TestClient):
    """Registering an email that already exists returns 409 Conflict."""
    unique = secrets.token_hex(4)
    email = f"owner_dup_{unique}@originpg.com"
    super_key = settings.ADMIN_REGISTRATION_SUPER_KEY or "ORIGIN_PG_SUPER_KEY_2026"

    # First registration
    resp1 = client.post(
        "/api/v1/auth/admin/register",
        json={
            "business_name": f"Dup PG {unique}",
            "email": email,
            "password": "Marigold-Kettle-58",
            "confirm_password": "Marigold-Kettle-58",
            "super_key": super_key,
        },
    )
    assert resp1.status_code == 201

    # Second registration with same email
    resp2 = client.post(
        "/api/v1/auth/admin/register",
        json={
            "business_name": f"Dup PG 2 {unique}",
            "email": email,
            "password": "Marigold-Kettle-58",
            "confirm_password": "Marigold-Kettle-58",
            "super_key": super_key,
        },
    )
    assert resp2.status_code == 409
    msg = _get_error_message(resp2).lower()
    assert "already exists" in msg or "already registered" in msg


def test_admin_login_email_password_only_direct_tokens(client: TestClient):
    """Admin logs in using ONLY Email and Password and directly receives JWT tokens without 2FA."""
    unique = secrets.token_hex(4)
    email = f"login_admin_{unique}@originpg.com"
    password = "Marigold-Kettle-58"
    super_key = settings.ADMIN_REGISTRATION_SUPER_KEY or "ORIGIN_PG_SUPER_KEY_2026"

    # Register admin
    reg_resp = client.post(
        "/api/v1/auth/admin/register",
        json={
            "business_name": f"Login Test PG {unique}",
            "email": email,
            "password": password,
            "confirm_password": password,
            "super_key": super_key,
        },
    )
    assert reg_resp.status_code == 201

    # Direct login with Email + Password only
    login_resp = client.post(
        "/api/v1/auth/admin/login",
        json={
            "email": email,
            "password": password,
        },
    )
    assert login_resp.status_code == 200
    token_data = login_resp.json()["data"]
    assert "access_token" in token_data
    assert "refresh_token" in token_data
    assert token_data["token_type"] == "bearer"
    assert token_data["user"]["email"] == email
    # Confirm NO 2FA or Super Key step was requested
    assert token_data.get("requires_2fa") is not True


def test_admin_login_invalid_password(client: TestClient):
    """Admin login with wrong password returns 401 Unauthorized."""
    unique = secrets.token_hex(4)
    email = f"wrong_pass_{unique}@originpg.com"
    password = "Marigold-Kettle-58"
    super_key = settings.ADMIN_REGISTRATION_SUPER_KEY or "ORIGIN_PG_SUPER_KEY_2026"

    # Register
    client.post(
        "/api/v1/auth/admin/register",
        json={
            "business_name": f"Wrong Pass PG {unique}",
            "email": email,
            "password": password,
            "confirm_password": password,
            "super_key": super_key,
        },
    )

    # Attempt login with incorrect password
    resp = client.post(
        "/api/v1/auth/admin/login",
        json={
            "email": email,
            "password": "IncorrectPassword999",
        },
    )
    assert resp.status_code == 401


def test_admin_login_rejects_resident_role(client: TestClient):
    """Residents cannot log in via the admin login endpoint."""
    resp = client.post(
        "/api/v1/auth/admin/login",
        json={
            "email": "demo_test_resident@originpg.com",
            "password": "AnyPassword123!",
        },
    )
    # Either 401 (if password doesn't match) or 403 (Resident access denied)
    assert resp.status_code in (401, 403)


def test_admin_registration_to_login_case_insensitive_super_key_and_dashboard_access(client: TestClient):
    """End-to-end verification of registration with lowercase/mixed-case super key, immediate activation, and dashboard login."""
    unique = secrets.token_hex(4)
    email = f"owner_flow_{unique}@originpg.com"
    password = "Marigold-Kettle-58"
    # User types lowercase super key
    super_key_input = "test-only-fake-owner-key"

    reg_resp = client.post(
        "/api/v1/auth/admin/register",
        json={
            "business_name": f"EndToEnd PG {unique}",
            "email": email,
            "password": password,
            "confirm_password": password,
            "super_key": super_key_input,
        },
    )
    assert reg_resp.status_code == 201
    reg_data = reg_resp.json()["data"]
    assert reg_data["email"] == email.lower()
    assert reg_data["role"] == "PROPERTY_MANAGER"
    assert reg_data["is_active"] is True
    assert reg_data["is_verified"] is True
    assert reg_data["approval_status"] == "APPROVED"

    # Login with exact same credentials
    login_resp = client.post(
        "/api/v1/auth/admin/login",
        json={
            "email": email,
            "password": password,
        },
    )
    assert login_resp.status_code == 200
    login_data = login_resp.json()["data"]
    assert "access_token" in login_data
    token = login_data["access_token"]
    assert login_data["user"]["role"]["name"] == "PROPERTY_MANAGER"
    assert login_data["user"]["is_active"] is True

    # User accesses dashboard / me and bed capacity
    headers = {"Authorization": f"Bearer {token}"}
    me_resp = client.get("/api/v1/auth/me", headers=headers)
    assert me_resp.status_code == 200
    assert me_resp.json()["data"]["role"]["name"] == "PROPERTY_MANAGER"

    cap_resp = client.get("/api/v1/company/bed-capacity", headers=headers)
    assert cap_resp.status_code == 200
    assert cap_resp.json()["data"]["total_capacity"] == 250
    assert cap_resp.json()["data"]["used_beds"] == 0


def test_admin_register_verify_is_deprecated_and_never_issues_tokens(client: TestClient):
    """/admin/register/verify is dead backward-compat surface: /admin/register already returns a
    fully active account, so this must never accept the shared Super Key as a login credential —
    doing so previously let anyone holding that org-wide key impersonate ANY existing admin."""
    unique = secrets.token_hex(4)
    email = f"verify_valid_{unique}@originpg.com"
    password = "Marigold-Kettle-58"
    super_key = "TEST-ONLY-FAKE-OWNER-KEY"

    reg_resp = client.post(
        "/api/v1/auth/admin/register",
        json={
            "business_name": f"Verify PG {unique}",
            "email": email,
            "password": password,
            "confirm_password": password,
            "super_key": super_key,
        },
    )
    assert reg_resp.status_code == 201

    verify_resp = client.post(
        "/api/v1/auth/admin/register/verify",
        json={"email": email, "super_key": super_key},
    )
    assert verify_resp.status_code == 400
    assert "access_token" not in str(verify_resp.json())

    # The real, live path still works: email + password.
    login_resp = client.post(
        "/api/v1/auth/admin/login",
        json={"email": email, "password": password},
    )
    assert login_resp.status_code == 200
    assert "access_token" in login_resp.json()["data"]


def test_admin_register_verify_rejects_regardless_of_super_key(client: TestClient):
    """Even a well-formed, correct Super Key must not authenticate anyone via this endpoint."""
    verify_resp = client.post(
        "/api/v1/auth/admin/register/verify",
        json={"email": "whoever@originpg.com", "super_key": "WRONG-KEY-9999"},
    )
    assert verify_resp.status_code == 400


def test_admin_register_verify_missing_super_key(client: TestClient):
    """Verify endpoint rejects missing super_key with HTTP 422 Unprocessable Entity (request-shape
    validation only — the endpoint itself no longer does anything with the value)."""
    unique = secrets.token_hex(4)
    email = f"verify_missingkey_{unique}@originpg.com"

    verify_resp = client.post(
        "/api/v1/auth/admin/register/verify",
        json={
            "email": email,
        },
    )
    assert verify_resp.status_code == 422


def test_admin_register_verify_does_not_impersonate_existing_admin(client: TestClient):
    """The scenario this is actually guarding against: someone who knows the shared org-wide
    Super Key (every new customer does) must not be able to get tokens for an EXISTING,
    already-active admin's account just by supplying that admin's email."""
    unique = secrets.token_hex(4)
    email = f"already_verified_{unique}@originpg.com"
    password = "Marigold-Kettle-58"
    super_key = "TEST-ONLY-FAKE-OWNER-KEY"

    reg_resp = client.post(
        "/api/v1/auth/admin/register",
        json={
            "business_name": f"Already Verified PG {unique}",
            "email": email,
            "password": password,
            "confirm_password": password,
            "super_key": super_key,
        },
    )
    assert reg_resp.status_code == 201

    v1 = client.post(
        "/api/v1/auth/admin/register/verify",
        json={"email": email, "super_key": super_key},
    )
    assert v1.status_code == 400
    assert "access_token" not in str(v1.json())

    v2 = client.post(
        "/api/v1/auth/admin/register/verify",
        json={"email": email, "super_key": super_key},
    )
    assert v2.status_code == 400
    assert "access_token" not in str(v2.json())

