"""Daily jobs for DATA_BACKEND=firestore (the Postgres ones are in app/tasks/run.py). Usage:

    python -m app.tasks.firestore_jobs kyc-deadlines   # access paused at the KYC deadline: tell resident + owner
    python -m app.tasks.firestore_jobs kyc-reminders   # "please finish your KYC", 2 days before the deadline
    python -m app.tasks.firestore_jobs rent-reminders  # rent and bills due within 3 days, or overdue
    python -m app.tasks.firestore_jobs daily           # all three, in that order

Every job is safe to run twice, or at the same time on two machines: a resident gets at most one
email a day from all of these together (the `reminder_log` claim below), and each KYC message is
sent once per deadline. Pausing itself needs no job: the API refuses a resident the minute their
deadline passes (repo._with_portal); this job only tells them and the owner.
"""
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.core.logging import logger, setup_logging
from app.firestore_db import client, fsutil, ops, repo
from app.integrations.email import branded_email_html, get_email_provider

KYC_REMIND_BEFORE = timedelta(days=2)
RENT_REMIND_BEFORE_DAYS = 3
RENT_OVERDUE_EVERY_DAYS = 3  # while unpaid, a reminder every few days rather than every day


# ---------------------------------------------------------------------------
# at most one message per resident per day
# ---------------------------------------------------------------------------

def claim_today(resident_id: str, job: str, day: str) -> bool:
    """True for the first message to this resident today, False when one went out (or is going out) already."""
    ref = client.db().collection("reminder_log").document(f"{resident_id}_{day}")

    def body(txn):
        if ref.get(transaction=txn).exists:
            return False
        txn.set(ref, {"resident_id": resident_id, "day": day, "job": job, "created_at": repo.now_iso()})
        return True

    return fsutil.run_transaction(body)


def release(resident_id: str, day: str) -> None:
    """The email did not go out: let a later run today try again."""
    client.db().collection("reminder_log").document(f"{resident_id}_{day}").delete()


def _mark_once(resident_id: str, field: str, value: str) -> bool:
    """Sets residents/{id}.field = value unless it already is. True when this call set it."""
    ref = client.db().collection("residents").document(resident_id)

    def body(txn):
        if (ref.get(transaction=txn).to_dict() or {}).get(field) == value:
            return False
        txn.update(ref, {field: value})
        return True

    return fsutil.run_transaction(body)


def _email_to(r: dict) -> Optional[str]:
    to = (r.get("email") or "").strip()
    if not to and r.get("user_id"):
        to = ((repo.get_user(r["user_id"]) or {}).get("email") or "").strip()
    return to if "@" in to else None


def _send_once_today(r: dict, job: str, day: str, subject: str, heading: str, lines: list[str]) -> str:
    """'sent', 'no-email', 'already-today' or 'failed'."""
    to = _email_to(r)
    if not to:
        return "no-email"
    if not claim_today(r["id"], job, day):
        return "already-today"
    pg = r.get("property_name") or "your PG"
    try:
        get_email_provider().send_email(to, subject, "\n\n".join([f"Hello {r.get('full_name') or ''},", *lines]),
                                        body_html=branded_email_html(heading=heading, lines=lines, pg_name=pg))
        return "sent"
    except Exception as exc:  # noqa: BLE001 -- one bad address must not stop the batch
        release(r["id"], day)
        logger.warning(f"[jobs] {job} email to resident {r['id']} failed: {type(exc).__name__}")
        return "failed"


def _live_residents() -> list[tuple[dict, dict]]:
    """(home, resident) for everyone living in an open home, every company."""
    out = []
    for c in client.db().collection("companies").stream():
        for p in repo.list_properties(c.id):
            out += [(p, repo._with_portal(r)) for r in repo.residents_for_report(p["id"], repo.LIVE_STATUSES)]
    return out


def _pg_day(now: datetime) -> str:
    return now.astimezone(ZoneInfo(settings.PG_TIMEZONE)).date().isoformat()


def _due(r: dict) -> Optional[datetime]:
    return repo._parse_dt(r.get("kyc_due_at")) if r.get("kyc_due_at") and r.get("kyc_status") != "VERIFIED" else None


# ---------------------------------------------------------------------------
# jobs
# ---------------------------------------------------------------------------

