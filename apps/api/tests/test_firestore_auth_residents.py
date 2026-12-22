"""Firestore backend: sign-in, sessions, resident lifecycle, beds and deposits.

Needs the Firestore emulator and is skipped without it:
    FIRESTORE_EMULATOR_HOST=127.0.0.1:8451 GOOGLE_CLOUD_PROJECT=demo-f pytest tests/test_firestore_auth_residents.py
"""
import importlib.util
import os
import re
import threading
import urllib.request
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.exceptions import BadRequestError, ConflictError
from app.core.rate_limit import reset_rate_limits
from app.core.security import create_access_token, create_refresh_token

EMULATOR = os.environ.get("FIRESTORE_EMULATOR_HOST")
PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT", "")
pytestmark = pytest.mark.skipif(not (EMULATOR and PROJECT.startswith("demo-")),
                                reason="needs the Firestore emulator and a demo- project")

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
OWNER_PW, RES_PW = "Owner-pass-2026", "Resident-pass-1"


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def repo():
    req = urllib.request.Request(f"http://{EMULATOR}/emulator/v1/projects/{PROJECT}/databases/(default)/documents", method="DELETE")
    urllib.request.urlopen(req, timeout=10).read()
    from app.firestore_db import repo as r

    reset_rate_limits()
    return r


@pytest.fixture
def mails(monkeypatch):
    sent = []

    class Box:
        def send_email(self, to, subject, text, *a, **k):
            sent.append((to, subject, text))
            return True

    from app.api.v1.firestore_endpoints import auth
    from app.firestore_db import notifications

    monkeypatch.setattr(auth, "get_email_provider", lambda: Box())
    monkeypatch.setattr(notifications, "get_email_provider", lambda: Box())
    return sent


@pytest.fixture
def api(repo, mails):
    from app.api.v1.firestore_endpoints import auth, resident_mobile, residents
    from app.firestore_db.auth_deps import FSUser, require_active_resident
    from app.main import app as real

    app = FastAPI(exception_handlers=real.exception_handlers)
    app.include_router(auth.router, prefix="/api/v1/auth")
    app.include_router(residents.router, prefix="/api/v1/residents")
    app.include_router(resident_mobile.router, prefix="/api/v1/resident")

    @app.get("/api/v1/resident/probe")
    def probe(user: FSUser = Depends(require_active_resident)):
        return {"id": user.resident["id"]}

    return TestClient(app, raise_server_exceptions=False)


class Home:
    def __init__(self, repo, code="A"):
        self.company = repo.create_company(name=f"Co {code}", code=code, email=f"co-{code}@example.com", phone="")
        self.prop = repo.create_property(company_id=self.company["id"], name=f"Home {code}", code=code)
        self.room = repo.create_room(property_id=self.prop["id"], room_number="101")
        self.beds = [repo.create_bed(property_id=self.prop["id"], room_id=self.room["id"], room_number="101",
                                     bed_number=f"101-{n}", monthly_rent=5000) for n in "AB"]
        self.owner = repo.create_user(company_id=self.company["id"], role_name="SUPER_ADMIN", full_name="Owner",
                                      email=f"owner-{code}@example.com".lower(), password=OWNER_PW)


@pytest.fixture
def home(repo):
    return Home(repo)


def login(api, who, pw):
    return api.post("/api/v1/auth/login", json={"identifier": who, "password": pw})


def bearer(res):
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['data']['access_token']}"}


@pytest.fixture
def owner(api, home):
    return bearer(login(api, home.owner["email"], OWNER_PW))


def onboard(api, owner, home, phone="9876500001", email="r1@example.com", **extra):
    return api.post("/api/v1/residents/onboard", headers=owner, json={
        "full_name": "Asha Rao", "phone": phone, "email": email, "property_id": home.prop["id"], "monthly_rent": 5000, **extra})


def add_resident(api, owner, home, **kw):
    rid = onboard(api, owner, home, **kw).json()["data"]["id"]
    assert api.post(f"/api/v1/residents/{rid}/set-password", headers=owner, json={"password": RES_PW}).status_code == 200
    return rid


def pending(repo, home, phone="9876500009", email="p@example.com"):
    return repo.request_resident_signup(company_id=home.company["id"], property_id=home.prop["id"],
                                        property_name="Home", full_name="Pending Person", phone=phone, email=email)


def count(repo, coll):
    return len(list(repo.db().collection(coll).stream()))


# --- 16 / 17: bootstrap -------------------------------------------------------

