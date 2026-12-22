"""Firestore backend: the owner's invite at startup, and the staff password link. Needs the emulator."""
import re

import pytest

from app.core.config import settings
from app.core.rate_limit import reset_rate_limits
from app.services import password_links
from app.services.email_service import EmailService
from tests.firestore_support import at_once
from tests.test_firestore_auth_residents import (  # noqa: F401  (fixtures)
    Home,
    OWNER_PW,
    RES_PW,
    add_resident,
    api,
    bearer,
    home,
    load_script,
    login,
    mails,
    owner,
    pytestmark,
    repo,
)

REAL, NEW_PW = "asha.owner@example.com", "Marigold-Kettle-58"
SAMPLE = "admin@originliving.app"


@pytest.fixture(autouse=True)
def links_sent(monkeypatch):
    """(address, token, first_time) of every link email. `fail` makes the mail service refuse."""
    class Sent(list):
        fail = False

    sent = Sent()

    def send(self, to_email, url, name, first_time, valid_hours):
        if sent.fail:
            raise RuntimeError("mail service down")
        sent.append((to_email, url.split("#token=")[1], first_time))
        return True

    monkeypatch.setattr(EmailService, "send_password_link", send)
    monkeypatch.setattr(password_links, "ANSWER_SECONDS", 0)
    monkeypatch.setattr(password_links, "in_background", lambda work: work())
    for name in ("OWNER_INVITE_EMAIL", "OWNER_INVITE_USER_ID", "OWNER_INVITE_RESEND"):
        monkeypatch.setattr(settings, name, "")
    return sent


@pytest.fixture
def invite(monkeypatch):
    from app.firestore_db import owner_invite

    def run(email=REAL, **more):
        monkeypatch.setattr(settings, "OWNER_INVITE_EMAIL", email)
        for name, value in more.items():
            monkeypatch.setattr(settings, f"OWNER_INVITE_{name.upper()}", value)
        return owner_invite.run_once()

    run.Attention = owner_invite.NeedsAttention
    return run


@pytest.fixture
def sample(repo):
    """The database as the old bootstrap left it: an owner with a placeholder address and a known password."""
    company = repo.create_company(name="Smart Group Living", code="ORIGIN", email=SAMPLE, phone="")
    return repo.create_user(company_id=company["id"], role_name="SUPER_ADMIN", full_name="Admin", email=SAMPLE, password=OWNER_PW)


def use(api, token, password=NEW_PW):
    return api.post("/api/v1/auth/password-link/set", json={"token": token, "new_password": password})


def check(api, token):
    return api.post("/api/v1/auth/password-link/check", json={"token": token})


def ask(api, who):
    reset_rate_limits()
    return api.post("/api/v1/auth/password-link/request", json={"identifier": who})


def refused(res):
    return (res.status_code, res.json()["error"]["code"]) == (400, "LINK_INVALID")


def end_grace(repo, user_id):
    repo.db().collection("users").document(user_id).update({"password_ends_at": "2020-01-01T00:00:00+00:00"})


# --- invite -------------------------------------------------------------------------

def test_invite_moves_the_login_and_only_the_owner_sets_the_password(api, repo, sample, invite, links_sent):
    old = login(api, SAMPLE, OWNER_PW).json()["data"]
    assert invite() is True
    [(to, token, first_time)] = links_sent
    assert (to, first_time) == (REAL, True)
    # Until the owner has opened the email nothing they had stops working.
    assert login(api, SAMPLE, OWNER_PW).status_code == 200 and login(api, REAL, OWNER_PW).status_code == 200
    assert check(api, token).json()["data"] == {"email": REAL, "role": "SUPER_ADMIN"}

    res = use(api, token)
    assert api.get("/api/v1/auth/me", headers=bearer(res)).json()["data"]["email"] == REAL
    assert api.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old['access_token']}"}).status_code == 401
    assert api.post("/api/v1/auth/refresh", json={"refresh_token": old["refresh_token"]}).status_code == 401
    assert login(api, REAL, OWNER_PW).status_code == 401
    assert login(api, SAMPLE, NEW_PW).status_code == 401 and not repo.identifier_in_use(SAMPLE)
    assert login(api, f" {REAL.upper()} ", NEW_PW).status_code == 200
    assert refused(use(api, token))
    assert repo.get_company(sample["company_id"])["email"] == REAL


def test_invite_is_sent_once_per_request(repo, sample, invite, links_sent):
    assert [invite(), invite(), invite(f' "{REAL.title()}" ')] == [True] * 3
    assert len(links_sent) == 1
    invite(resend="2026-12-20")
    invite(resend="2026-12-20")
    assert len(links_sent) == 2
    invite("other.owner@example.com")
    assert [to for to, *_ in links_sent] == [REAL, REAL, "other.owner@example.com"]


def test_later_restarts_leave_the_owner_alone(api, repo, sample, invite, links_sent):
    invite()
    assert use(api, links_sent[0][1]).status_code == 200
    before = repo.get_user(sample["id"])
    invite()
    assert repo.get_user(sample["id"]) == before


