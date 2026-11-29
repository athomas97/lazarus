"""Plain-code time handling: natural-language times, quiet hours, preference schedules. No AI involved.

All datetimes that are stored or compared are timezone-aware. Local wall-clock times are resolved through
zoneinfo, so daylight saving changes never shift a call.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from orchestrator.models import CallPreference, WEEKDAYS

_DAY_NAMES = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
              "mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}


class TimeParseError(ValueError):
    """The text could not be turned into one exact time. The message is safe to say to the AI."""


def tz_of(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def parse_hhmm(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))


def at_local(day: date, hhmm: str, tz: ZoneInfo) -> datetime:
    """Local wall-clock time on `day`, as an aware datetime. A time skipped by DST resolves forward."""
    t = parse_hhmm(hhmm)
    naive = datetime.combine(day, t)
    local = naive.replace(tzinfo=tz)
    # Round-trip through UTC: a nonexistent local time (spring forward) lands on the real instant after the gap.
    return local.astimezone(timezone.utc).astimezone(tz)


# ---------------------------------------------------------------- quiet hours


def is_quiet(when: datetime, tz: ZoneInfo, start: str, end: str) -> bool:
    """True if `when`, in the employee's timezone, is inside the quiet window (which may cross midnight)."""
    local = when.astimezone(tz).time().replace(second=0, microsecond=0)
    s, e = parse_hhmm(start), parse_hhmm(end)
    return (local >= s or local < e) if s > e else (s <= local < e)


def next_allowed(when: datetime, tz: ZoneInfo, start: str, end: str) -> datetime:
    """The first moment at or after `when` that is outside quiet hours."""
    if not is_quiet(when, tz, start, end):
        return when
    local = when.astimezone(tz)
    day = local.date()
    if parse_hhmm(start) > parse_hhmm(end) and local.time() >= parse_hhmm(start):
        day += timedelta(days=1)  # evening part of the window: allowed again tomorrow morning
    return at_local(day, end, tz)


# ---------------------------------------------------------------- natural-language times

_REL_RE = re.compile(r"\bin\s+(?:(\d+|an?|half an?)\s*(?:and a half\s*)?)(hours?|hrs?|minutes?|mins?)\b")
_CLOCK_RE = re.compile(
    r"(?:\bat\s+|\b)(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?(?=\W|$)"
)


def parse_when(text: str, now: datetime, tz: ZoneInfo) -> datetime:
    """Resolve phrases like 'tomorrow at 10', 'today 3pm', 'monday at 9:30', 'in 2 hours' to an exact aware datetime.

    A bare hour with no am/pm is read as business hours: 7-11 is morning, 12 is noon, 1-6 is afternoon.
    Raises TimeParseError if the phrase is ambiguous or unknown. Past/quiet-hour checks are the caller's job.
    """
    raw = text.strip()
    t = raw.lower().replace(",", " ")
    if not t:
        raise TimeParseError("No time was given.")
    try:  # exact ISO datetimes pass straight through
        iso = datetime.fromisoformat(raw)
        return (iso if iso.tzinfo else iso.replace(tzinfo=tz)).astimezone(tz)
    except ValueError:
        pass

    local_now = now.astimezone(tz)
    m = _REL_RE.search(t)
    if m:
        qty = {"a": 1, "an": 1, "half a": 0.5, "half an": 0.5}.get(m.group(1)) or float(m.group(1))
        unit = timedelta(hours=1) if m.group(2).startswith(("h")) else timedelta(minutes=1)
        return (now + qty * unit).astimezone(tz).replace(second=0, microsecond=0)

    day: date | None = None
    if "tomorrow" in t:
        day = local_now.date() + timedelta(days=1)
    elif "today" in t or "tonight" in t:
        day = local_now.date()
    else:
        for name, idx in _DAY_NAMES.items():
            if re.search(rf"\b{name}\b", t):
                ahead = (idx - local_now.weekday()) % 7
                day = local_now.date() + timedelta(days=ahead or 7)  # a bare weekday means the next one
                break

    hhmm: tuple[int, int] | None = None
    if re.search(r"\bnoon\b", t):
        hhmm = (12, 0)
    elif re.search(r"\bmidnight\b", t):
        hhmm = (0, 0)
    else:
        for cm in _CLOCK_RE.finditer(t):
            hour, minute, mer = int(cm.group(1)), int(cm.group(2) or 0), (cm.group(3) or "").replace(".", "")
            if cm.group(2) is None and not mer and not re.search(r"\bat\s+" + cm.group(1) + r"\b", t):
                continue  # a lone number that isn't "at N" is not a time (e.g. a date)
            if not (0 <= minute < 60) or hour > 24 or (mer and not 1 <= hour <= 12):
                raise TimeParseError(f"'{cm.group(0).strip()}' is not a valid time.")
            if mer == "pm" and hour != 12:
                hour += 12
            elif mer == "am" and hour == 12:
                hour = 0
            elif not mer and cm.group(2) is None and hour < 7:
                hour += 12  # "at 3" means 3 p.m.
            hhmm = (hour % 24, minute)
            break
    if hhmm is None:
        raise TimeParseError("I couldn't find a clock time. Ask for a specific time, like 'tomorrow at 10 a.m.'")
    if day is None:  # "at 3": today if still ahead, otherwise tomorrow
        day = local_now.date()
        if at_local(day, f"{hhmm[0]:02d}:{hhmm[1]:02d}", tz) <= local_now:
            day += timedelta(days=1)
    return at_local(day, f"{hhmm[0]:02d}:{hhmm[1]:02d}", tz)


def say_time(when: datetime, tz: ZoneInfo, now: datetime | None = None) -> str:
    """A spoken-friendly form, like 'tomorrow at 10 a.m.' or 'Friday at 3:30 p.m.'."""
    local = when.astimezone(tz)
    today = (now or datetime.now(timezone.utc)).astimezone(tz).date()
    hour12 = local.hour % 12 or 12
    clock = f"{hour12}" + (f":{local.minute:02d}" if local.minute else "") + (" a.m." if local.hour < 12 else " p.m.")
    delta = (local.date() - today).days
    if delta == 0:
        label = "today"
    elif delta == 1:
        label = "tomorrow"
    elif 1 < delta < 7:
        label = local.strftime("%A")
    else:
        label = local.strftime("%A %B ") + str(local.day)
    return f"{label} at {clock}"


# ---------------------------------------------------------------- preference schedule


def preference_due(pref: CallPreference, now: datetime, grace: timedelta) -> datetime | None:
    """The slot (as aware UTC) this preference should be called for right now, or None.

    A slot is due once its local time has passed, but only for `grace` afterwards, so a restart at noon
    never fires the morning call. `last_called_for` (stored on the preference) stops a second call.
    """
    tz = tz_of(pref.timezone)
    local_now = now.astimezone(tz)
    if WEEKDAYS[local_now.weekday()] not in pref.days:
        return None
    slot = at_local(local_now.date(), pref.time, tz)
    if not (slot <= local_now < slot + grace):
        return None
    return slot.astimezone(timezone.utc)