def test_bootstrap_never_makes_up_or_prints_a_password(repo, monkeypatch):
    for name in ("BOOTSTRAP_OWNER_PASSWORD", "OWNER_INVITE_EMAIL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(SystemExit, match="OWNER_INVITE_EMAIL"):
        load_script("bootstrap_firestore").main()
    assert count(repo, "users") == 0


def test_bootstrap_refuses_a_weak_password_and_never_echoes_a_given_one(repo, monkeypatch, capsys):
    boot = load_script("bootstrap_firestore")
    monkeypatch.setenv("BOOTSTRAP_OWNER_PASSWORD", "admin")
    with pytest.raises(SystemExit):
        boot.main()
    assert count(repo, "users") == 0
    monkeypatch.setenv("BOOTSTRAP_OWNER_PASSWORD", OWNER_PW)
    boot.main()
    assert OWNER_PW not in capsys.readouterr().out


def test_bootstrap_rerun_leaves_a_rotated_owner_alone(repo, monkeypatch):
    monkeypatch.setenv("BOOTSTRAP_OWNER_PASSWORD", OWNER_PW)
    boot = load_script("bootstrap_firestore")
    boot.main()
    owner = repo.get_user_by_email("admin@originliving.app")
    repo.set_user_password(owner["id"], "Rotated-pass-99")
    before = count(repo, "users"), count(repo, "companies")
    boot.main()
    assert (count(repo, "users"), count(repo, "companies")) == before
    assert repo.authenticate("admin@originliving.app", "Rotated-pass-99")["id"] == owner["id"]


def test_bootstrap_skips_when_a_different_owner_exists(repo, home, monkeypatch):
    monkeypatch.setenv("BOOTSTRAP_OWNER_PASSWORD", OWNER_PW)
    load_script("bootstrap_firestore").main()
    assert count(repo, "companies") == 1


def test_published_admin_password_is_refused_and_the_reset_script_lets_the_owner_back_in(api, repo, home, capsys):
    repo.set_user_password(home.owner["id"], "admin")
    res = login(api, home.owner["email"], "admin")
    assert (res.status_code, res.json()["error"]["code"]) == (403, "PASSWORD_RESET_REQUIRED")
    script = load_script("reset_firestore_password")
    assert [u["id"] for u in script.check()] == [home.owner["id"]]
    # An old re-run may also have pointed the email at a duplicate account.
    repo.db().collection("login_index").document(home.owner["email"]).set({"user_id": "someone-else"})
    [user] = script.find(home.owner["email"])
    script.reset(user, "Fresh-owner-pass-1")
    assert login(api, home.owner["email"], "Fresh-owner-pass-1").status_code == 200


def test_deploy_script_does_not_publish_a_password():
    sh = (Path(__file__).resolve().parents[3] / "infra/firebase/deploy_firestore.sh").read_text()
    assert "/ admin" not in sh and "OWNER_INVITE_EMAIL" in sh and "BOOTSTRAP_OWNER_PASSWORD" not in sh


# --- 22: initial resident passwords ---------------------------------------------

def test_new_resident_password_is_not_their_phone_and_email_has_a_link_instead(api, repo, home, owner, mails):
    res = onboard(api, owner, home)
    assert res.status_code == 201 and res.json()["data"]["invite_sent"] is True
    assert login(api, "9876500001", "9876500001").status_code == 401
    text = mails[-1][2]
    assert "Password:" not in text and not re.search(r"\b\d{6}\b", text)
    token = re.search(r"/create-password#token=([\w.-]+)", text).group(1)
    weak = api.post("/api/v1/auth/password-link/set", json={"token": token, "new_password": "9876500001"})
    assert weak.status_code == 400
    assert api.post("/api/v1/auth/password-link/set", json={"token": token, "new_password": RES_PW}).status_code == 200
    assert login(api, "+91 98765 00001", RES_PW).status_code == 200


def test_existing_phone_password_is_refused_but_email_code_and_owner_reset_work(api, repo, home, owner, mails):
    rid = onboard(api, owner, home).json()["data"]["id"]
    uid = repo.get_resident(rid)["user_id"]
    repo.set_user_password(uid, "9876500001")  # how accounts used to be created
    res = login(api, "9876500001", "9876500001")
    assert (res.status_code, res.json()["error"]["code"]) == (403, "PASSWORD_RESET_REQUIRED")
    assert api.post("/api/v1/auth/resident/login/otp/request", json={"phone": "9876500001"}).status_code == 200
    code = re.search(r"code is (\d{6})", mails[-1][2]).group(1)
    assert api.post("/api/v1/auth/resident/login/otp/verify", json={"phone": "9876500001", "otp": code}).status_code == 200
    assert api.post(f"/api/v1/residents/{rid}/set-password", headers=owner, json={"password": "9876500001"}).status_code == 400
    assert api.post(f"/api/v1/residents/{rid}/set-password", headers=owner, json={"password": RES_PW}).status_code == 200
    assert login(api, "9876500001", RES_PW).status_code == 200


def test_approved_resident_password_is_not_their_phone(api, repo, home, owner):
    p = pending(repo, home)
    assert api.post(f"/api/v1/residents/{p['id']}/approve", headers=owner,
                    json={"room_id": home.room["id"], "bed_id": home.beds[0]["id"], "monthly_rent": 5000}).status_code == 200
    assert login(api, "9876500009", "9876500009").status_code == 401


# --- 15: throttling ---------------------------------------------------------------

@pytest.fixture
def limits_on(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    reset_rate_limits()


def test_login_locks_after_repeated_failures_and_survives_a_restart(api, home, limits_on):
    for _ in range(settings.LOGIN_MAX_ATTEMPTS):
        assert login(api, home.owner["email"], "wrong-pass").status_code == 401
    assert login(api, home.owner["email"], OWNER_PW).status_code == 429
    reset_rate_limits()  # what a recycled Cloud Run instance does
    assert login(api, home.owner["email"], OWNER_PW).status_code == 429


def test_login_is_limited_per_ip_whatever_the_identifier(api, limits_on):
    codes = [login(api, f"nobody{i}@example.com", "wrong-pass").status_code for i in range(11)]
    assert codes[-1] == 429


def test_registration_codes_cannot_flood_one_inbox(api, home, mails, limits_on):
    for i in range(12):
        reset_rate_limits()  # take the per-IP and per-phone limits out of the picture
        res = api.post("/api/v1/auth/resident/register/otp/request", data={
            "primary_phone": f"98765001{i:02d}", "email": "victim@example.com", "full_name": "Some One", "property_id": home.prop["id"]})
    assert res.status_code == 429 and len(mails) == 6


def test_codes_are_hashed_single_use_and_die_after_five_wrong_guesses(repo):
    repo.save_password_otp("a@example.com", "123456", 15)
    assert "123456" not in str(repo.db().collection("password_otps").document("a@example.com").get().to_dict())
    assert repo.consume_password_otp("a@example.com", "123456") and not repo.consume_password_otp("a@example.com", "123456")
    repo.save_password_otp("a@example.com", "123456", 15)
    for _ in range(5):
        assert not repo.consume_password_otp("a@example.com", "000000")
    assert not repo.consume_password_otp("a@example.com", "123456")
    repo.save_password_otp("a@example.com", "123456", -1)
    assert not repo.consume_password_otp("a@example.com", "123456")


def test_code_mailed_before_the_upgrade_still_works(repo):
    repo.db().collection("password_otps").document("a@example.com").set(
        {"otp": "654321", "created_at": repo.now_iso(), "expires_at": "2099-01-01T00:00:00+00:00"})
    assert repo.consume_password_otp("a@example.com", "654321")


def test_odd_identifiers_are_just_unknown(api):
    for who in ("a/b", "a/b/c", "..", "__x__", "/"):
        assert login(api, who, "whatever").status_code == 401


# --- 14: sessions ---------------------------------------------------------------------

def refresh(api, token):
    return api.post("/api/v1/auth/refresh", json={"refresh_token": token})


def me(api, tokens):
    return api.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}).status_code


