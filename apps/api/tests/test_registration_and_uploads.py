"""Sign-up and uploads: no orphaned files, capped emails, no fake documents, no phone squatting, no blocked event loop."""
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from app.core.config import settings
from app.integrations.email import DevMockEmailProvider
from app.models.complaint import Complaint
from app.models.otp_verification import OTPVerification
from app.models.pending_registration import PendingResidentRegistration
from app.models.resident import Resident
from app.models.stored_upload import StoredUpload
from app.models.user import User
from app.services import file_service, phone_claim_service, upload_service
from app.services.file_service import FileService
from tests.test_kyc_portal import quick_add, resident_token, submit_kyc
from tests.test_phase3_payment_completion import setup_test_context
from tests.test_resident_invite import Inbox, auth

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
REQUEST = "/api/v1/auth/resident/register/otp/request"
VERIFY = "/api/v1/auth/resident/register/otp/verify"


@pytest.fixture(autouse=True)
def uploads(tmp_path, monkeypatch):
    """Files go to a throwaway folder; returns a function listing what is stored."""
    monkeypatch.setattr(file_service, "BASE_DIR", tmp_path)
    monkeypatch.setattr(file_service, "UPLOAD_DIR", tmp_path / "uploads" / "kyc")
    DevMockEmailProvider.clear()
    return lambda: {f"uploads/kyc/{p.name}" for p in (tmp_path / "uploads" / "kyc").glob("*")}


@pytest.fixture
def ctx(client):
    tokens, ids = setup_test_context(client.app.state.testing_session)
    return {"tokens": tokens, "ids": ids, "db": client.app.state.testing_session}


def form(ctx, **over):
    return {"full_name": "Asha Rao", "date_of_birth": "2000-01-31", "gender": "Female", "occupation": "Nurse",
            "primary_phone": "9845011111", "email": "asha@example.com", "emergency_contact": "Ravi 9845011112",
            "house_flat_no": "1", "street": "MG Road", "city": "Kochi", "state": "Kerala", "pincode": "682001",
            "property_id": str(ctx["ids"]["p1"]), "verification_method": "Passport Only", **over}


def ask(client, ctx, files=True, **over):
    parts = {k: (f"{k}.jpg", JPEG, "image/jpeg") for k in ("passport_file", "resident_selfie_file")} if files else None
    return client.post(REQUEST, data=form(ctx, **over), files=parts)


def later(client, ctx, **over):
    return ask(client, ctx, files=False, verification_method="LATER", **over)


def age(ctx, model, **delta):
    """Makes every row of a table older."""
    with ctx["db"]() as db:
        for row in db.scalars(sa.select(model)).all():
            row.created_at = row.created_at - timedelta(**delta)
            if hasattr(row, "expires_at"):
                row.expires_at = row.expires_at - timedelta(**delta)
        db.commit()


def cleanup(ctx, **ahead):
    with ctx["db"]() as db:
        return upload_service.cleanup(db, datetime.now(timezone.utc) + timedelta(**ahead))


def verify(client, inbox="asha@example.com", phone="9845011111", **extra):
    return client.post(VERIFY, json={"phone": phone, "otp": DevMockEmailProvider.get_last_otp(inbox), **extra})


# ---- 41: nothing is stored for a request that fails, and nothing is left behind
@pytest.mark.parametrize("over,status", [
    ({"property_id": str(uuid.uuid4())}, 404), ({"property_id": "x"}, 400), ({"date_of_birth": "31/01/2000"}, 400),
    ({"primary_phone": "123"}, 400), ({"email": "nope"}, 400), ({"city": "x" * 101}, 400), ({"full_name": "<a href=x>"}, 400),
])
def test_bad_fields_store_no_files(client, ctx, uploads, monkeypatch, over, status):
    monkeypatch.setattr(FileService, "save", lambda *a: pytest.fail("stored a file"))
    assert ask(client, ctx, **over).status_code == status
    assert uploads() == set()


def test_one_bad_file_stores_none_of_them(client, ctx, uploads):
    r = client.post(REQUEST, data=form(ctx), files={"passport_file": ("p.jpg", JPEG), "resident_selfie_file": ("s.jpg", b"<script>")})
    assert r.status_code == 400 and uploads() == set()


