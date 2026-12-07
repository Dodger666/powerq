"""Time helpers: 5-minute slots, local/UTC conversion (DST-safe)."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

SLOT = 300  # seconds


def floor_slot(ts: float) -> int:
    ts = int(ts)
    return ts - ts % SLOT


def slot_local(slot_utc: int, tz: ZoneInfo) -> str:
    """Local wall-clock label of a slot start, `YYYY-MM-DDTHH:MM`."""
    return datetime.fromtimestamp(slot_utc, tz).strftime("%Y-%m-%dT%H:%M")


def local_to_utc(naive: datetime, tz: ZoneInfo) -> int | None:
    """Convert a naive local time to epoch seconds (fold=0).

    Returns None for wall-clock times that do not exist (spring-forward gap).
    """
    aware = naive.replace(tzinfo=tz, fold=0)
    ts = aware.timestamp()
    if datetime.fromtimestamp(ts, tz).replace(tzinfo=None) != naive:
        return None
    return int(ts)


def day_bounds_utc(day: date, tz: ZoneInfo) -> tuple[int, int]:
    """UTC epoch range [start, end) of a local calendar day."""
    start = datetime(day.year, day.month, day.day, tzinfo=tz)
    end = start + timedelta(days=1)  # wall-clock arithmetic: next local midnight
    return int(start.timestamp()), int(end.replace(tzinfo=tz).timestamp())


def local_now(now_utc: float, tz: ZoneInfo) -> datetime:
    return datetime.fromtimestamp(now_utc, tz)
