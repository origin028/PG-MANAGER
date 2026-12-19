"""Firestore backend: menus, complaints, announcements, staff, settings, leads and the resident's own requests."""
import uuid
from datetime import datetime, timezone

import pytest

from app.core.config import settings
from app.core.rate_limit import reset_rate_limits
from tests.firestore_support import World, at_once, build_client, needs_emulator

pytestmark = needs_emulator
JPG = b"\xff\xd8\xff" + b"0" * 1000


@pytest.fixture(scope="module")
def client():
    return build_client()


@pytest.fixture
def w(client):
    reset_rate_limits()
    return World(client)


def number():
    return f"9{uuid.uuid4().int % 10**9:09d}"


def data(r, code=200):
    assert r.status_code == code, r.text
    return r.json()["data"]


def meal(w, headers=None, **over):
    return w.call("POST", "/food-menus", headers, json={"property_id": w.pid, "day_of_week": "MONDAY", "meal_type": "LUNCH", "dishes": ["Rice"], **over})


def utc(h, m=0):  # 2026-01-05 is a Monday
    return datetime(2026, 1, 5, h, m, tzinfo=timezone.utc)


# --- menu ---------------------------------------------------------------------------------------

def test_kitchen_login_edits_the_menu_of_its_homes_only(w):
    w.repo.switch_kitchen(w.cid, True)
    second = w.repo.create_property(company_id=w.cid, name="Second", code="S")["id"]
    cook, elsewhere = w.login("KITCHEN"), w.login("KITCHEN", [second])
    item = data(meal(w, cook), 201)["id"]
    assert [i["id"] for i in data(w.call("GET", f"/food-menus?property_id={w.pid}", cook))] == [item]
    assert data(w.call("PATCH", f"/food-menus/{item}", cook, json={"dishes": ["Dal"]}))["dishes"] == ["Dal"]
    assert w.call("POST", f"/food-menus/{item}/image", cook, files={"photo": ("a.jpg", JPG, "image/jpeg")}).status_code == 200
    for r in (w.call("GET", f"/food-menus?property_id={w.pid}", elsewhere), meal(w, elsewhere, meal_type="DINNER"),
              w.call("PATCH", f"/food-menus/{item}", elsewhere, json={"dishes": []}), w.call("DELETE", f"/food-menus/{item}", elsewhere),
              w.call("POST", f"/food-menus/{item}/image", elsewhere, files={"photo": ("a.jpg", JPG, "image/jpeg")})):
        assert r.status_code == 404
    assert w.call("DELETE", f"/food-menus/{item}", cook).status_code == 200
    assert meal(w, w.resident().headers).status_code == 403


def test_one_entry_per_meal(w):
    assert sorted(r.status_code for r in at_once(4, lambda i: meal(w, day_of_week="monday"))) == [201, 409, 409, 409]
    tuesday = data(meal(w, day_of_week="TUESDAY"), 201)["id"]
    assert w.call("PATCH", f"/food-menus/{tuesday}", json={"day_of_week": "MONDAY"}).status_code == 409
    items = data(w.call("GET", f"/food-menus?property_id={w.pid}"))
    assert sorted(i["day_of_week"] for i in items) == ["MONDAY", "TUESDAY"]
    for bad in ({"day_of_week": "FUNDAY"}, {"meal_type": "BRUNCH"}):
        assert meal(w, **bad).status_code == 400


def test_duplicates_saved_earlier_show_as_one_everywhere(w):
    for i, dish in enumerate(("Old", "New")):
        w.repo.db().collection("food_menus").document(str(uuid.uuid4())).set({
            "property_id": w.pid, "day_of_week": "MONDAY", "meal_type": "LUNCH", "dishes": [dish], "is_active": True, "updated_at": f"2026-01-0{i + 1}"})
    assert [i["dishes"] for i in data(w.call("GET", f"/food-menus?property_id={w.pid}"))] == [["New"]]
    shown = data(w.call("GET", "/resident/food-menu", w.resident().headers))["menu_by_day"]["MONDAY"]
    assert [m["dishes"] for m in shown] == [["New"]]