def test_failed_email_removes_the_files(client, ctx, uploads, monkeypatch):
    monkeypatch.setattr(DevMockEmailProvider, "send_email", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("mail down")))
    with pytest.raises(RuntimeError):
        ask(client, ctx)
    assert uploads() == set()


def test_resubmitting_replaces_the_earlier_files(client, ctx, uploads):
    assert ask(client, ctx).status_code == 200
    first = uploads()
    age(ctx, OTPVerification, seconds=61)
    assert ask(client, ctx).status_code == 200
    assert len(first) == len(uploads()) == 2 and not first & uploads()


def test_cleanup_removes_only_expired_signups_and_never_confirmed_files(client, ctx, uploads):
    assert ask(client, ctx).status_code == 200
    confirmed = uploads()
    assert verify(client).status_code == 201
    assert ask(client, ctx, primary_phone="9845022222", email="b@example.com").status_code == 200
    assert cleanup(ctx)["files_deleted"] == 0 and len(uploads()) == 4  # still within its 30 minutes
    result = cleanup(ctx, minutes=40)
    assert result["expired_registrations"] == 1 and result["files_deleted"] == 2
    assert uploads() == confirmed
    cleanup(ctx, days=400)
    assert uploads() == confirmed


def test_cleanup_leaves_files_it_has_no_record_of_and_stops_when_the_lookup_fails(client, ctx, uploads, monkeypatch):
    foreign = FileService._validate_and_store(JPEG, "a.jpg", "x")  # e.g. another environment sharing the bucket
    with ctx["db"]() as db:
        ours = upload_service.store(db, {"x": Upload(JPEG)}, upload_service.MENU_PHOTO)["x"]
    with monkeypatch.context() as m:
        m.setattr(upload_service, "_names_in_use", lambda *a: (_ for _ in ()).throw(RuntimeError("db down")))
        with pytest.raises(RuntimeError):
            cleanup(ctx, days=2)
    assert uploads() == {foreign, ours}
    cleanup(ctx, days=2)
    assert uploads() == {foreign}


class Upload:
    filename = "a.jpg"

    def __init__(self, content):
        import io
        self.file = io.BytesIO(content)


def test_files_mentioned_anywhere_in_the_database_are_kept(ctx, uploads):
    with ctx["db"]() as db:
        key = upload_service.store(db, {"x": Upload(JPEG)}, upload_service.KYC)["x"]
        db.scalars(sa.select(Resident)).first().kyc_documents = {"old": {"passport": "/" + key}}
        db.commit()
        upload_service.discard(db, [key])
    cleanup(ctx, days=2)
    assert uploads() == {key}


def test_unconfirmed_signups_share_one_storage_budget(client, ctx, uploads, monkeypatch):
    monkeypatch.setattr(upload_service, "REGISTRATION_BYTES", 2 * len(JPEG))
    assert ask(client, ctx).status_code == 200
    assert ask(client, ctx, primary_phone="9845022222", email="b@example.com").status_code == 429
    assert len(uploads()) == 2
    assert later(client, ctx, primary_phone="9845022222", email="b@example.com").status_code == 200


def test_delete_refuses_names_we_did_not_issue():
    for bad in ("../app/main.py", "uploads/kyc/../../x", "", None):
        with pytest.raises(ValueError):
            FileService.delete(bad)


# ---- 58: resident uploads
def test_kyc_resubmission_deletes_old_files_and_is_limited(client, ctx, uploads, monkeypatch):
    inbox = Inbox(monkeypatch)
    quick_add(client, ctx["tokens"], ctx["ids"])
    tok = resident_token(client, inbox)
    codes = [submit_kyc(client, tok).status_code for _ in range(6)]
    assert codes == [200] * 5 + [429]
    assert len(uploads()) == 4