def test_logout_ends_that_session_only(api, home):
    a, b = (login(api, home.owner["email"], OWNER_PW).json()["data"] for _ in range(2))
    assert api.post("/api/v1/auth/logout", json={"refresh_token": a["refresh_token"]}).status_code == 200
    assert me(api, a) == 401 and refresh(api, a["refresh_token"]).status_code == 401
    assert me(api, b) == 200 and refresh(api, b["refresh_token"]).status_code == 200
    assert api.post("/api/v1/auth/logout").status_code == 200  # old clients send nothing


def test_refresh_rotates_and_replay_ends_every_session(api, repo, home, monkeypatch):
    monkeypatch.setattr(repo, "REFRESH_GRACE_SECONDS", 0)  # the grace for parallel tabs has passed
    first = login(api, home.owner["email"], OWNER_PW).json()["data"]
    second = refresh(api, first["refresh_token"]).json()["data"]
    assert me(api, second) == 200
    assert refresh(api, first["refresh_token"]).status_code == 401
    assert me(api, second) == 401 and refresh(api, second["refresh_token"]).status_code == 401


def test_two_tabs_refreshing_together_both_stay_signed_in(api, repo, home):
    first = login(api, home.owner["email"], OWNER_PW).json()["data"]
    tab_a = refresh(api, first["refresh_token"]).json()["data"]
    tab_b = refresh(api, first["refresh_token"]).json()["data"]  # within the grace period
    assert me(api, tab_a) == 200 and me(api, tab_b) == 200
    assert refresh(api, tab_a["refresh_token"]).status_code == 200
    assert refresh(api, tab_b["refresh_token"]).status_code == 200
    doc = repo.get_user(home.owner["id"])
    assert first["refresh_token"] not in str(doc) and all("jti" not in s for s in doc["sessions"].values())


