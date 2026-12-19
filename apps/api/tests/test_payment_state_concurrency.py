"""Payment and invoice status changes under real concurrent Postgres transactions.

Each race is made deterministic: the first transaction is held just before its commit until
the second one is seen waiting on a row lock, and only then released.
"""
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app.core.exceptions import ConflictError
from app.db.session import SessionLocal, engine
from app.models.invoice import Invoice
from app.models.payment import Payment
from app.models.property import Company, Property
from app.models.receipt import Receipt
from app.models.resident import Resident
from app.models.role import Role
from app.models.user import User
from app.services.settlement_service import WebhookSettlementService
from app.services.upi_payment_service import UpiPaymentService

pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="needs real row locks")


@pytest.fixture
def seeded():
    """One invoice of 10,000 with a pending part payment of 3,000, so a double credit would fit."""
    with SessionLocal() as db:
        roles = {}
        for name in ("RESIDENT", "SUPER_ADMIN"):
            roles[name] = db.scalar(sa.select(Role).where(Role.name == name)) or Role(name=name, display_name=name)
            db.add(roles[name])
        company = Company(name="Race Co", code=f"RC_{uuid.uuid4().hex[:8]}")
        db.add(company)
        db.flush()
        users = {
            name: User(company_id=company.id, role_id=role.id, phone=f"93{uuid.uuid4().int % 10**8:08d}",
                       full_name=name, password_hash="x")
            for name, role in roles.items()
        }
        prop = Property(company_id=company.id, name="Race PG", code=f"RP_{uuid.uuid4().hex[:8]}",
                        address_line1="x", pincode="560001")
        db.add_all([*users.values(), prop])
        db.flush()
        resident = Resident(user_id=users["RESIDENT"].id, property_id=prop.id, check_in_date=date.today())
        db.add(resident)
        db.flush()
        invoice = Invoice(property_id=prop.id, resident_id=resident.id, invoice_number=f"INV-{uuid.uuid4().hex[:10]}",
                          billing_month="2026-12", amount=Decimal("10000"), paid_amount=Decimal("0"),
                          due_date=date.today(), status="PENDING")
        db.add(invoice)
        db.flush()
        payment = Payment(property_id=prop.id, invoice_id=invoice.id, resident_id=resident.id,
                          payment_number=f"PAY-{uuid.uuid4().hex[:12]}", amount=Decimal("3000"), payment_mode="UPI",
                          gateway_order_id=f"TXN{uuid.uuid4().hex[:12].upper()}", status="PENDING",
                          idempotency_key=uuid.uuid4().hex,
                          reservation_expires_at=datetime.now(timezone.utc) + timedelta(minutes=30))
        db.add(payment)
        db.commit()
        return {"invoice": invoice.id, "payment": payment.id, "resident": resident.id,
                "order": payment.gateway_order_id, "owner": users["SUPER_ADMIN"].id}


def _waiting_on_lock() -> int:
    with engine.connect() as conn:
        return conn.scalar(sa.text(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
        ))


def race(first, second):
    """Runs ``first`` up to its commit, starts ``second``, and lets ``first`` commit once ``second`` waits."""
    ready, go = threading.Event(), threading.Event()

    def run_first():
        with SessionLocal() as db:
            real_commit = db.commit

            def held_commit():
                if not go.is_set():
                    ready.set()
                    assert go.wait(15)
                real_commit()

            db.commit = held_commit
            return first(db)

    def run_second():
        with SessionLocal() as db:
            try:
                return second(db)
            except ConflictError as exc:
                return exc

    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(run_first)
        try:
            assert ready.wait(15)
            b = pool.submit(run_second)
            deadline = time.monotonic() + 15
            while not _waiting_on_lock():
                assert time.monotonic() < deadline and not b.done(), "second transaction never waited"
                time.sleep(0.02)
        finally:
            go.set()
        return a.result(20), b.result(20)


def settle(ids, ref="UTR-RACE", **kwargs):
    ref = f"{ref}-{ids['payment'].hex[:8]}"
    return lambda db: UpiPaymentService(db).settle_trusted_payment(ids["payment"], bank_reference=ref, **kwargs)


def capture(ids):
    return lambda db: WebhookSettlementService(db).settle_payment_captured(
        ids["order"], f"pay_{ids['payment'].hex[:10]}", 300000, "INR")


def assert_settled_once(ids):
    with SessionLocal() as db:
        assert db.get(Payment, ids["payment"]).status in ("PAID", "SUCCESS")
        invoice = db.get(Invoice, ids["invoice"])
        assert (invoice.paid_amount, invoice.status) == (Decimal("3000.00"), "PARTIALLY_PAID")
        assert db.scalar(sa.select(sa.func.count(Receipt.id)).where(Receipt.payment_id == ids["payment"])) == 1


WRITERS = {
    "cancel": lambda db, ids, r: UpiPaymentService(db).cancel_payment(ids["payment"], r),
    "return": lambda db, ids, r: UpiPaymentService(db).record_app_return(ids["payment"], r),
    "verify": lambda db, ids, r: UpiPaymentService(db).verify_client_attempt(ids["payment"], r),
    "response": lambda db, ids, r: UpiPaymentService(db).record_upi_response(ids["payment"], r, "FAILURE"),
    "reject": lambda db, ids, r: UpiPaymentService(db).reject_pending_payment(ids["payment"], None),
    "gateway_failed": lambda db, ids, r: WebhookSettlementService(db).handle_payment_failed(ids["order"]),
}