def test_complaint_photos_are_limited_owned_and_cleaned_up(client, ctx, uploads, monkeypatch):
    inbox = Inbox(monkeypatch)
    quick_add(client, ctx["tokens"], ctx["ids"])
    headers = auth(resident_token(client, inbox))

    def upload():
        return client.post("/api/v1/resident/complaints/upload-photo", headers=headers, files={"photo": ("a.jpg", JPEG, "image/jpeg")})

    def complain(photo):
        return client.post("/api/v1/resident/complaints", headers=headers, json={"title": "Tap", "description": "Leaks", "photo_path": photo})

    keys = [upload().json()["data"]["photo_path"] for _ in range(10)]
    assert upload().status_code == 429
    assert complain(keys[0]).status_code == 201
    for bad in ("uploads/kyc/" + "0" * 32 + ".jpg.enc", "anything"):
        assert complain(bad).status_code == 400
    with ctx["db"]() as db:  # somebody else's photo
        db.scalar(sa.select(StoredUpload).where(StoredUpload.storage_key == keys[1])).owner_user_id = None
        db.commit()
    assert complain(keys[1]).status_code == 400
    cleanup(ctx, days=2)
    assert uploads() == {keys[0]}
    assert complain(keys[2]).status_code == 400  # already gone
    with ctx["db"]() as db:
        assert db.scalars(sa.select(Complaint.photo_path).where(Complaint.photo_path.is_not(None))).all() == [keys[0]]


# ---- 52: sign-up email caps
def test_one_inbox_gets_few_codes_whatever_the_phone(client, ctx):
    assert later(client, ctx, primary_phone="9845000000", email="victim@example.com").status_code == 200
    assert later(client, ctx, primary_phone="9845000001", email="victim@example.com").status_code == 429  # 60 s cooldown
    assert later(client, ctx, primary_phone="9845000002", email="victim+x@example.com").status_code == 429
    sent = 1
    for i in range(3, 30):
        age(ctx, OTPVerification, seconds=61)
        sent += later(client, ctx, primary_phone=f"98450000{i:02d}", email="victim@example.com").status_code == 200
    assert sent == settings.SIGNUP_EMAILS_PER_INBOX_HOURLY


def test_gmail_dots_are_the_same_inbox_but_similar_names_are_not(client, ctx):
    assert later(client, ctx, primary_phone="9845000000", email="a.b_c@gmail.com").status_code == 200
    assert later(client, ctx, primary_phone="9845000001", email="ab_c+1@gmail.com").status_code == 429
    assert later(client, ctx, primary_phone="9845000002", email="abxc@gmail.com").status_code == 200


def test_all_signups_together_are_capped_but_login_codes_are_not(client, ctx, monkeypatch):
    monkeypatch.setattr(settings, "SIGNUP_EMAILS_HOURLY", 2)
    codes = [later(client, ctx, primary_phone=f"984500000{i}", email=f"p{i}@example.com").status_code for i in range(3)]
    assert codes == [200, 200, 429]
    r = client.post("/api/v1/auth/change-password/request-otp", json={"email": "admin@example.com"})
    assert r.status_code == 200


# ---- 65: text is not a document
def test_json_paths_are_not_documents(client, ctx):
    body = form(ctx, passport_path="x", resident_selfie_path="uploads/kyc/" + "0" * 32 + ".jpg.enc")
    assert client.post(REQUEST, json=body).status_code == 200
    created = verify(client)
    assert created.status_code == 201
    rid = created.json()["data"]["resident_id"]
    approved = client.post(f"/api/v1/residents/{rid}/approve", headers=auth(ctx["tokens"]["pm1"]), json={})
    assert approved.status_code == 200, approved.text
    with ctx["db"]() as db:
        resident = db.get(Resident, uuid.UUID(rid))
        assert resident.passport_path is None and resident.resident_selfie_path is None
        assert resident.kyc_status == "PENDING" and resident.kyc_due_at is not None


def test_fake_paths_saved_before_the_fix_do_not_verify_kyc():
    from app.services.portal_service import kyc_submitted

    real = "uploads/kyc/" + "a" * 32 + ".jpg.enc"
    assert not kyc_submitted(Resident(resident_selfie_path="x", passport_path="x"))
    assert kyc_submitted(Resident(resident_selfie_path=real, passport_path=real))


# ---- 66: slow mail must not stop other requests
def test_slow_email_does_not_block_the_server(client, ctx, monkeypatch):
    sending, finish = threading.Event(), threading.Event()

    def slow(*a, **k):
        sending.set()
        finish.wait(10)
        return True

    monkeypatch.setattr(DevMockEmailProvider, "send_email", slow)
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(ask, client, ctx)
        assert sending.wait(10)
        started = time.monotonic()
        try:
            assert client.get("/api/v1/health/live").status_code == 200
            assert time.monotonic() - started < 3 and not job.done()
        finally:
            finish.set()
        assert job.result().status_code == 200


