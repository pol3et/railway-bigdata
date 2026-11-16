from datetime import datetime
import pytest


def dt(value):
    return datetime.fromisoformat(value)


@pytest.mark.parametrize("cursor,now,expected", [
    ("2026-11-17T10:30:00Z", "2026-11-17T10:29:59Z", None),
    ("2026-11-17T10:30:00Z", "2026-11-17T10:30:00Z", ("2026-11-17T10:30:00Z", "2026-11-17T22:30:00Z", 0)),
    ("2026-11-15T10:30:00Z", "2026-11-17T11:00:00Z", ("2026-11-17T10:30:00Z", "2026-11-17T22:30:00Z", 4)),
    ("2026-03-28T22:30:00Z", "2026-03-29T09:30:00Z", ("2026-03-29T09:30:00Z", "2026-03-29T21:30:00Z", 1)),
    ("2026-10-24T21:30:00Z", "2026-10-25T10:30:00Z", ("2026-10-25T10:30:00Z", "2026-10-25T22:30:00Z", 1)),
    ("2028-02-28T22:30:00Z", "2028-03-01T10:30:00Z", ("2028-03-01T10:30:00Z", "2028-03-01T22:30:00Z", 3)),
    ("2026-11-17T22:30:00Z", "2026-11-17T10:00:00Z", None),
])
def test_calendar_latest_window_and_exact_missed_count(cursor, now, expected):
    from railway_engine.refresh.schedule import due_window
    result = due_window(dt(cursor), dt(now))
    assert result == (None if expected is None else (dt(expected[0]), dt(expected[1]), expected[2]))


@pytest.mark.parametrize("value", ["2026-11-17T10:30:00", "2026-11-17T10:31:00Z"])
def test_reject_naive_or_corrupt_cursor(value):
    from railway_engine.refresh.schedule import due_window
    with pytest.raises(ValueError):
        due_window(dt(value), dt("2026-11-17T22:30:00Z"))


def test_setup_uses_next_future_slot():
    from railway_engine.refresh.schedule import next_window
    assert next_window(dt("2026-11-17T10:30:00Z")) == dt("2026-11-17T22:30:00Z")


@pytest.mark.parametrize("timezone,times", [("Unknown", ("11:30", "23:30")), ("Europe/Brussels", ("02:30",))])
def test_unsupported_schedules_refused(timezone, times):
    from railway_engine.refresh.schedule import due_window
    with pytest.raises(ValueError):
        due_window(dt("2026-11-17T10:30:00Z"), dt("2026-11-17T22:30:00Z"), timezone, times)
