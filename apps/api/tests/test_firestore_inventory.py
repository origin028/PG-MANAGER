"""Firestore backend: rooms, beds, homes and the resident's whole stay, as the owner's app drives them."""
import json
import re
import uuid
from types import SimpleNamespace

import pytest

from tests.firestore_support import World, at_once, build_client, needs_emulator

pytestmark = needs_emulator
PNG = b"\x89PNG\r\n\x1a\n"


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
def w(mails):
    from app.core.rate_limit import reset_rate_limits

    reset_rate_limits()
    return World(build_client())


def ok(res, status=200):
    assert res.status_code == status, res.text
    return res.json()["data"]


def why(res, status):
    assert res.status_code == status, res.text
    return res.json()["error"]["message"]


def raw(w, method, path, body):
    """For NaN and Infinity, which json= refuses to send but Python's JSON parser accepts."""
    return w.call(method, path, headers={**w.owner, "Content-Type": "application/json"}, content=body)


def new_room(w, number="101", beds=2, **kw):
    """The room as GET /rooms/{id} shows it, beds included."""
    body = {"property_id": w.pid, "room_number": number, "floor_number": 1, "base_monthly_rent": 6000, "bed_count": beds, **kw}
    return ok(w.call("GET", f"/rooms/{ok(w.call('POST', '/rooms', json=body), 201)['id']}"))


def someone():
    n = uuid.uuid4().int
    return SimpleNamespace(phone=f"9{n % 10**9:09d}", email=f"{uuid.uuid4().hex[:12]}@example.com")


def onboard(w, bed=None, who=None, **kw):
    who = who or someone()
    body = {"full_name": "Asha Rao", "phone": who.phone, "email": who.email, "property_id": w.pid, "check_in_date": "2026-01-10",
            **({"bed_id": bed["id"], "monthly_rent": 6000} if bed else {}), **kw}
    return w.call("POST", "/residents/onboard", json=body)


def sign_up(w, mails, who=None, photos=(), **fields):
    """Registration as the Join screen does it, up to and including the emailed code."""
    from app.core.rate_limit import reset_rate_limits

    reset_rate_limits()
    who = who or someone()
    mails.clear()
    form = {"primary_phone": who.phone, "email": who.email, "full_name": "Ravi Kumar", "property_id": w.pid, "date_of_birth": "1999-08-14",
            "street": "MG Road", "city": "Pune", "pincode": "411001", "emergency_contact": "Father 9876543210", **fields}
    files = {f"{k}_file": ("a.png", v, "image/png") for k, v in dict(photos).items()}
    res = w.call("POST", "/auth/resident/register/otp/request", headers={"X": "1"}, data=form, files=files or None)
    if res.status_code != 200:
        return res
    code = re.search(r"code is (\d{6})", mails[-1][2]).group(1)
    return w.call("POST", "/auth/resident/register/otp/verify", headers={"X": "1"}, json={"phone": who.phone, "otp": code})


def waiting(w):
    return ok(w.call("GET", f"/residents/pending-approvals?property_id={w.pid}"))


# --- rooms and beds ------------------------------------------------------------------

def test_a_room_number_is_used_once_per_home(w):
    new_room(w, "G-1")
    other = new_room(w, "G-2")
    assert "already" in why(w.call("POST", "/rooms", json={"property_id": w.pid, "room_number": " g-1 ", "base_monthly_rent": 1}), 409)
    assert "already" in why(w.call("PATCH", f"/rooms/{other['id']}", json={"room_number": "G-1"}), 409)
    ok(w.call("PATCH", f"/rooms/{other['id']}", json={"room_number": "G-2", "floor_number": 0}))  # its own number is fine
    codes = [r.status_code for r in at_once(4, lambda i: w.call("POST", "/rooms", json={
        "property_id": w.pid, "room_number": "300", "base_monthly_rent": 1}))]
    assert sorted(codes) == [201, 409, 409, 409]
    ok(w.call("DELETE", f"/rooms/{other['id']}"))
    new_room(w, "G-2")  # a deleted room gives its number back


@pytest.mark.parametrize("bad", [{"room_number": "  "}, {"floor_number": -1}, {"deposit_amount": -5}, {"base_monthly_rent": 1e999}, {"bed_count": 0}])
def test_rooms_refuse_nonsense(w, bad):
    body = {"property_id": w.pid, "room_number": "1", "base_monthly_rent": 5000, **bad}
    assert raw(w, "POST", "/rooms", json.dumps(body)).status_code in (400, 422)
    if "bed_count" not in bad:
        room = new_room(w)
        assert raw(w, "PATCH", f"/rooms/{room['id']}", json.dumps(bad)).status_code in (400, 422)


