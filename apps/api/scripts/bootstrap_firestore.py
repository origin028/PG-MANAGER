"""One-time seed for DATA_BACKEND=firestore: a company, the owner login, one property, a few rooms/beds
and sample residents so the owner's screens aren't empty on first login.

    GOOGLE_CLOUD_PROJECT=originpg BOOTSTRAP_OWNER_PASSWORD=... python scripts/bootstrap_firestore.py

BOOTSTRAP_OWNER_PASSWORD (12+ characters) is the owner's first password. Leave it out and a strong one is
generated and printed, once. BOOTSTRAP_OWNER_EMAIL is optional.

Safe to re-run: if the database already has any owner or manager login it changes nothing at all. To get
back into an existing account use scripts/reset_firestore_password.py.
"""
import os
import secrets
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.firestore_db import repo  # noqa: E402

DEFAULT_OWNER_EMAIL = "admin@originliving.app"


def _existing_owner(email: str):
    """Any staff login at all, or any account already using this email: then this is not a fresh database."""
    for role in ("SUPER_ADMIN", "PROPERTY_MANAGER"):
        for snap in repo.db().collection("users").where("role_name", "==", role).limit(1).stream():
            return {**snap.to_dict(), "id": snap.id}
    return repo.get_user_by_email(email)


def _owner_password() -> tuple[str, bool]:
    given = os.environ.get("BOOTSTRAP_OWNER_PASSWORD", "")
    if not given:
        return secrets.token_urlsafe(18), True
    if len(given) < 12 or len(set(given)) < 5:
        raise SystemExit("BOOTSTRAP_OWNER_PASSWORD must be at least 12 characters and not repetitive.")
    return given, False


def main() -> None:
    email = (os.environ.get("BOOTSTRAP_OWNER_EMAIL") or DEFAULT_OWNER_EMAIL).strip().lower()
    existing = _existing_owner(email)
    if existing:
        print("An owner login already exists. Nothing was changed.")
        if repo.has_published_password(existing):
            print("WARNING: it still has the old published password, which the API now refuses. "
                  "Set a new one with scripts/reset_firestore_password.py.")
        return

    password, generated = _owner_password()
    company = repo.create_company(name="Smart Group Living", code="ORIGIN", email=email, phone="")
    prop = repo.create_property(company_id=company["id"], name="Smart Group Living PG", code="ORIGIN-1", city="Bengaluru")
    owner = repo.create_user(company_id=company["id"], role_name="SUPER_ADMIN", full_name="Admin",
                              email=email, password=password, property_ids=[prop["id"]])
    # Straight away, so a failure in the sample data below can't lose the only copy.
    print(f"Created company '{company['name']}' and owner login {email}")
    if generated:
        print(f"Owner password (shown only this once, change it after signing in): {password}")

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

    print(f"Owner id: {owner['id']}  Property id: {prop['id']}")
    print("Sample residents have no usable password; set one from the owner app if you want to sign in as them.")


if __name__ == "__main__":
    main()