@pytest.mark.parametrize("settler", [settle, capture])
@pytest.mark.parametrize("writer", WRITERS)
def test_status_writers_never_overwrite_a_concurrent_settlement(seeded, writer, settler):
    def stale_then_write(db):
        db.get(Payment, seeded["payment"])  # read before the settlement commits, as the endpoints do
        return WRITERS[writer](db, seeded, db.get(Resident, seeded["resident"]))

    race(settler(seeded), stale_then_write)
    assert_settled_once(seeded)
    # A later settlement attempt must still see it as settled.
    with SessionLocal() as db:
        assert settle(seeded, ref="UTR-OTHER")(db)[2] is False
    assert_settled_once(seeded)


@pytest.mark.parametrize("first", [settle, capture])
@pytest.mark.parametrize("second", [settle, capture])
def test_two_settlements_credit_the_invoice_once(seeded, first, second):
    def stale_then_settle(db):
        db.get(Payment, seeded["payment"])
        db.get(Invoice, seeded["invoice"])
        return second(seeded)(db)

    _, result = race(first(seeded), stale_then_settle)
    assert not isinstance(result, Exception)
    assert_settled_once(seeded)


def test_regressed_status_from_before_the_fix_is_healed_without_a_second_credit(seeded):
    for settler in (settle, capture):
        with SessionLocal() as db:
            settler(seeded)(db)
        with SessionLocal() as db:
            db.execute(sa.update(Payment).where(Payment.id == seeded["payment"]).values(status="CANCELLED"))
            db.commit()
    with SessionLocal() as db:
        settle(seeded, ref="UTR-AGAIN")(db)
    assert_settled_once(seeded)


def test_retry_racing_settlement_does_not_deadlock(seeded):
    """The retry flow locks invoice then payment; settlement must use the same order."""
    with SessionLocal() as db:
        db.execute(sa.update(Payment).where(Payment.id == seeded["payment"]).values(status="CANCELLED"))
        db.commit()
        key = db.get(Payment, seeded["payment"]).idempotency_key

    def retry(db):
        return UpiPaymentService(db).initiate_payment(db.get(Resident, seeded["resident"]), seeded["invoice"], key)

    _, result = race(settle(seeded), retry)
    assert isinstance(result, ConflictError)
    assert_settled_once(seeded)


def cancel_invoice(ids):
    from app.api.v1.endpoints.invoices import update_invoice
    from app.schemas.invoice import InvoiceUpdate

    def run(db):
        db.get(Invoice, ids["invoice"])
        return update_invoice(ids["invoice"], InvoiceUpdate(status="CANCELLED"), db.get(User, ids["owner"]), db)

    return run


def expire_reservation(ids):
    with SessionLocal() as db:
        db.get(Payment, ids["payment"]).reservation_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()


def test_invoice_cancel_racing_settlement_is_refused(seeded):
    expire_reservation(seeded)  # otherwise the pending payment alone blocks the cancel
    _, result = race(settle(seeded), cancel_invoice(seeded))
    assert isinstance(result, ConflictError)
    assert_settled_once(seeded)


def test_settlement_racing_invoice_cancel_credits_nothing(seeded):
    expire_reservation(seeded)
    _, result = race(cancel_invoice(seeded), settle(seeded))
    assert isinstance(result, ConflictError)
    with SessionLocal() as db:
        invoice = db.get(Invoice, seeded["invoice"])
        assert (invoice.status, invoice.paid_amount) == ("CANCELLED", Decimal("0.00"))
        assert db.get(Payment, seeded["payment"]).status == "PENDING"


def test_parallel_duplicate_bank_notifications_settle_once(seeded):
    from app.services.payment_bank_webhook import process_bank_notification

    payload = {"transaction_ref": seeded["order"], "utr": f"U{seeded['order']}", "status": "SUCCESS", "amount": 3000}
    first, second = race(*[lambda db: process_bank_notification(db, payload, b"same").message] * 2)
    assert "settled via direct bank webhook" in first and "already settled" in second
    assert_settled_once(seeded)


def test_migration_fills_in_the_company_only_where_it_is_certain(migrated_test_database, seeded):
    from alembic import command

    from app.models.audit_log import AuditLog

    with SessionLocal() as db:
        owner, invoice = db.get(User, seeded["owner"]), db.get(Invoice, seeded["invoice"])
        rows = {
            "property": AuditLog(action="T", resource_type="t", property_id=invoice.property_id),
            "user": AuditLog(action="T", resource_type="t", user_id=owner.id),
            "neither": AuditLog(action="T", resource_type="t"),
        }
        db.add_all(rows.values())
        db.commit()
        wanted = owner.company_id
        ids = {name: row.id for name, row in rows.items()}
    command.downgrade(migrated_test_database, "bd96230cdab9")
    command.upgrade(migrated_test_database, "head")
    with SessionLocal() as db:
        got = {name: db.get(AuditLog, row_id).company_id for name, row_id in ids.items()}
    assert got == {"property": wanted, "user": wanted, "neither": None}
