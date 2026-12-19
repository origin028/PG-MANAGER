"""Meal passes for DATA_BACKEND=firestore: the same rotating signed QR and the same checks as
services/meal_service.py, which cannot be imported here because it needs SQLAlchemy."""
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

import jwt

from app.core.config import settings
from app.core.exceptions import BadRequestError
from app.firestore_db import repo
from app.firestore_db.client import db
from app.firestore_db.fsutil import run_transaction

MEALS = ("BREAKFAST", "LUNCH", "DINNER")
DEFAULT_WINDOWS = {"BREAKFAST": (time(7, 0), time(10, 0)), "LUNCH": (time(12, 0), time(15, 0)), "DINNER": (time(19, 30), time(22, 30))}
DAYS = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
INVALID = "Not a valid Smart Group PGs meal pass."


def local(now: Optional[datetime] = None) -> datetime:
    return (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(settings.PG_TIMEZONE))


@dataclass(frozen=True)
class MealWindow:
    meal: str
    start: datetime
    end: datetime


def _parse(t: Optional[str]) -> Optional[time]:
    """"07:30 AM", "7.30am", "7 pm", "13:30" or "13:30:00"; None for anything else."""
    m = re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?(?::\d{2})?\s*([AP])?(?:\.?M\.?)?", (t or "").strip().upper())
    if not m or not (m[2] or m[3]):
        return None
    hour = int(m[1])
    if m[3]:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if m[3] == "P" else 0)
    return time(hour, int(m[2] or 0)) if hour < 24 and int(m[2] or 0) < 60 else None