def test_corrected_typo_stops_the_first_link_and_frees_the_wrong_address(api, repo, sample, invite, links_sent):
    invite("tyop@example.com")
    invite()
    assert refused(check(api, links_sent[0][1])) and check(api, links_sent[1][1]).status_code == 200
    assert not repo.identifier_in_use("tyop@example.com")
    assert login(api, SAMPLE, OWNER_PW).status_code == 200  # still the way in until the password is set


def test_old_password_ends_by_itself_and_a_new_link_is_always_possible(api, repo, sample, invite, links_sent):
    session = login(api, SAMPLE, OWNER_PW).json()["data"]
    invite()
    end_grace(repo, sample["id"])
    for who in (SAMPLE, REAL):
        res = login(api, who, OWNER_PW)
        assert (res.status_code, res.json()["error"]["code"]) == (403, "PASSWORD_RESET_REQUIRED")
    assert login(api, REAL, "wrong-password").status_code == 401  # says nothing to someone guessing
    assert api.post("/api/v1/auth/refresh", json={"refresh_token": session["refresh_token"]}).status_code == 401
    invite(resend="again")
    assert login(api, REAL, OWNER_PW).status_code == 403  # a second email does not bring it back
    assert ask(api, SAMPLE).status_code == 200
    assert links_sent[-1][0] == REAL and use(api, links_sent[-1][1]).status_code == 200
    assert login(api, REAL, NEW_PW).status_code == 200


def test_whoever_has_the_old_password_cannot_replace_it(api, repo, sample, invite, links_sent):
    headers = bearer(login(api, SAMPLE, OWNER_PW))
    invite()
    res = api.post("/api/v1/auth/change-password", headers=headers, json={"current_password": OWNER_PW, "new_password": NEW_PW})
    assert res.status_code == 400 and "link" in res.json()["error"]["message"]
    assert check(api, links_sent[0][1]).status_code == 200


def test_failed_email_changes_nothing_for_the_owner_and_is_tried_again(api, repo, sample, invite, links_sent):
    links_sent.fail = True
    with pytest.raises(RuntimeError):
        invite()
    assert login(api, SAMPLE, OWNER_PW).status_code == 200
    assert not repo.get_user(sample["id"]).get("password_ends_at")
    links_sent.fail = False
    assert invite() is True and len(links_sent) == 1


def test_two_servers_starting_together_send_one_email(repo, sample, invite, links_sent):
    invite_once = at_once(4, lambda i: invite())
    assert True in invite_once and len(links_sent) == 1


def test_several_owners_are_listed_not_guessed(api, repo, home, invite, links_sent):
    second = Home(repo, "B").owner
    with pytest.raises(invite.Attention) as exc:
        invite()
    assert home.owner["id"] in str(exc.value) and second["id"] in str(exc.value)
    assert home.owner["email"] not in str(exc.value) and not links_sent
    assert login(api, home.owner["email"], OWNER_PW).status_code == 200
    with pytest.raises(invite.Attention):
        invite(user_id="nobody")
    assert invite(user_id=second["id"]) is True
    assert repo.get_user_by_email(REAL)["id"] == second["id"]
    assert invite(home.owner["email"], user_id="") is True  # an address that is already one owner's names them


def test_address_of_a_resident_is_not_taken_over(api, repo, home, owner, invite, links_sent):
    add_resident(api, owner, home, email=REAL)
    with pytest.raises(invite.Attention, match="already used"):
        invite()
    assert not links_sent and repo.get_user_by_email(REAL)["role_name"] == "RESIDENT"
    assert login(api, REAL, RES_PW).status_code == 200


@pytest.mark.parametrize("email", ["owner", "a@b@c", "<owner's real address>", SAMPLE, "a@example.com,b@example.com"])
def test_bad_addresses_are_refused(repo, sample, invite, links_sent, email):
    with pytest.raises(invite.Attention):
        invite(email)
    assert not links_sent and repo.get_user(sample["id"])["email"] == SAMPLE


def test_empty_database_gets_an_owner_nobody_knows_the_password_of(api, repo, monkeypatch, links_sent, capsys):
    monkeypatch.setenv("OWNER_INVITE_EMAIL", REAL)
    monkeypatch.setattr(settings, "OWNER_INVITE_EMAIL", REAL)
    boot = load_script("bootstrap_firestore")
    boot.main()
    boot.main()
    out = capsys.readouterr().out
    assert len(links_sent) == 1 and links_sent[0][1] not in out
    users = [s.to_dict() for s in repo.db().collection("users").stream()]
    assert [(u["role_name"], u["email"]) for u in users] == [("SUPER_ADMIN", REAL)]
    assert not list(repo.db().collection("residents").stream())  # no sample data for a real PG
    assert use(api, links_sent[0][1]).status_code == 200


def test_data_without_an_owner_is_left_alone(repo, invite, links_sent):
    repo.create_company(name="X", code="X", email="", phone="")
    with pytest.raises(invite.Attention):
        invite()
    assert not links_sent