# ---- 67: an unapproved sign-up does not own a phone number
def signup(client, ctx, email, **over):
    assert later(client, ctx, email=email, **over).status_code == 200
    r = verify(client, email)
    assert r.status_code == 201, r.text
    return r.json()["data"]["resident_id"]


def test_staging_the_same_phone_does_not_disturb_the_first_person(client, ctx):
    assert later(client, ctx, email="genuine@example.com", full_name="Genuine").status_code == 200
    assert later(client, ctx, email="squatter@example.com", full_name="Squatter").status_code == 200
    r = verify(client, "genuine@example.com")
    assert r.status_code == 201 and r.json()["data"]["full_name"] == "Genuine"


def test_wrong_codes_with_an_email_only_count_against_that_email(client, ctx):
    for who in ("genuine@example.com", "squatter@example.com"):
        assert later(client, ctx, email=who).status_code == 200
    for _ in range(3):
        assert client.post(VERIFY, json={"phone": "9845011111", "otp": "000000", "email": "squatter@example.com"}).status_code == 400
    assert verify(client, "genuine@example.com", email="genuine@example.com").status_code == 201


def test_rejected_signup_frees_phone_and_email(client, ctx):
    rid = signup(client, ctx, "squatter@example.com")
    assert later(client, ctx, email="genuine@example.com").status_code == 409  # holds it for a while
    r = client.post(f"/api/v1/residents/{rid}/reject", headers=auth(ctx["tokens"]["pm1"]), json={"reason": "Unknown person"})
    assert r.status_code == 200, r.text
    signup(client, ctx, "genuine@example.com")


def test_waiting_signup_holds_a_phone_only_for_a_few_days(client, ctx):
    rid = signup(client, ctx, "squatter@example.com")
    with ctx["db"]() as db:
        user = db.get(Resident, uuid.UUID(rid)).user
        user.created_at = datetime.now(timezone.utc) - phone_claim_service.HOLD - timedelta(minutes=1)
        db.commit()
    signup(client, ctx, "genuine@example.com")
    with ctx["db"]() as db:
        old = db.get(Resident, uuid.UUID(rid))
        assert old.status == "REJECTED" and old.user.is_active is False and old.user.phone.startswith("released-")
        assert "registered again" in old.kyc_notes


def test_owner_can_add_the_real_person_at_once(client, ctx):
    rid = signup(client, ctx, "squatter@example.com")
    r = client.post("/api/v1/residents", headers=auth(ctx["tokens"]["pm1"]),
                    json={"full_name": "Real", "phone": "9845011111", "property_id": str(ctx["ids"]["p1"])})
    assert r.status_code == 201, r.text
    with ctx["db"]() as db:
        assert db.get(Resident, uuid.UUID(rid)).status == "REJECTED"


def test_approved_accounts_never_give_way(client, ctx):
    rid = signup(client, ctx, "first@example.com")
    assert client.post(f"/api/v1/residents/{rid}/approve", headers=auth(ctx["tokens"]["pm1"]), json={}).status_code == 200
    age(ctx, User, days=400)
    assert later(client, ctx, email="second@example.com").status_code == 409
    r = client.post("/api/v1/residents", headers=auth(ctx["tokens"]["pm1"]),
                    json={"full_name": "Other", "phone": "9845011111", "property_id": str(ctx["ids"]["p1"])})
    assert r.status_code == 409


def test_owner_sees_that_the_phone_is_not_verified(client, ctx):
    from app.models.notification import Notification

    signup(client, ctx, "asha@example.com")
    items = client.get("/api/v1/residents/pending-approvals", headers=auth(ctx["tokens"]["pm1"])).json()["data"]["items"]
    assert items[0]["phone_verified"] is False
    with ctx["db"]() as db:
        assert "not verified" in db.scalars(sa.select(Notification.body).where(Notification.kind == "NEW_SIGNUP")).first()


def test_emailed_code_cannot_be_used_on_the_legacy_phone_route(client, ctx):
    assert later(client, ctx).status_code == 200
    r = client.post("/api/v1/auth/resident/register", json={
        "phone": "9845011111", "otp": DevMockEmailProvider.get_last_otp("asha@example.com"), "full_name": "Asha",
        "property_id": str(ctx["ids"]["p1"]), "email": "someone.else@example.com", "password": "secret-123"})
    assert r.status_code == 400


