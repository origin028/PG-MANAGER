"""Phase 2 launch checks: privacy and permissions, on the same in-memory Firestore as test_firestore_security.py.

    cd apps/api
    .venv/bin/pytest launch_checks/test_privacy.py -v
"""
import base64
import csv
import io

import pytest

from launch_checks.test_firestore_security import V, World, a, b, fs, http  # noqa: F401 -- fixtures

JPG = b"\xff\xd8\xff" + b"ID-PHOTO-BYTES" * 10
PNG = b"\x89PNG\r\n\x1a\n" + b"selfie" * 10


# ------------------------------------------------------------------ 2.5 ID photos are encrypted
def test_owner_opens_an_encrypted_id_photo_and_another_company_cannot(http, a, b, fs):
    res, me = a.resident()
    assert http.post(V + "/resident/kyc", headers=me, files={"aadhaar_front_file": ("a.jpg", JPG, "image/jpeg")}).status_code == 200
    stored = fs.data["kyc_documents"][f"{res['id']}_aadhaar_front"]
    assert "data_b64" not in stored and JPG not in bytes(stored["data_enc"])
    r = http.get(f"{V}/residents/{res['id']}/kyc-document/aadhaar_front", headers=a.owner)
    assert r.status_code == 200 and r.content == JPG and r.headers["content-type"] == "image/jpeg"
    assert http.get(f"{V}/residents/{res['id']}/kyc-document/aadhaar_front", headers=b.owner).status_code == 404
    assert http.get(f"{V}/residents/{res['id']}/kyc-document/aadhaar_front", headers=me).status_code == 403


def test_photos_stored_before_encryption_still_open(http, a, fs):
    res, _ = a.resident()
    fs.data.setdefault("kyc_documents", {})[f"{res["id"]}_passport"] = {
        "resident_id": res["id"], "doc_type": "passport", "content_type": "image/png",
        "data_b64": base64.b64encode(PNG).decode(), "uploaded_at": "2026-01-01T00:00:00+00:00"}
    r = http.get(f"{V}/residents/{res['id']}/kyc-document/passport", headers=a.owner)
    assert r.status_code == 200 and r.content == PNG


def test_signup_photos_are_encrypted_while_waiting_for_the_code(http, a, fs):
    from app.firestore_db import repo
    from app.integrations.email import DevMockEmailProvider

    r = http.post(V + "/auth/resident/register/otp/request", files={"aadhaar_front_file": ("a.jpg", JPG, "image/jpeg")}, data={
        "primary_phone": "9876512399", "email": "held@test.in", "full_name": "Held Photo", "property_id": a.pg["id"]})
    assert r.status_code == 200, r.text
    held = list(fs.data["pending_registration_photos"].values())
    assert held and all("data_b64" not in d for d in held)
    assert base64.b64encode(JPG).decode() not in str(held) and JPG not in bytes(held[0]["data_enc"])
    otp = DevMockEmailProvider.get_last_otp("held@test.in")
    assert http.post(V + "/auth/resident/register/otp/verify", json={"phone": "9876512399", "otp": otp}).status_code == 200
    rid = next(k for k, d in fs.data["residents"].items() if d.get("email") == "held@test.in")
    assert repo.open_photo(repo.get_kyc_document(rid, "aadhaar_front")) == JPG
    assert not fs.data["pending_registration_photos"]


def test_largest_allowed_photo_still_fits_one_firestore_document():
    from app.firestore_db import repo

    doc = repo._kyc_doc("r" * 36, "resident_selfie", "image/jpeg", b"\xff" * repo.MAX_KYC_DOC_BYTES)
    size = sum(len(k) + 1 + (len(v) if isinstance(v, (str, bytes)) else 8) for k, v in doc.items()) + 32 + 36
    assert size < 1_048_576 - 10_000, size
    assert repo.open_photo(doc) == b"\xff" * repo.MAX_KYC_DOC_BYTES


