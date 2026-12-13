"""Evaluate structured weekly opening hours in the restaurant's local timezone."""

from datetime import datetime
from zoneinfo import ZoneInfo

from schemas import OpeningInterval, Weekday

TAIPEI = ZoneInfo("Asia/Taipei")
WEEKDAYS: tuple[Weekday, ...] = (
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
)


def local_time(at: datetime) -> datetime:
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return at.astimezone(TAIPEI)


def scheduled_open(
    schedule: dict[Weekday, list[OpeningInterval]] | None, at: datetime,
) -> bool | None:
    """Return confirmed open, confirmed closed, or unknown at the supplied instant."""
    local = local_time(at)
    if not schedule:
        return None
    today = schedule.get(WEEKDAYS[local.weekday()])
    previous = schedule.get(WEEKDAYS[(local.weekday() - 1) % 7])
    clock = f"{local.hour:02d}:{local.minute:02d}"
    if today is not None and any(
        interval.start <= clock and (interval.end < interval.start or clock < interval.end)
        for interval in today
    ):
        return True
    if previous is not None and any(
        clock < interval.end < interval.start for interval in previous
    ):
        return True
    # A missing previous day can still contribute an overnight interval.
    return False if today is not None and previous is not None else None
