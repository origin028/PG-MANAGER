"""Company and property scoping on announcements, notices, menus, staff, complaints and properties."""
import uuid
from datetime import date
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from app.core.security import create_access_token
from app.models.announcement import Announcement
from app.models.complaint import Complaint
from app.models.food_menu import FoodMenu
from app.models.notice import Notice
from app.models.property import Company, Property
from app.models.resident import Resident
from app.models.role import Role
from app.models.staff import Staff
from app.models.user import User, UserPropertyAccess
from tests.test_phase3_payment_completion import setup_test_context

API = "/api/v1"


@pytest.fixture
def w(client):
    """Company A (homes p1, p2; pm1/staff only on p1, res1 in p1) and company B (home pb)."""
    tokens, ids = setup_test_context(client.app.state.testing_session)
    db = client.app.state.testing_session()
    a = db.get(Property, ids["p1"]).company_id
    b = Company(name="Rival", code="RIVAL")
    db.add(b)
    db.flush()
    pb = Property(company_id=b.id, name="Rival Home", code="RV1", address_line1="x", pincode="560010")
    db.add(pb)
    db.flush()

    def user(role, company, n, *homes):
        r = db.scalar(sa.select(Role).where(Role.name == role))
        if not r:
            r = Role(name=role, display_name=role)
            db.add(r)
            db.flush()
        u = User(company_id=company, role_id=r.id, phone=f"97700000{n:02d}", email=f"x{n}@example.com", full_name=f"Extra {n}",
                 password_hash="x", is_active=True, approval_status="APPROVED")
        db.add(u)
        db.flush()
        db.add_all([UserPropertyAccess(user_id=u.id, property_id=h) for h in homes])
        db.commit()
        return u.id, {"Authorization": f"Bearer {create_access_token(str(u.id), {'role': role})}"}

    def add(obj):
        db.add(obj)
        db.commit()
        return obj.id

    db.commit()
    yield SimpleNamespace(
        client=client, db=db, a=a, b=b.id, p1=ids["p1"], p2=ids["p2"], pb=pb.id, ids=ids, user=user, add=add,
        h={k: {"Authorization": f"Bearer {t}"} for k, t in tokens.items()},
    )
    db.close()


def announcement(w, title, property_id, active=True):
    return w.add(Announcement(company_id=w.a, property_id=property_id, title=title, content="c", is_active=active))


# ---- announcements: who may read -------------------------------------------------
def test_staff_only_read_live_announcements_of_their_homes(w):
    mine, everyone = announcement(w, "mine", w.p1), announcement(w, "everyone", None)
    hidden = [announcement(w, "draft", w.p1, False), announcement(w, "company draft", None, False), announcement(w, "other home", w.p2)]
    rows = w.client.get(f"{API}/announcements", headers=w.h["staff"]).json()["data"]
    assert {r["title"] for r in rows} == {"mine", "everyone"}
    assert w.client.get(f"{API}/announcements?is_active=false", headers=w.h["staff"]).json()["data"] == []
    for i in hidden:
        assert w.client.get(f"{API}/announcements/{i}", headers=w.h["staff"]).status_code in (403, 404)
    for i in (mine, everyone):
        assert w.client.get(f"{API}/announcements/{i}", headers=w.h["staff"]).status_code == 200
    # Managers still see drafts of their own home.
    assert "draft" in w.client.get(f"{API}/announcements", headers=w.h["pm1"]).text


# ---- announcements: company-wide writes ------------------------------------------
def write_attempts(w, headers, ann_id):
    c = w.client
    yield c.post(f"{API}/announcements", headers=headers, json={"title": "t", "content": "c", "property_id": None})
    yield c.put(f"{API}/announcements/{ann_id}", headers=headers, json={"title": "t2"})
    yield c.put(f"{API}/announcements/{ann_id}", headers=headers, json={"is_active": True})
    yield c.patch(f"{API}/announcements/{ann_id}/status", headers=headers, json={"is_active": False})
    yield c.delete(f"{API}/announcements/{ann_id}", headers=headers)


def test_manager_of_one_home_cannot_write_company_wide_announcements(w):
    i = announcement(w, "all", None)
    assert [r.status_code for r in write_attempts(w, w.h["pm1"], i)] == [403] * 5
    assert w.client.put(f"{API}/announcements/{i}", headers=w.h["pm1"], json={"property_id": str(w.p1)}).status_code == 403
    r = w.client.post(f"{API}/announcements", headers=w.h["pm1"], json={"title": "t", "content": "c", "property_id": str(w.p1)})
    assert r.status_code == 201


