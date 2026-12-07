"""One-time seed for DATA_BACKEND=firestore: a company, the owner login ("admin"/"admin" per the
user's explicit instruction for this demo), one property, a few rooms/beds, and a sample kitchen
scan feed so the owner's screens aren't empty on first login. Safe to re-run: skips what exists.

    GOOGLE_CLOUD_PROJECT=originpg python scripts/bootstrap_firestore.py
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.firestore_db import repo  # noqa: E402

OWNER_EMAIL = "admin@originliving.app"
OWNER_PASSWORD = "admin"


def main() -> None:
    existing = repo.authenticate(OWNER_EMAIL, OWNER_PASSWORD)
    if existing:
        print(f"Owner already exists: {OWNER_EMAIL}")
        return

    company = repo.create_company(name="Smart Group Living", code="ORIGIN", email=OWNER_EMAIL, phone="9999999999")
    prop = repo.create_property(company_id=company["id"], name="Smart Group Living PG", code="ORIGIN-1", city="Bengaluru")
    owner = repo.create_user(company_id=company["id"], role_name="SUPER_ADMIN", full_name="Admin",
                              email=OWNER_EMAIL, phone="9999999999", password=OWNER_PASSWORD,
                              property_ids=[prop["id"]])

    rooms_beds = [("101", 2, 8000), ("102", 2, 8000), ("103", 3, 7500), ("201", 2, 8500)]
    beds = []
    for room_number, total_beds, rent in rooms_beds:
        room = repo.create_room(property_id=prop["id"], room_number=room_number, total_beds=total_beds, base_rent=rent)
        for i in range(total_beds):
            beds.append(repo.create_bed(property_id=prop["id"], room_id=room["id"], room_number=room_number,
                                         bed_number=f"{room_number}-{chr(65 + i)}", monthly_rent=rent))

    # A couple of residents already in, so the Payments/Residents screens aren't empty either.
    sample = [("Aditi Sharma", "9876500001"), ("Rohan Verma", "9876500002")]
    for i, (name, phone) in enumerate(sample):
        bed = beds[i]
        repo.set_bed_status(bed["id"], "OCCUPIED")
        resident = repo.onboard_resident(
            company_id=company["id"], property_id=prop["id"], property_name=prop["name"],
            full_name=name, phone=phone, email=None,
            extra={"monthly_rent": bed["monthly_rent"], "room_id": bed["room_id"], "bed_id": bed["id"]},
        )
        repo.create_payment(company_id=company["id"], property_id=prop["id"], resident_id=resident["id"],
                             resident_name=name, room_number=bed["room_number"], amount=bed["monthly_rent"],
                             method="UPI", status="PENDING_VERIFICATION")

    repo.set_kitchen_settings(prop["id"], True)
    repo.seed_recent_scans(prop["id"], [
        {"name": "Aditi Sharma", "room": "101", "meal": "DINNER", "served_at": "2026-11-30T19:42:00+05:30"},
        {"name": "Rohan Verma", "room": "101", "meal": "DINNER", "served_at": "2026-11-30T19:38:00+05:30"},
    ])

    print(f"Created company '{company['name']}', property '{prop['name']}', owner login {OWNER_EMAIL} / {OWNER_PASSWORD}")
    print(f"Owner id: {owner['id']}  Property id: {prop['id']}")
    print("Resident logins (identifier / password is each resident's own phone number):")
    for name, phone in sample:
        print(f"  {name}: {phone} / {phone}")


if __name__ == "__main__":
    main()