def tidy_times(meal: str, start: Optional[str], end: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """The times a person typed, as "07:30 AM". Raises BadRequestError for ones that cannot be read or would
    leave the meal never being served, which used to be ignored or close the meal without a word."""
    out = []
    for label, text in (("From", start), ("To", end)):
        t = _parse(text)
        if t is None and (text or "").strip():
            raise BadRequestError(f"Write the '{label}' time like 07:30 AM.")
        out.append(t)
    usual = DEFAULT_WINDOWS.get(meal)
    opens, closes = out[0] or (usual and usual[0]), out[1] or (usual and usual[1])
    if opens and closes and closes != time(0) and closes <= opens:
        raise BadRequestError(f"{meal.capitalize()} would end at {closes:%I:%M %p}, before it starts at {opens:%I:%M %p}. Check both times.")
    return tuple(t.strftime("%I:%M %p") if t else None for t in out)


def current_meal(property_id: str, now: Optional[datetime] = None) -> tuple[Optional[MealWindow], Optional[MealWindow]]:
    """(meal being served now, next meal today), from the home's menu timings plus a short grace period."""
    now = local(now)
    today = {str(m.get("meal_type")).upper(): m for m in repo.list_food_menu(property_id)
             if str(m.get("day_of_week")).upper() == DAYS[now.weekday()] and m.get("is_active", True)}
    grace = timedelta(minutes=settings.MEAL_GRACE_MINUTES)
    windows = []
    for meal in MEALS:
        item = today.get(meal) or {}
        start = _parse(item.get("start_time")) or DEFAULT_WINDOWS[meal][0]
        end = _parse(item.get("end_time")) or DEFAULT_WINDOWS[meal][1]
        last_day = now.date() + timedelta(days=1) if end <= start else now.date()  # "to 12:00 AM" runs up to midnight
        windows.append(MealWindow(meal, datetime.combine(now.date(), start, now.tzinfo) - grace,
                                  datetime.combine(last_day, end, now.tzinfo) + grace))
    current = next((w for w in windows if w.start <= now <= w.end), None)
    upcoming = next((w for w in windows if w.start > now), None)
    if current is None and settings.MEAL_DEMO_OPEN and not settings.is_production:
        current = MealWindow(upcoming.meal if upcoming else "DINNER", now - timedelta(hours=1), now + timedelta(hours=1))
    return current, upcoming


def issue_pass(resident: dict, meal: str, day: date, now: Optional[datetime] = None) -> tuple[str, int]:
    now, ttl = now or datetime.now(timezone.utc), settings.MEAL_PASS_TTL_SECONDS
    token = jwt.encode(
        {"type": "meal_pass", "rid": resident["id"], "pid": resident["property_id"], "meal": meal, "d": day.isoformat(),
         "iat": now, "exp": now + timedelta(seconds=ttl), "jti": uuid.uuid4().hex},
        settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM,
    )
    return token, ttl


def _serving_ref(resident_id: str, day: date, meal: str):
    return db().collection("meal_servings").document(f"{resident_id}_{day.isoformat()}_{meal}")


def served_at(resident_id: str, day: date, meal: str) -> Optional[str]:
    return (_serving_ref(resident_id, day, meal).get().to_dict() or {}).get("served_at")


@dataclass
class ScanResult:
    status: str  # SERVED | ALREADY_SERVED | EXPIRED | INVALID | WRONG_HOME | NOT_ACTIVE | NOT_SERVING_NOW | WRONG_MEAL
    message: str
    resident: Optional[dict] = None
    meal: Optional[str] = None
    served_at: Optional[str] = None


def scan(token: str, *, company_id: str, homes: set[str], served_by: str, now: Optional[datetime] = None) -> ScanResult:
    """Checks a meal pass and records the serving exactly once. `homes` are the homes this scanner may serve."""
    now = now or datetime.now(timezone.utc)
    try:
        # The signature is always verified; expiry is checked below against the same clock as the meal window.
        claims = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM],
                            options={"require": ["exp", "type", "rid", "meal", "d"], "verify_exp": False})
    except jwt.PyJWTError:
        return ScanResult("INVALID", INVALID)
    if claims.get("type") != "meal_pass":
        return ScanResult("INVALID", INVALID)
    if now.timestamp() > float(claims["exp"]):
        return ScanResult("EXPIRED", "This pass has expired. Ask them to reopen the meal pass.")

    resident = repo.get_resident(str(claims["rid"]))
    if not resident or resident.get("company_id") != company_id:  # another company's resident: reveal nothing
        return ScanResult("INVALID", "Resident not found.")
    if resident["property_id"] not in homes:
        return ScanResult("WRONG_HOME", "This resident does not live in this home.", resident)
    user = repo.get_user(resident["user_id"]) if resident.get("user_id") else None
    if resident.get("status") not in ("ACTIVE", "NOTICE_PERIOD") or not user or not user.get("is_active", True):
        return ScanResult("NOT_ACTIVE", "This person is not an active resident.", resident)
    current = current_meal(resident["property_id"], now)[0] if repo.get_kitchen_settings(resident["property_id"]).get("enabled") else None
    if current is None:
        return ScanResult("NOT_SERVING_NOW", "No meal is being served right now.", resident)
    day, meal = local(now).date(), current.meal
    if claims["meal"] != meal or claims["d"] != day.isoformat():
        return ScanResult("WRONG_MEAL", f"This pass is for {str(claims['meal']).lower()}, not {meal.lower()}.", resident)

    serving, feed = _serving_ref(resident["id"], day, meal), repo.meal_day_ref(resident["property_id"], day.isoformat())
    stamp = now.isoformat()

    def record(txn):
        before = serving.get(transaction=txn)
        totals = feed.get(transaction=txn).to_dict() or repo.empty_meal_day()
        if before.exists:
            return before.to_dict().get("served_at")
        totals["served"][meal] = totals["served"].get(meal, 0) + 1
        entry = {"name": resident.get("full_name"), "room": resident.get("room_number"), "meal": meal, "served_at": stamp}
        totals["recent"] = [entry] + (totals.get("recent") or [])[:24]
        txn.set(serving, {"company_id": company_id, "property_id": resident["property_id"], "resident_id": resident["id"],
                          "meal_date": day.isoformat(), "meal_type": meal, "served_at": stamp, "served_by": served_by})
        txn.set(feed, totals)
        return None

    earlier = run_transaction(record)
    if earlier:
        return ScanResult("ALREADY_SERVED", f"Already had {meal.lower()} today.", resident, meal, earlier)
    return ScanResult("SERVED", f"Enjoy your {meal.lower()}!", resident, meal, stamp)