def test_startup_survives_everything(repo, monkeypatch, caplog):
    import asyncio

    from app.firestore_db import owner_invite

    monkeypatch.setattr(settings, "OWNER_INVITE_EMAIL", REAL)
    tries = []

    def flaky():
        tries.append(1)
        if len(tries) < 3:
            raise RuntimeError("secret detail")
        return True

    monkeypatch.setattr(owner_invite, "run_once", flaky)
    monkeypatch.setattr(owner_invite, "RETRY_SECONDS", (0,))
    asyncio.run(owner_invite.invite_loop())
    assert len(tries) == 3 and owner_invite.state["owner_invite"] == "sent"
    assert "NOT SENT YET" in caplog.text and "secret detail" not in caplog.text


# --- forgot password ------------------------------------------------------------------

def test_forgot_password_replies_alike_and_only_staff_get_a_link(api, repo, home, owner, links_sent):
    add_resident(api, owner, home)
    nomail = repo.create_user(company_id=home.company["id"], role_name="PROPERTY_MANAGER", full_name="No Mail",
                              username="nomail", password=OWNER_PW)
    replies = [ask(api, who) for who in (home.owner["email"], "r1@example.com", "nobody@example.com", "nomail", "+91 98765 00001")]
    assert {r.status_code for r in replies} == {200} and len({str((r.json()["message"], r.json()["data"])) for r in replies}) == 1
    assert [to for to, *_ in links_sent] == [home.owner["email"]] and not links_sent[0][2]
    assert repo.get_user(nomail["id"]).get("password_link") is None


def test_older_apps_asking_for_a_code_get_the_link(api, repo, home, links_sent, mails):
    res = api.post("/api/v1/auth/change-password/request-otp", json={"email": home.owner["email"]})
    assert res.status_code == 200 and links_sent[0][0] == home.owner["email"] and not mails


def test_link_is_hashed_single_use_and_dies_with_a_password_change(api, repo, home, owner, links_sent):
    ask(api, home.owner["email"])
    ask(api, home.owner["email"])
    first, second = (t for _, t, _ in links_sent)
    assert second.split(".")[1] not in str(repo.get_user(home.owner["id"]))
    assert refused(check(api, first)) and check(api, second).status_code == 200
    weak = use(api, second, "Password@2026")
    assert weak.status_code == 400 and not refused(weak)
    assert api.post("/api/v1/auth/change-password", headers=owner,
                    json={"current_password": OWNER_PW, "new_password": NEW_PW}).status_code == 200
    assert refused(use(api, second))


def test_expired_link_and_closed_account(api, repo, home, links_sent):
    ref = repo.db().collection("users").document(home.owner["id"])
    ask(api, home.owner["email"])
    token = links_sent[0][1]
    ref.update({"is_active": False})
    assert refused(check(api, token))
    ref.update({"is_active": True, "password_link.expires_at": "2020-01-01T00:00:00+00:00"})
    assert refused(check(api, token)) and refused(use(api, token))


def test_one_link_used_twice_at_once_works_once(api, repo, home, links_sent):
    ask(api, home.owner["email"])
    token = links_sent[0][1]
    codes = at_once(4, lambda i: use(api, token, f"Marigold-Kettle-{i}").status_code)
    assert sorted(codes) == [200, 400, 400, 400]


def test_links_per_account_are_limited_and_the_newest_keeps_working(api, repo, home, links_sent, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    for _ in range(password_links.LINKS_PER_ACCOUNT_HOURLY + 3):
        assert ask(api, home.owner["email"]).status_code == 200
    assert len(links_sent) == password_links.LINKS_PER_ACCOUNT_HOURLY
    assert check(api, links_sent[-1][1]).status_code == 200


@pytest.mark.parametrize("who", ["phone", "email"])
def test_a_new_password_works_at_once_after_too_many_wrong_ones(api, repo, home, owner, mails, monkeypatch, who):
    add_resident(api, owner, home)
    name = {"phone": "9876500001", "email": "r1@example.com"}[who]
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    codes = [login(api, name, "wrong-one").status_code for _ in range(settings.LOGIN_MAX_ATTEMPTS + 1)]
    assert codes[-1] == 429
    api.post("/api/v1/auth/change-password/request-otp", json={"email": "r1@example.com"})
    code = re.search(r"\b\d{6}\b", mails[-1][2]).group(0)
    assert api.post("/api/v1/auth/change-password/reset-with-otp",
                    json={"email": "r1@example.com", "otp": code, "new_password": "Better-pass-2"}).status_code == 200
    assert login(api, name, "Better-pass-2").status_code == 200


def test_staff_rules_apply_when_changing_a_password_but_residents_keep_theirs(api, home, owner, repo):
    add_resident(api, owner, home)
    change = "/api/v1/auth/change-password"
    assert api.post(change, headers=owner, json={"current_password": OWNER_PW, "new_password": "Kettle-58"}).status_code == 400
    resident = bearer(login(api, "9876500001", RES_PW))
    assert api.post(change, headers=resident, json={"current_password": RES_PW, "new_password": "Kettle-58"}).status_code == 200
