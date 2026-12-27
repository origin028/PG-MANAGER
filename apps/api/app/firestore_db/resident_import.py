"""Owner moves existing residents onto the app from a spreadsheet (CSV), one PG at a time.

check() reads only and says what is wrong with each row. run() writes only when check() finds nothing
wrong, in batches small enough for one Firestore transaction each, through the same repo.plan_onboard
the "Add resident" screen uses, so an imported resident is exactly like a hand-added one. A row whose
person already lives here from an earlier import of theirs is skipped, so the same file (or a fixed copy
after an import that stopped half way) can be sent again safely."""
import csv
import io
import re
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from app.core.exceptions import BadRequestError, ConflictError
from app.firestore_db import meals, repo

MAX_ROWS = 300
BATCH = 25  # up to ~10 writes a resident plus the summaries: well inside a transaction's 500
COLUMNS = ("full_name", "phone", "email", "room_number", "bed_number", "monthly_rent", "security_deposit",
           "check_in_date", "rent_due_day")
REQUIRED = ("full_name", "phone", "room_number", "monthly_rent", "check_in_date")
EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def _amount(raw: str) -> Optional[float]:
    s = re.sub(r"[₹,\s]|rs\.?|inr", "", (raw or "").lower())
    try:
        v = float(s)
    except ValueError:
        return None
    return v if 0 <= v <= 99_999_999 and round(v, 2) == v else None


def _date(raw: str) -> Optional[date]:
    s = (raw or "").strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def parse(text: str) -> list[dict]:
    """Rows as {column: text, "row": spreadsheet line}. Raises BadRequestError for a file that can't be read."""
    text = (text or "").lstrip("\ufeff")
    reader = csv.reader(io.StringIO(text))
    try:
        lines = [r for r in reader]
    except csv.Error:
        raise BadRequestError("This file could not be read. Save it as CSV from your spreadsheet and try again.")
    while lines and not any(c.strip() for c in lines[0]):
        lines.pop(0)
    if not lines:
        raise BadRequestError("The file is empty. Download the template and fill it in.")
    head = [re.sub(r"[^a-z]+", "_", c.strip().lower()).strip("_") for c in lines[0]]
    missing = [c for c in REQUIRED if c not in head]
    if missing:
        raise BadRequestError(f"The first row must be the column names. Missing: {', '.join(missing)}. "
                              "Download the template to see them.")
    rows = []
    for n, cells in enumerate(lines[1:], start=2):
        if not any(c.strip() for c in cells):
            continue
        row = {c: (cells[i].strip() if i < len(cells) else "") for i, c in enumerate(head) if c in COLUMNS}
        rows.append({**row, "row": n})
    if not rows:
        raise BadRequestError("The file has column names but no residents.")
    if len(rows) > MAX_ROWS:
        raise BadRequestError(f"A file can have at most {MAX_ROWS} residents. Split it into smaller files.")
    return rows


def _taken(identifiers: list[str]) -> set[str]:
    """Which sign-in identifiers already belong to a current account (one read-only transaction)."""
    def run(txn):
        out = set()
        for ident in identifiers:
            try:
                repo._plan_claims(txn, {}, [ident])
            except ConflictError:
                out.add(ident)
        return out

    return repo.run_txn(run) if identifiers else set()


def import_key(property_id: str, phone: str) -> str:
    return f"{property_id}:{phone}"


