"""Creates the PG company and its first owner login on a freshly migrated database, and emails the owner a
link to create their own password.

Run once per deployment (e.g. in the Render shell) after `alembic upgrade head`:

    python scripts/create_owner.py --company "Smart Group Living" --email owner@example.com \
        --phone 98XXXXXXXX --name "Owner Name" [--beds 250]

There is no password to type, print or pass on: the login has none that anyone knows until the owner opens the
link. The mail settings (EMAIL_PROVIDER...) and STAFF_APP_URL must be set. Safe to re-run: if this email
already belongs to an owner, manager or staff login, only a new link is sent.
"""
import argparse
import os
import re
import secrets
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import sqlalchemy as sa  # noqa: E402

import app.models  # noqa: E402,F401  (registers every model)
from app.core.security import get_password_hash  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.property import Company  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import password_links, staff_password_service  # noqa: E402
from app.services.otp_service import normalize_phone  # noqa: E402
from app.services.role_service import ensure_system_roles_exist  # noqa: E402


def email_link(db, user: User) -> None:
    try:
        staff_password_service.send(db, user, first_time=True)
    except Exception as exc:
        raise SystemExit(f"The login {user.email} is ready, but the email could not be sent: {getattr(exc, 'message', exc)}\n"
                         "Fix the mail settings, then run this again or use 'Forgot password?' on the staff sign-in page.")
    print(f"Emailed a 'create your password' link to {user.email}.")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--company", required=True)
    ap.add_argument("--email", required=True)
    ap.add_argument("--phone", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--beds", type=int, default=250, help="Bed capacity on the plan")
    a = ap.parse_args(argv)

    email = a.email.strip().lower()
    if not re.fullmatch(r"[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+", email):
        raise SystemExit("--email must be the owner's email address.")
    phone = normalize_phone(a.phone)
    if problem := password_links.setup_problem():
        raise SystemExit(f"Nothing was created: {problem}.")

    with SessionLocal() as db:
        existing = db.scalar(sa.select(User).where(sa.func.lower(User.email) == email))
        if existing and staff_password_service.is_staff(existing):
            email_link(db, existing)
            return
        if existing or db.scalar(sa.select(User.id).where(User.phone == phone)):
            raise SystemExit("A user with this email or phone already exists. Nothing was changed.")
        roles = ensure_system_roles_exist(db)
        code = re.sub(r"[^A-Z0-9]", "", a.company.upper())[:20] or "PG"
        if db.scalar(sa.select(Company.id).where(Company.code == code)):
            code = f"{code[:14]}{os.urandom(3).hex().upper()}"
        company = Company(name=a.company.strip(), code=code, email=email, phone=phone, is_active=True, bed_limit=a.beds)
        db.add(company)
        db.flush()
        owner = User(company_id=company.id, role_id=roles["SUPER_ADMIN"].id, email=email, phone=phone, full_name=a.name.strip(),
                     password_hash=get_password_hash(secrets.token_urlsafe(32)), is_active=True, is_verified=True,
                     approval_status="APPROVED")
        db.add(owner)
        db.commit()
        print(f"Created company '{company.name}' and owner login {email}.")
        email_link(db, owner)


if __name__ == "__main__":
    main()
