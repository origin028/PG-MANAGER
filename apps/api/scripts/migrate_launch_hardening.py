"""One-off data migration for the launch-hardening release (DATA_BACKEND=firestore).

Brings data written by older versions in line with what the API now expects. It prints counts only (per
home, by the home's code), never a name, phone number, email or id.

Run it where the API's own settings are (the Render shell, or a shell with the same environment), so it uses
the same SECRET_KEY, ENCRYPTION_KEY, RENT_BILLING_START_MONTH and mail settings as the live API:

    cd apps/api
    python scripts/migrate_launch_hardening.py                          # dry run: reads only, changes nothing
    python scripts/migrate_launch_hardening.py --apply --project <id>   # makes the changes
    python scripts/migrate_launch_hardening.py --apply --project <id> --send-links   # then, hourly, the emails

Safe to stop at any point and to run again: every change is made one record at a time, in a transaction that
re-reads the record first, and a record that is already right is left alone. A second full run changes nothing.

Steps (choose some with --only):
  login-index  rebuild the sign-in index from the logins; report identifiers two accounts share (never picks one)
  passwords    a login whose password is still its own mobile number gets a random one and is signed out
  codes        delete expired one-time codes, unfinished sign-ups and their held ID photos
  photos       encrypt ID photos still stored unencrypted (each one is read back before the original goes)
  deposits     a current resident's deposit held from before the deposit history becomes its opening entry
  beds         bed OCCUPIED exactly when a current resident holds it; beds held by two people are only reported
  rent         store the unpaid rent of past months as bills (from RENT_BILLING_START_MONTH), print the arrears,
               then rebuild the summaries
"""
import argparse
import base64
import binascii
import os
import secrets
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from google.cloud.firestore_v1.transforms import DELETE_FIELD  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.security import verify_password  # noqa: E402
from app.firestore_db import ops, repo, staff_links  # noqa: E402
from app.firestore_db.fsutil import stream_all, this_month  # noqa: E402
from app.firestore_db.kyc import PENDING as HELD_PHOTOS  # noqa: E402
from app.services import password_links as links  # noqa: E402

STEPS = ("login-index", "passwords", "codes", "photos", "deposits", "beds", "rent")
LIVE = repo.LIVE_STATUSES
MARK = "password_replaced_by_migration"  # when this script gave the login a random password
SIGNUP_MINUTES = 30  # a sign-up's code lasts 15 minutes; its record and photos are kept twice that
NO_HOME = "(no home)"


class Refused(SystemExit):
    pass


class Report:
    """Counts by step, line and home code. Never holds personal data."""

    def __init__(self):
        self.counts: dict[str, Counter] = defaultdict(Counter)
        self.money: dict[str, Counter] = defaultdict(Counter)
        self.ran: list[str] = []

    def add(self, step: str, line: str, home: str = "", n: int = 1, paise: int = 0) -> None:
        self.counts[step][(line, home)] += n
        if paise:
            self.money[step][(line, home)] += paise

    def get(self, step: str, line: str, home: Optional[str] = None) -> int:
        return sum(n for (ln, h), n in self.counts[step].items() if ln == line and (home is None or h == home))

    def paise(self, step: str, line: str) -> int:
        return sum(p for (ln, _), p in self.money[step].items() if ln == line)

    def print(self, out: Callable[[str], None]) -> None:
        for step in STEPS:
            if step not in self.ran:
                continue
            out(f"[{step}]")
            rows = self.counts.get(step, Counter())
            if not any(rows.values()):
                out("  nothing to do")
            for (line, home), n in sorted(rows.items()):
                if not n:
                    continue
                amount = self.money.get(step, Counter()).get((line, home))
                money = f"  (Rs {amount / 100:,.2f})" if amount else ""
                out(f"  {line}{f' [{home}]' if home else ''}: {n}{money}")


class Run:
    def __init__(self, apply: bool, out: Callable[[str], None]):
        self.apply, self.out, self.report = apply, out, Report()
        self.homes = {p.id: (p.to_dict() or {}).get("code") or "?" for p in stream_all(repo.db().collection("properties"))}

    def home(self, property_id: Optional[str]) -> str:
        return self.homes.get(property_id, "?") if property_id else NO_HOME