def test_meal_times_are_checked_tidied_and_can_be_cleared(w):
    from app.firestore_db import meals

    item = data(meal(w, start_time="1 pm", end_time="14:30"), 201)
    assert (item["start_time"], item["end_time"]) == ("01:00 PM", "02:30 PM")
    patch = lambda **kw: w.call("PATCH", f"/food-menus/{item['id']}", json=kw)  # noqa: E731
    assert data(patch(start_time="7.30 am", end_time="9:30am"))["start_time"] == "07:30 AM"
    for bad in ({"start_time": "noon"}, {"start_time": "25:00"}, {"start_time": "02:00 PM", "end_time": "01:00 PM"}, {"start_time": "05:00 PM", "end_time": None}):
        assert patch(**bad).status_code == 400, bad
    cleared = data(patch(dishes=["Rice"], start_time=None, end_time=None))
    assert (cleared["start_time"], cleared["end_time"]) == (None, None)
    assert data(patch(is_active=False))["is_active"] is False

    data(meal(w, meal_type="DINNER", start_time="08:00 PM", end_time="12:00 AM"), 201)
    assert meals.current_meal(w.pid, utc(18, 15))[0].meal == "DINNER"  # 23:45 in India


def test_a_deleted_meals_photo_goes_with_it(w):
    item = data(meal(w), 201)["id"]
    r = w.resident()
    w.call("POST", f"/food-menus/{item}/image", files={"photo": ("a.jpg", JPG, "image/jpeg")})
    assert w.call("GET", f"/food-menus/{item}/image", r.headers).content == JPG
    w.call("DELETE", f"/food-menus/{item}")
    assert w.call("GET", f"/food-menus/{item}/image", r.headers).status_code == 404
    assert not w.repo.db().collection("meal_photos").document(item).get().exists


def test_reading_meal_times():
    from app.core.meal_times import parse_time as _parse

    read = {t: (v := _parse(t)) and v.strftime("%H:%M") for t in ("07:30 AM", "7:30am", "7.30 p.m.", "12 am", "12:15 PM", "13:30", "13:30:00", "7", "", "25:00", "13 PM", "7:75", "noon")}
    assert read == {"07:30 AM": "07:30", "7:30am": "07:30", "7.30 p.m.": "19:30", "12 am": "00:00", "12:15 PM": "12:15", "13:30": "13:30", "13:30:00": "13:30",
                    "7": None, "": None, "25:00": None, "13 PM": None, "7:75": None, "noon": None}


# --- complaints ---------------------------------------------------------------------------------

def complain(w, r, **over):
    return data(w.call("POST", "/resident/complaints", r.headers, json={"category": "WIFI", "title": "No wifi", "description": "x", **over}), 201)["id"]


def staff(w, **over):
    return data(w.call("POST", "/staff", json={"name": "Ram", "role": "MAINTENANCE", "phone": "9876500000", "property_id": w.pid, **over}), 201)


def test_complaint_from_report_to_resolved(w):
    r, s = w.resident(), staff(w)
    cid = complain(w, r)
    c = data(w.call("POST", f"/complaints/{cid}/assign", json={"assigned_staff_id": s["id"]}))
    assert (c["status"], c["assigned_staff_name"]) == ("ASSIGNED", "Ram")
    for bad in ("OPEN", "whatever", ""):
        assert w.call("POST", f"/complaints/{cid}/resolve", json={"resolution_notes": "Done", "status": bad}).status_code in (400, 422)
    assert w.call("POST", f"/complaints/{cid}/resolve", json={"resolution_notes": "   "}).status_code in (400, 422)
    done = data(w.call("POST", f"/complaints/{cid}/resolve", json={"resolution_notes": " Done ", "status": "resolved"}))
    assert (done["status"], done["resolution_notes"]) == ("RESOLVED", "Done")
    mine = data(w.call("GET", "/resident/complaints", r.headers))[0]
    assert mine["updated_at"] == mine["resolved_at"] > mine["created_at"]  # dates the resident's "Complaint resolved" notice
    assert w.call("POST", f"/complaints/{cid}/assign", json={"assigned_staff_id": s["id"]}).status_code == 409  # must not reopen it


def test_removed_staff_cannot_be_assigned_or_called(w):
    r, s = w.resident(), staff(w)
    company_wide = staff(w, name="Area manager", role="MANAGER", property_id=None)
    contacts = lambda: data(w.call("GET", "/resident/property-contacts", r.headers))  # noqa: E731
    assert [c["name"] for c in contacts()["staff_contacts"]] == ["Ram"]
    assert contacts()["property_manager"]["id"] == company_wide["id"]
    cid = complain(w, r)
    assert w.call("DELETE", f"/staff/{s['id']}").status_code == 200
    assert contacts()["staff_contacts"] == []
    assert w.call("POST", f"/complaints/{cid}/assign", json={"assigned_staff_id": s["id"]}).status_code == 404
    assert w.call("POST", f"/complaints/{cid}/assign", json={"assigned_staff_id": ""}).status_code == 404


