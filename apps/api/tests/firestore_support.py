"""Shared setup for tests of the Firestore backend. They need the Firestore emulator:

    FIRESTORE_EMULATOR_HOST=127.0.0.1:8451 GOOGLE_CLOUD_PROJECT=demo-test pytest tests/test_firestore_*.py

Without FIRESTORE_EMULATOR_HOST they are skipped, so they can never reach a real project.
"""
import importlib.util
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace

import pytest

needs_emulator = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")


@lru_cache(maxsize=1)
def build_client():
    """The API exactly as router.py mounts it for DATA_BACKEND=firestore, next to the Postgres app under test."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import app.main as main_module
    from app.core.config import settings

    os.environ.setdefault("GOOGLE_CLOUD_PROJECT", "demo-test")
    before = settings.DATA_BACKEND
    settings.DATA_BACKEND = "firestore"
    try:
        spec = importlib.util.spec_from_file_location("firestore_router_under_test", Path(main_module.__file__).parent / "api/v1/router.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        settings.DATA_BACKEND = before
    app = FastAPI(exception_handlers=dict(main_module.app.exception_handlers))
    app.include_router(module.v1_router, prefix="/api/v1")
    return TestClient(app, raise_server_exceptions=False)


class World:
    """One throwaway company with a home, an owner and residents."""

    def __init__(self, client, bed_limit=250):
        from app.firestore_db import repo

        self.client, self.repo = client, repo
        tag = uuid.uuid4().hex[:8]
        self.company = repo.create_company(name=f"Co {tag}", code=tag, email=f"{tag}@example.com", phone="9", bed_limit=bed_limit)
        self.cid = self.company["id"]
        self.prop = repo.create_property(company_id=self.cid, name=f"Home {tag}", code=tag)
        self.pid = self.prop["id"]
        self.owner = self.login("SUPER_ADMIN")

    def login(self, role, property_ids=None, user_id=None):
        from app.core.security import create_access_token
        from app.firestore_db.client import db

        uid = user_id or str(uuid.uuid4())
        db().collection("users").document(uid).set({
            "company_id": self.cid, "role_name": role, "full_name": role.title(), "is_active": True, "property_ids": property_ids or []})
        return {"Authorization": f"Bearer {create_access_token(subject=uid, claims={'role': role})}"}

    def resident(self, **fields):
        from app.firestore_db import summaries
        from app.firestore_db.client import db

        rid, uid = str(uuid.uuid4()), str(uuid.uuid4())
        doc = {"company_id": self.cid, "property_id": self.pid, "property_name": self.prop["name"], "user_id": uid,
               "full_name": "Asha Rao", "phone": "9876543210", "monthly_rent": 5000.0, "status": "ACTIVE", "rent_due_day": 5,
               "room_number": "101", "portal_enabled": True, "kyc_status": "PENDING", "created_at": self.repo.now_iso(), **fields}
        batch = db().batch()  # as the app adds a resident: with its line in the home's summaries
        batch.set(db().collection("residents").document(rid), doc)
        summaries.write(batch, summaries.resident_ops(None, {**doc, "id": rid}))
        batch.commit()
        headers = self.login("RESIDENT", [doc["property_id"]], uid)
        return SimpleNamespace(id=rid, headers=headers, doc={**doc, "id": rid})

    def call(self, method, path, headers=None, **kw):
        return self.client.request(method, f"/api/v1{path}", headers=headers or self.owner, **kw)


def at_once(n, fn):
    """Runs fn(i) in n threads released together."""
    gate = Barrier(n)

    def go(i):
        gate.wait()
        return fn(i)

    with ThreadPoolExecutor(n) as pool:
        return list(pool.map(go, range(n)))