def _docs(collection: str, fields: Optional[list[str]] = None) -> list[dict]:
    q = repo.db().collection(collection)
    if fields:
        q = q.select(fields)
    return [{**(s.to_dict() or {}), "id": s.id} for s in stream_all(q)]


def _when(value) -> Optional[datetime]:
    return repo._parse_dt(value)


# ---------------------------------------------------------------------------------- 2. login index

def _exists(owner: dict) -> bool:
    if owner.get("kitchen_staff_id"):
        return repo.db().collection("kitchen_staff").document(owner["kitchen_staff_id"]).get().exists
    return bool(owner.get("user_id")) and repo.db().collection("users").document(owner["user_id"]).get().exists


def step_login_index(run: Run, users: list[dict], kitchen: list[dict]) -> None:
    claims: dict[str, dict[tuple, set]] = defaultdict(lambda: defaultdict(set))  # index key -> owner -> kinds
    user_ids = {u["id"] for u in users}
    accounts = [({"user_id": u["id"]}, u, ("email", "phone", "username")) for u in users]
    accounts += [({"kitchen_staff_id": k["id"]}, k, ("phone", "username")) for k in kitchen if k["id"] not in user_ids]
    for owner, doc, fields in accounts:
        for kind in fields:
            if doc.get(kind):
                key = repo._doc_key(repo.normalize_identifier(str(doc[kind])))
                claims[key][tuple(owner.items())].add(kind)
    index = {s.id: s.to_dict() or {} for s in stream_all(repo.db().collection("login_index"))}
    for key, owners in claims.items():
        if len(owners) > 1:  # reported for the operator; scripts/reset_firestore_password.py --user-id resolves one
            kinds = "+".join(sorted(set().union(*owners.values())))
            run.report.add("login-index", f"identifiers shared by {len(owners)} accounts, by {kinds}")
            continue
        owner = dict(next(iter(owners)))
        current = index.get(key)
        if current == owner:
            continue
        if current and _exists(current):
            run.report.add("login-index", "entries pointing at a different account (left alone)")
            continue
        run.report.add("login-index", "entries missing or pointing at a removed account: written")
        if run.apply:
            ref = repo.db().collection("login_index").document(key)

            def write(txn, ref=ref, owner=owner):
                snap = ref.get(transaction=txn)
                now = snap.to_dict() if snap.exists else None
                if now != owner and not (now and _exists(now)):
                    txn.set(ref, owner)

            repo.run_txn(write)
    orphans = sum(1 for key, entry in index.items() if key not in claims and not _exists(entry))
    if orphans:
        run.report.add("login-index", "entries for accounts that no longer exist (left alone, harmless)", n=orphans)


# ---------------------------------------------------------------------------------- 1. passwords

def _phone_guesses(phone) -> set[str]:
    raw = str(phone or "").strip()
    norm = repo.normalize_phone(raw)
    if not norm:
        return set()
    return {g for g in (raw, norm, "+91" + norm, "91" + norm, "0" + norm) if g}


def _uses_phone(doc: dict) -> bool:
    hashed = doc.get("password_hash") or ""
    return bool(hashed) and any(verify_password(g, hashed) for g in _phone_guesses(doc.get("phone")))


def _user_home(run: Run, user: dict, resident_home: dict) -> str:
    if user["id"] in resident_home:
        return run.home(resident_home[user["id"]])
    pids = user.get("property_ids") or []
    return run.home(pids[0]) if len(pids) == 1 else "(all homes)" if pids else NO_HOME


