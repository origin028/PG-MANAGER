"""The PG's own calendar. Servers run on UTC, where the day (and month) changes 5.5 hours late for India,
so anything the owner or a resident calls "today" or "this month" is worked out here."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.core.config import settings


def tz() -> ZoneInfo:
    return ZoneInfo(settings.PG_TIMEZONE)


def today() -> date:
    return datetime.now(tz()).date()


def local(moment: datetime) -> datetime:
    """A stored time on the PG's clock. SQLite hands times back without a zone; they are UTC."""
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone(tz())


def day_start(day: date) -> datetime:
    """When a day begins at the PG, as a UTC time that can be compared with stored times."""
    return datetime.combine(day, time.min, tz()).astimezone(timezone.utc)


def day_end(day: date) -> datetime:
    """When a day is over (not included in it)."""
    return day_start(day + timedelta(days=1))
