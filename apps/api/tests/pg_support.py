"""A whole PG on the real Postgres test database: row locks, column sizes and races behave as they do live.

`world` gives an owner, a home with rooms and beds, and helpers to call the API as anyone."""
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from types import SimpleNamespace

import sqlalchemy as sa
from fastapi.testclient import TestClient

from app.core.security import create_access_token
from app.db.session import SessionLocal
from app.main import app
from app.models.invoice import Invoice
from app.models.property import Company
from app.models.resident import Resident
from app.models.user import User
from app.services.role_service import ensure_system_roles_exist

API = "/api/v1"


def new_phone() -> str:
    return f"9{uuid.uuid4().int % 10**9:09d}"


def headers(user_id) -> dict:
    return {"Authorization": f"Bearer {create_access_token(str(user_id))}"}


class World(SimpleNamespace):
    def call(self, method, path, as_=None, **kw):
        return self.client.request(method, f"{API}{path}", headers=headers(as_ or self.owner), **kw)

    def ok(self, method, path, as_=None, **kw):
        r = self.call(method, path, as_, **kw)
        assert r.status_code < 300, f"{method} {path}: {r.status_code} {r.text[:400]}"
        return r.json().get("data")

    def room(self, beds=2, rent=8000, home=None, **extra):
        body = {"property_id": home or self.home, "room_number": uuid.uuid4().hex[:6], "room_type": "DOUBLE_SHARING",
                "base_monthly_rent": rent, "auto_create_beds": True, "bed_count": beds, **extra}
        return self.ok("POST", "/rooms", json=body)

    def beds(self, room):
        return self.ok("GET", f"/beds/rooms/{room['id']}/beds")

    def resident(self, rent=8000, deposit=0, bed=None, **extra):
        body = {"full_name": "Test Resident", "phone": new_phone(), "property_id": self.home, "monthly_rent": rent,
                "security_deposit": deposit, "check_in_date": "2026-01-01", "bed_id": bed, **extra}
        return self.ok("POST", "/residents/onboard", json=body)

    def bill(self, resident, amount=8000, month="2026-11", kind="RENT", due="2026-11-05"):
        return self.ok("POST", "/invoices", json={
            "property_id": resident["property_id"], "resident_id": resident["id"], "billing_month": month,
            "invoice_type": kind, "amount": amount, "due_date": due})

    def together(self, *calls):
        """Runs the calls at the same moment, each on its own connection."""
        with ThreadPoolExecutor(len(calls)) as pool:
            return [f.result() for f in [pool.submit(c) for c in calls]]


def make_world(client) -> World:
    with SessionLocal() as db:
        ensure_system_roles_exist(db)
        from app.models.role import Role

        tag = uuid.uuid4().hex[:8]
        company = Company(name=f"Co {tag}", code=tag, email=f"{tag}@example.com", phone="9000000000")
        db.add(company)
        db.flush()
        role = db.scalar(sa.select(Role).where(Role.name == "SUPER_ADMIN"))
        owner = User(company_id=company.id, role_id=role.id, full_name="Owner", email=f"owner-{tag}@example.com",
                     phone=new_phone(), password_hash="x", is_active=True, is_verified=True, approval_status="APPROVED")
        db.add(owner)
        db.commit()
        w = World(client=client, owner=owner.id, company=company.id, db=SessionLocal)
    w.home = w.ok("POST", "/properties", json={"name": f"Home {tag}"})["id"]
    return w


def pg_client():
    return TestClient(app, raise_server_exceptions=False)


__all__ = ["API", "Invoice", "Resident", "World", "date", "headers", "make_world", "new_phone", "pg_client"]
