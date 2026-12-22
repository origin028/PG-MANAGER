"""Phase 6 launch checks (privacy consent, account deletion requests, monitoring), on the same
in-memory Firestore as test_firestore_security.py.

    cd apps/api
    .venv/bin/pytest launch_checks/test_phase6_delivery.py -v
"""
import logging

import pytest

from launch_checks.test_firestore_security import V, World, a, fs, http  # noqa: F401 -- fixtures

PHOTO = ("id.jpg", b"\xff\xd8\xff\xe0" + b"0" * 2000, "image/jpeg")
DOCS = {"aadhaar_front_file": PHOTO, "aadhaar_back_file": PHOTO}


def _owner_alerts(fs, company_id, kind):
    return [n for n in fs.data.get("notifications", {}).values() if n.get("company_id") == company_id and n.get("kind") == kind]


# ------------------------------------------------------------------ 6.3 consent before ID upload
def test_kyc_upload_records_consent_time_and_policy_version(http, a, fs):
    r, h = a.resident()
    res = http.post(V + "/resident/kyc", headers=h, data={"consent_version": "2026-12-draft", "city": "Pune"},
                    files=DOCS)
    assert res.status_code == 200, res.text
    saved = fs.data["residents"][r["id"]]
    assert saved.get("kyc_consent_version") == "2026-12-draft"
    assert saved.get("kyc_consent_at"), "the time the resident agreed was not saved"


def test_kyc_consent_version_is_not_free_text(http, a, fs):
    r, h = a.resident()
    http.post(V + "/resident/kyc", headers=h, data={"consent_version": "<script>" * 20},
              files=DOCS)
    assert "<" not in str(fs.data["residents"][r["id"]].get("kyc_consent_version") or "")


def test_signup_records_consent_time_and_policy_version(http, a, fs):
    from app.integrations.email import DevMockEmailProvider

    r = http.post(V + "/auth/resident/register/otp/request", files=DOCS, data={
        "primary_phone": "9876512345", "email": "consent@test.in", "full_name": "Ravi", "property_id": a.pg["id"],
        "verification_method": "AADHAAR", "consent_version": "2026-12-draft"})
    assert r.status_code == 200, r.text
    otp = DevMockEmailProvider.get_last_otp("consent@test.in")
    assert http.post(V + "/auth/resident/register/otp/verify", json={"phone": "9876512345", "otp": otp}).status_code == 200
    saved = next(d for d in fs.data["residents"].values() if d.get("phone") == "9876512345")
    assert saved.get("kyc_consent_version") == "2026-12-draft"
    assert saved.get("kyc_consent_at")


# ------------------------------------------------------------------ 6.3 account deletion requests
def test_resident_can_ask_for_account_deletion_and_the_owner_decides(http, a, fs):
    r, h = a.resident()
    res = http.post(V + "/resident/deletion-request", headers=h, json={"reason": "Moving out of the city"})
    assert res.status_code == 200, res.text
    assert fs.data["residents"][r["id"]].get("deletion_requested_at")
    assert fs.data["residents"][r["id"]].get("status") == "ACTIVE", "a request must not delete or change anything by itself"
    alerts = _owner_alerts(fs, a.co["id"], "ACCOUNT_DELETION_REQUEST")
    assert len(alerts) == 1 and alerts[0]["link"] == f"/manage/resident/{r['id']}"
    # Asking twice is one alert, not two.
    http.post(V + "/resident/deletion-request", headers=h, json={})
    assert len(_owner_alerts(fs, a.co["id"], "ACCOUNT_DELETION_REQUEST")) == 1