def step_passwords(run: Run, users: list[dict], kitchen: list[dict], residents: list[dict]) -> None:
    resident_home = {r["user_id"]: r.get("property_id") for r in residents if r.get("user_id")}
    user_ids = {u["id"] for u in users}
    accounts = [("users", u) for u in users] + [("kitchen_staff", k) for k in kitchen if k["id"] not in user_ids]
    with ThreadPoolExecutor(max_workers=8) as pool:  # bcrypt is slow on purpose, and frees the GIL
        found = [acc for acc, hit in zip(accounts, pool.map(lambda a: _uses_phone(a[1]), accounts)) if hit]
    for collection, doc in found:
        home = _user_home(run, doc, resident_home) if collection == "users" else "(all homes)"
        run.report.add("passwords", "logins whose password is their mobile number: replaced, signed out", home)
        if collection == "users" and not doc.get("email"):
            run.report.add("passwords", "of those, without an email (owner sets a new password for them)", home)
        if run.apply:
            _replace_password(collection, doc)


def _replace_password(collection: str, doc: dict) -> None:
    ref = repo.db().collection(collection).document(doc["id"])
    if collection == "users":
        patch = repo.password_patch(secrets.token_urlsafe(24))
        patch[MARK] = patch["password_changed_at"]
    else:  # a kitchen login from before kitchen logins were users: it has no sessions to end
        patch = {"password_hash": repo.get_password_hash(secrets.token_urlsafe(24)), "password_changed_at": repo.now_iso()}

    def write(txn):
        now = ref.get(transaction=txn).to_dict() or {}
        if now.get("password_hash") == doc.get("password_hash"):  # unchanged since it was checked
            txn.update(ref, patch)
            repo.write_audit("PASSWORD_REPLACED_BY_MIGRATION", company_id=now.get("company_id"), resource_id=doc["id"],
                             details={"reason": "password was the mobile number"}, txn=txn)

    repo.run_txn(write)


def step_send_links(run: Run, max_links: int) -> None:
    """A "choose your password" email for each login this script gave a random password, that has an email and
    has not set a password since. Respects the API's own link limits; run again later for the rest."""
    now = repo.now_iso()
    waiting = [u for u in _docs("users") if u.get(MARK) and u.get("password_changed_at") == u[MARK]
               and u.get("email") and staff_links.may_use_link(u)
               and not ((u.get("password_link") or {}).get("expires_at", "") > now)]
    sent = 0
    for user in waiting:
        if not run.apply:
            run.report.add("passwords", "set-password emails to send (with --send-links)")
            continue
        if sent >= max_links or repo.count_attempt("password-link:all", links.LINKS_HOURLY, 3600):
            run.report.add("passwords", "set-password emails left for a later run (hourly limit)")
            continue
        if repo.count_attempt(f"password-link:{user['id']}", links.LINKS_PER_ACCOUNT_HOURLY, 3600):
            run.report.add("passwords", "set-password emails left for a later run (hourly limit)")
            continue
        site = settings.APP_URL if user.get("role_name") == "RESIDENT" else None
        try:
            staff_links.send(user, site=site)
            sent += 1
            run.report.add("passwords", "set-password emails sent")
        except Exception:
            run.report.add("passwords", "set-password emails that failed (see the log; run again)")


# ---------------------------------------------------------------------------------- 6. codes and sign-ups

def _expired_code(rec: dict, now: datetime) -> bool:
    if rec.get("attempts", 0) >= repo.OTP_MAX_ATTEMPTS:
        return True
    if rec.get("expires_at"):
        expires = _when(rec["expires_at"])
    else:  # codes from before expires_at was stored lasted INVITE_CODE_HOURS at most
        created = _when(rec.get("created_at"))
        expires = created + timedelta(hours=settings.INVITE_CODE_HOURS) if created else None
    return not expires or expires <= now


def _old_signup(rec: dict, now: datetime) -> bool:
    created = _when(rec.get("created_at"))
    return not created or created <= now - timedelta(minutes=SIGNUP_MINUTES)


def _old_counter(rec: dict, now: datetime) -> bool:
    return float(rec.get("resets_at") or 0) <= now.timestamp()