def test_beds_added_after_one_was_removed_get_their_own_letter(w):
    room = new_room(w, beds=3)
    a = next(b for b in room["beds"] if b["bed_number"] == "A")
    ok(w.call("DELETE", f"/beds/{a['id']}"))
    ok(w.call("PATCH", f"/rooms/{room['id']}", json={"add_beds": 2}))
    assert [b["bed_number"] for b in ok(w.call("GET", f"/beds/rooms/{room['id']}/beds"))] == ["A", "B", "C", "D"]


def test_the_add_beds_box_takes_any_digit(w):
    room = new_room(w, beds=1)
    assert ok(w.call("PATCH", f"/rooms/{room['id']}", json={"add_beds": 9}))["total_beds"] == 10


def test_renaming_a_room_shows_everywhere(w):
    room = new_room(w, "101")
    r = ok(onboard(w, room["beds"][0]), 201)
    ok(w.call("PATCH", f"/rooms/{room['id']}", json={"room_number": "201", "floor_number": 2}))
    assert ok(w.call("GET", f"/residents/{r['id']}"))["room_number"] == "201"
    assert {b["room_number"] for b in ok(w.call("GET", f"/beds?property_id={w.pid}"))} == {"201"}


def test_an_occupied_bed_or_room_cannot_be_removed_even_if_its_status_is_stale(w):
    room = new_room(w)
    bed = room["beds"][0]
    ok(onboard(w, bed), 201)
    w.repo.set_bed_status(bed["id"], "AVAILABLE")  # as old double bookings left it
    assert w.call("DELETE", f"/beds/{bed['id']}").status_code == 400
    assert w.call("DELETE", f"/rooms/{room['id']}").status_code == 400
    seen = ok(w.call("GET", f"/rooms/{room['id']}"))
    assert (seen["occupied_beds"], seen["available_beds"]) == (1, 1)


def test_giving_out_a_bed_while_it_is_being_removed(w):
    for path in ("beds", "rooms"):
        for _ in range(4):
            room = new_room(w, uuid.uuid4().hex[:6], beds=1)
            bed = room["beds"][0]
            target = bed["id"] if path == "beds" else room["id"]
            gone, placed = at_once(2, lambda i: onboard(w, bed) if i else w.call("DELETE", f"/{path}/{target}"))
            assert (gone.status_code, placed.status_code) in ((200, 400), (400, 201)), (path, gone.text, placed.text)


def test_rooms_and_beds_come_in_order(w):
    for n in ("10", "2", "1"):
        new_room(w, n, beds=3)
    floors = ok(w.call("GET", f"/rooms/floor-wise?property_id={w.pid}"))["floors"]
    assert [r["room_number"] for r in floors[0]["rooms"]] == ["1", "2", "10"]
    beds = ok(w.call("GET", f"/beds?property_id={w.pid}"))
    assert [(b["room_number"], b["bed_number"]) for b in beds][:4] == [("1", "A"), ("1", "B"), ("1", "C"), ("2", "A")]


def test_odd_ids_are_not_found(w):
    for path in ("/rooms/floor-wise?property_id=", "/rooms/floor-wise?property_id=a/b", "/beds?property_id=__x__", "/rooms/__x__",
                 "/beds/rooms/__x__/beds", "/residents/__x__", "/properties/__x__", "/residents?property_id="):
        assert w.call("GET", path).status_code == 404, path


# --- homes -------------------------------------------------------------------------------

def test_a_home_people_live_in_or_wait_for_cannot_be_deactivated(w, mails):
    assert "1" in why((ok(onboard(w), 201), w.call("DELETE", f"/properties/{w.pid}"))[1], 400)
    home = World(w.client)
    rid = ok(sign_up(home, mails))["resident_id"]
    assert "sign-up" in why(home.call("DELETE", f"/properties/{home.pid}"), 400)
    ok(home.call("POST", f"/residents/{rid}/reject", json={"reason": "No space"}))
    ok(home.call("DELETE", f"/properties/{home.pid}"))
    assert ok(home.call("GET", "/properties")) == []
    assert onboard(home).status_code == 400
    assert home.call("POST", "/rooms", json={"property_id": home.pid, "room_number": "1", "base_monthly_rent": 1}).status_code == 400
    assert sign_up(home, mails).status_code == 400


def test_moving_in_while_the_home_is_being_deactivated(w):
    for _ in range(4):
        home = World(w.client)
        closed, added = at_once(2, lambda i: onboard(home) if i else home.call("DELETE", f"/properties/{home.pid}"))
        assert (closed.status_code, added.status_code) in ((200, 400), (400, 201)), (closed.text, added.text)


