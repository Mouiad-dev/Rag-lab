"""Small five-field UTC cron parser; day-of-week/day-of-month use Vixie OR."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


class CronInvalid(ValueError):
    """Raised when a five-field UTC cron expression is invalid."""


_FIELD_RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
_FIELD_NAMES = ("minute", "hour", "day of month", "month", "day of week")


def _parse_field(field: str, bounds: tuple[int, int], name: str) -> tuple[set[int], bool]:
    low, high = bounds
    # Vixie cron: a field that starts with "*" (including "*/n") is unrestricted.
    restricted = not field.startswith("*")
    values: set[int] = set()
    for item in field.split(","):
        if not item:
            raise CronInvalid(f"invalid {name}")
        base, slash, step_text = item.partition("/")
        if slash:
            if not step_text.isascii() or not step_text.isdigit() or int(step_text) < 1:
                raise CronInvalid(f"invalid {name} step")
            step = int(step_text)
        else:
            step = 1
        if base == "*":
            start, end = low, high
        elif "-" in base:
            pieces = base.split("-")
            if len(pieces) != 2 or not all(part.isascii() and part.isdigit() for part in pieces):
                raise CronInvalid(f"invalid {name} range")
            start, end = map(int, pieces)
            if start > end:
                raise CronInvalid(f"invalid {name} range")
        elif base.isascii() and base.isdigit():
            start = int(base)
            end = high if slash else start
        else:
            raise CronInvalid(f"invalid {name}")
        if start < low or end > high:
            raise CronInvalid(f"{name} out of range")
        for value in range(start, end + 1, step):
            values.add(0 if name == "day of week" and value == 7 else value)
    if not values:
        raise CronInvalid(f"empty {name}")
    return values, restricted


def _parse(expr: str) -> tuple[list[set[int]], list[bool]]:
    if not isinstance(expr, str):
        raise CronInvalid("cron expression must be text")
    fields = expr.split()
    if len(fields) != 5:
        raise CronInvalid("cron expression must have five fields")
    parsed = [
        _parse_field(field, bounds, name)
        for field, bounds, name in zip(fields, _FIELD_RANGES, _FIELD_NAMES, strict=True)
    ]
    return [item[0] for item in parsed], [item[1] for item in parsed]


def _matches_day(day: datetime, dom: set[int], dow: set[int], dom_restricted: bool, dow_restricted: bool) -> bool:
    # Vixie cron uses OR when both day fields are restricted, otherwise the
    # restricted field (or both wildcards) controls the match.
    if dom_restricted and dow_restricted:
        return day.day in dom or ((day.weekday() + 1) % 7) in dow
    return day.day in dom and ((day.weekday() + 1) % 7) in dow


def next_after(expr: str, t: datetime) -> datetime:
    """Return the first matching UTC minute strictly after ``t``.

    Cron expressions have five fields (minute hour day-of-month month day-of-week).
    Names, seconds and timezones are not supported. Day 0 and 7 both mean Sunday;
    when both day-of-month and day-of-week are restricted, Vixie cron's OR rule
    applies; a day field starting with ``*`` (also ``*/n``) counts as unrestricted. ``t`` must be timezone-aware UTC.
    """
    if t.tzinfo is None or t.utcoffset() != timedelta(0):
        raise ValueError("t must be timezone-aware UTC")
    values, restricted = _parse(expr)
    minute_values, hour_values, dom, months, dow = values
    start = t.astimezone(UTC).replace(second=0, microsecond=0) + timedelta(minutes=1)
    # A Gregorian leap day repeats within eight years; the search bound also
    # covers sparse month/day combinations without scanning every minute.
    last_year = start.year + 8
    day = start.date()
    while day.year <= last_year:
        if day.month in months and _matches_day(
            datetime(day.year, day.month, day.day), dom, dow, restricted[2], restricted[4]
        ):
            for hour in sorted(hour_values):
                for minute in sorted(minute_values):
                    candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)
                    if candidate >= start:
                        return candidate
        day += timedelta(days=1)
    raise CronInvalid("cron expression has no occurrence in the next eight years")