def step_codes(run: Run) -> None:
    now = datetime.now(timezone.utc)
    for collection, line, stale, fields in (
        ("password_otps", "expired one-time codes deleted", _expired_code, None),
        ("pending_registrations", "unfinished sign-ups deleted", _old_signup, None),
        (HELD_PHOTOS, "ID photos of unfinished sign-ups deleted", _old_signup, ["created_at"]),
        ("auth_counters", "expired sign-in attempt counters deleted", _old_counter, None),
    ):
        for rec in _docs(collection, fields):
            if not stale(rec, now):
                continue
            run.report.add("codes", line)
            if run.apply:
                ref = repo.db().collection(collection).document(rec["id"])

                def delete(txn, ref=ref, stale=stale):
                    snap = ref.get(transaction=txn)
                    if snap.exists and stale(snap.to_dict() or {}, now):  # not replaced by a new code meanwhile
                        txn.delete(ref)

                repo.run_txn(delete)


# ---------------------------------------------------------------------------------- 3. ID photos

def _plain_bytes(doc: dict) -> Optional[bytes]:
    try:
        return base64.b64decode(doc["data_b64"], validate=True)
    except (binascii.Error, TypeError, ValueError):
        return None


def step_photos(run: Run, resident_home: dict) -> None:
    now = datetime.now(timezone.utc)
    for collection in ("kyc_documents", HELD_PHOTOS):
        for head in _docs(collection, ["created_at"]):
            if collection == HELD_PHOTOS and _old_signup(head, now):
                continue  # an unfinished sign-up's photo: the codes step deletes it
            ref = repo.db().collection(collection).document(head["id"])
            snap = ref.get()  # one at a time: each can be most of a megabyte
            doc = snap.to_dict() if snap.exists else None
            if not doc or doc.get("data_b64") is None:
                continue
            home = run.home(resident_home.get(doc.get("resident_id"))) if collection == "kyc_documents" else "(sign-ups)"
            data = _plain_bytes(doc)
            if data is None:
                run.report.add("photos", "unencrypted photos that are not readable (left alone)", home)
                continue
            if doc.get("data_enc") is not None:  # both kept: drop the plain copy only if the sealed one is the same photo
                try:
                    same = repo.open_photo({"data_enc": doc["data_enc"]}) == data
                except ValueError:
                    same = False
                if not same:
                    run.report.add("photos", "photos whose encrypted copy does not match (left alone)", home)
                    continue
                patch = {"data_b64": DELETE_FIELD}
            else:
                sealed = repo.seal_photo(data)
                if repo.open_photo({"data_enc": sealed}) != data:
                    run.report.add("photos", "photos that did not read back after encrypting (left alone)", home)
                    continue
                patch = {"data_enc": sealed, "data_b64": DELETE_FIELD}
            run.report.add("photos", "unencrypted photos encrypted", home)
            if run.apply:
                def write(txn, ref=ref, original=doc["data_b64"], patch=patch):
                    now = ref.get(transaction=txn).to_dict() or {}
                    if now.get("data_b64") == original:  # nobody replaced the photo meanwhile
                        txn.update(ref, patch)

                repo.run_txn(write)


# ---------------------------------------------------------------------------------- 4. deposits

def step_deposits(run: Run, residents: list[dict]) -> None:
    with_entries = Counter(e.get("resident_id") for e in _docs("deposit_ledger", ["resident_id"]))
    for r in residents:
        held = repo._paise(r.get("security_deposit")) if isinstance(r.get("security_deposit"), (int, float)) else 0
        if held <= 0 or r.get("deposit_ledger_started"):
            continue
        home = run.home(r.get("property_id"))
        if r.get("status") not in LIVE:
            run.report.add("deposits", "former residents with a deposit figure (left alone)", home)
            continue
        if with_entries[r["id"]]:
            run.report.add("deposits", "deposit history present but not marked started (left for review)", home)
            continue
        run.report.add("deposits", "opening deposit entries created", home, paise=held)
        if run.apply:
            def write(txn, rid=r["id"]):
                ref, now = repo._resident_in_txn(txn, rid)
                entries = list(repo.db().collection("deposit_ledger").where("resident_id", "==", rid).stream(transaction=txn))
                if entries or now.get("deposit_ledger_started") or repo._paise(now.get("security_deposit")) <= 0:
                    return
                fields, writes = repo._plan_deposit(now, [], None)
                repo._apply(txn, writes + [("update", ref, fields)])

            repo.run_txn(write)