def test_complaints_saved_before_updated_at_still_have_a_date(w):
    r = w.resident()
    cid = complain(w, r)
    from google.cloud.firestore import DELETE_FIELD
    w.repo.db().collection("complaints").document(cid).update({"updated_at": DELETE_FIELD, "status": "RESOLVED", "resolved_at": "2026-01-02"})
    assert data(w.call("GET", "/resident/complaints", r.headers))[0]["updated_at"] == "2026-01-02"


# --- announcements ------------------------------------------------------------------------------

def test_announcements_say_which_home_they_are_for(w):
    second = w.repo.create_property(company_id=w.cid, name="Second", code="S")
    here, there = w.resident(), w.resident(property_id=second["id"])
    post = lambda **kw: w.call("POST", "/announcements", json={"title": "Water off", "content": "Sunday", **kw})  # noqa: E731
    one = data(post(property_id=w.pid), 201)
    assert one["property_name"] == w.prop["name"]
    every = data(post(title="All"), 201)
    paused = data(post(title="Draft", is_active=False), 201)
    assert paused["is_active"] is False
    names = {a["title"]: a["property_name"] for a in data(w.call("GET", "/announcements"))}
    assert names == {"Water off": w.prop["name"], "All": None, "Draft": None}
    seen = lambda r: [a["title"] for a in data(w.call("GET", "/announcements/resident", r.headers))]  # noqa: E731
    assert (seen(here), seen(there)) == (["All", "Water off"], ["All"])
    moved = data(w.call("PUT", f"/announcements/{one['id']}", json={"title": "Water off", "content": "Monday", "property_id": second["id"]}))
    assert moved["property_name"] == "Second" and seen(here) == ["All"] and "Water off" in seen(there)
    w.call("PATCH", f"/announcements/{every['id']}/status", json={"is_active": False})
    assert seen(here) == []
    assert w.call("DELETE", f"/announcements/{one['id']}").status_code == 200 and seen(there) == []
    assert post(content="x" * 2_000_000).status_code == 422


# --- staff --------------------------------------------------------------------------------------

def test_staff_fields_are_checked_and_can_be_cleared(w):
    raw = lambda body: w.client.post("/api/v1/staff", headers={**w.owner, "Content-Type": "application/json"}, content=body)  # noqa: E731
    assert raw('{"name": "Ram", "phone": "9876500000", "salary": 1e999}').status_code == 422
    for bad in ({"salary": -1}, {"name": "  "}, {"phone": ""}, {"joining_date": "15/08/2026"}):
        assert w.call("POST", "/staff", json={"name": "Ram", "phone": "9876500000", **bad}).status_code in (400, 422), bad
    s = staff(w, joining_date="2026-01-05", salary=9000)
    assert s["property_name"] == w.prop["name"]
    edit = lambda **kw: w.call("PATCH", f"/staff/{s['id']}", json=kw)  # noqa: E731
    changed = data(edit(name=" Ram K ", salary=0, joining_date=None))
    assert (changed["name"], changed["salary"], changed["joining_date"], changed["phone"]) == ("Ram K", 0, None, "9876500000")
    assert edit(salary=-5).status_code == 422 and edit(name="").status_code == 422
    assert edit().status_code == 200
    assert w.call("DELETE", f"/staff/{s['id']}").status_code == 200
    assert [x["is_active"] for x in data(w.call("GET", "/staff"))] == [False]


# --- company settings ---------------------------------------------------------------------------

def test_company_settings(w):
    save = lambda **kw: w.call("PATCH", "/settings/company", json=kw)  # noqa: E731
    before = data(w.call("GET", "/settings/company"))
    assert data(save(**before))["name"] == before["name"]  # the screen sends everything back
    out = data(save(email=" Owner@Example.com ", phone=None, tax_id="", kyc_deadline_days=10))
    assert (out["email"], out["phone"], out["kyc_deadline_days"]) == ("owner@example.com", None, 10)
    for bad in ({"kyc_deadline_days": 0}, {"kyc_deadline_days": 61}, {"email": "not-an-email"}, {"name": " "}):
        assert save(**bad).status_code in (400, 422), bad
    after = data(w.call("GET", "/settings/company"))
    assert (after["email"], after["kyc_deadline_days"], after["name"]) == ("owner@example.com", 10, before["name"])


# --- leads --------------------------------------------------------------------------------------

def lead(w, **over):
    return data(w.call("POST", "/leads", json={"property_id": w.pid, "name": "Asha", "phone": number(), **over}), 201)