# ------------------------------------------------------------------ 2.4 property managers stay in their homes
@pytest.fixture
def manager(http, a):
    """A manager of a's first PG only, in a company that also has a second PG with a resident."""
    from app.firestore_db import repo

    other = repo.create_property(company_id=a.co["id"], name="PG-other", code="POTHER")
    room = repo.create_room(property_id=other["id"], room_number="201", total_beds=1)
    bed = repo.create_bed(property_id=other["id"], room_id=room["id"], room_number="201", bed_number="A", monthly_rent=9000)
    there = repo.onboard_resident(company_id=a.co["id"], property_id=other["id"], property_name="PG-other", full_name="Elsewhere",
                                  phone="9876577001", email=None, extra={"monthly_rent": 9000, "room_id": room["id"], "bed_id": bed["id"]})
    here, _ = a.resident()
    repo.create_user(company_id=a.co["id"], role_name="PROPERTY_MANAGER", full_name="Manager", password="Manager-Pass-9",
                     email="manager@test.in", phone="9000000077", property_ids=[a.pg["id"]])
    return {"h": a.login("manager@test.in", "Manager-Pass-9"), "other": other, "room": room, "there": there, "here": here}


@pytest.mark.parametrize("path", ["/properties/{o}", "/residents?property_id={o}", "/residents/{t}", "/rooms/{m}",
                                  "/payments?property_id={o}", "/invoices?property_id={o}", "/beds?property_id={o}",
                                  "/reports/occupancy?property_id={o}", "/reports/finance?property_id={o}",
                                  "/residents/{t}/deposit", "/rooms/floor-wise?property_id={o}", "/leads?property_id={o}"])
def test_manager_cannot_reach_a_home_not_assigned_to_them(http, a, manager, path):
    url = V + path.format(o=manager["other"]["id"], t=manager["there"]["id"], m=manager["room"]["id"])
    r = http.get(url, headers=manager["h"])
    assert r.status_code in (403, 404), (path, r.status_code)
    assert "Elsewhere" not in r.text
    assert http.get(url, headers=a.owner).status_code == 200  # the owner sees every home


def test_manager_works_in_their_own_home_and_sees_only_it_in_lists(http, a, manager):
    h = manager["h"]
    assert http.get(f"{V}/residents/{manager['here']['id']}", headers=h).status_code == 200
    assert [p["id"] for p in http.get(V + "/properties", headers=h).json()["data"]] == [a.pg["id"]]
    assert len(http.get(V + "/properties", headers=a.owner).json()["data"]) == 2
    homes = http.get(V + "/reports/homes", headers=h).json()["data"]["homes"]
    assert [x["id"] for x in homes] == [a.pg["id"]]
    assert "Elsewhere" not in http.get(V + "/reports/payments/export", headers=h).text


@pytest.mark.parametrize("method, path, body", [
    ("GET", "/reports/finance", None), ("GET", "/audit-logs", None), ("PATCH", "/settings/company", {"name": "Taken"}),
    ("POST", "/properties", {"name": "New PG"}), ("POST", "/announcements", {"title": "Hi", "content": "All homes"}),
    ("POST", "/kitchen/staff", {"full_name": "Cook", "username": "cook-m", "phone": "9876522299", "password": "secret12"}),
])
def test_manager_cannot_act_for_the_whole_company(http, manager, method, path, body):
    assert http.request(method, V + path, headers=manager["h"], json=body).status_code == 403


def test_manager_cannot_post_to_or_put_staff_in_another_home(http, manager):
    o = manager["other"]["id"]
    r = http.post(V + "/announcements", headers=manager["h"], json={"title": "Hi", "content": "x", "property_id": o})
    assert r.status_code == 404
    r = http.post(V + "/staff", headers=manager["h"], json={"name": "Cleaner", "phone": "9876500999", "property_id": o})
    assert r.status_code == 404