def test_password_change_ends_old_sessions_and_returns_a_new_one(api, home):
    old = login(api, home.owner["email"], OWNER_PW).json()["data"]
    res = api.post("/api/v1/auth/change-password", headers={"Authorization": f"Bearer {old['access_token']}"},
                   json={"current_password": OWNER_PW, "new_password": "Another-pass-1"})
    assert res.status_code == 200
    assert me(api, old) == 401 and refresh(api, old["refresh_token"]).status_code == 401
    assert me(api, res.json()["data"]) == 200


def test_reset_by_code_and_owner_reset_end_old_sessions(api, repo, home, owner):
    rid = add_resident(api, owner, home)
    old = login(api, "9876500001", RES_PW).json()["data"]
    repo.save_password_otp("r1@example.com", "123456", 15)
    assert api.post("/api/v1/auth/change-password/reset-with-otp",
                    json={"email": "r1@example.com", "otp": "123456", "new_password": "Second-pass-2"}).status_code == 200
    assert me(api, old) == 401
    old = login(api, "9876500001", "Second-pass-2").json()["data"]
    api.post(f"/api/v1/residents/{rid}/set-password", headers=owner, json={"password": RES_PW})
    assert me(api, old) == 401 and refresh(api, old["refresh_token"]).status_code == 401


def test_tokens_from_before_sessions_work_until_the_credentials_change(api, repo, home):
    uid = home.owner["id"]
    repo.db().collection("users").document(uid).update({"token_version": None, "sessions": None})  # an old record
    legacy = {"access_token": create_access_token(uid, {"role": "SUPER_ADMIN"}), "refresh_token": create_refresh_token(uid)}
    other = create_refresh_token(uid)
    assert me(api, legacy) == 200
    assert refresh(api, legacy["refresh_token"]).status_code == 200
    repo.db().collection("users").document(uid).update({"token_version": 0})
    repo.set_user_password(uid, "Another-pass-1")
    assert me(api, legacy) == 401 and refresh(api, other).status_code == 401


def test_replayed_old_style_refresh_token_is_caught(api, home):
    old = create_refresh_token(home.owner["id"])
    new = refresh(api, old).json()["data"]
    assert refresh(api, old).status_code == 401 and me(api, new) == 401


# --- 24 / 35: access off, check-out, KYC ---------------------------------------------------

def test_access_off_blocks_the_app_but_still_shows_why(api, repo, home, owner):
    rid = add_resident(api, owner, home)
    old = login(api, "9876500001", RES_PW).json()["data"]
    assert api.post(f"/api/v1/residents/{rid}/access", headers=owner, json={"enabled": False}).json()["data"]["portal_reason"] == "OWNER"
    assert me(api, old) == 401 and refresh(api, old["refresh_token"]).status_code == 401
    hdr = bearer(login(api, "9876500001", RES_PW))
    for path in ("dashboard", "invoices", "probe", "profile"):
        res = api.get(f"/api/v1/resident/{path}", headers=hdr)
        assert (res.status_code, res.json()["error"]["code"]) == (403, "PORTAL_OFF"), path
    assert api.post("/api/v1/resident/exit-request", headers=hdr).status_code == 403
    for path in ("portal", "kyc", "property-contacts"):
        assert api.get(f"/api/v1/resident/{path}", headers=hdr).status_code == 200, path
    portal = api.get("/api/v1/resident/portal", headers=hdr).json()["data"]
    assert (portal["enabled"], portal["reason"]) == (False, "OWNER")
    api.post(f"/api/v1/residents/{rid}/access", headers=owner, json={"enabled": True})
    assert api.get("/api/v1/resident/probe", headers=hdr).json() == {"id": rid}