def test_lead_becomes_one_resident(w):
    room = data(w.call("POST", "/rooms", json={"property_id": w.pid, "room_number": "1", "base_monthly_rent": 5000, "bed_count": 2}), 201)
    beds = w.repo.list_beds_by_room(room["id"])
    item = lead(w)
    go = lambda i=0, **kw: w.call("POST", f"/leads/{item['id']}/convert", json={"bed_id": beds[i]["id"], "monthly_rent": 5000, **kw})  # noqa: E731
    assert go(monthly_rent=-1).status_code == 422
    codes = sorted(r.status_code for r in at_once(2, go))
    assert codes[0] == 200 and codes[1] in (400, 409)
    assert len(w.repo.list_residents(w.pid)) == 1
    again = go(1)
    assert again.status_code == 400 and "already" in again.json()["error"]["message"]
    assert data(w.call("GET", f"/leads/{item['id']}"))["status"] == "BOOKED"


def test_check_in_date_of_a_converted_lead_is_the_local_day(w, monkeypatch):
    from app.firestore_db import meals

    monkeypatch.setattr(meals, "local", lambda now=None: datetime(2030, 2, 3, 0, 30))
    done = data(w.call("POST", f"/leads/{lead(w)['id']}/convert", json={"monthly_rent": 1}))
    assert w.repo.get_resident(done["resident_id"])["check_in_date"] == "2030-02-03"


def test_lead_edits_and_bad_numbers(w):
    item = lead(w, phone="12345")
    bad = w.call("POST", f"/leads/{item['id']}/convert", json={"monthly_rent": 1})
    assert bad.status_code == 400 and "mobile" in bad.json()["error"]["message"]
    change = lambda **kw: w.call("PATCH", f"/leads/{item['id']}", json=kw)  # noqa: E731
    assert data(change(status="lost", notes="Too far"))["status"] == "LOST"
    assert data(change(notes=None))["notes"] is None
    assert change(status="BOGUS").status_code == 400
    assert w.call("DELETE", f"/leads/{item['id']}").status_code == 200 and change(status="NEW").status_code == 404


def test_enquiry_for_an_unknown_home(w):
    for pid in ("", "a/b", "..", "nope"):
        assert w.client.post("/api/v1/public/enquiries", json={"name": "Asha", "phone": "9876543210", "property_id": pid}).status_code in (404, 422), pid
        assert w.call("GET", "/food-menus", params={"property_id": pid}).status_code == 404
    reset_rate_limits()
    w.repo.deactivate_property(w.pid)
    assert w.client.post("/api/v1/public/enquiries", json={"name": "Asha", "phone": "9876543210", "property_id": w.pid}).status_code == 404


# --- resident -----------------------------------------------------------------------------------

def test_exit_request_tells_the_owner_once(w):
    r = w.resident()
    for _ in range(2):
        assert data(w.call("POST", "/resident/exit-request", r.headers)) == {"status": "NOTICE_PERIOD"}
    alerts = data(w.call("GET", "/notifications"))
    assert [(a["kind"], a["link"]) for a in alerts] == [("EXIT_REQUEST", f"/manage/resident/{r.id}")]
    assert "Asha Rao" in alerts[0]["body"] and "more" not in alerts[0]["body"]


def test_exit_request_cannot_bring_back_someone_who_left(w, monkeypatch):
    from app.core.exceptions import PGException
    from app.firestore_db import ops

    r = w.resident(status="CHECKED_OUT")  # checked out after the route's own check
    with pytest.raises(PGException):
        ops.request_exit(r.id)
    assert w.repo.get_resident(r.id)["status"] == "CHECKED_OUT"


def test_meal_pass_without_a_meal_names_the_next_one(w, monkeypatch):
    monkeypatch.setattr(settings, "MEAL_DEMO_OPEN", False)
    from app.firestore_db import meals

    w.repo.switch_kitchen(w.cid, True)
    monkeypatch.setattr(meals, "current_meal", lambda pid, now=None, real=meals.current_meal: real(pid, utc(11, 30)))
    p = data(w.call("GET", "/resident/meal-pass", w.resident().headers))
    assert p["enabled"] and p["meal"] is None and p["next"]["meal"] == "DINNER"


# --- complaint photos and the long list ---------------------------------------------------------

def upload(w, r, content=JPG):
    return w.call("POST", "/resident/complaints/upload-photo", r.headers, files={"photo": ("a.png", content, "text/html")})