# ---------------------------------------------------------------------------------- 7. beds

def _bed_target(bed: dict, holders: int) -> Optional[str]:
    """The status the bed should have, or None to leave it."""
    if bed.get("is_active") is False or holders > 1:
        return None
    if holders == 1:
        return "OCCUPIED"
    return "AVAILABLE" if bed.get("status") in ("OCCUPIED", None, "") else None


def step_beds(run: Run, residents: list[dict]) -> None:
    held = Counter(r["bed_id"] for r in residents if r.get("status") in LIVE and r.get("bed_id"))
    beds = {b["id"]: b for b in _docs("beds")}
    for bed_id, n in held.items():
        if repo._doc_key(bed_id) not in beds:
            run.report.add("beds", "current residents whose bed no longer exists (left alone)", n=n)
    for bed in beds.values():
        n, home = held.get(bed["id"], 0), run.home(bed.get("property_id"))
        if n > 1:
            run.report.add("beds", "beds held by two or more current residents (left alone, resolve by hand)", home)
        if bed.get("is_active") is False and n:
            run.report.add("beds", "switched-off beds with a current resident (left alone)", home)
        target = _bed_target(bed, n)
        if not target or target == bed.get("status"):
            continue
        run.report.add("beds", f"bed status set to {target}", home)
        if run.apply:
            ref = repo.db().collection("beds").document(bed["id"])

            def write(txn, ref=ref, bed_id=bed["id"]):
                now = ref.get(transaction=txn).to_dict()
                q = repo.db().collection("residents").where("bed_id", "==", bed_id)
                count = sum(1 for s in q.stream(transaction=txn) if (s.to_dict() or {}).get("status") in LIVE)
                want = _bed_target(now or {}, count) if now else None
                if want and want != now.get("status"):
                    txn.update(ref, {"status": want})

            repo.run_txn(write)


# ---------------------------------------------------------------------------------- 5. rent and summaries

def step_rent(run: Run, residents: list[dict]) -> None:
    last = ops._shift(this_month(), -1)
    for r in residents:
        if r.get("status") not in LIVE or not r.get("company_id") or not r.get("property_id"):
            continue
        home = run.home(r.get("property_id"))
        charges = ops.list_charges(resident_id=r["id"])
        for c in charges:
            if c.get("invoice_type") == "RENT" and c["status"] != "PAID":
                owed = repo._paise(float(c["amount"]) - float(c.get("paid_amount") or 0))
                run.report.add("rent", "rent bills already stored and unpaid", home, paise=owed)
        bills = ops.unpaid_rent_months(r, ops.list_payments_for_resident(r["id"]), charges, through=last)
        for bill in bills:
            run.report.add("rent", "past months' unpaid rent stored as bills", home,
                           paise=repo._paise(bill["amount"] - bill["paid_amount"]))
        if run.apply and bills:
            for bill in bills:
                ops._store_rent_bill(r, bill)  # fixed id per resident and month: never stored twice
            try:
                repo.db().collection("residents").document(r["id"]).update(
                    {"rent_carried": {"from": ops.first_rent_month(r), "through": last}})
            except Exception:  # the resident was removed meanwhile
                pass


def step_summaries(run: Run, companies: list[str]) -> None:
    try:
        from app.tasks.firestore_summaries import rebuild_summaries
    except ImportError:
        run.out("Summaries: this version has no stored summaries to rebuild; nothing to do.")
        return
    for company_id in companies:
        rebuild_summaries(company_id, run.apply)
    run.report.add("rent", "companies whose summaries were rebuilt" if run.apply else "companies whose summaries will be rebuilt",
                   n=len(companies))


# ---------------------------------------------------------------------------------- running it

def target_project() -> Optional[str]:
    return os.environ.get("GOOGLE_CLOUD_PROJECT") or None


