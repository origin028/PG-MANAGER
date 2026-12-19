"""Reading the serving times people type for a meal. Plain Python, so both data backends can use it."""
import re
from datetime import time
from typing import Optional

from app.core.exceptions import BadRequestError

MEALS = ("BREAKFAST", "LUNCH", "DINNER")
DAYS = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
DEFAULT_WINDOWS = {"BREAKFAST": (time(7, 0), time(10, 0)), "LUNCH": (time(12, 0), time(15, 0)), "DINNER": (time(19, 30), time(22, 30))}


def parse_time(text: Optional[str]) -> Optional[time]:
    """"07:30 AM", "7.30am", "7 pm", "13:30" or "13:30:00"; None for anything else."""
    m = re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?(?::\d{2})?\s*([AP])?(?:\.?M\.?)?", (text or "").strip().upper())
    if not m or not (m[2] or m[3]):
        return None
    hour = int(m[1])
    if m[3]:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if m[3] == "P" else 0)
    return time(hour, int(m[2] or 0)) if hour < 24 and int(m[2] or 0) < 60 else None


def tidy_times(meal: str, start: Optional[str], end: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """The times a person typed, as "07:30 AM". Refuses ones that cannot be read or would mean the meal is
    never served, instead of quietly using the usual hours or closing the meal."""
    out = []
    for label, text in (("From", start), ("To", end)):
        t = parse_time(text)
        if t is None and (text or "").strip():
            raise BadRequestError(f"Write the '{label}' time like 07:30 AM.")
        out.append(t)
    usual = DEFAULT_WINDOWS.get(meal)
    opens, closes = out[0] or (usual and usual[0]), out[1] or (usual and usual[1])
    if opens and closes and closes != time(0) and closes <= opens:
        raise BadRequestError(f"{meal.capitalize()} would end at {closes:%I:%M %p}, before it starts at {opens:%I:%M %p}. Check both times.")
    return tuple(t.strftime("%I:%M %p") if t else None for t in out)