def check(prop: dict, text: str) -> dict:
    """Every row with its problems (or the bed it gets), without writing anything."""
    rows = parse(text)
    today = meals.local().date()
    rooms = {str(r.get("room_number")).strip().lower(): r for r in repo.list_rooms(prop["id"])}
    residents = repo.list_residents(prop["id"])
    live = [r for r in residents if r.get("status") in repo.LIVE_STATUSES]
    in_use = {r.get("bed_id") for r in live}
    imported = {r["import_key"] for r in live if r.get("import_key")}
    free: dict[str, list[dict]] = {}
    for b in repo.list_beds_by_property(prop["id"]):
        if b.get("status") == "AVAILABLE" and b["id"] not in in_use:
            free.setdefault(b["room_id"], []).append(b)

    seen_phone: dict[str, int] = {}
    seen_email: dict[str, int] = {}
    for r in rows:
        r["errors"] = errs = []
        name = r.get("full_name", "")
        if not 2 <= len(name) <= 150:
            errs.append("Enter the full name.")
        phone = repo.normalize_phone(r.get("phone"))
        if not phone or not re.fullmatch(r"[6-9]\d{9}", phone) or len(re.sub(r"\D", "", r.get("phone", ""))) > 12:
            errs.append("Mobile number must be 10 digits (if the spreadsheet shows 9.87E+09, format the column as text).")
            phone = None
        r["phone"] = phone or r.get("phone", "")
        if phone and import_key(prop["id"], phone) in imported:
            r["status"], r["errors"] = "already_imported", []
            continue
        if phone and phone in seen_phone:
            errs.append(f"This mobile number is also on row {seen_phone[phone]}.")
        elif phone:
            seen_phone[phone] = r["row"]
        email = (r.get("email") or "").strip().lower()
        if email and not EMAIL.match(email):
            errs.append("Check the email address.")
        elif email and email in seen_email:
            errs.append(f"This email is also on row {seen_email[email]}.")
        elif email:
            seen_email[email] = r["row"]
        r["email"] = email or None
        rent = _amount(r.get("monthly_rent", ""))
        if not rent:
            errs.append("Monthly rent must be a number above 0, like 8000.")
        deposit = _amount(r.get("security_deposit") or "0")
        if deposit is None:
            errs.append("Security deposit must be a number, like 10000, or left empty.")
        r["monthly_rent"], r["security_deposit"] = rent, deposit or 0
        joined = _date(r.get("check_in_date", ""))
        if not joined:
            errs.append("Joining date must look like 25-03-2024 or 2024-03-25.")
        elif joined > today:
            errs.append("Joining date can't be in the future.")
        elif joined.year < 1990:
            errs.append("Check the joining date.")
        r["check_in_date"] = joined.isoformat() if joined else r.get("check_in_date")
        due = (r.get("rent_due_day") or "").strip()
        r["rent_due_day"] = int(due) if due.isdigit() and 1 <= int(due) <= 28 else 5
        if due and str(r["rent_due_day"]) != due.lstrip("0"):
            errs.append("Rent due day must be a day of the month from 1 to 28, or left empty.")
        room = rooms.get((r.get("room_number") or "").strip().lower())
        r["bed_id"] = None
        if not room:
            errs.append(f"There is no room {r.get('room_number') or '(empty)'} in {prop.get('name') or 'this PG'}.")
        else:
            r["room_id"], r["room_number"] = room["id"], room.get("room_number")
            beds, want = free.get(room["id"], []), (r.get("bed_number") or "").strip().lower()
            pick = next((b for b in beds if str(b.get("bed_number")).strip().lower() == want), None) if want else (beds[0] if beds else None)
            if pick:
                beds.remove(pick)
                r["bed_id"], r["bed_number"] = pick["id"], pick.get("bed_number")
            elif want:
                errs.append(f"Bed {r.get('bed_number')} in room {room.get('room_number')} is not free (or is on another row).")
            else:
                errs.append(f"Room {room.get('room_number')} has no free bed left.")
        r["status"] = "error" if errs else "ok"

    ok = [r for r in rows if r["status"] == "ok"]
    taken = _taken([x for r in ok for x in (r["phone"], r["email"]) if x])
    for r in ok:
        if r["phone"] in taken:
            r["errors"].append("This mobile number is already registered in the app.")
        if r["email"] and r["email"] in taken:
            r["errors"].append("This email is already registered in the app.")
        if r["errors"]:
            r["status"] = "error"
    keep = ("row", "status", "errors", "full_name", "phone", "email", "room_number", "bed_number", "monthly_rent",
            "security_deposit", "check_in_date", "rent_due_day")
    out = [{k: r.get(k) for k in keep} for r in rows]
    count = {s: sum(r["status"] == s for r in rows) for s in ("ok", "error", "already_imported")}
    return {"rows": out, "total": len(rows), **count, "can_import": not count["error"] and count["ok"] > 0,
            "_plan": [r for r in rows if r["status"] == "ok"]}


def run(prop: dict, text: str, *, kyc_days: Optional[int], actor: dict) -> dict:
    """Imports the whole file, or nothing when any row has a problem. Returns the new residents too."""
    result = check(prop, text)
    plan = result.pop("_plan")
    if result["error"]:
        raise BadRequestError(f"{result['error']} row(s) have problems, so nothing was imported. Check the file again to see them.")
    due = (datetime.now(timezone.utc) + timedelta(days=kyc_days)).isoformat() if kyc_days else None
    made: list[dict] = []
    for start in range(0, len(plan), BATCH):
        batch = [repo.new_resident(
            company_id=prop["company_id"], property_id=prop["id"], property_name=prop.get("name", ""),
            full_name=r["full_name"], phone=r["phone"], email=r["email"],
            extra={"monthly_rent": r["monthly_rent"], "security_deposit": r["security_deposit"],
                   "deposit_received": r["security_deposit"], "check_in_date": r["check_in_date"],
                   "rent_due_day": r["rent_due_day"], "kyc_due_at": due, "room_id": r["room_id"], "bed_id": r["bed_id"],
                   "import_key": import_key(prop["id"], r["phone"])}) for r in plan[start:start + BATCH]]

        def body(txn, batch=batch):
            repo._open_property(txn, prop["id"])
            docs, ops = [], []
            for new in batch:
                doc, more = repo.plan_onboard(txn, new, actor)
                docs.append(doc)
                ops += more
            repo._apply(txn, ops)
            for doc in docs:
                repo.write_audit("RESIDENT_ONBOARDED", company_id=doc["company_id"], resource_id=doc["id"], actor=actor,
                                 details={"property_id": doc["property_id"], "bed_id": doc.get("bed_id"), "imported": True}, txn=txn)
                if doc.get("deposit_ledger_started"):
                    repo.write_audit("DEPOSIT_RECEIVED", company_id=doc["company_id"], resource_id=doc["id"], actor=actor,
                                     details={"amount": doc["security_deposit"], "deposit_held": doc["security_deposit"]}, txn=txn)
            return docs

        try:
            made += repo.run_txn(body)
        except (BadRequestError, ConflictError) as e:
            first = plan[start]["row"]
            raise BadRequestError(f"{len(made)} of {len(plan)} residents were added, then rows from {first} on stopped: {e}. "
                                  "Check the file again and import it: the ones already added are skipped.")
    repo.write_audit("RESIDENTS_IMPORTED", company_id=prop["company_id"], resource_id=prop["id"], actor=actor,
                     details={"imported": len(made), "skipped": result["already_imported"], "kyc_deadline_days": kyc_days})
    result.update(imported=len(made), skipped=result["already_imported"])
    return {**result, "residents": made}


def template(prop: dict) -> str:
    """The column names and two made-up example rows using this PG's own rooms."""
    rooms = [r.get("room_number") for r in repo.list_rooms(prop["id"])] or ["101"]
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(COLUMNS)
    w.writerow(["Example Resident One", "9876500001", "one@example.com", rooms[0], "", "8000", "10000", "01-04-2024", "5"])
    w.writerow(["Example Resident Two", "9876500002", "", rooms[-1], "", "7500", "", "2024-05-15", ""])
    return out.getvalue()