def photo_of(w, cid, headers=None):
    return w.call("GET", f"/complaints/{cid}/photo", headers)


def test_complaint_photo_reaches_the_owner_and_nobody_else(w, client):
    r, neighbour, other = w.resident(), w.resident(), World(client)
    path = data(upload(w, r))["photo_path"]
    cid = complain(w, r, photo_path=path)
    for mine in (data(w.call("GET", "/resident/complaints", r.headers)), data(w.call("GET", "/complaints", params={"state": "open"}))):
        assert mine[0]["photo_path"] == path
    for who in (r.headers, w.owner, w.login("PROPERTY_MANAGER")):
        got = photo_of(w, cid, who)
        assert (got.status_code, got.content, got.headers["content-type"], got.headers["x-content-type-options"]) == (200, JPG, "image/jpeg", "nosniff")
    w.repo.switch_kitchen(w.cid, True)
    for who in (neighbour.headers, other.owner, w.login("KITCHEN"), w.login("STAFF"), other.resident().headers):
        assert photo_of(w, cid, who).status_code == 404
    assert w.client.get(f"/api/v1/complaints/{cid}/photo").status_code == 401
    assert photo_of(w, complain(w, r, photo_path="")).status_code == 404
    # Attached once, by its sender only.
    loose = data(upload(w, r))["photo_path"]
    for who, bad in ((r, path), (neighbour, loose), (r, "a/b"), (r, "nope")):
        assert w.call("POST", "/resident/complaints", who.headers, json={"title": "t", "description": "d", "photo_path": bad}).status_code == 400, bad
    assert len(data(w.call("GET", "/resident/complaints", r.headers))) == 2
    both = at_once(2, lambda i: w.call("POST", "/resident/complaints", r.headers, json={"title": "t", "description": "d", "photo_path": loose}).status_code)
    assert sorted(both) == [201, 400]


def _photos(w, r):
    return list(w.repo.db().collection("complaint_photos").where("resident_id", "==", r.id).stream())


def test_complaint_photo_limits(w, monkeypatch):
    from app.firestore_db import complaint_photos

    r = w.resident()
    for bad in (b"<script>", b"%PDF-1.4", b"", JPG + b"0" * 740_000):
        assert upload(w, r, bad).status_code == 400
    assert w.call("POST", "/resident/complaints/upload-photo", w.owner, files={"photo": ("a.jpg", JPG)}).status_code == 403
    assert sum(x.status_code == 200 for x in at_once(3, lambda i: upload(w, r))) == len(_photos(w, r)) <= 3
    assert [upload(w, r).status_code for _ in range(11)][-1] == 429 and len(_photos(w, r)) <= 10
    assert upload(w, w.resident()).status_code == 200
    monkeypatch.setattr(complaint_photos, "KEPT", 1)
    fresh = w.resident()
    assert [upload(w, fresh).status_code for _ in range(2)] == [200, 429]


def test_unused_complaint_photos_are_deleted(w):
    from app.firestore_db import complaint_photos

    r = w.resident()
    used, unused, recent = (data(upload(w, r))["photo_path"] for _ in range(3))
    cid = complain(w, r, photo_path=used)
    complaint_photos.photo_ref(unused).update({"unattached_since": "2020-01-01"})
    complaint_photos.purge_unused()
    assert [complaint_photos.photo_ref(p).get().exists for p in (used, unused, recent)] == [True, False, True]
    assert photo_of(w, cid).status_code == 200
    assert w.call("POST", "/resident/complaints", r.headers, json={"title": "t", "description": "d", "photo_path": unused}).status_code == 400


def test_open_complaints_are_never_cut_off(w):
    from app.firestore_db.fsutil import newest_first_id

    batch = w.repo.db().batch()
    for i in range(260):
        status = "ASSIGNED" if i == 0 else "OPEN" if i == 1 or i > 250 else "RESOLVED"
        batch.set(w.repo.db().collection("complaints").document(newest_first_id()), {
            "company_id": w.cid, "property_id": w.pid, "title": str(i), "status": status, "created_at": f"2026-01-01T00:00:00.{i:06d}"})
    batch.commit()
    get = lambda **q: [int(c["title"]) for c in data(w.call("GET", "/complaints", params=q))]  # noqa: E731
    assert get(state="open", page_size=5) == [*range(259, 250, -1), 1, 0]
    assert get(state="done", page_size=100) == list(range(250, 150, -1))
    assert len(get(page_size=100)) == 100
    assert w.call("GET", "/complaints", params={"state": "x"}).status_code == 422