def kyc_deadlines(now: Optional[datetime] = None) -> dict:
    """Residents whose KYC deadline has passed: the owner is alerted once, the resident is emailed once."""
    now = now or datetime.now(timezone.utc)
    day = _pg_day(now)
    out = {"checked": 0, "access_paused": 0, "emails_sent": 0}
    for _, r in _live_residents():
        due = _due(r)
        if not due or due > now:
            continue
        out["checked"] += 1
        stamp = r["kyc_due_at"]
        pg = r.get("property_name") or "your PG"
        if r.get("kyc_pause_alerted_for") != stamp and _mark_once(r["id"], "kyc_pause_alerted_for", stamp):
            out["access_paused"] += 1
            ops.notify_owners(r["company_id"], title=f"Access paused: {r.get('full_name')}",
                              body=f"{r.get('full_name')}'s KYC wasn't verified in time at {pg}, so their app access is paused.",
                              kind="ACCESS_PAUSED", link=f"/manage/resident/{r['id']}", dedupe_key=f"kyc-paused:{r['id']}", property_id=r.get("property_id"))
        if r.get("kyc_pause_emailed_for") == stamp:
            continue
        sent = _send_once_today(r, "kyc-deadlines", day, f"{pg}: your app access is paused", "Your app access is paused", [
            f"Your KYC at {pg} was not completed and verified in time, so your access to the app is paused.",
            "You can still sign in to upload your documents. Once the owner verifies them, access opens again.",
            "Questions? Please speak to your PG owner or manager."])
        if sent in ("sent", "no-email") and _mark_once(r["id"], "kyc_pause_emailed_for", stamp):
            out["emails_sent"] += sent == "sent"
    return out


def kyc_reminders(now: Optional[datetime] = None) -> dict:
    """One reminder per deadline, sent in the last two days before it."""
    now = now or datetime.now(timezone.utc)
    day = _pg_day(now)
    out = {"checked": 0, "reminders_sent": 0}
    for _, r in _live_residents():
        due = _due(r)
        if not due or not (now < due <= now + KYC_REMIND_BEFORE) or r.get("kyc_reminder_for") == r["kyc_due_at"]:
            continue
        out["checked"] += 1
        pg = r.get("property_name") or "your PG"
        left = max(1, -(-int((due - now).total_seconds()) // 86400))
        sent = _send_once_today(r, "kyc-reminders", day, f"{pg}: please finish your KYC", "Please finish your KYC", [
            f"Your KYC at {pg} needs to be done within {left} day{'s' if left != 1 else ''}. Open the app and tap "
            "'Finish your KYC' to add your details and ID photos. If it is not verified in time, your app access is paused.",
            "It takes about two minutes."])
        if sent in ("sent", "no-email") and _mark_once(r["id"], "kyc_reminder_for", r["kyc_due_at"]):
            out["reminders_sent"] += sent == "sent"
    return out


def _remind_rent_today(days_left: int) -> bool:
    return days_left in (RENT_REMIND_BEFORE_DAYS, 0) or (days_left < 0 and -days_left % RENT_OVERDUE_EVERY_DAYS == 0)


def rent_reminders(today: Optional[date] = None) -> dict:
    """Residents with rent or bills unpaid that are due in 3 days, due today, or overdue (every 3 days)."""
    today = today or fsutil.now_local().date()
    day = today.isoformat()
    out = {"residents_owing": 0, "reminders_sent": 0, "failed": 0}
    homes: dict[str, tuple[list, list]] = {}
    for home, r in _live_residents():
        if home["id"] not in homes:
            ops.carry_unpaid_rent(home["id"])
            homes[home["id"]] = (repo.list_payments_for_month(home["id"], fsutil.this_month()),
                                 [c for c in ops.list_charges(property_id=home["id"]) if c["status"] != "PAID"])
        payments, charges = homes[home["id"]]
        bills = [b for b in ([ops.rent_invoice(r, payments)] + [c for c in charges if c.get("resident_id") == r["id"]])
                 if b and b["status"] != "PAID" and float(b["amount"]) - float(b.get("paid_amount") or 0) > 0]
        if not bills:
            continue
        out["residents_owing"] += 1
        soonest = min((date.fromisoformat(b["due_date"][:10]) - today).days for b in bills)
        if not _remind_rent_today(soonest):
            continue
        owed = ops.amount_due(bills)
        pg = r.get("property_name") or "your PG"
        overdue = soonest < 0
        first = min(bills, key=lambda b: b["due_date"])
        when = date.fromisoformat(first["due_date"][:10]).strftime("%d %b %Y")
        sent = _send_once_today(r, "rent-reminders", day, f"{pg}: rent {'overdue' if overdue else 'due soon'}",
                                "Rent overdue" if overdue else "Rent due soon", [
            f"You have INR {owed:,.2f} to pay at {pg} ({'it was due on' if overdue else 'due on'} {when}).",
            "Open the app and tap Rent to pay. If you have already paid, please ignore this email."])
        out["reminders_sent"] += sent == "sent"
        out["failed"] += sent == "failed"
    return out


JOBS: dict[str, Callable[[], dict]] = {"kyc-deadlines": kyc_deadlines, "kyc-reminders": kyc_reminders, "rent-reminders": rent_reminders}


def main(argv: list) -> int:
    setup_logging()
    names = list(JOBS) if argv[:1] == ["daily"] else argv[:1]
    if not names or any(n not in JOBS for n in names):
        print(__doc__)
        return 2
    from app.firestore_db.push import drain

    for name in names:
        result = JOBS[name]()
        logger.info(f"[jobs] {name}: {result}")
        print(name, result)
    drain(30)  # owner pushes queued by the jobs
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
