"""First set-up of an empty DATA_BACKEND=firestore database. Two ways:

For a real PG (nobody learns the owner's password):

    GOOGLE_CLOUD_PROJECT=originpg OWNER_INVITE_EMAIL=owner@example.com ... python scripts/bootstrap_firestore.py

makes the company and the owner login, and emails the owner a link to create their password. It needs the same
mail settings and STAFF_APP_URL as the API. It is exactly what the API does by itself at startup when
OWNER_INVITE_EMAIL is set, so where there is no shell (Render) setting the variable is enough. On a database
that already has an owner it moves that login to the address and emails the link, once per address.

For a demonstration database with sample rooms and residents:

    GOOGLE_CLOUD_PROJECT=demo BOOTSTRAP_OWNER_PASSWORD=... python scripts/bootstrap_firestore.py

BOOTSTRAP_OWNER_PASSWORD (12+ characters) is the sample owner's password; BOOTSTRAP_OWNER_EMAIL is optional.

Safe to re-run: a database that already has an owner or manager login keeps it. To get back into an existing
account use "Forgot password?" on the staff sign-in page, or scripts/reset_firestore_password.py.
"""
import os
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


def _owner_password() -> str:
    given = os.environ.get("BOOTSTRAP_OWNER_PASSWORD", "")
    if not given:
        raise SystemExit("Set OWNER_INVITE_EMAIL to the owner's email address: they get a link to create their own password. "
                         "(BOOTSTRAP_OWNER_PASSWORD is only for a demonstration database.) Nothing was changed.")
    if len(given) < 12 or len(set(given)) < 5:
        raise SystemExit("BOOTSTRAP_OWNER_PASSWORD must be at least 12 characters and not repetitive.")
    return given


def _invite() -> None:
    from app.core.logging import setup_logging
    from app.firestore_db import owner_invite

    setup_logging()
    try:
        done = owner_invite.run_once()
    except Exception as exc:
        raise SystemExit(f"The owner was not invited: {getattr(exc, 'message', exc)}")
    print("The owner has been emailed a link to create their password." if done
          else "Another server is sending the owner's link right now. Nothing more to do.")


def main() -> None:
    if os.environ.get("OWNER_INVITE_EMAIL", "").strip():
        _invite()
        return
    email = (os.environ.get("BOOTSTRAP_OWNER_EMAIL") or DEFAULT_OWNER_EMAIL).strip().lower()
    existing = _existing_owner(email)
    if existing:
        print("An owner login already exists. Nothing was changed.")
        if repo.has_published_password(existing):
            print("WARNING: it still has the old published password, which the API now refuses. "
                  "Set a new one with scripts/reset_firestore_password.py.")
        return

    password = _owner_password()
    company = repo.create_company(name="Smart Group Living", code="ORIGIN", email=email, phone="")
    prop = repo.create_property(company_id=company["id"], name="Smart Group Living PG", code="ORIGIN-1", city="Bengaluru")
    owner = repo.create_user(company_id=company["id"], role_name="SUPER_ADMIN", full_name="Admin",
                              email=email, password=password, property_ids=[prop["id"]])
    print(f"Created company '{company['name']}' and owner login {email}")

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