# ---- the same on real PostgreSQL (JSON columns, advisory lock, SKIP LOCKED), in the migrated test database
def test_cleanup_and_email_cap_on_postgres(migrated_test_database, uploads, monkeypatch):
    from app.core.exceptions import TooManyRequestsError
    from app.db.session import SessionLocal, engine
    from app.services.otp_service import OTPService

    if engine.dialect.name != "postgresql":
        pytest.skip("needs PostgreSQL")
    with SessionLocal() as db:
        used, unused = (upload_service.store(db, {"x": Upload(JPEG)}, upload_service.REGISTRATION)["x"] for _ in range(2))
        expired = PendingResidentRegistration(phone="9845033333", email="pg@example.com", registration_data={"passport_path": unused},
                                              expires_at=datetime.now(timezone.utc) - timedelta(hours=1))
        live = PendingResidentRegistration(phone="9845033333", email="pg2@example.com", registration_data={"passport_path": used},
                                           expires_at=datetime.now(timezone.utc) + timedelta(days=9))
        db.add_all([expired, live])
        db.commit()
        try:
            upload_service.cleanup(db)
            assert uploads() == {used}
            upload_service.cleanup(db, datetime.now(timezone.utc) + timedelta(days=2))
            assert uploads() == {used}

            monkeypatch.setattr(settings, "SIGNUP_EMAILS_HOURLY", 3)

            def send(i):
                with SessionLocal() as own:
                    try:
                        OTPService(own).request_registration_otp(f"984503444{i}", f"pg{i}@example.org")
                        return 1
                    except TooManyRequestsError:
                        return 0

            with ThreadPoolExecutor(8) as pool:
                assert sum(pool.map(send, range(8))) == 3
        finally:
            db.execute(sa.delete(OTPVerification).where(OTPVerification.email.like("pg%@example.org")))
            db.execute(sa.delete(PendingResidentRegistration))
            db.execute(sa.delete(StoredUpload))
            db.commit()


def test_complaint_photo_is_served_to_the_sender_and_the_owner_only(client, ctx, uploads, monkeypatch):
    inbox = Inbox(monkeypatch)
    quick_add(client, ctx["tokens"], ctx["ids"])
    headers = auth(resident_token(client, inbox))
    key = client.post("/api/v1/resident/complaints/upload-photo", headers=headers, files={"photo": ("a.jpg", JPEG, "image/jpeg")}).json()["data"]["photo_path"]
    made = client.post("/api/v1/resident/complaints", headers=headers, json={"title": "Tap", "description": "Leaks", "photo_path": key})
    url = f"/api/v1/complaints/{made.json()['data']['id']}/photo"
    for who in (headers, auth(ctx["tokens"]["admin"])):
        got = client.get(url, headers=who)
        assert got.status_code == 200 and got.content == JPEG and got.headers["content-type"] == "image/jpeg"
    assert client.get(url, headers=auth(ctx["tokens"]["res1"])).status_code == 403
    assert client.get(url).status_code == 401
    with ctx["db"]() as db:  # an old complaint naming a file that is not its sender's complaint photo
        db.scalar(sa.select(StoredUpload).where(StoredUpload.storage_key == key)).purpose = "KYC"
        db.commit()
    assert client.get(url, headers=auth(ctx["tokens"]["admin"])).status_code == 404


def test_open_complaints_ignore_the_page_size(client, ctx):
    owner = auth(ctx["tokens"]["admin"])
    with ctx["db"]() as db:
        resident = db.scalar(sa.select(Resident))
        db.add_all(Complaint(property_id=resident.property_id, resident_id=resident.id, category="OTHER", title=str(i), description="d",
                             status=s) for i, s in enumerate(("PENDING", "OPEN", "ASSIGNED", "IN_PROGRESS", "RESOLVED", "CLOSED", "RESOLVED")))
        db.commit()

    def got(**q):
        return sorted(c["status"] for c in client.get("/api/v1/complaints", headers=owner, params=q).json()["data"])

    assert got(state="open", limit=1) == ["ASSIGNED", "IN_PROGRESS", "OPEN", "PENDING"]
    assert got(state="done") == ["CLOSED", "RESOLVED", "RESOLVED"] and len(got(state="done", limit=1)) == 1 and len(got()) == 7