def check_can_run(apply: bool, project: Optional[str], steps: list[str]) -> None:
    if "rent" in steps and not ops.billing_start_month():
        raise Refused("RENT_BILLING_START_MONTH is not set. Set it to the first month whose unpaid rent is owed "
                      "(the same value as on the API), or leave out the rent step with --only.")
    if not apply:
        return
    configured = target_project()
    client = getattr(repo.db(), "project", None)
    if not project:
        raise Refused("--apply needs --project <project id>, typed out, so changes cannot reach the wrong project.")
    if not (configured or client) or any(p and p != project for p in (configured, client)):
        raise Refused(f"--project {project} is not the project this would change "
                      f"(GOOGLE_CLOUD_PROJECT={configured or 'unset'}, client={client or 'unset'}). Nothing was changed.")
    if not settings.is_production and not project.startswith("demo-"):
        raise Refused("Run --apply with the API's production settings (ENVIRONMENT=production and its SECRET_KEY and "
                      "ENCRYPTION_KEY, e.g. in the Render shell); with development settings photos and links would use "
                      "the wrong keys. Nothing was changed.")


def run(*, apply: bool = False, project: Optional[str] = None, only: Optional[list[str]] = None,
        send_links: bool = False, max_links: int = 50, out: Callable[[str], None] = print) -> Report:
    steps = list(only or STEPS)
    check_can_run(apply, project, steps)
    out(("APPLYING changes to project " + str(project)) if apply else
        "DRY RUN: nothing is changed. The counts show what --apply would do.")
    ctx = Run(apply, out)
    try:
        users, kitchen = _docs("users"), _docs("kitchen_staff")
        residents = _docs("residents")
        resident_home = {r["id"]: r.get("property_id") for r in residents}
        if "login-index" in steps:
            ctx.report.ran.append("login-index")
            step_login_index(ctx, users, kitchen)
        if "passwords" in steps:
            ctx.report.ran.append("passwords")
            step_passwords(ctx, users, kitchen, residents)
            if send_links:
                step_send_links(ctx, max_links)
        if "codes" in steps:
            ctx.report.ran.append("codes")
            step_codes(ctx)
        if "photos" in steps:
            ctx.report.ran.append("photos")
            step_photos(ctx, resident_home)
        if "deposits" in steps:
            ctx.report.ran.append("deposits")
            step_deposits(ctx, residents)
        if "beds" in steps:
            ctx.report.ran.append("beds")
            step_beds(ctx, residents)
        if "rent" in steps:
            ctx.report.ran.append("rent")
            step_rent(ctx, residents)
            step_summaries(ctx, sorted({c["id"] for c in _docs("companies", ["name"])}))
    finally:
        ctx.report.print(out)
    if apply:
        out("Done. Run it again: a second run should report nothing left to do.")
    return ctx.report


def main(argv: Optional[list[str]] = None) -> None:
    ap = argparse.ArgumentParser(
        description="Launch-hardening data migration (Firestore). Dry run unless --apply. Prints counts only.",
        epilog="Steps: " + ", ".join(STEPS) + ". See the top of this file and docs/DEPLOY.md.")
    ap.add_argument("--apply", action="store_true", help="make the changes (default: dry run, changes nothing)")
    ap.add_argument("--project", help="with --apply: the Google Cloud project id, typed out; must match GOOGLE_CLOUD_PROJECT")
    ap.add_argument("--only", help="comma-separated steps to run (default: all): " + ",".join(STEPS))
    ap.add_argument("--send-links", action="store_true",
                    help="also email a set-password link to each login this script gave a random password "
                         f"(needs --apply; at most --max-links a run and {links.LINKS_HOURLY} an hour; run again for the rest)")
    ap.add_argument("--max-links", type=int, default=50, help="most set-password emails in one run (default 50)")
    args = ap.parse_args(argv)
    only = [s.strip() for s in args.only.split(",") if s.strip()] if args.only else None
    if only and (bad := [s for s in only if s not in STEPS]):
        ap.error("unknown step(s): " + ", ".join(bad))
    if args.send_links and only and "passwords" not in only:
        ap.error("--send-links belongs to the passwords step")
    try:
        run(apply=args.apply, project=args.project, only=only, send_links=args.send_links,
            max_links=max(0, min(args.max_links, links.LINKS_HOURLY)))
    except Refused as exc:
        print(f"Refused: {exc.code}", file=sys.stderr)
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
