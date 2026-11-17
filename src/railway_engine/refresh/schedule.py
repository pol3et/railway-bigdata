"""Two Brussels wall-clock slots, represented and identified in UTC."""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

TIMEZONE = "Europe/Brussels"
LOCAL_TIMES = ("11:30", "23:30")


def aware(value):
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Refresh times must include a timezone")
    return value.astimezone(UTC)


def iso(value):
    return aware(value).isoformat().replace("+00:00", "Z")


def _zone(timezone, local_times):
    if timezone != TIMEZONE or tuple(local_times) != LOCAL_TIMES:
        raise ValueError("Only 11:30/23:30 Europe/Brussels is supported")
    return ZoneInfo(timezone)


def _slots(day, zone):
    return tuple(datetime.combine(day, time.fromisoformat(t), zone).astimezone(UTC)
                 for t in LOCAL_TIMES)


def next_window(now, timezone=TIMEZONE, local_times=LOCAL_TIMES):
    zone = _zone(timezone, local_times)
    now = aware(now)
    day = now.astimezone(zone).date()
    return next(s for d in (day, day + timedelta(days=1)) for s in _slots(d, zone) if s > now)


def due_window(next_due, now, timezone=TIMEZONE, local_times=LOCAL_TIMES):
    """Return latest due, next future slot, and skipped slots (excluding latest).

    Calendar ordinals keep a multi-year outage bounded and count DST days as two
    slots, even when their elapsed duration is 23 or 25 hours.
    """
    zone = _zone(timezone, local_times)
    next_due, now = aware(next_due), aware(now)
    cursor_day = next_due.astimezone(zone).date()
    cursor_slots = _slots(cursor_day, zone)
    if next_due not in cursor_slots:
        raise ValueError("Refresh cursor is not a scheduled slot")
    if now < next_due:
        return None
    today = now.astimezone(zone).date()
    due = max(s for d in (today - timedelta(days=1), today)
              for s in _slots(d, zone) if s <= now)
    due_day = due.astimezone(zone).date()
    missed = ((due_day - cursor_day).days * 2
              + _slots(due_day, zone).index(due) - cursor_slots.index(next_due))
    return due, next_window(now, timezone, local_times), missed