# ------------------------------------------------------------------ 2.1 who can call the shared routes
def test_only_the_recipient_can_mark_an_alert_read(http, a, b, fs):
    from app.firestore_db import ops

    ops.notify_owners(a.co["id"], title="UPI to confirm", body="x", kind="PAYMENT")
    nid = next(iter(fs.data["notifications"]))
    _, me = a.resident()
    assert http.patch(f"{V}/notifications/{nid}/read", headers=b.owner).status_code == 404
    assert http.patch(f"{V}/notifications/{nid}/read", headers=me).status_code == 404
    assert http.post(V + "/notifications/read-all", headers=me).json()["data"]["updated"] == 0
    assert fs.data["notifications"][nid]["is_read"] is False
    assert http.get(V + "/notifications", headers=me).json()["data"] == []
    assert http.patch(f"{V}/notifications/{nid}/read", headers=a.owner).status_code == 200
    assert fs.data["notifications"][nid]["is_read"] is True


@pytest.mark.parametrize("path", ["/reports/financial", "/reports/homes", "/reports/occupancy?property_id={p}",
                                  "/company/bed-capacity", "/audit-logs", "/reports/finance", "/reports/payments/export"])
def test_resident_cannot_open_owner_reports(http, a, path):
    _, me = a.resident()
    assert http.get(V + path.format(p=a.pg["id"]), headers=me).status_code == 403


def test_resident_sees_only_their_own_home(http, a):
    from app.firestore_db import repo

    other = repo.create_property(company_id=a.co["id"], name="PG-other", code="POTHER")
    _, me = a.resident()
    assert [p["id"] for p in http.get(V + "/properties", headers=me).json()["data"]] == [a.pg["id"]]
    assert http.get(f"{V}/properties/{other['id']}", headers=me).status_code == 404


def test_receipt_pdf_only_for_the_payer_and_their_owner(http, a, b):
    res, me = a.resident()
    _, other = a.resident(phone="9876500002", bed=1)
    pay = http.post(V + "/payments/manual", headers=a.owner, json={"resident_id": res["id"], "amount": 8000}).json()["data"]
    assert http.get(f"{V}/receipts/{pay['id']}/pdf", headers=me).status_code == 200
    assert http.get(f"{V}/receipts/{pay['id']}/pdf", headers=a.owner).status_code == 200
    assert http.get(f"{V}/receipts/{pay['id']}/pdf", headers=other).status_code == 403
    assert http.get(f"{V}/receipts/{pay['id']}/pdf", headers=b.owner).status_code == 404


# ------------------------------------------------------------------ 2.3 ids in requests are checked
def test_owner_cannot_use_another_companys_bed_room_or_home(http, a, b):
    body = {"full_name": "Neha", "phone": "9876544441", "monthly_rent": 8000, "security_deposit": 0}
    r = http.post(V + "/residents/onboard", headers=a.owner, json={
        **body, "property_id": a.pg["id"], "room_id": b.room["id"], "bed_id": b.beds[0]["id"]})
    assert r.status_code in (400, 404)
    r = http.post(V + "/residents/onboard", headers=a.owner, json={**body, "property_id": b.pg["id"]})
    assert r.status_code == 404
    r = http.post(V + "/residents/onboard", headers=a.owner, json={
        **body, "property_id": a.pg["id"], "room_id": a.room["id"], "bed_id": a.beds[0]["id"], "phone": "9876544442"})
    assert r.status_code == 201
    assert http.post(V + "/staff", headers=a.owner, json={"name": "Cleaner", "phone": "9876500999",
                                                          "property_id": b.pg["id"]}).status_code == 404
    assert http.post(V + "/announcements", headers=a.owner, json={"title": "Hi", "content": "x",
                                                                  "property_id": b.pg["id"]}).status_code == 404
    lead = http.post(V + "/leads", headers=a.owner, json={"property_id": a.pg["id"], "name": "Lead", "phone": "9876511111"}).json()["data"]
    r = http.post(f"{V}/leads/{lead['id']}/convert", headers=a.owner, json={"bed_id": b.beds[1]["id"]})
    assert r.status_code == 400