def test_owners_with_manager_role_keep_company_wide_announcements(w):
    _, no_rows = w.user("PROPERTY_MANAGER", w.a, 1)
    _, every_home = w.user("PROPERTY_MANAGER", w.a, 2, w.p1, w.p2)
    for headers in (no_rows, every_home, w.h["admin"]):
        i = announcement(w, "all", None)
        assert [r.status_code for r in write_attempts(w, headers, i)] == [201, 200, 200, 200, 200]


# ---- notices and food menus ------------------------------------------------------
def test_residents_read_notices_and_menus_of_their_own_home_only(w):
    for prop, expected in ((w.p1, 200), (w.p2, 403), (w.pb, 403)):
        notice = w.add(Notice(property_id=prop, created_by_user_id=w.ids["res_user1"], title="n", content="c"))
        menu = w.add(FoodMenu(property_id=prop, day_of_week="MONDAY", meal_type="LUNCH", dishes=["Dal"]))
        for url in (f"/notices?property_id={prop}", f"/notices/{notice}", f"/food-menus?property_id={prop}",
                    f"/food-menus/{menu}", f"/food-menus/property/{prop}/weekly"):
            assert w.client.get(API + url, headers=w.h["res1"]).status_code == expected, url


# ---- staff -----------------------------------------------------------------------
NEW_STAFF = {"name": "Ravi", "role": "WARDEN", "phone": "9811100000", "salary": 12345}


def test_staff_without_a_home_belong_to_the_callers_company(w):
    _, owner_b = w.user("PROPERTY_MANAGER", w.b, 1)
    r = w.client.post(f"{API}/staff", headers=owner_b, json=NEW_STAFF)
    assert r.status_code == 201 and r.json()["data"]["company_id"] == str(w.b)
    url = f"{API}/staff/{r.json()['data']['id']}"
    assert w.client.get(url, headers=w.h["admin"]).status_code == 403
    assert w.client.patch(url, headers=w.h["admin"], json={"salary": 1}).status_code == 403
    assert w.client.delete(url, headers=w.h["admin"]).status_code == 403
    assert w.client.get(url, headers=owner_b).status_code == 200


def test_manager_of_one_home_cannot_create_or_detach_company_level_staff(w):
    assert w.client.post(f"{API}/staff", headers=w.h["pm1"], json=NEW_STAFF).status_code == 403
    r = w.client.post(f"{API}/staff", headers=w.h["pm1"], json={**NEW_STAFF, "property_id": str(w.p1)})
    assert r.status_code == 201
    url = f"{API}/staff/{r.json()['data']['id']}"
    assert w.client.patch(url, headers=w.h["pm1"], json={"property_id": None}).status_code == 403
    assert w.client.patch(url, headers=w.h["pm1"], json={"property_id": str(w.p1), "name": "Ravi K"}).status_code == 200


def test_staff_model_never_guesses_a_company(w):
    w.db.add(Staff(name="Nobody", phone="1"))
    with pytest.raises(sa.exc.IntegrityError):
        w.db.commit()
    w.db.rollback()


# ---- complaints ------------------------------------------------------------------
def complaint(w, prop=None, **kw):
    return w.add(Complaint(**{"property_id": prop or w.p1, "resident_id": w.ids["res1"], "title": "Tap", "description": "Leak", **kw}))


def test_complaints_only_accept_staff_the_caller_manages(w):
    def staff(company, prop, name):
        return w.add(Staff(company_id=company, property_id=prop, name=name, phone="1"))

    i = complaint(w)
    foreign, foreign_loose = staff(w.b, w.pb, "Foreign One"), staff(w.b, None, "Foreign Two")
    sibling, own = staff(w.a, w.p2, "Sibling"), staff(w.a, w.p1, "Own")

    def assign(who, sid):
        return [w.client.post(f"{API}/complaints/{i}/assign", headers=w.h[who], json={"assigned_staff_id": str(sid)}),
                w.client.patch(f"{API}/complaints/{i}", headers=w.h[who], json={"assigned_staff_id": str(sid)})]

    for who in ("pm1", "admin"):
        for sid in (foreign, foreign_loose):
            for r in assign(who, sid):
                assert r.status_code == 404 and "Foreign" not in r.text
    assert [r.status_code for r in assign("pm1", sibling)] == [403, 403]
    assert [r.status_code for r in assign("admin", sibling)] == [200, 200]
    assert [r.json()["data"]["assigned_staff_name"] for r in assign("pm1", own)] == ["Own", "Own"]


