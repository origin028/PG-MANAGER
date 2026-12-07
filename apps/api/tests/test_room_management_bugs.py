from datetime import date
import uuid
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.models.bed import Bed
from app.models.resident import Resident
from app.models.role import Role
from app.models.user import User
from tests.test_p0_room_deletion_and_aliases import test_setup  # noqa: F401


def _create_resident_in_bed(db, company_id, property_id, room_id, bed_id, name, phone, status="ACTIVE"):
    role = db.scalar(sa.select(Role).where(Role.name == "RESIDENT"))
    user = User(
        company_id=company_id,
        role_id=role.id,
        full_name=name,
        email=f"{uuid.uuid4().hex[:8]}@example.com",
        phone=phone,
        password_hash=get_password_hash("password123"),
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    db.flush()

    bed = db.get(Bed, bed_id)
    if bed:
        bed.status = "OCCUPIED"

    res = Resident(
        property_id=property_id,
        user_id=user.id,
        room_id=room_id,
        bed_id=bed_id,
        full_name=name,
        phone=phone,
        status=status,
        check_in_date=date.today(),
    )
    db.add(res)
    db.flush()
    return res


def test_room_detail_returns_exact_property_occupants_when_room_numbers_collide(client: TestClient, test_setup):
    """Rooms with identical room/bed numbers across two PGs must resolve occupants strictly by bed FK."""
    headers = test_setup["admin_headers"]
    prop1_id = str(test_setup["property_id"])

    # Create second property in the same company
    prop2_res = client.post(
        "/api/v1/properties",
        json={
            "name": "Second Branch PG",
            "code": "BRANCH2",
            "address_line1": "200 Ring Road",
            "city": "Bengaluru",
            "state": "Karnataka",
            "pincode": "560102",
        },
        headers=headers,
    )
    assert prop2_res.status_code == 201, prop2_res.text
    prop2_id = prop2_res.json()["data"]["id"]

    # Create Room 101 in both properties
    r1 = client.post(
        "/api/v1/rooms",
        json={
            "property_id": prop1_id,
            "room_number": "101",
            "floor_number": 1,
            "room_type": "DOUBLE_SHARING",
            "base_monthly_rent": 8000,
            "auto_create_beds": True,
            "bed_count": 2,
        },
        headers=headers,
    ).json()["data"]
    r2 = client.post(
        "/api/v1/rooms",
        json={
            "property_id": prop2_id,
            "room_number": "101",
            "floor_number": 1,
            "room_type": "DOUBLE_SHARING",
            "base_monthly_rent": 9000,
            "auto_create_beds": True,
            "bed_count": 2,
        },
        headers=headers,
    ).json()["data"]

    db = client.app.state.testing_session()
    try:
        occ1 = _create_resident_in_bed(
            db, test_setup["company_id"], uuid.UUID(prop1_id), uuid.UUID(r1["id"]), uuid.UUID(r1["beds"][0]["id"]), "Aarav PG1", "9111100001"
        )
        occ2 = _create_resident_in_bed(
            db, test_setup["company_id"], uuid.UUID(prop2_id), uuid.UUID(r2["id"]), uuid.UUID(r2["beds"][0]["id"]), "Priya PG2", "9111100002"
        )
        db.commit()
        occ1_id, occ2_id = str(occ1.id), str(occ2.id)
    finally:
        db.close()

    detail1 = client.get(f"/api/v1/rooms/{r1['id']}", headers=headers).json()["data"]
    detail2 = client.get(f"/api/v1/rooms/{r2['id']}", headers=headers).json()["data"]

    assert detail1["beds"][0]["bed_number"] == "101-A"
    assert detail1["beds"][0]["resident_id"] == occ1_id
    assert detail1["beds"][0]["resident_name"] == "Aarav PG1"
    assert detail1["beds"][1]["resident_id"] is None

    assert detail2["beds"][0]["bed_number"] == "101-A"
    assert detail2["beds"][0]["resident_id"] == occ2_id
    assert detail2["beds"][0]["resident_name"] == "Priya PG2"


def test_add_beds_after_removal_never_creates_duplicate_bed_numbers(client: TestClient, test_setup):
    """Deleting 202-A and adding 1 bed must allocate a non-colliding bed_number rather than duplicate 202-B."""
    headers = test_setup["admin_headers"]
    prop_id = str(test_setup["property_id"])

    room = client.post(
        "/api/v1/rooms",
        json={
            "property_id": prop_id,
            "room_number": "202",
            "floor_number": 2,
            "room_type": "DOUBLE_SHARING",
            "base_monthly_rent": 8500,
            "auto_create_beds": True,
            "bed_count": 2,
        },
        headers=headers,
    ).json()["data"]
    room_id = room["id"]
    bed_a_id = room["beds"][0]["id"]

    del_res = client.delete(f"/api/v1/beds/{bed_a_id}", headers=headers)
    assert del_res.status_code == 200

    add_one = client.patch(f"/api/v1/rooms/{room_id}", json={"add_beds": 1}, headers=headers)
    assert add_one.status_code == 200
    bed_numbers = [b["bed_number"] for b in add_one.json()["data"]["beds"]]
    assert len(bed_numbers) == 2
    assert len(set(bed_numbers)) == 2

    add_more = client.patch(f"/api/v1/rooms/{room_id}", json={"add_beds": 1}, headers=headers)
    assert add_more.status_code == 200
    bed_numbers_3 = [b["bed_number"] for b in add_more.json()["data"]["beds"]]
    assert bed_numbers_3 == ["202-A", "202-B", "202-C"]


def test_room_validation_guards_and_archived_add_beds_blocked(client: TestClient, test_setup):
    """Rejects blank/negative room payloads, preserves omitted rent on edit, and blocks adding beds to archived rooms."""
    headers = test_setup["admin_headers"]
    prop_id = str(test_setup["property_id"])

    bad_blank = client.post(
        "/api/v1/rooms",
        json={"property_id": prop_id, "room_number": "   ", "floor_number": 1, "base_monthly_rent": 7000},
        headers=headers,
    )
    assert bad_blank.status_code == 400

    bad_neg = client.post(
        "/api/v1/rooms",
        json={"property_id": prop_id, "room_number": "305", "floor_number": -1, "base_monthly_rent": 7000},
        headers=headers,
    )
    assert bad_neg.status_code == 400

    room = client.post(
        "/api/v1/rooms",
        json={
            "property_id": prop_id,
            "room_number": "305",
            "floor_number": 3,
            "room_type": "SINGLE",
            "base_monthly_rent": 11000,
            "deposit_amount": 22000,
            "auto_create_beds": True,
            "bed_count": 1,
        },
        headers=headers,
    ).json()["data"]
    room_id = room["id"]

    # Edit without rent/deposit preserves stored pricing
    edit_res = client.patch(
        f"/api/v1/rooms/{room_id}",
        json={"room_number": "306", "floor_number": 2, "room_type": "DOUBLE_SHARING"},
        headers=headers,
    )
    assert edit_res.status_code == 200
    edited = edit_res.json()["data"]
    assert edited["room_number"] == "306"
    assert edited["floor_number"] == 2
    assert edited["base_monthly_rent"] == 11000.0
    assert edited["deposit_amount"] == 22000.0

    # Non-positive add_beds rejected
    bad_add = client.patch(f"/api/v1/rooms/{room_id}", json={"add_beds": 0}, headers=headers)
    assert bad_add.status_code == 400

    # Attach historical checked-out resident so deleting archives the room
    db = client.app.state.testing_session()
    try:
        db.add(
            Resident(
                property_id=uuid.UUID(prop_id),
                user_id=test_setup["resident_user_id"],
                room_id=uuid.UUID(room_id),
                bed_id=uuid.UUID(edited["beds"][0]["id"]),
                full_name="Former Occupant",
                phone="9999900002",
                status="CHECKED_OUT",
                check_in_date=date(2025, 1, 1),
                actual_check_out_date=date(2025, 5, 1),
            )
        )
        db.commit()
    finally:
        db.close()

    arch_res = client.delete(f"/api/v1/rooms/{room_id}", headers=headers)
    assert arch_res.status_code == 200
    assert arch_res.json()["data"]["status"] == "DEACTIVATED"

    add_archived = client.patch(f"/api/v1/rooms/{room_id}", json={"add_beds": 1}, headers=headers)
    assert add_archived.status_code == 400


def test_notice_period_resident_retains_bed_occupancy_and_blocks_deletion(client: TestClient, test_setup):
    """A resident in NOTICE_PERIOD still occupies their bed across room detail, floor view, and delete guards."""
    headers = test_setup["admin_headers"]
    prop_id = str(test_setup["property_id"])

    room = client.post(
        "/api/v1/rooms",
        json={
            "property_id": prop_id,
            "room_number": "401",
            "floor_number": 4,
            "room_type": "SINGLE",
            "base_monthly_rent": 12000,
            "auto_create_beds": True,
            "bed_count": 1,
        },
        headers=headers,
    ).json()["data"]
    room_id = room["id"]
    bed_id = room["beds"][0]["id"]

    db = client.app.state.testing_session()
    try:
        res = _create_resident_in_bed(
            db, test_setup["company_id"], uuid.UUID(prop_id), uuid.UUID(room_id), uuid.UUID(bed_id), "Notice Resident", "9111100009", status="NOTICE_PERIOD"
        )
        db.commit()
        res_id = str(res.id)
    finally:
        db.close()

    detail = client.get(f"/api/v1/rooms/{room_id}", headers=headers).json()["data"]
    assert detail["occupied_beds"] == 1
    assert detail["beds"][0]["status"] == "OCCUPIED"
    assert detail["beds"][0]["resident_id"] == res_id
    assert detail["beds"][0]["resident_name"] == "Notice Resident"

    del_bed = client.delete(f"/api/v1/beds/{bed_id}", headers=headers)
    assert del_bed.status_code == 400

    del_room = client.delete(f"/api/v1/rooms/{room_id}", headers=headers)
    assert del_room.status_code == 400