def test_website_deletion_request_reaches_the_owner_without_revealing_who_lives_here(http, a, fs):
    r, _ = a.resident(phone="9876500777")
    known = http.post(V + "/public/deletion-requests", json={"name": "Asha", "phone": "9876500777"})
    unknown = http.post(V + "/public/deletion-requests", json={"name": "Nobody", "phone": "9876500999"})
    assert known.status_code == unknown.status_code == 200, (known.text, unknown.text)
    assert known.json()["message"] == unknown.json()["message"], "the answer tells strangers whether a number lives here"
    alerts = _owner_alerts(fs, a.co["id"], "ACCOUNT_DELETION_REQUEST")
    assert len(alerts) == 1 and "website" in alerts[0]["body"].lower()
    assert fs.data["residents"][r["id"]].get("status") == "ACTIVE"


def test_website_deletion_requests_are_rate_limited(http, a):
    codes = [http.post(V + "/public/deletion-requests", json={"name": "Spam", "phone": f"98765{i:05d}"}).status_code
             for i in range(12)]
    assert 429 in codes


# ------------------------------------------------------------------ 6.11 monitoring
def test_health_check_does_not_read_firestore(http, fs, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("/health read Firestore")

    for name in ("collection", "collection_group", "document", "batch", "transaction", "get_all"):
        monkeypatch.setattr(fs, name, boom, raising=False)
    r = http.get(V + "/health")
    assert r.status_code == 200 and r.json()["data"]["database"] == "firestore", r.text


def test_deep_health_check_is_owner_or_key_only_and_reads_firestore(http, a, monkeypatch):
    from app.core.config import settings

    assert http.get(V + "/health/deep").status_code in (401, 403)
    _, resident = a.resident()
    assert http.get(V + "/health/deep", headers=resident).status_code == 403
    r = http.get(V + "/health/deep", headers=a.owner)
    assert r.status_code == 200 and r.json()["data"]["firestore"] == "ok", r.text
    monkeypatch.setattr(settings, "HEALTH_CHECK_KEY", "k" * 32)
    assert http.get(V + "/health/deep", headers={"X-Health-Key": "wrong"}).status_code in (401, 403)
    assert http.get(V + "/health/deep", headers={"X-Health-Key": "k" * 32}).status_code == 200


def test_deep_health_check_reports_firestore_down(http, a, fs, monkeypatch):
    owner = a.owner

    def down(*_a, **_k):
        raise RuntimeError("firestore down for 9876500001")

    real = fs.collection
    monkeypatch.setattr(fs, "collection", lambda name, *r, **k: down() if name == "health_checks" else real(name, *r, **k))
    r = http.get(V + "/health/deep", headers=owner)
    assert r.status_code == 503, r.text
    assert "9876500001" not in r.text


def test_crash_log_has_request_id_and_no_personal_data(http, a, caplog):
    from app.main import app

    @app.get("/api/v1/__boom_for_test")
    def boom():
        raise ValueError("phone 9876500001 email asha@test.in")

    try:
        with caplog.at_level(logging.ERROR, logger="pg_management"):
            r = http.get(V + "/__boom_for_test", headers={"X-Request-ID": "req-abc-123"})
    finally:
        app.router.routes[:] = [rt for rt in app.router.routes if getattr(rt, "path", "") != "/api/v1/__boom_for_test"]
    assert r.status_code == 500 and r.headers["X-Request-ID"] == "req-abc-123"
    text = "\n".join(rec.getMessage() + (logging.Formatter().formatException(rec.exc_info) if rec.exc_info else "")
                     for rec in caplog.records)
    assert "req-abc-123" in text and "ValueError" in text
    assert "9876500001" not in text and "asha@test.in" not in text, text


def test_error_reporting_is_off_without_a_key(monkeypatch):
    from app.core import error_reporting
    from app.core.config import settings

    monkeypatch.setattr(settings, "SENTRY_DSN", "")
    assert error_reporting.init() is False
    error_reporting.capture(ValueError("x"), "rid")  # a no-op, never raises


@pytest.mark.parametrize("path", ["/health", "/health/live", "/health/ready"])
def test_public_health_checks_stay_open(http, fs, path):
    assert http.get(V + path).status_code == 200