def test_old_foreign_assignment_does_not_reveal_the_name(w):
    sid = w.add(Staff(company_id=w.b, property_id=w.pb, name="Foreign One", phone="1"))
    i = complaint(w, assigned_staff_id=sid)
    assert "Foreign One" not in w.client.get(f"{API}/complaints/{i}", headers=w.h["pm1"]).text
    r = w.client.get(f"{API}/resident/complaints", headers=w.h["res1"])
    assert r.status_code == 200 and "Foreign One" not in r.text


def test_complaint_text_is_capped_but_old_long_rows_stay_readable(w):
    i = complaint(w, description="x" * 20000)
    r = w.client.get(f"{API}/complaints/{i}", headers=w.h["pm1"])
    assert r.status_code == 200 and len(r.json()["data"]["description"]) == 20000
    for body in ({"title": "x" * 201}, {"description": "x" * 5001}, {"resolution_notes": "x" * 1001}, {"status": "x" * 51},
                 {"category": "x" * 51}, {"priority": "x" * 31}):
        assert w.client.patch(f"{API}/complaints/{i}", headers=w.h["pm1"], json=body).status_code == 422, body
    assert w.client.post(f"{API}/complaints/{i}/resolve", headers=w.h["pm1"], json={"resolution_notes": "done", "status": "x" * 51}).status_code == 422
    good = {"category": "PLUMBING", "title": "Tap", "description": "x"}
    for extra in ({"description": "x" * 5001}, {"photo_path": "x" * 513}):
        assert w.client.post(f"{API}/resident/complaints", headers=w.h["res1"], json={**good, **extra}).status_code == 422
    assert w.client.post(f"{API}/resident/complaints", headers=w.h["res1"], json=good).status_code == 201


def test_complaint_list_is_paged_with_a_fixed_number_of_queries(w):
    sid = w.add(Staff(company_id=w.a, property_id=w.p1, name="Own", phone="1"))
    statements = []
    sa.event.listen(w.db.get_bind(), "before_cursor_execute", lambda *a: statements.append(a[2]))

    def count(url, who):
        statements.clear()
        r = w.client.get(API + url, headers=w.h[who])
        assert r.status_code == 200
        return len(statements), r

    def add(n):
        w.db.add_all([Complaint(property_id=w.p1, resident_id=w.ids["res1"], title=f"T{k}", description="d", assigned_staff_id=sid,
                                status="RESOLVED") for k in range(n)])
        w.db.commit()

    add(1)
    few = count("/complaints", "pm1")[0], count("/resident/complaints", "res1")[0]
    for _ in range(30):  # distinct residents and staff defeat the session's identity cache
        k = uuid.uuid4().int % 10**10
        u = User(company_id=w.a, role_id=w.db.get(User, w.ids["res_user1"]).role_id, phone=str(k), full_name="R", password_hash="x")
        s = Staff(company_id=w.a, property_id=w.p1, name="S", phone="1")
        w.db.add_all([u, s])
        w.db.flush()
        r = Resident(user_id=u.id, property_id=w.p1, status="ACTIVE", check_in_date=date(2026, 1, 1))
        w.db.add(r)
        w.db.flush()
        w.db.add_all([Complaint(property_id=w.p1, resident_id=r.id, title="T", description="d", assigned_staff_id=s.id),
                      Complaint(property_id=w.p1, resident_id=w.ids["res1"], title="T", description="d", assigned_staff_id=s.id, status="CLOSED")])
    w.db.commit()
    n, r = count("/complaints", "pm1")
    assert n == few[0] and len(r.json()["data"]) == 61  # default shape is still a plain list
    assert count("/resident/complaints", "res1")[0] == few[1]

    first = w.client.get(f"{API}/complaints?limit=40", headers=w.h["pm1"])
    second = w.client.get(f"{API}/complaints?limit=40&offset=40", headers=w.h["pm1"])
    assert first.headers["X-Total-Count"] == "61"
    seen = [x["id"] for x in first.json()["data"] + second.json()["data"]]
    assert len(first.json()["data"]) == 40 and len(set(seen)) == 61
    assert w.client.get(f"{API}/complaints?limit=100000", headers=w.h["pm1"]).status_code == 422


