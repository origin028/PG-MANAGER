"""Pre-launch security and money tests for DATA_BACKEND=firestore (the backend that is actually live).

Runs the REAL FastAPI app against an in-memory stand-in for Firestore. It never connects to your live
project, sends no email, and needs no keys. Every test states the behaviour you WANT, so a
failing test is an open problem. After fixing something, re-run and watch it go green.

    cd apps/api
    .venv/bin/pytest launch_checks/test_firestore_security.py -v
"""
import copy
import os
import re
import uuid
from datetime import datetime, timezone

os.environ.update(ENVIRONMENT="test", DEBUG="false", DATA_BACKEND="firestore", EMAIL_PROVIDER="MOCK",
                  RATE_LIMIT_ENABLED="true", PUSH_PROVIDER="MOCK", ADMIN_REGISTRATION_SUPER_KEY="test-only-key",
                  DATABASE_URL="postgresql+psycopg://unused:unused@127.0.0.1:1/unused",
                  SECRET_KEY="unit-test-secret-key-that-is-long-enough-000", UPI_MERCHANT_VPA="test@upi",
                  FIRESTORE_EMULATOR_HOST="127.0.0.1:9", GOOGLE_CLOUD_PROJECT="demo-launch-checks")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


# ------------------------------------------------------------------ in-memory Firestore
# Supports what the backend uses: transactions (run one at a time, so they behave like Firestore's
# serialisable ones), ==/</<=/>/>=/!=/in filters, order_by, cursors, limit, offset, select, count/sum,
# batches, get_all, create, DELETE_FIELD and Increment. Reads are counted the way Firestore bills them:
# one per document returned (at least one per query), one per 1,000 index entries for an aggregation.
import threading  # noqa: E402

from google.api_core.exceptions import AlreadyExists, NotFound  # noqa: E402
from google.cloud.firestore_v1.transforms import DELETE_FIELD, Increment  # noqa: E402

_ID = "__name__"


def _apply(old, new):
    out = copy.deepcopy(old or {})
    for k, v in new.items():
        if v is DELETE_FIELD:
            out.pop(k, None)
        elif isinstance(v, Increment):
            out[k] = (out.get(k) or 0) + v.value
        else:
            out[k] = copy.deepcopy(v)
    return out


class Snap:
    def __init__(self, ref, data, fields=None):
        self.reference, self.id = ref, ref.id
        self._d = data if data is None or fields is None else {k: data[k] for k in fields if k in data}

    exists = property(lambda s: s._d is not None)

    def to_dict(self):
        return copy.deepcopy(self._d)

    def get(self, k):
        return copy.deepcopy((self._d or {}).get(k))


class Ref:
    def __init__(self, fs, col, id):
        assert id and "/" not in id, f"invalid Firestore document id: {id!r}"
        self.fs, self.col, self.id = fs, col, id

    def _now(self):  # reading never creates the collection, as in Firestore
        return self.fs.data.get(self.col, {}).get(self.id)

    def get(self, transaction=None, field_paths=None, **_):
        self.fs.reads += 1
        return Snap(self, copy.deepcopy(self._now()), field_paths)

    def set(self, d, merge=False, **_):
        self.fs.writes += 1
        self.fs.data.setdefault(self.col, {})[self.id] = _apply(self._now() if merge else None, d)

    def update(self, d, **_):
        if self._now() is None:
            raise NotFound(f"no document {self.col}/{self.id}")
        self.fs.writes += 1
        self.fs.data[self.col][self.id] = _apply(self._now(), d)

    def create(self, d, **_):
        if self._now() is not None:
            raise AlreadyExists(f"{self.col}/{self.id} exists")
        self.set(d)

    def delete(self, **_):
        self.fs.writes += 1
        self.fs.data.get(self.col, {}).pop(self.id, None)


def _key(v):  # Firestore orders null first, then numbers, then text
    return (0, 0) if v is None else (1, v) if isinstance(v, (int, float)) and not isinstance(v, bool) else (2, str(v))