def test_checkout_closes_the_login_and_frees_the_number(api, repo, home, owner):
    rid = add_resident(api, owner, home, bed_id=home.beds[0]["id"], room_id=home.room["id"], monthly_rent=0)
    old = login(api, "9876500001", RES_PW).json()["data"]
    assert api.post(f"/api/v1/residents/{rid}/checkout", headers=owner, json={}).status_code == 200
    assert me(api, old) == 401 and refresh(api, old["refresh_token"]).status_code == 401
    assert login(api, "9876500001", RES_PW).status_code == 401
    r = repo.get_resident(rid)
    assert (r["status"], r["bed_id"], repo.get_bed(home.beds[0]["id"])["status"]) == ("CHECKED_OUT", None, "AVAILABLE")
    assert api.post(f"/api/v1/residents/{rid}/access", headers=owner, json={"enabled": True}).status_code == 400
    assert onboard(api, owner, home).status_code == 201  # the same person moves back in


def test_resident_checked_out_before_the_upgrade_is_locked_out_too(api, repo, home, owner):
    rid = add_resident(api, owner, home)
    old = login(api, "9876500001", RES_PW).json()["data"]
    repo.update_resident(rid, {"status": "CHECKED_OUT"})  # old check-out left the login open
    assert me(api, old) == 401 and refresh(api, old["refresh_token"]).status_code == 401
    assert login(api, "9876500001", RES_PW).status_code == 401
    assert onboard(api, owner, home).status_code == 201


def test_notice_period_keeps_access(api, repo, home, owner):
    rid = add_resident(api, owner, home)
    repo.update_resident(rid, {"status": "NOTICE_PERIOD"})
    assert api.get("/api/v1/resident/probe", headers=bearer(login(api, "9876500001", RES_PW))).status_code == 200


def test_missed_kyc_deadline_pauses_access_and_verifying_reopens_it(api, repo, home, owner):
    rid = add_resident(api, owner, home)
    hdr = bearer(login(api, "9876500001", RES_PW))
    assert api.get(f"/api/v1/residents/{rid}", headers=owner).json()["data"]["kyc_days_left"] == 7
    repo.update_resident(rid, {"kyc_due_at": "2020-01-01T00:00:00+00:00"})
    assert api.get("/api/v1/resident/probe", headers=hdr).json()["error"]["code"] == "PORTAL_OFF"
    assert repo.get_resident(rid)["portal_reason"] == "KYC_OVERDUE"
    assert api.post(f"/api/v1/residents/{rid}/kyc/verify", headers=owner, json={}).status_code == 200
    assert api.get("/api/v1/resident/probe", headers=hdr).status_code == 200


# --- 31 / 43: one owner per sign-in identifier ---------------------------------------------------

def test_identifiers_of_another_company_cannot_be_taken(api, repo, home, owner):
    other = Home(repo, "B")
    other_hdr = bearer(login(api, other.owner["email"], OWNER_PW))
    add_resident(api, owner, home)
    for kw in ({"phone": "9876500001", "email": "new@example.com"}, {"phone": "+919876500001", "email": "new@example.com"},
               {"phone": "9876500055", "email": "r1@example.com"}, {"phone": "9876500055", "email": home.owner["email"]}):
        assert onboard(api, other_hdr, other, **kw).status_code == 409
    assert count(repo, "residents") == 1
    rid = onboard(api, other_hdr, other, phone="9876500055", email="b@example.com").json()["data"]["id"]
    res = api.patch(f"/api/v1/residents/{rid}", headers=other_hdr, json={"phone": "9876500001", "full_name": "Changed"})
    assert res.status_code == 409 and repo.get_resident(rid)["full_name"] == "Asha Rao"
    p = pending(repo, other, phone="9876500001")
    assert api.post(f"/api/v1/residents/{p['id']}/approve", headers=other_hdr,
                    json={"bed_id": other.beds[0]["id"]}).status_code == 409
    assert repo.get_bed(other.beds[0]["id"])["status"] == "AVAILABLE"
    assert login(api, "9876500001", RES_PW).status_code == 200


def test_changing_a_phone_moves_the_login_and_releases_the_old_number(api, repo, home, owner):
    rid = add_resident(api, owner, home)
    assert api.patch(f"/api/v1/residents/{rid}", headers=owner, json={"phone": "9876500002", "email": "r2@example.com"}).status_code == 200
    assert login(api, "9876500001", RES_PW).status_code == 401 and login(api, "r2@example.com", RES_PW).status_code == 200
    assert onboard(api, owner, home).status_code == 201


