from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from schemas import OpeningInterval
from services.opening_hours import TAIPEI, WEEKDAYS, scheduled_open


@pytest.mark.parametrize(("day", "hour", "minute", "state"), [
    (30, 0, 59, True),   # Sunday's late service.
    (30, 1, 0, False),
    (30, 10, 59, False),
    (30, 11, 0, True),
    (30, 14, 0, False),
    (30, 17, 0, True),
    (30, 23, 59, True),
    (1, 0, 59, True),    # Monday night carries into Tuesday's closure.
    (1, 1, 0, False),
    (1, 12, 0, False),
    (2, 23, 59, True),  # All-day Wednesday.
])
def test_weekly_intervals(day, hour, minute, state):
    hours = {weekday: [] for weekday in WEEKDAYS}
    hours["sunday"] = [OpeningInterval(start="17:00", end="01:00")]
    hours["monday"] = [
        OpeningInterval(start="11:00", end="14:00"),
        OpeningInterval(start="17:00", end="01:00"),
    ]
    hours["wednesday"] = [OpeningInterval(start="00:00", end="24:00")]
    local = datetime(2026, 11 if day == 30 else 12, day, hour, minute, tzinfo=TAIPEI)
    assert scheduled_open(hours, local) is state
    assert scheduled_open(hours, local.astimezone(timezone.utc)) is state


def test_partial_and_unknown_schedule():
    now = datetime(2026, 11, 30, 12, tzinfo=TAIPEI)
    assert scheduled_open(None, now) is None
    assert scheduled_open({}, now) is None
    assert scheduled_open({"monday": []}, now) is None
    assert scheduled_open({"monday": [], "sunday": []}, now) is False
    assert scheduled_open({"monday": [OpeningInterval(start="11:00", end="14:00")]}, now) is True
    with pytest.raises(ValueError, match="timezone-aware"):
        scheduled_open(None, now.replace(tzinfo=None))


@pytest.mark.parametrize(("start", "end"), [
    ("24:00", "01:00"), ("17:00", "24:01"), ("7:00", "08:00"), ("07:00", "07:00"),
])
def test_invalid_intervals_are_rejected(start, end):
    with pytest.raises(ValidationError):
        OpeningInterval(start=start, end=end)