def test_editing_a_home(w):
    ok(w.call("PATCH", f"/properties/{w.pid}", json={"contact_phone": "9876543210", "contact_email": "a@example.com"}))
    r = ok(onboard(w), 201)
    ok(w.call("PATCH", f"/properties/{w.pid}", json={"name": " New Name ", "contact_phone": None, "contact_email": None}))
    prop = ok(w.call("GET", f"/properties/{w.pid}"))
    assert (prop["name"], prop["contact_phone"], prop["contact_email"]) == ("New Name", None, None)
    assert ok(w.call("GET", f"/residents/{r['id']}"))["property_name"] == "New Name"
    assert w.call("PATCH", f"/properties/{w.pid}", json={"name": "  "}).status_code == 400
    assert w.call("POST", "/properties", json={"name": "  "}).status_code == 400


def test_home_screen_numbers_follow_the_rooms(w, mails):
    room, gone = new_room(w, "1"), new_room(w, "2")
    new_room(w, "3", auto_create_beds=False)
    for b in gone["beds"]:
        w.repo.deactivate_bed(b["id"])
    w.repo.archive_room(gone["id"])
    r = ok(onboard(w, room["beds"][0]), 201)
    w.repo.update_resident(r["id"], {"kyc_status": "SUBMITTED"})
    paused = ok(onboard(w), 201)
    ok(w.call("POST", f"/residents/{paused['id']}/access", json={"enabled": False}))
    ok(sign_up(w, mails))
    home = ok(w.call("GET", "/reports/homes"))["homes"][0]
    got = {k: home[k] for k in ("rooms", "empty_rooms", "beds", "occupied_beds", "free_beds", "residents", "signups_waiting", "kyc_to_verify", "access_paused")}
    assert got == {"rooms": 2, "empty_rooms": 1, "beds": 2, "occupied_beds": 1, "free_beds": 1, "residents": 2,
                   "signups_waiting": 1, "kyc_to_verify": 1, "access_paused": 1}


# --- residents ------------------------------------------------------------------------------