def test_resident_open_complaints_are_limited(w):
    w.db.add_all([Complaint(property_id=w.p1, resident_id=w.ids["res1"], title="T", description="d") for _ in range(50)])
    w.db.commit()
    body = {"category": "PLUMBING", "title": "Tap", "description": "x"}
    assert w.client.post(f"{API}/resident/complaints", headers=w.h["res1"], json=body).status_code == 400
    w.db.execute(sa.update(Complaint).values(status="RESOLVED"))
    w.db.commit()
    assert w.client.post(f"{API}/resident/complaints", headers=w.h["res1"], json=body).status_code == 201


# ---- properties ------------------------------------------------------------------
def test_super_admin_cannot_touch_another_companys_property_or_user(w):
    uid, _ = w.user("STAFF", w.a, 1)
    foreign_uid, _ = w.user("STAFF", w.b, 2)
    admin = w.h["admin"]
    assert w.client.delete(f"{API}/properties/{w.pb}", headers=admin).status_code == 403
    assert w.client.post(f"{API}/properties/{w.pb}/access", headers=admin, json={"user_id": str(uid)}).status_code == 403
    assert w.client.post(f"{API}/properties/{w.p1}/access", headers=admin, json={"user_id": str(foreign_uid)}).status_code == 404
    assert w.client.post(f"{API}/properties/{w.p1}/access", headers=admin, json={"user_id": str(uid)}).status_code == 200
    w.db.expire_all()
    assert w.db.get(Property, w.pb).is_active


def test_existing_foreign_assignments_grant_nothing_and_do_not_lock_out(w):
    company = w.db.get(Company, w.a)
    company.kitchen_enabled = True
    w.db.commit()
    _, cook = w.user("KITCHEN", w.a, 1, w.pb)
    assert w.client.get(f"{API}/kitchen/today?property_id={w.pb}", headers=cook).status_code == 404
    assert w.client.get(f"{API}/kitchen/today?property_id={w.p1}", headers=cook).status_code == 200
    _, owner = w.user("PROPERTY_MANAGER", w.a, 2, w.pb)
    assert w.client.get(f"{API}/properties/{w.p1}", headers=owner).status_code == 200
    assert {p["id"] for p in w.client.get(f"{API}/properties", headers=owner).json()["data"]} == {str(w.p1), str(w.p2)}
    assert w.client.get(f"{API}/properties/{w.pb}", headers=owner).status_code == 403


def test_patch_cannot_bypass_the_deactivation_rules(w):
    url = f"{API}/properties/{w.p1}"
    assert w.client.patch(url, headers=w.h["pm1"], json={"is_active": False}).status_code == 403
    r = w.client.patch(url, headers=w.h["admin"], json={"is_active": False})
    assert r.status_code == 400 and "active resident" in r.text
    # Forms that send the unchanged flag keep working.
    assert w.client.patch(url, headers=w.h["pm1"], json={"name": "Renamed", "is_active": True}).status_code == 200
    w.db.execute(sa.update(Resident).values(status="CHECKED_OUT"))
    w.db.commit()
    assert w.client.patch(url, headers=w.h["pm1"], json={"is_active": False}).status_code == 403
    r = w.client.patch(url, headers=w.h["admin"], json={"is_active": False})
    assert r.status_code == 200 and r.json()["data"]["is_active"] is False
    assert w.client.patch(url, headers=w.h["admin"], json={"is_active": True}).json()["data"]["is_active"] is True


def test_owner_still_sees_every_home_after_adding_one(w):
    _, owner = w.user("PROPERTY_MANAGER", w.a, 71)  # no assignment rows: runs the whole company
    body = {"name": "New Home", "code": "NEWH", "address_line1": "x", "city": "Pune", "state": "MH", "pincode": "411001"}
    res = w.client.post(f"{API}/properties", headers=owner, json=body)
    assert res.status_code in (200, 201), res.text
    for home in (w.p1, w.p2, res.json()["data"]["id"]):
        assert w.client.get(f"{API}/properties/{home}", headers=owner).status_code == 200
    # A manager of one home gains the new one and nothing else.
    res = w.client.post(f"{API}/properties", headers=w.h["pm1"], json={**body, "code": "NEWH2"})
    assert w.client.get(f"{API}/properties/{res.json()['data']['id']}", headers=w.h["pm1"]).status_code == 200
    assert w.client.get(f"{API}/properties/{w.p2}", headers=w.h["pm1"]).status_code == 403