# ------------------------------------------------------------------ 2.6 KYC uploads
def test_kyc_upload_takes_only_known_documents_and_real_images(http, a):
    _, me = a.resident()
    assert http.post(V + "/resident/kyc", headers=me, files={"aadhaar_front_file": ("a.jpg", b"<svg onload=1>", "image/jpeg")}).status_code == 400
    assert http.post(V + "/resident/kyc", headers=me, files={"electricity_bill_file": ("a.jpg", JPG, "image/jpeg")}).status_code == 400


# ------------------------------------------------------------------ 2.9 spreadsheet exports
def test_payment_export_neutralises_formulas(http, a, fs):
    res, _ = a.resident(name="=HYPERLINK(\"http://x\")")
    http.post(V + "/payments/manual", headers=a.owner, json={"resident_id": res["id"], "amount": 8000})
    rows = list(csv.reader(io.StringIO(http.get(V + "/reports/payments/export", headers=a.owner).text)))
    cells = [c for row in rows[1:] for c in row]
    assert cells and not any(c[:1] in ("=", "+", "-", "@", "\t", "\r") for c in cells), cells


# ------------------------------------------------------------------ 2.11 audit trail
def test_audit_trail_records_money_kyc_access_and_passwords_without_secrets(http, a, fs):
    res, me = a.resident()
    http.post(V + "/payments/manual", headers=a.owner, json={"resident_id": res["id"], "amount": 8000})
    http.post(V + "/resident/kyc", headers=me, files={"aadhaar_front_file": ("a.jpg", JPG, "image/jpeg")},
              data={"id_proof_number": "1234-5678-9012"})
    assert http.post(f"{V}/residents/{res['id']}/kyc/verify", headers=a.owner, json={}).status_code == 200
    assert http.post(f"{V}/residents/{res['id']}/access", headers=a.owner, json={"enabled": False}).status_code == 200
    assert http.patch(f"{V}/residents/{res['id']}", headers=a.owner, json={"id_proof_number": "9999-8888-7777"}).status_code == 200
    assert http.post(f"{V}/residents/{res['id']}/set-password", headers=a.owner,
                     json={"password": "Brand-New-Pass-5"}).status_code == 200
    r = http.get(V + "/audit-logs?page_size=3", headers=a.owner)
    assert r.status_code == 200, r.text
    page = r.json()["data"]
    assert page["total"] >= 5 and page["total_pages"] >= 2 and len(page["items"]) == 3
    everything = http.get(V + "/audit-logs?page_size=100", headers=a.owner).json()["data"]["items"]
    actions = [i["action"] for i in everything]
    assert actions[0] == "RESIDENT_PASSWORD_SET"  # newest first
    for want in ("PAYMENT_RECORDED", "KYC_VERIFIED", "RESIDENT_ACCESS_OFF", "RESIDENT_EDITED"):
        assert want in actions, actions
    assert all(i["created_at"] and "resource_id" in i and "details" in i for i in everything)
    stored = str(fs.data["audit_logs"])
    for secret in ("Brand-New-Pass-5", "9999-8888-7777", "1234-5678-9012", "Private-Pass-7"):
        assert secret not in stored
    assert [i["action"] for i in http.get(V + "/audit-logs?action=KYC_VERIFIED", headers=a.owner).json()["data"]["items"]] == ["KYC_VERIFIED"]


def test_audit_trail_is_the_owners_alone(http, a, b):
    res, me = a.resident()
    http.post(f"{V}/residents/{res['id']}/access", headers=a.owner, json={"enabled": True})
    assert http.get(V + "/audit-logs", headers=me).status_code == 403
    assert http.get(V + "/audit-logs", headers=b.owner).json()["data"]["items"] == []


# ------------------------------------------------------------------ 2.10 Firestore rules
def test_firestore_rules_deny_every_client():
    import json
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    rules = (root / "firestore.rules").read_text()
    assert re.findall(r"allow\s+[^;]+;", rules) == ["allow read, write: if false;"]
    assert "match /{document=**}" in rules
    config = json.loads((root / "firebase.json").read_text())["firestore"]
    assert (root / config["rules"]).exists()
    assert isinstance(json.loads((root / config["indexes"]).read_text())["indexes"], list)
