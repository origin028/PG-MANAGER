"""Development only: sample company, roles and owner login (admin@originpg.com) on a local database.

Nothing here knows a password. Set INITIAL_ADMIN_PASSWORD to choose one for the sample login, or leave it out
and open the "create your password" link this prints (no real email is sent to the sample address).
Real deployments use scripts/create_owner.py, which emails the link to the owner.
"""
import secrets
import sys
import os

# Add backend directory to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from unittest.mock import patch

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.logging import logger, setup_logging
from app.core.password_policy import ensure_staff_password
from app.core.security import get_password_hash
from app.db.base import Base
from app.db.session import engine, SessionLocal
from app.models.property import Company, Property
from app.models.role import Role
from app.models.user import User
from app.services import staff_password_service
from app.services.email_service import EmailService


def create_password_url(db: Session, user: User) -> str:
    """The link that would be emailed, kept off the mail service: the sample address is not a real inbox."""
    caught = {}
    with patch.object(EmailService, "send_password_link", lambda self, **mail: caught.update(mail)):
        staff_password_service.send(db, user, first_time=True)
    return caught["url"]


def create_initial_admin(db: Session) -> None:
    """Seeds the initial operating company, system roles, and super administrator."""
    setup_logging()
    logger.info("Initializing metadata tables in PostgreSQL...")
    Base.metadata.create_all(bind=engine)

    # 1. Seed or retrieve Company
    company = db.scalar(sa.select(Company).where(Company.code == "ORIGIN"))
    if not company:
        company = Company(
            name="Origin PG Hospitality",
            code="ORIGIN",
            email="admin@originpg.com",
            phone="+919876500000",
            address="100 Feet Road, Koramangala 4th Block, Bangalore 560034",
            tax_id="29ABCDE1234F1Z5",
            is_active=True,
        )
        db.add(company)
        db.flush()
        logger.info(f"Created company: {company.name}")
    else:
        logger.info(f"Existing company found: {company.name}")

    # 2. Seed System Roles
    roles = [
        ("SUPER_ADMIN", "Super Administrator / Owner", ["*"]),
        ("PROPERTY_MANAGER", "Property Manager", ["properties:read", "rooms:manage", "residents:manage", "invoices:manage", "complaints:manage"]),
        ("STAFF", "Staff / Warden", ["properties:read", "rooms:read", "beds:status_update", "residents:read", "complaints:read"]),
        ("RESIDENT", "Resident", ["profile:self", "bed:self", "invoices:self", "payments:self", "complaints:self", "notices:read"]),
    ]

    role_map = {}
    for r_name, r_display, r_perms in roles:
        role = db.scalar(sa.select(Role).where(Role.name == r_name))
        if not role:
            role = Role(
                name=r_name,
                display_name=r_display,
                is_system_role=True,
                permissions=r_perms,
            )
            db.add(role)
            db.flush()
            logger.info(f"Created system role: {r_name}")
        role_map[r_name] = role

    # 3. Seed Initial Super Administrator User
    admin_phone = "9876543210"
    admin_email = "admin@originpg.com"
    password = os.environ.get("INITIAL_ADMIN_PASSWORD", "")
    if password:
        ensure_staff_password(password, (admin_email, admin_phone))
    existing_admin = db.scalar(sa.select(User).where(User.phone == admin_phone))
    if not existing_admin:
        admin_user = User(
            company_id=company.id,
            role_id=role_map["SUPER_ADMIN"].id,
            full_name="Rajesh Kumar (Owner)",
            email=admin_email,
            phone=admin_phone,
            password_hash=get_password_hash(password or secrets.token_urlsafe(32)),
            is_active=True,
            is_verified=True,
        )
        db.add(admin_user)
        db.commit()
        logger.info(f"Successfully created Super Administrator: {admin_user.email} / {admin_user.phone}")
        if not password:
            print(f"Create the password here: {create_password_url(db, admin_user)}")
    else:
        logger.info(f"Super Administrator already exists: {existing_admin.email}")


if __name__ == "__main__":
    from app.core.config import settings as _settings
    if _settings.is_production:
        # Creates a sample login and prints its link: development only.
        raise SystemExit("Refusing to run in production. Use scripts/create_owner.py instead.")
    db = SessionLocal()
    try:
        create_initial_admin(db)
    finally:
        db.close()