_OPS = {"==": lambda a, b: a == b, "!=": lambda a, b: a != b and a is not None, "<": lambda a, b: a is not None and a < b,
        "<=": lambda a, b: a is not None and a <= b, ">": lambda a, b: a is not None and a > b,
        ">=": lambda a, b: a is not None and a >= b, "in": lambda a, b: a in b, "not-in": lambda a, b: a not in b,
        "array_contains": lambda a, b: b in (a or [])}


class Agg:
    def __init__(self, q, kind, field=None):
        self.q, self.kind, self.field = q, kind, field

    def get(self, transaction=None, **_):
        rows = self.q._match()
        self.q.fs.reads += max(1, -(-len(rows) // 1000))
        v = len(rows) if self.kind == "count" else sum((d.get(self.field) or 0) for _, d in rows)
        return [[type("V", (), {"value": v, "alias": self.kind})()]]


class Query:
    def __init__(self, fs, col, filters=(), n=None, order=(), cursor=None, skip=0, fields=None):
        self.fs, self.col, self.f, self.n, self.o, self.c, self.skip, self.fields = fs, col, tuple(filters), n, tuple(order), cursor, skip, fields
        self._parent = Col(fs, col) if type(self) is Query else self

    def _with(self, **kw):
        a = dict(filters=self.f, n=self.n, order=self.o, cursor=self.c, skip=self.skip, fields=self.fields)
        a.update(kw)
        return Query(self.fs, self.col, **a)

    def where(self, field=None, op=None, value=None, filter=None):
        if filter is not None:
            field, op, value = filter.field_path, filter.op_string, filter.value
        assert op in _OPS, op
        return self._with(filters=self.f + ((field, op, value),))

    def order_by(self, field, direction="ASCENDING"):
        return self._with(order=self.o + ((field, str(direction).upper().startswith("DESC")),))

    def limit(self, n):
        return self._with(n=n)

    def offset(self, n):
        return self._with(skip=n)

    def select(self, fields):
        return self._with(fields=list(fields))

    def start_after(self, x):
        return self._with(cursor=(x, False))

    def start_at(self, x):
        return self._with(cursor=(x, True))

    def count(self, alias=None):
        return Agg(self, "count")

    def sum(self, field, alias=None):
        return Agg(self, "sum", field)

    def _order(self):
        order = list(self.o)
        for field, op, _ in self.f:  # an inequality sorts by its field first, as Firestore requires
            if op not in ("==", "in", "array_contains") and field not in [o[0] for o in order]:
                order.insert(0, (field, False))
        if _ID not in [o[0] for o in order]:
            order.append((_ID, order[-1][1] if order else False))
        return order

    def _match(self):
        rows = [(i, d) for i, d in self.fs.data.get(self.col, {}).items()
                if all(_OPS[op](d.get(k) if k != _ID else i, v.id if isinstance(v, Ref) else v) for k, op, v in self.f)]
        order = self._order()
        rows = [r for r in rows if all(k == _ID or k in r[1] for k, _ in order)]  # missing order field: left out

        def val(i, d, k):
            return i if k == _ID else d.get(k)

        for k, desc in reversed(order):
            rows.sort(key=lambda r: _key(val(*r, k)), reverse=desc)
        if self.c is not None:
            x, inclusive = self.c
            if isinstance(x, Snap):
                cur = [_key(val(x.id, x._d or {}, k)) for k, _ in order]
            else:
                cur = [_key((x[k].id if isinstance(x[k], Ref) else x[k]) if k in x else None) for k, _ in order if k in x]
            n = len(cur)

            def after(r):
                mine = [_key(val(*r, k)) for k, _ in order[:n]]
                for m, c, (_, desc) in zip(mine, cur, order):
                    if m != c:
                        return (m < c) if desc else (m > c)
                return inclusive
            rows = [r for r in rows if after(r)]
        rows = rows[self.skip:]
        return rows[: self.n] if self.n is not None else rows

    def stream(self, transaction=None, **_):
        rows = self._match()
        self.fs.reads += max(1, len(rows))
        return iter([Snap(Ref(self.fs, self.col, i), copy.deepcopy(d), self.fields) for i, d in rows])

    def get(self, transaction=None, **_):
        return list(self.stream())


class Col(Query):
    def document(self, id=None):
        return Ref(self.fs, self.col, id or uuid.uuid4().hex)


class Writes:
    """A batch, or a transaction's writes: kept until commit, then applied together."""

    def __init__(self, fs):
        self.fs, self.ops = fs, []

    def set(self, ref, d, merge=False, **_):
        self.ops.append(lambda: ref.set(d, merge=merge))

    def update(self, ref, d, **_):
        self.ops.append(lambda: ref.update(d))

    def create(self, ref, d, **_):
        self.ops.append(lambda: ref.create(d))

    def delete(self, ref, **_):
        self.ops.append(lambda: ref.delete())

    def commit(self):
        saved = copy.deepcopy(self.fs.data)
        try:
            for op in self.ops:
                op()
        except Exception:
            self.fs.data = saved
            raise
        self.ops = []


class FakeFirestore:
    def __init__(self):
        self.data, self.reads, self.writes, self.lock = {}, 0, 0, threading.RLock()

    def collection(self, name):
        return Col(self, name)

    def batch(self):
        return Writes(self)

    def get_all(self, refs, transaction=None, **_):
        # Real Firestore returns these in any order, not the order asked: reversed here so code can't rely on it.
        return [r.get() for r in refs][::-1]

    def run_transaction(self, body):
        with self.lock:  # one at a time: the strictest possible Firestore transaction
            txn = Writes(self)
            out = body(txn)
            txn.commit()
            return out


# ------------------------------------------------------------------ fixtures
@pytest.fixture
def fs(monkeypatch):
    import sys

    import bcrypt
    from google.cloud import firestore as real_firestore

    import app.main  # noqa: F401 -- load every module first, so all of them get the fake
    from app.core import rate_limit
    from app.firestore_db import client, fsutil

    fake = FakeFirestore()

    def refuse(*_a, **_k):
        raise RuntimeError("a launch check tried to reach a real Firestore")

    monkeypatch.setattr(real_firestore, "Client", refuse)  # nothing may reach a real project, whatever is cached
    real_db, real_txn = client.db, fsutil.run_transaction
    for mod in [m for name, m in list(sys.modules.items()) if name.startswith("app.") and m is not None]:
        if getattr(mod, "db", None) is real_db:
            monkeypatch.setattr(mod, "db", lambda: fake)
        if getattr(mod, "run_transaction", None) is real_txn:
            monkeypatch.setattr(mod, "run_transaction", fake.run_transaction)
    real = bcrypt.gensalt
    monkeypatch.setattr(bcrypt, "gensalt", lambda rounds=12, prefix=b"2b": real(4))  # fast tests
    rate_limit.reset_rate_limits()
    yield fake
    from app.firestore_db import push

    push.drain()  # owner pushes still queued must finish on this fake, not on a real Firestore once it is gone


@pytest.fixture
def http(fs):
    from app.main import app
    return TestClient(app, raise_server_exceptions=False)


class World:
    """One PG business: owner, one PG, one room with beds."""

    def __init__(self, http, n):
        from app.firestore_db import repo

        self.http, self.repo = http, repo
        self.co = repo.create_company(name=f"Co{n}", code=f"C{n}", email=f"owner{n}@test.in", phone=f"900000000{n}")
        self.pg = repo.create_property(company_id=self.co["id"], name=f"PG{n}", code=f"P{n}")
        self.owner_email, self.owner_pw = f"owner{n}@test.in", "Correct-Horse-9"
        repo.create_user(company_id=self.co["id"], role_name="SUPER_ADMIN", full_name="Owner", password=self.owner_pw,
                         email=self.owner_email, phone=f"900000000{n}")
        self.room = repo.create_room(property_id=self.pg["id"], room_number="101", total_beds=4)
        self.beds = [repo.create_bed(property_id=self.pg["id"], room_id=self.room["id"], room_number="101",
                                     bed_number=b, monthly_rent=8000) for b in "ABCD"]
        self.owner = self.login(self.owner_email, self.owner_pw)

    def login(self, ident, pw):
        r = self.http.post("/api/v1/auth/login", json={"identifier": ident, "password": pw})
        assert r.status_code == 200, r.text
        self.tokens = r.json()["data"]
        return {"Authorization": f"Bearer {self.tokens['access_token']}"}

    def resident(self, phone="9876500001", bed=0, rent=8000, **kw):
        """An active resident with a password only they know."""
        r = self.repo.onboard_resident(
            company_id=self.co["id"], property_id=self.pg["id"], property_name=self.pg["name"], full_name=kw.get("name", "Asha"),
            phone=phone, email=kw.get("email"),
            extra={"monthly_rent": rent, "room_id": self.room["id"], "bed_id": self.beds[bed]["id"]})
        self.repo.link_resident_login(r["id"], "Private-Pass-7")
        return r, self.login(phone, "Private-Pass-7")


@pytest.fixture
def a(http):
    return World(http, 1)


@pytest.fixture
def b(http):
    return World(http, 2)


MONTH = datetime.now(timezone.utc).strftime("%Y-%m")
V = "/api/v1"


# ------------------------------------------------------------------ accounts
def test_new_resident_cannot_be_opened_with_just_their_phone_number(http, a):
    a.repo.onboard_resident(company_id=a.co["id"], property_id=a.pg["id"], property_name="PG", full_name="Asha",
                            phone="9876500001", email=None, extra={})
    r = http.post(V + "/auth/login", json={"identifier": "9876500001", "password": "9876500001"})
    assert r.status_code == 401, "anyone who knows a resident's mobile number can sign in as them"


def test_password_guessing_is_blocked(http, a):
    codes = [http.post(V + "/auth/login", json={"identifier": a.owner_email, "password": f"guess{i}"}).status_code
             for i in range(60)]
    assert 429 in codes, "60 wrong owner passwords in a row and the server never slowed down"


def test_changing_password_ends_old_sessions(http, a):
    old_refresh = a.tokens["refresh_token"]
    r = http.post(V + "/auth/change-password", headers=a.owner,
                  json={"current_password": a.owner_pw, "new_password": "Mango-River-Tulip-77"})  # "New-Password-77" is refused as too easy
    assert r.status_code == 200
    assert http.post(V + "/auth/refresh", json={"refresh_token": old_refresh}).status_code == 401


def test_logout_ends_the_session(http, a):
    http.post(V + "/auth/logout", headers=a.owner, json={"refresh_token": a.tokens["refresh_token"]})
    assert http.post(V + "/auth/refresh", json={"refresh_token": a.tokens["refresh_token"]}).status_code == 401


def test_pausing_access_really_blocks_the_resident(http, a):
    res, me = a.resident()
    http.post(f"{V}/residents/{res['id']}/access", headers=a.owner, json={"enabled": False})
    assert http.get(V + "/resident/dashboard", headers=me).status_code in (401, 403)


def test_checked_out_resident_loses_access(http, a):
    res, me = a.resident()
    r = http.post(f"{V}/residents/{res['id']}/checkout", headers=a.owner, json={"force_checkout": True})
    assert r.status_code == 200
    assert http.get(V + "/resident/dashboard", headers=me).status_code in (401, 403)


def _join(http, a, phone, email, name="New Person"):
    from app.integrations.email import DevMockEmailProvider

    r = http.post(V + "/auth/resident/register/otp/request", files={"x": (None, "y")},
                  data={"primary_phone": phone, "email": email, "full_name": name, "property_id": a.pg["id"]})
    assert r.status_code == 200, r.text
    otp = DevMockEmailProvider.get_last_otp(email)
    r = http.post(V + "/auth/resident/register/otp/verify", json={"phone": phone, "otp": otp})
    return r


def test_signup_with_the_owners_phone_cannot_break_the_owners_login(http, a):
    r = _join(http, a, "9000000001", "stranger@evil.test")
    if r.status_code == 200:
        rid = r.json()["data"]["resident_id"]
        http.post(f"{V}/residents/{rid}/approve", headers=a.owner,
                  json={"room_id": a.room["id"], "bed_id": a.beds[0]["id"], "monthly_rent": 8000, "rent_due_day": 5})
    r = http.post(V + "/auth/login", json={"identifier": "9000000001", "password": a.owner_pw})
    assert r.status_code == 200, "owner is locked out of phone login after approving a sign-up that used their number"


def test_signup_form_cannot_flood_one_inbox(http, a):
    codes = [http.post(V + "/auth/resident/register/otp/request", files={"x": (None, "y")},
                       data={"primary_phone": f"98765{i:05d}", "email": "victim@test.in", "property_id": a.pg["id"]}).status_code
             for i in range(40)]
    assert 429 in codes, "40 emails sent to one address in seconds; this can burn the whole daily email allowance"


def test_name_cannot_inject_html_into_owner_email(http, a):
    from app.integrations.email import DevMockEmailProvider

    _join(http, a, "9876511111", "x@test.in", name='<a href="https://evil.test">Click to verify</a>')
    html = DevMockEmailProvider.get_last_email(a.owner_email)["body_html"]
    assert '<a href="https://evil.test">' not in html


def test_one_time_codes_are_not_stored_readable(http, a, fs):
    from app.integrations.email import DevMockEmailProvider

    a.resident(email="asha@test.in")
    http.post(V + "/auth/change-password/request-otp", json={"email": "asha@test.in"})
    otp = DevMockEmailProvider.get_last_otp("asha@test.in")
    assert otp not in str(fs.data["password_otps"])


# ------------------------------------------------------------------ privacy
@pytest.mark.parametrize("path", ["/reports/financial", "/reports/homes"])
def test_resident_cannot_see_business_finances(http, a, path):
    _, me = a.resident()
    assert http.get(V + path, headers=me).status_code == 403


def test_id_photos_are_encrypted(http, a, fs):
    import base64

    _, me = a.resident()
    photo = b"\xff\xd8\xffAADHAAR-PHOTO"
    r = http.post(V + "/resident/kyc", headers=me, files={"aadhaar_front_file": ("a.jpg", photo, "image/jpeg")})
    assert r.status_code == 200, r.text
    assert base64.b64encode(photo).decode() not in str(fs.data["kyc_documents"])


def test_kyc_upload_rejects_non_images(http, a):
    _, me = a.resident()
    r = http.post(V + "/resident/kyc", headers=me, files={"anything_i_like_file": ("a.html", b"<script>1</script>", "text/html")})
    assert r.status_code in (400, 415, 422)


# ------------------------------------------------------------------ one PG business vs another
def test_owner_cannot_change_another_companys_kitchen_login(http, a, b):
    s = http.post(V + "/kitchen/staff", headers=a.owner,
                  json={"full_name": "Cook", "username": "cook-a", "phone": "9876522222", "password": "secret12"}).json()["data"]
    r = http.patch(f"{V}/kitchen/staff/{s['id']}", headers=b.owner, json={"password": "stolen-pass"})
    assert r.status_code in (403, 404)


def test_owner_cannot_read_another_companys_kitchen_feed(http, a, b):
    a.repo.record_scan(a.pg["id"], "r", "Asha Private", "101", "LUNCH")
    r = http.get(f"{V}/kitchen/today?property_id={a.pg['id']}", headers=b.owner)
    assert r.status_code in (403, 404)


def test_owner_cannot_look_up_another_companys_resident_by_scan(http, a, b):
    res, _ = a.resident()
    r = http.post(f"{V}/kitchen/scan?property_id={b.pg['id']}", headers=b.owner, json={"token": res["id"]})
    assert "Asha" not in r.text


@pytest.mark.parametrize("path", ["/residents/{r}", "/residents/{r}/deposit", "/properties/{p}", "/rooms/{m}",
                                  "/residents?property_id={p}", "/payments?property_id={p}", "/invoices?property_id={p}",
                                  "/payments/history?property_id={p}", "/reports/finance?property_id={p}"])
def test_owner_cannot_read_another_companys_records(http, a, b, path):
    res, _ = a.resident()
    r = http.get(V + path.format(r=res["id"], p=a.pg["id"], m=a.room["id"]), headers=b.owner)
    assert r.status_code == 404


def test_resident_cannot_use_owner_actions(http, a):
    res, me = a.resident()
    other, _ = a.resident(phone="9876500002", bed=1, name="Ravi")
    assert http.get(f"{V}/residents/{other['id']}", headers=me).status_code == 403
    assert http.post(V + "/payments/manual", headers=me, json={"resident_id": res["id"], "amount": 8000}).status_code == 403


def test_api_refuses_requests_without_login(http, a):
    for path in ("/residents?property_id=x", "/payments/history", "/resident/dashboard", "/reports/homes", "/settings/company"):
        assert http.get(V + path).status_code == 401, path


# ------------------------------------------------------------------ beds
def _onboard(http, a, phone, bed):
    return http.post(V + "/residents/onboard", headers=a.owner, json={
        "full_name": "Test Person", "phone": phone, "property_id": a.pg["id"], "room_id": a.room["id"], "bed_id": bed,
        "monthly_rent": 8000, "security_deposit": 0, "email": f"p{phone}@test.in"})


def test_one_bed_cannot_go_to_two_people(http, a):
    r1 = _onboard(http, a, "9876533331", a.beds[0]["id"])
    assert r1.status_code == 201, r1.text
    assert _onboard(http, a, "9876533332", a.beds[0]["id"]).status_code in (400, 409)


def test_same_phone_cannot_be_added_twice(http, a):
    assert _onboard(http, a, "9876533331", a.beds[0]["id"]).status_code == 201
    assert _onboard(http, a, "9876533331", a.beds[1]["id"]).status_code in (400, 409)


# ------------------------------------------------------------------ money
def _bill(http, a, res, amount=500):
    r = http.post(V + "/invoices", headers=a.owner, json={
        "property_id": a.pg["id"], "resident_id": res["id"], "invoice_type": "ELECTRICITY", "amount": amount,
        "due_date": f"{MONTH}-28"})
    assert r.status_code == 201, r.text
    return r.json()["data"]


def _pay(http, me, bill_id):
    r = http.post(V + "/payments/upi/initiate", headers=me, json={"invoice_id": bill_id})
    assert r.status_code == 201, r.text
    return r.json()["data"]


def test_rent_link_asks_for_the_rent_even_after_paying_electricity(http, a):
    res, me = a.resident()
    _pay(http, me, _bill(http, a, res, 500)["id"])
    assert _pay(http, me, f"{res['id']}:{MONTH}")["amount"] == 8000, "rent link shows the electricity amount"


def test_part_payment_leaves_the_balance_payable(http, a):
    res, me = a.resident()
    r = http.post(V + "/payments/collect", headers=a.owner, json={
        "resident_id": res["id"], "invoice_id": f"{res['id']}:{MONTH}", "property_id": a.pg["id"], "collect_amount": 3000})
    assert r.status_code == 201, r.text
    p = _pay(http, me, f"{res['id']}:{MONTH}")
    assert (p["amount"], p["status"]) == (5000, "PENDING_VERIFICATION")


def test_last_months_unpaid_rent_is_still_owed(http, a, fs):
    res, me = a.resident()
    y, m = map(int, MONTH.split("-"))
    joined = f"{y - 1}-{m:02d}-01"  # lived here for a year, never paid
    fs.data["residents"][res["id"]]["check_in_date"] = joined
    due = http.get(V + "/resident/dashboard", headers=me).json()["data"]["rent_summary"]["outstanding_dues"]
    assert due > 8000, f"a year of unpaid rent shows as only Rs {due:.0f}"


def test_confirming_twice_does_not_rewrite_a_paid_payment(http, a):
    res, me = a.resident()
    p = _pay(http, me, f"{res['id']}:{MONTH}")
    url = f"{V}/payments/upi/{p['payment_id']}/admin-settle"
    assert http.post(url, headers=a.owner, json={"bank_reference": "UTR-000001"}).status_code == 200
    http.post(url, headers=a.owner, json={"bank_reference": "UTR-000002"})
    assert a.repo.get_payment(p["payment_id"])["bank_reference"] == "UTR-000001"


def test_same_bank_reference_cannot_settle_two_payments(http, a):
    r1, m1 = a.resident()
    r2, m2 = a.resident(phone="9876500002", bed=1)
    codes = [http.post(f"{V}/payments/upi/{_pay(http, m, r['id'] + ':' + MONTH)['payment_id']}/admin-settle", headers=a.owner,
                       json={"bank_reference": "UTR-SAME-0001"}).status_code for r, m in ((r1, m1), (r2, m2))]
    assert codes[1] in (400, 409)


def test_resident_cannot_mark_own_payment_paid(http, a):
    res, me = a.resident()
    p = _pay(http, me, f"{res['id']}:{MONTH}")
    r = http.post(V + "/payments/upi/response", headers=me, json={"payment_id": p["payment_id"], "status": "SUCCESS"})
    assert r.json()["data"]["status"] == "PENDING_VERIFICATION"


def test_deposit_entries_add_up(http, a):
    res, _ = a.resident()
    for amt in (5000, 3000):
        http.post(f"{V}/residents/{res['id']}/deposit", headers=a.owner, json={"amount": amt})
    held = http.get(f"{V}/residents/{res['id']}/deposit", headers=a.owner).json()["data"]["deposit_held"]
    assert held == 8000, f"two deposits of 5000 and 3000 show as {held:.0f}"


# ------------------------------------------------------------------ features that must work on launch day
class OnePmInIndia(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 22, 7, 30, tzinfo=timezone.utc).astimezone(tz)  # 1:00 pm in India


def _kitchen_on(http, a):
    """The kitchen module is off until the owner turns it on (as on the Postgres backend)."""
    assert http.put(V + "/kitchen/settings", headers=a.owner, json={"enabled": True}).status_code == 200


def _lunchtime(monkeypatch):
    from app.api.v1.firestore_endpoints import kitchen, resident_mobile

    for mod in (kitchen, resident_mobile):
        monkeypatch.setattr(mod, "datetime", OnePmInIndia)


def _meal_pass(http, me):
    """The signed, short-lived code the resident's app shows (not their permanent id)."""
    r = http.get(V + "/resident/meal-pass", headers=me)
    assert r.status_code == 200 and r.json()["data"].get("token"), r.text
    return r.json()["data"]["token"]


def test_kitchen_staff_can_sign_in(http, a):
    _kitchen_on(http, a)
    http.post(V + "/kitchen/staff", headers=a.owner,
              json={"full_name": "Cook", "username": "cook-a", "phone": "9876522222", "password": "secret12"})
    r = http.post(V + "/auth/login", json={"identifier": "cook-a", "password": "secret12"})
    assert r.status_code == 200, f"kitchen sign-in returned {r.status_code}"


def test_kitchen_scan_works_the_way_the_app_calls_it(http, a, monkeypatch):
    _kitchen_on(http, a)
    _lunchtime(monkeypatch)
    res, me = a.resident()
    r = http.post(V + "/kitchen/scan", headers=a.owner, json={"token": _meal_pass(http, me)})
    assert r.status_code == 200 and r.json()["data"]["status"] == "SERVED", r.text


def test_meal_pass_cannot_be_used_twice_for_one_meal(http, a, monkeypatch):
    _kitchen_on(http, a)
    _lunchtime(monkeypatch)
    res, me = a.resident()
    token = _meal_pass(http, me)
    out = [http.post(f"{V}/kitchen/scan?property_id={a.pg['id']}", headers=a.owner, json={"token": token}).json()["data"]["status"]
           for _ in range(2)]
    assert out == ["SERVED", "ALREADY_SERVED"]


def test_lunch_at_1pm_india_time_is_lunch(http, a, monkeypatch):
    _kitchen_on(http, a)
    _lunchtime(monkeypatch)
    res, me = a.resident()
    r = http.post(f"{V}/kitchen/scan?property_id={a.pg['id']}", headers=a.owner, json={"token": _meal_pass(http, me)})
    assert r.json()["data"]["meal"] == "LUNCH"


@pytest.mark.parametrize("path", ["/expenses", "/users", "/audit-logs"])
def test_no_page_crashes(http, a, path):
    assert http.get(V + path, headers=a.owner).status_code < 500


def test_home_screen_counts_everyone_in_a_big_pg(http, a, fs):
    for i in range(150):
        rid = f"r{i:04d}"
        fs.data.setdefault("residents", {})[rid] = {
            "company_id": a.co["id"], "property_id": a.pg["id"], "full_name": f"R{i}", "phone": f"98{i:08d}",
            "status": "ACTIVE", "monthly_rent": 8000, "created_at": f"{MONTH}-01T00:00:00+00:00"}
        fs.data.setdefault("payments", {})[f"p{i:04d}"] = {
            "company_id": a.co["id"], "property_id": a.pg["id"], "resident_id": rid, "amount": 8000.0, "status": "SUCCESS",
            "billing_month": MONTH, "paid_at": f"{MONTH}-02T00:00:00+00:00", "created_at": f"{MONTH}-02T00:00:00+00:00"}
    t = http.get(V + "/reports/homes", headers=a.owner).json()["data"]["totals"]
    assert (t["residents"], t["collected_this_month"]) == (150, 150 * 8000)


def test_print_firestore_reads_per_screen(http, a, fs, capsys):
    """Not pass/fail: prints database reads per screen for one 1,000-resident business with 3 months of rent."""
    for i in range(1000):
        rid = f"r{i:04d}"
        fs.data.setdefault("residents", {})[rid] = {
            "company_id": a.co["id"], "property_id": a.pg["id"], "full_name": f"R{i}", "phone": f"98{i:08d}", "status": "ACTIVE",
            "monthly_rent": 8000, "user_id": f"u{i}", "created_at": f"{MONTH}-01T00:00:00+00:00"}
        fs.data["beds"][f"b{i:04d}"] = {"property_id": a.pg["id"], "room_id": f"m{i // 2}", "status": "OCCUPIED", "is_active": True}
        for k in range(3):
            fs.data.setdefault("payments", {})[f"p{i:04d}{k}"] = {
                "company_id": a.co["id"], "property_id": a.pg["id"], "resident_id": rid, "amount": 8000.0, "status": "SUCCESS",
                "billing_month": MONTH, "paid_at": f"{MONTH}-02T00:00:00+00:00", "created_at": f"{MONTH}-02T00:00:00+00:00"}
    from app.core.security import create_access_token

    fs.data["users"]["u5"] = {"company_id": a.co["id"], "role_name": "RESIDENT", "full_name": "R5", "is_active": True}
    me = {"Authorization": f"Bearer {create_access_token('u5')}"}
    out = []
    for who, h, path in (("owner", a.owner, "/reports/homes"), ("owner", a.owner, f"/invoices?property_id={a.pg['id']}"),
                         ("owner", a.owner, "/reports/financial"), ("owner", a.owner, "/reports/finance"),
                         ("resident", me, "/resident/dashboard"), ("resident", me, "/resident/invoices"),
                         ("resident", me, "/resident/portal")):
        fs.reads = 0
        code = http.get(V + path, headers=h).status_code
        out.append(f"{who:9}{re.sub('=.*', '=…', path):30} {code}  {fs.reads:>6} reads")
    with capsys.disabled():
        print("\n" + "\n".join(out))
