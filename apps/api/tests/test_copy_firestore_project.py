"""scripts/copy_firestore_project.py between two projects on one Firestore emulator (demo-src -> demo-dst).

    FIRESTORE_EMULATOR_HOST=127.0.0.1:8791 pytest tests/test_copy_firestore_project.py

The emulator tests are skipped without FIRESTORE_EMULATOR_HOST, so they can never reach a real project.
The credential tests at the bottom need nothing.
"""
import datetime as dt
import importlib.util
import json
import os
import urllib.request
from pathlib import Path

import pytest

SRC, DST = "demo-src", "demo-dst"
EMULATOR = os.environ.get("FIRESTORE_EMULATOR_HOST")
needs_emulator = pytest.mark.skipif(not EMULATOR, reason="needs the Firestore emulator")
SENTINEL = "Asha Sentinel-Name 98765 43210"  # personal-looking content that must never be printed
EMAIL_ID = "asha.sentinel@example.com"       # a personal-looking document ID


def _load():
    path = Path(__file__).resolve().parents[1] / "scripts" / "copy_firestore_project.py"
    spec = importlib.util.spec_from_file_location("copy_firestore_project", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cfp = _load()


def _client(project):
    from google.cloud import firestore

    return firestore.Client(project=project)


def _wipe(project):
    req = urllib.request.Request(f"http://{EMULATOR}/emulator/v1/projects/{project}/databases/(default)/documents",
                                 method="DELETE")
    urllib.request.urlopen(req).read()


def _dump(client) -> dict:
    """{document path: hash} for every existing document at any depth."""
    res = {}
    for _coll, refs in cfp.walk(client, "test", set()):
        for snap in client.get_all(refs):
            if snap.exists:
                res[snap.reference.path] = cfp.doc_hash(snap.to_dict())
    return res


def _run(capsys, *extra):
    rc = cfp.main(["--source-project", SRC, "--target-project", DST, *extra])
    text = capsys.readouterr().out
    assert SENTINEL not in text and EMAIL_ID not in text and "98765" not in text
    return rc, text


@pytest.fixture
def seeded(monkeypatch):
    from google.api_core.datetime_helpers import DatetimeWithNanoseconds
    from google.cloud.firestore_v1 import GeoPoint

    for name in ("SOURCE_TOKEN", "TARGET_TOKEN", "GOOGLE_CLOUD_PROJECT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(cfp.time, "sleep", lambda s: None)
    _wipe(SRC)
    _wipe(DST)
    src = _client(SRC)
    prop = src.collection("properties").document("p1")
    prop.set({"name": "Home 1", "location": GeoPoint(12.9716, 77.5946), "beds": 40})
    prop.collection("rooms").document("r1").set({"number": "101", "property": prop})
    prop.collection("rooms").document("r1").collection("beds").document("b1").set({"label": "A", "rent": 6500.5})
    src.collection("residents").document("res1").set({
        "full_name": SENTINEL, "phone": "9876543210", "active": True, "left_at": None,
        "deposit": 4000, "big": 2 ** 62, "ratio": -0.0, "score": 0.1 + 0.2,
        "checked_in": dt.datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=dt.timezone.utc),
        "precise": DatetimeWithNanoseconds(2026, 5, 6, 7, 8, 9, nanosecond=123456789, tzinfo=dt.timezone.utc),
        "property": prop, "history": [{"bed": prop.collection("rooms").document("r1"), "on": "2026-01-02"}, 3, "x"],
        "prefs": {"veg": True, "a.b": "dotted key", "empty": {}, "list": []}, "unicode": "नमस्ते ✓",
    })
    src.collection("login_index").document(EMAIL_ID).set({"user_id": "u1"})
    # Encrypted ID photos are raw bytes up to ~1 MiB: 14 x 600 KB crosses the 3 MiB-per-batch cap.
    for i in range(14):
        src.collection("kyc_documents").document(f"k{i}").set(
            {"resident_id": "res1", "data_enc": os.urandom(600_000), "content_type": "image/jpeg"})
    # A parent that does not exist but holds a subcollection.
    src.collection("phantoms").document("ghost").collection("children").document("c1").set({"n": 1})
    # A large collection that crosses the 400-writes-per-batch limit several times.
    for part in range(0, 1200, 400):
        batch = src.batch()
        for i in range(part, part + 400):
            batch.set(src.collection("payments").document(f"pay{i:04d}"), {"amount": i, "n": str(i)})
        batch.commit()
    src.collection("auth_counters").document("c1").set({"count": 3})
    return src


@needs_emulator
def test_dry_run_writes_nothing(seeded, capsys):
    rc, text = _run(capsys)
    assert rc == 0
    assert "dry run: nothing was written" in text
    assert "payments" in text and "1200" in text and "properties/*/rooms/*/beds" in text
    assert _dump(_client(DST)) == {}


@needs_emulator
def test_apply_copies_everything_exactly_and_is_idempotent(seeded, capsys):
    from google.cloud.firestore_v1 import GeoPoint

    before = _dump(seeded)
    rc, text = _run(capsys, "--apply")
    assert rc == 0, text
    dst = _client(DST)
    after = _dump(dst)
    assert after == before and len(after) == 1 + 1 + 1 + 1 + 1 + 14 + 1 + 1200 + 1

    res = dst.collection("residents").document("res1").get().to_dict()
    assert res["property"]._client.project == DST and res["property"].path == "properties/p1"
    assert res["history"][0]["bed"]._client.project == DST
    assert res["left_at"] is None and res["big"] == 2 ** 62 and res["prefs"]["a.b"] == "dotted key"
    assert res["precise"].microsecond == 123456 and res["checked_in"].microsecond == 678901
    assert dst.document("properties/p1").get().to_dict()["location"] == GeoPoint(12.9716, 77.5946)
    src_photo = seeded.document("kyc_documents/k3").get().to_dict()["data_enc"]
    assert dst.document("kyc_documents/k3").get().to_dict()["data_enc"] == src_photo
    assert dst.document("phantoms/ghost/children/c1").get().exists
    assert not dst.document("phantoms/ghost").get().exists

    rc, text = _run(capsys, "--apply")  # a second plain --apply refuses: the target now has data
    assert rc == 2 and "REFUSED" in text
    rc, text = _run(capsys, "--apply", "--allow-nonempty")  # resume / re-run: same result
    assert rc == 0, text
    assert _dump(dst) == before

    rc, text = _run(capsys, "--verify-all")
    assert rc == 0 and "0 mismatches" in text
    rc, text = _run(capsys, "--verify", "--seed", "1")
    assert rc == 0 and "0 mismatches" in text


@needs_emulator
def test_verify_reports_differences_by_id_only(seeded, capsys):
    assert _run(capsys, "--apply")[0] == 0
    dst = _client(DST)
    dst.document("residents/res1").update({"deposit": 1})
    dst.document("payments/pay0007").delete()
    dst.document("payments/extra").set({"amount": 1})
    dst.document(f"login_index/{EMAIL_ID}").update({"user_id": "u2"})

    rc, text = _run(capsys, "--verify-all")
    assert rc == 1
    assert "data differs: residents/res1" in text
    assert "missing in target: payments/pay0007" in text
    assert "only in target: payments/extra" in text
    assert "data differs: login_index/#" in text  # the email-like ID is hashed, never printed
    assert "deposit" not in text


@needs_emulator
def test_refusals(seeded, capsys):
    rc, text = cfp.main(["--source-project", SRC, "--target-project", SRC, "--apply"]), capsys.readouterr().out
    assert rc == 2 and "same" in text

    _client(DST).document("existing/doc").set({"x": 1})
    rc, text = _run(capsys, "--apply")
    assert rc == 2 and "already has data" in text
    assert set(_dump(_client(DST))) == {"existing/doc"}


@needs_emulator
def test_skip(seeded, capsys):
    rc, text = _run(capsys, "--apply", "--skip", "auth_counters,no_such")
    assert rc == 0, text
    assert "skip auth_counters: skipped by --skip" in text and "skip no_such: not in source" in text
    assert "not copied (--skip): auth_counters" in text
    assert not _client(DST).document("auth_counters/c1").get().exists
    assert _run(capsys, "--verify-all", "--skip", "auth_counters")[0] == 0
    assert _run(capsys, "--verify-all")[0] == 1  # without --skip the missing collection shows up


@needs_emulator
def test_transient_errors_are_retried(seeded, capsys, monkeypatch):
    from google.api_core import exceptions

    real_commit = __import__("google.cloud.firestore_v1.batch", fromlist=["WriteBatch"]).WriteBatch.commit
    failures = {"n": 0}

    def flaky(self, *a, **kw):
        if failures["n"] < 2:
            failures["n"] += 1
            raise exceptions.ResourceExhausted("quota")
        return real_commit(self, *a, **kw)

    monkeypatch.setattr("google.cloud.firestore_v1.batch.WriteBatch.commit", flaky)
    rc, text = _run(capsys, "--apply")
    assert rc == 0 and failures["n"] == 2 and "ResourceExhausted, retrying" in text
    assert _dump(_client(DST)) == _dump(seeded)


# --- credentials: no emulator needed ----------------------------------------------------------------------

def test_token_from_environment_is_used_and_never_printed(monkeypatch, capsys):
    monkeypatch.setenv("SOURCE_TOKEN", "ya29.dummy-test-token")
    creds, desc = cfp.load_credentials("source", None, "SOURCE_TOKEN", "proj-a")
    assert creds.token == "ya29.dummy-test-token" and creds.quota_project_id == "proj-a"
    assert desc == "access token from $SOURCE_TOKEN" and "ya29" not in desc
    monkeypatch.delenv("SOURCE_TOKEN")
    assert cfp.load_credentials("source", None, "SOURCE_TOKEN", "proj-a") == (None, "Application Default Credentials")


def test_credentials_files(tmp_path):
    au = tmp_path / "user.json"
    au.write_text(json.dumps({"type": "authorized_user", "client_id": "dummy", "client_secret": "dummy",
                              "refresh_token": "dummy"}))
    creds, desc = cfp.load_credentials("target", str(au), "TARGET_TOKEN", "proj-b")
    assert desc == "authorized-user file" and creds.quota_project_id == "proj-b"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"type": "external_account"}))
    with pytest.raises(cfp.Refused):
        cfp.load_credentials("target", str(bad), "TARGET_TOKEN", "proj-b")


def test_safe_ids():
    assert cfp.safe_id("pay0001") == "pay0001"
    assert cfp.safe_id("a@b.com").startswith("#") and cfp.safe_id("9876543210").startswith("#")
    assert cfp.pattern("properties/p1/rooms/r1/beds") == "properties/*/rooms/*/beds"