def test_kitchen_entries_share_the_namespace_and_do_not_crash_login(api, repo, home):
    repo.db().collection("kitchen_staff").document("k1").set({"username": "cook"})
    repo.claim_login_identifiers({"kitchen_staff_id": "k1"}, ["cook"])
    assert login(api, "cook", "whatever").status_code == 401
    with pytest.raises(ConflictError):
        repo.claim_login_identifiers({"kitchen_staff_id": "k1"}, [home.owner["email"]])


def test_two_people_racing_for_one_number(repo, home):
    results = []

    def go(i):
        try:
            repo.create_user(company_id="c", role_name="STAFF", full_name="X", password=RES_PW, phone="9876500077", email=f"{i}@example.com")
            results.append("ok")
        except ConflictError:
            results.append("taken")

    threads = [threading.Thread(target=go, args=(i,)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["ok", "taken", "taken", "taken"]


# --- 29 / 32: beds ----------------------------------------------------------------------

def test_only_a_free_bed_of_the_same_home_can_be_assigned(api, repo, home, owner):
    other = Home(repo, "B")
    second = repo.create_property(company_id=home.company["id"], name="Second", code="A2")
    room2 = repo.create_room(property_id=second["id"], room_number="1")
    bed2 = repo.create_bed(property_id=second["id"], room_id=room2["id"], room_number="1", bed_number="1A", monthly_rent=1)
    closed = repo.create_bed(property_id=home.prop["id"], room_id=home.room["id"], room_number="101", bed_number="X", monthly_rent=1)
    repo.deactivate_bed(closed["id"])
    taken = home.beds[0]
    repo.set_bed_status(taken["id"], "OCCUPIED")
    p = pending(repo, home)
    for bed in (other.beds[0]["id"], bed2["id"], closed["id"], taken["id"], "00000000-0000-4000-8000-000000000000", None):
        body = {"bed_id": bed} if bed else {}
        assert api.post(f"/api/v1/residents/{p['id']}/approve", headers=owner, json=body).status_code == 400, bed
        if bed:
            assert onboard(api, owner, home, **body).status_code == 400, bed
    assert onboard(api, owner, home, bed_id=home.beds[1]["id"], room_id=room2["id"]).status_code == 400
    assert repo.get_resident(p["id"])["status"] == "PENDING_APPROVAL"
    assert repo.get_bed(other.beds[0]["id"])["status"] == "AVAILABLE"
    assert count(repo, "residents") == 1 and count(repo, "users") == 2
    ok = api.post(f"/api/v1/residents/{p['id']}/approve", headers=owner, json={"bed_id": home.beds[1]["id"]})
    assert ok.status_code == 200 and ok.json()["data"]["room_id"] == home.room["id"]
    assert api.post(f"/api/v1/residents/{p['id']}/approve", headers=owner, json={"bed_id": closed["id"]}).status_code == 400
    assert api.post(f"/api/v1/residents/{p['id']}/reject", headers=owner, json={"reason": "no"}).status_code == 400


def test_two_residents_racing_for_one_bed(repo, home):
    ps = [pending(repo, home, phone=f"987650001{i}", email=f"p{i}@example.com") for i in range(3)]
    won = []

    def go(p):
        try:
            repo.approve_resident(p["id"], room_id=None, bed_id=home.beds[0]["id"], monthly_rent=1, rent_due_day=5)
            won.append(p["id"])
        except (BadRequestError, ConflictError):
            pass

    threads = [threading.Thread(target=go, args=(p,)) for p in ps]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(won) == 1


def test_moving_bed_frees_the_old_one(api, repo, home, owner):
    rid = onboard(api, owner, home, bed_id=home.beds[0]["id"]).json()["data"]["id"]
    assert api.patch(f"/api/v1/residents/{rid}", headers=owner, json={"bed_id": home.beds[1]["id"]}).status_code == 200
    assert [repo.get_bed(b["id"])["status"] for b in home.beds] == ["AVAILABLE", "OCCUPIED"]


# --- 21: deposit ledger ----------------------------------------------------------------------

def test_deposits_add_up_and_leave_a_trail(api, repo, home, owner):
    # The app sends the deposit when adding the resident and then records it: it must count once.
    rid = onboard(api, owner, home, security_deposit=10000).json()["data"]["id"]
    url = f"/api/v1/residents/{rid}/deposit"
    for amount in ("10000.00", 5000):
        assert api.post(url, headers=owner, json={"amount": amount, "note": "cash"}).status_code == 200
    data = api.get(url, headers=owner).json()["data"]
    assert data["deposit_held"] == 15000 and [e["amount"] for e in data["entries"]] == [10000, 5000]
    for bad in (0, -5, "NaN", "Infinity", 1e12, 1.234):
        assert api.post(url, headers=owner, json={"amount": bad}).status_code == 422, bad
    logs = [d.to_dict() for d in repo.db().collection("audit_logs").where("action", "==", "DEPOSIT_RECEIVED").stream()]
    assert len(logs) == 2 and logs[0]["actor_id"] == home.owner["id"]


def test_old_single_value_deposit_is_carried_over_and_edits_are_recorded(api, repo, home, owner):
    rid = onboard(api, owner, home).json()["data"]["id"]
    repo.update_resident(rid, {"security_deposit": 8000.0})  # as stored before the ledger
    url = f"/api/v1/residents/{rid}/deposit"
    assert [e["amount"] for e in api.get(url, headers=owner).json()["data"]["entries"]] == [8000]
    api.post(url, headers=owner, json={"amount": 500})
    api.patch(f"/api/v1/residents/{rid}", headers=owner, json={"security_deposit": 8500})  # unchanged
    api.patch(f"/api/v1/residents/{rid}", headers=owner, json={"security_deposit": 8000})
    data = api.get(url, headers=owner).json()["data"]
    assert data["deposit_held"] == 8000
    assert [e["type"] for e in data["entries"]] == ["DEPOSIT_OPENING", "DEPOSIT_RECEIVED", "DEPOSIT_REDUCED"]


def test_checkout_settles_the_ledger_and_closes_it(api, repo, home, owner):
    rid = onboard(api, owner, home, monthly_rent=0).json()["data"]["id"]
    url = f"/api/v1/residents/{rid}/deposit"
    api.post(url, headers=owner, json={"amount": 10000})
    out = api.post(f"/api/v1/residents/{rid}/checkout", headers=owner, json={"damage_charges": 6000})
    assert out.status_code == 409 and "exceeding" in out.json()["error"]["message"]
    out = api.post(f"/api/v1/residents/{rid}/checkout", headers=owner, json={"damage_charges": 1000}).json()["data"]
    assert (out["security_deposit"], out["deposit_refund_amount"], out["net_payable_by_resident"]) == (10000, 4000, 0)
    assert api.get(url, headers=owner).json()["data"]["deposit_held"] == 0
    assert api.post(url, headers=owner, json={"amount": 5}).status_code == 400
    assert api.post(f"/api/v1/residents/{rid}/checkout", headers=owner, json={}).status_code == 400


# --- 13 / registration input --------------------------------------------------------------------

def test_registration_rejects_markup_unknown_homes_and_registered_numbers(api, repo, home, owner, mails):
    form = {"primary_phone": "9876500044", "email": "new@example.com", "full_name": "New Person", "property_id": home.prop["id"]}
    url = "/api/v1/auth/resident/register/otp/request"
    for bad in ({"full_name": "<>"}, {"full_name": "x" * 200}, {"property_id": "nope"}, {"property_id": "a/b"}):  # "<>" is dropped, leaving no name
        assert api.post(url, data={**form, **bad}).status_code == 400, bad
    assert not mails
    assert api.post(url, data=form).status_code == 200
    onboard(api, owner, home, phone="9876500044", email="first@example.com")
    code = next(re.search(r"code is (\d{6})", m[2]).group(1) for m in mails if m[0] == "new@example.com")
    res = api.post("/api/v1/auth/resident/register/otp/verify", json={"phone": "9876500044", "otp": code})
    assert res.status_code == 409


def test_signup_keeps_the_address_and_id_photos_for_the_owner(api, repo, home, owner, mails):
    url = "/api/v1/auth/resident/register/otp/request"
    form = {"primary_phone": "9876500045", "email": "new@example.com", "full_name": "New Person", "property_id": home.prop["id"],
            "house_flat_no": "12", "street": "MG Road", "city": "Pune", "state": "MH", "pincode": "411001"}
    photo = b"\x89PNG\r\n\x1a\nphoto"
    assert api.post(url, data=form, files={"pan_card_file": ("a.png", b"<html>", "image/png")}).status_code == 400
    # One that is never finished: its photos must not stay behind.
    api.post(url, data=form, files={"pan_card_file": ("a.png", photo, "image/png")})
    held = repo.db().collection("pending_registration_photos")
    for snap in held.stream():
        snap.reference.update({"created_at": "2020-01-01T00:00:00+00:00"})
    reset_rate_limits()
    mails.clear()
    files = {f"{k}_file": ("a.png", photo, "image/png") for k in ("aadhaar_front", "aadhaar_back", "pan_card", "resident_selfie")}
    assert api.post(url, data=form, files=files).status_code == 200
    assert len(list(held.stream())) == 4
    code = re.search(r"code is (\d{6})", mails[0][2]).group(1)
    res = api.post("/api/v1/auth/resident/register/otp/verify", json={"phone": "9876500045", "otp": code})
    rid = res.json()["data"]["resident_id"]
    assert not list(held.stream())
    row = api.get(f"/api/v1/residents/pending-approvals?property_id={home.prop['id']}", headers=owner).json()["data"][0]
    assert (row["resident_id"], row["street"], row["pincode"]) == (rid, "MG Road", "411001")
    assert repo.list_kyc_document_types(rid) == ["aadhaar_back", "aadhaar_front", "pan_card", "resident_selfie"]
    assert api.get(f"/api/v1/residents/{rid}/kyc-document/pan_card", headers=owner).content == photo
    assert repo.get_resident(rid)["kyc_status"] == "SUBMITTED"


def test_old_kyc_files_are_never_served_as_web_pages(api, repo, home, owner):
    rid = add_resident(api, owner, home)
    repo.save_kyc_document(rid, "aadhaar_front", "text/html", b"<script>alert(1)</script>")
    res = api.get(f"/api/v1/residents/{rid}/kyc-document/aadhaar_front", headers=owner)
    assert res.headers["content-type"] == "application/octet-stream"
    assert res.headers["x-content-type-options"] == "nosniff"
    repo.save_kyc_document(rid, "aadhaar_back", "text/html", b"\x89PNG\r\n\x1a\nrest")
    assert api.get(f"/api/v1/residents/{rid}/kyc-document/aadhaar_back", headers=owner).headers["content-type"] == "image/png"


# --- sign-in in practice ----------------------------------------------------------

def test_any_spelling_of_a_login_works(api, repo, home, owner):
    add_resident(api, owner, home)
    for who in ("+91 98765 00001", "098765 00001", "(98765) 00001", " R1@Example.com ", "\u202a+91 98765 00001\u202c", "r1@example.com\u200b"):
        assert login(api, who, RES_PW).status_code == 200, repr(who)


def test_resident_is_turned_away_from_the_staff_app(api, repo, home, owner):
    add_resident(api, owner, home)

    def at(client_type, who="9876500001", pw=RES_PW):
        return api.post("/api/v1/auth/login", json={"identifier": who, "password": pw, "client_type": client_type})

    refused = at("admin_mobile")
    assert refused.status_code == 403 and "resident app" in refused.json()["error"]["message"]
    assert at("admin_mobile", pw="wrong-one-1").status_code == 401  # says nothing about the account without the password
    assert at("resident_mobile").status_code == 200
    assert at("admin_mobile", home.owner["email"], OWNER_PW).status_code == 200


def test_moved_out_resident_can_come_back_but_nothing_old_works(api, repo, home, owner, mails):
    rid = add_resident(api, owner, home)
    old = login(api, "9876500001", RES_PW).json()["data"]
    assert api.post(f"/api/v1/residents/{rid}/checkout", headers=owner, json={"force_checkout": True}).status_code == 200
    assert onboard(api, owner, home).status_code == 201
    assert login(api, "9876500001", RES_PW).status_code == 401
    assert api.post("/api/v1/auth/refresh", json={"refresh_token": old["refresh_token"]}).status_code == 401
    assert api.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old['access_token']}"}).status_code == 401
    api.post("/api/v1/auth/resident/login/otp/request", json={"phone": "9876500001"})
    code = re.search(r"\b(\d{6})\b", mails[-1][2]).group(1)
    assert api.post("/api/v1/auth/resident/login/otp/verify", json={"phone": "+919876500001", "otp": code}).status_code == 200


def test_invite_link_opened_twice_works_once(api, repo, home, owner, mails):
    rid = add_resident(api, owner, home)
    assert api.post(f"/api/v1/residents/{rid}/resend-invite", headers=owner).status_code == 200
    body = {"token": re.search(r"#token=([\w.-]+)", mails[-1][2]).group(1), "new_password": "Monsoon-77-tea"}
    assert api.post("/api/v1/auth/password-link/set", json=body).status_code == 200
    assert api.post("/api/v1/auth/password-link/set", json={**body, "new_password": "Someone-else-1"}).status_code == 400
    assert login(api, "r1@example.com", "Monsoon-77-tea").status_code == 200
