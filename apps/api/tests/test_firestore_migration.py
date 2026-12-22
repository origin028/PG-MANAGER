"""scripts/migrate_launch_hardening.py on the Firestore emulator: a dry run reads, and writes nothing."""
import base64
import importlib.util
from pathlib import Path

import pytest

from tests.firestore_support import World, build_client, needs_emulator

pytestmark = needs_emulator


def _everything() -> dict:
    from app.firestore_db.client import db

    return {c.id: {s.id: s.to_dict() for s in c.stream()} for c in db().collections()}


def test_dry_run_writes_nothing(monkeypatch):
    from app.core.config import settings
    from app.firestore_db import ops, repo
    from app.firestore_db.client import db
    from app.firestore_db.fsutil import this_month

    w = World(build_client())
    monkeypatch.setattr(settings, "RENT_BILLING_START_MONTH", ops._shift(this_month(), -2))
    res = w.resident(security_deposit=4000.0, check_in_date=f"{ops._shift(this_month(), -2)}-01", bed_id="no-such-bed")
    db().collection("users").document(res.doc["user_id"]).update({"phone": "9876543210",
                                                                  "password_hash": repo.get_password_hash("9876543210")})
    db().collection("kyc_documents").document(f"{res.id}_aadhaar_front").set(
        {"resident_id": res.id, "doc_type": "aadhaar_front", "content_type": "image/jpeg",
         "data_b64": base64.b64encode(b"\xff\xd8\xff photo").decode()})
    db().collection("password_otps").document(f"{w.cid}@old.test").set(
        {"otp_hash": "x", "created_at": "2025-01-01T00:00:00+00:00", "expires_at": "2025-01-01T00:15:00+00:00"})

    spec = importlib.util.spec_from_file_location("migrate_launch_hardening",
                                                  Path(__file__).resolve().parents[1] / "scripts" / "migrate_launch_hardening.py")
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    before = _everything()
    report = mig.run(out=lambda _: None)
    assert _everything() == before, "a dry run changed the database"
    assert report.get("passwords", "logins whose password is their mobile number: replaced, signed out") >= 1
    assert report.get("photos", "unencrypted photos encrypted") >= 1
    assert report.get("deposits", "opening deposit entries created") >= 1
    assert report.get("codes", "expired one-time codes deleted") >= 1
    with pytest.raises(SystemExit):
        mig.run(apply=True, project="demo-somewhere-else", out=lambda _: None)
    assert _everything() == before
