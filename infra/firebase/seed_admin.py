"""One-time bootstrap: creates the single owner/admin login for a fresh Firestore deployment,
with no email involved. Run once, right after deploy_firestore.sh, with the same
GOOGLE_CLOUD_PROJECT / GOOGLE_APPLICATION_CREDENTIALS env the deployed service uses:

    SEED_ADMIN_PASSWORD='...' python3 infra/firebase/seed_admin.py

The password is deliberately never hardcoded or committed here — only passed at run time via
env var, so it never ends up in git history. SEED_ADMIN_USERNAME/SEED_ADMIN_BUSINESS_NAME are
optional overrides.

Creates exactly one Company and one owner User — no properties, rooms, or residents. The owner
adds all of that themselves from the app after logging in.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "apps", "api"))

from app.firestore_db import repo  # noqa: E402

ADMIN_USERNAME = os.environ.get("SEED_ADMIN_USERNAME", "origin")
ADMIN_PASSWORD = os.environ.get("SEED_ADMIN_PASSWORD")
BUSINESS_NAME = os.environ.get("SEED_ADMIN_BUSINESS_NAME", "Origin Living")


def main() -> None:
    if not ADMIN_PASSWORD:
        raise SystemExit("Set SEED_ADMIN_PASSWORD before running this script.")
    if len(ADMIN_PASSWORD) < 12 or ADMIN_USERNAME.lower() in ADMIN_PASSWORD.lower():
        raise SystemExit("SEED_ADMIN_PASSWORD must be at least 12 characters and not contain the username.")

    existing = repo.db().collection("login_index").document(ADMIN_USERNAME).get()
    if existing.exists:
        print(f"'{ADMIN_USERNAME}' already exists — not creating a duplicate. Nothing done.")
        return

    company = repo.create_company(name=BUSINESS_NAME, code="ORIGIN", email="", phone="")
    user = repo.create_user(
        company_id=company["id"], role_name="PROPERTY_MANAGER", full_name="Origin Admin",
        username=ADMIN_USERNAME, password=ADMIN_PASSWORD, is_active=True, is_verified=True,
    )
    print(f"Created company '{company['name']}' ({company['id']}) and admin user {user['id']}.")
    print(f"Log in with username: {ADMIN_USERNAME}")


if __name__ == "__main__":
    main()