def test_every_resident_is_listed(w):
    batch = w.repo.db().batch()
    for i in range(130):
        batch.set(w.repo.db().collection("residents").document(str(uuid.uuid4())), {
            "company_id": w.cid, "property_id": w.pid, "full_name": f"Person {i:03d}", "phone": "9876543210", "status": "ACTIVE",
            "created_at": f"2026-02-01T00:{i // 60:02d}:{i % 60:02d}+00:00"})
        batch.set(w.repo.db().collection("residents").document(str(uuid.uuid4())), {
            "company_id": w.cid, "property_id": w.pid, "full_name": f"Waiting {i:03d}", "phone": "9876543210", "status": "PENDING_APPROVAL",
            "created_at": f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}+00:00"})
    batch.commit()
    data = ok(w.call("GET", f"/residents?status=ACTIVE&page_size=100&property_id={w.pid}"))
    # newest first, so the people who just moved in are on top (Phase 5: every long list pages newest first)
    assert [r["full_name"] for r in data["items"]] == [f"Person {i:03d}" for i in range(129, -1, -1)] and data["total"] == 130
    page = ok(w.call("GET", f"/residents?status=ACTIVE&page_size=100&page=2&property_id={w.pid}"))
    assert (len(page["items"]), page["total"], page["total_pages"]) == (30, 130, 2)
    assert len(waiting(w)) == 130
    assert w.call("GET", f"/residents?page_size=-1&property_id={w.pid}").status_code == 422


def test_editing_details(w):
    r = ok(onboard(w), 201)
    url = f"/residents/{r['id']}"
    for bad in ({"full_name": "  "}, {"email": "not-an-email"}, {"phone": "12"}):
        assert w.call("PATCH", url, json=bad).status_code == 400, bad
    ok(w.call("PATCH", url, json={"full_name": " Asha R ", "email": " New@Example.com ".replace("New", uuid.uuid4().hex)}))
    doc = w.repo.get_resident(r["id"])
    assert doc["full_name"] == "Asha R" == w.repo.get_user(doc["user_id"])["full_name"]
    assert ok(w.call("PATCH", url, json={"email": ""}))["email"] is None


@pytest.mark.parametrize("rent", ["-1", "NaN", "Infinity"])
def test_rent_must_be_a_real_amount(w, mails, rent):
    room = new_room(w)
    who, bed = someone(), room["beds"][0]["id"]
    body = f'{{"full_name":"Asha","phone":"{who.phone}","property_id":"{w.pid}","bed_id":"{bed}","monthly_rent":{rent}}}'
    assert raw(w, "POST", "/residents/onboard", body).status_code in (400, 422)
    rid = ok(sign_up(w, mails))["resident_id"]
    assert raw(w, "POST", f"/residents/{rid}/approve", f'{{"bed_id":"{bed}","monthly_rent":{rent}}}').status_code in (400, 422)
    assert w.repo.get_bed(bed)["status"] == "AVAILABLE"


def test_approval_uses_the_bed_rent_and_the_given_date(w, mails):
    room = new_room(w)
    rid = ok(sign_up(w, mails))["resident_id"]
    got = ok(w.call("POST", f"/residents/{rid}/approve", json={"bed_id": room["beds"][0]["id"], "check_in_date": "2026-02-03"}))
    assert (got["monthly_rent"], got["check_in_date"]) == (6000, "2026-02-03")


# --- sign-up, rejection and ID photos --------------------------------------------------------------

def test_an_impossible_birth_date_is_refused_and_an_old_one_does_not_break_the_page(w, mails):
    assert "birth" in why(sign_up(w, mails, date_of_birth="1999-13-45"), 400)
    rid = ok(sign_up(w, mails))["resident_id"]
    w.repo.update_resident(rid, {"date_of_birth": "1999-13-45"})  # accepted by earlier versions
    assert ok(w.call("GET", f"/residents/{rid}"))["date_of_birth"] is None
    room = new_room(w)
    ok(w.call("POST", f"/residents/{rid}/approve", json={"bed_id": room["beds"][0]["id"], "monthly_rent": 5000}))


def test_rejection_tells_the_applicant_and_removes_their_id_photos(w, mails):
    who = someone()
    rid = ok(sign_up(w, mails, who, {"pan_card": PNG + b"old", "resident_selfie": PNG}))["resident_id"]
    mails.clear()
    ok(w.call("POST", f"/residents/{rid}/reject", json={"reason": "Photo is not readable"}))
    assert [(m[0], "Photo is not readable" in m[2]) for m in mails] == [(who.email, True)]
    assert w.repo.list_kyc_document_types(rid) == [] and waiting(w) == []
    # They may try again, and only the new photos count.
    again = ok(sign_up(w, mails, who, {"passport": PNG + b"new", "resident_selfie": PNG}))["resident_id"]
    assert [p["resident_id"] for p in waiting(w)] == [again]
    assert ok(w.call("GET", f"/residents/{again}"))["kyc_documents"] == ["passport", "resident_selfie"]
    room = new_room(w)
    ok(w.call("POST", f"/residents/{again}/approve", json={"bed_id": room["beds"][0]["id"], "monthly_rent": 5000}))


def test_signing_up_twice_leaves_one_application(w, mails):
    who = someone()
    first = ok(sign_up(w, mails, who))["resident_id"]
    assert "already" in why(sign_up(w, mails, who, {"pan_card": PNG}), 409)
    assert [p["resident_id"] for p in waiting(w)] == [first]


def test_the_largest_photos_fit_and_larger_ones_are_explained(w, mails):
    biggest = {k: PNG + bytes([i]) * (w.repo.MAX_KYC_DOC_BYTES - 8)
               for i, k in enumerate(("aadhaar_front", "aadhaar_back", "pan_card", "resident_selfie"))}
    rid = ok(sign_up(w, mails, photos=biggest))["resident_id"]
    res = w.call("GET", f"/residents/{rid}/kyc-document/aadhaar_back")
    assert res.content == biggest["aadhaar_back"]
    assert "too large" in why(sign_up(w, mails, photos={"pan_card": biggest["pan_card"] + b"x"}), 400)


def test_kyc_rejected_then_sent_again_then_verified(w):
    r = ok(onboard(w), 201)
    uid = w.repo.get_resident(r["id"])["user_id"]
    me = w.login("RESIDENT", [w.pid], uid)
    png = lambda *names: {f"{n}_file": ("a.png", PNG, "image/png") for n in names}  # noqa: E731
    url, owner_url = "/resident/kyc", f"/residents/{r['id']}"
    assert w.call("POST", url, headers=me, data={"city": "Pune"}).status_code == 400  # nothing for the owner to check
    ok(w.call("POST", url, headers=me, data={"city": "Pune"}, files=png("aadhaar_front", "aadhaar_back", "pan_card", "resident_selfie")))
    assert ok(w.call("GET", owner_url))["id_proof_type"] == "AADHAAR"
    ok(w.call("POST", f"{owner_url}/kyc/verify", json={}))
    back = ok(w.call("POST", f"{owner_url}/kyc/reject", json={"notes": "Blurry"}))
    assert (back["kyc_status"], back["verified_at"], back["kyc_documents"]) == ("REJECTED", None, None)
    assert ok(w.call("GET", url, headers=me))["kyc_notes"] == "Blurry"
    ok(w.call("POST", url, headers=me, data={}, files=png("passport", "resident_selfie")))
    seen = ok(w.call("GET", owner_url))
    assert (seen["kyc_status"], seen["kyc_documents"], seen["id_proof_type"]) == ("SUBMITTED", ["passport", "resident_selfie"], "PASSPORT")
    assert ok(w.call("GET", url, headers=me))["kyc_notes"] is None  # the old reason no longer applies
    ok(w.call("POST", f"{owner_url}/kyc/verify", json={}))
    assert w.call("POST", url, headers=me, data={}, files=png("passport")).status_code == 409


# --- leaving and coming back ----------------------------------------------------------------------------

def test_notice_reaches_the_owner_and_cannot_undo_a_check_out(w):
    r = w.resident()
    assert ok(w.call("POST", "/resident/exit-request", headers=r.headers))["status"] == "NOTICE_PERIOD"
    ok(w.call("POST", "/resident/exit-request", headers=r.headers))  # a second tap
    alerts = [n for n in ok(w.call("GET", "/notifications")) if n["title"].startswith("Moving out")]
    assert len(alerts) == 1 and alerts[0]["link"] == f"/manage/resident/{r.id}"
    assert [x["id"] for x in ok(w.call("GET", f"/residents?status=NOTICE_PERIOD&property_id={w.pid}"))["items"]] == [r.id]
    ok(w.call("POST", f"/residents/{r.id}/checkout", json={"force_checkout": True}))
    from app.core.exceptions import PGException
    from app.firestore_db import ops

    with pytest.raises(PGException):  # a request that was already past the sign-in check
        ops.request_exit(r.id)
    assert w.repo.get_resident(r.id)["status"] == "CHECKED_OUT"


def test_leaving_and_coming_back(w, mails):
    room, who = new_room(w), someone()
    bed = room["beds"][0]
    first = ok(onboard(w, bed, who), 201)["id"]
    ok(w.call("POST", f"/residents/{first}/deposit", json={"amount": 10000}))
    assert "exceeding" in why(w.call("POST", f"/residents/{first}/checkout", json={"damage_charges": 500}), 409)
    codes = [x.status_code for x in at_once(3, lambda i: w.call("POST", f"/residents/{first}/checkout", json={"damage_charges": 500, "force_checkout": True}))]
    assert sorted(codes) == [200, 400, 400]
    old = ok(w.call("GET", f"/residents/{first}"))
    assert (old["status"], old["security_deposit"], old["bed_id"]) == ("CHECKED_OUT", 0, None)
    assert w.repo.get_resident(first)["balance_owed_at_checkout"] == 1500
    # Back through the app's own sign-up this time, into the same bed.
    second = ok(sign_up(w, mails, who))["resident_id"]
    ok(w.call("POST", f"/residents/{second}/approve", json={"bed_id": bed["id"], "monthly_rent": 7000}))
    uid = w.repo.get_resident(second)["user_id"]
    me = ok(w.call("GET", "/resident/profile", headers=w.login("RESIDENT", [w.pid], uid)))
    assert (me["stay_details"]["monthly_rent"], me["phone"]) == (7000, who.phone)
    # Correcting the old record does not touch the new login.
    ok(w.call("PATCH", f"/residents/{first}", json={"phone": someone().phone}))
    assert w.repo.find_login(who.phone) == {"user_id": uid}


def test_the_same_person_cannot_live_in_two_homes(w):
    second, who = World(w.client), someone()
    ok(onboard(w, who=who), 201)
    for clash in (SimpleNamespace(phone=who.phone, email=someone().email), SimpleNamespace(phone=someone().phone, email=who.email.upper())):
        assert onboard(second, who=clash).status_code == 409
        assert onboard(w, who=clash).status_code == 409


def test_several_changes_to_one_person_at_once_all_get_an_answer(w):
    r, room = ok(onboard(w), 201), new_room(w, beds=3)
    url = f"/residents/{r['id']}"
    calls = [("POST", f"{url}/kyc/verify", {}), ("POST", f"{url}/kyc/reject", {"notes": "Blurry"}), ("POST", f"{url}/access", {"enabled": True}),
             ("POST", f"{url}/kyc/verify", {}), ("PATCH", f"/rooms/{room['id']}", {"room_number": "102"})]
    assert [x.status_code for x in at_once(len(calls), lambda i: w.call(calls[i][0], calls[i][1], json=calls[i][2]))] == [200] * len(calls)
