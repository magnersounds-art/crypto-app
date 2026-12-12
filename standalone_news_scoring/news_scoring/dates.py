"""Safe publication-time parsing.  Never guesses."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

STATUS_VALID, STATUS_MISSING, STATUS_INVALID, STATUS_NAIVE, STATUS_FUTURE = (
    "valid", "missing", "invalid", "naive_timezone", "future")


def parse_pub_dt(value, now: datetime, future_tolerance_minutes: float = 5.0) -> Tuple[Optional[datetime], str]:
    """Return (UTC datetime or None, status).

    * missing (None/'')                      -> status 'missing'
    * unparseable / wrong type / bool / NaN  -> 'invalid'
    * timezone-less datetime or string       -> 'naive_timezone' (NOT assumed UTC)
    * later than now + tolerance             -> 'future'
    Only a 'valid' status yields a datetime.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, STATUS_MISSING
    dt = None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        s = value.strip()
        if s.endswith(("Z", "z")):
            s = s[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            return None, STATUS_INVALID
    else:
        return None, STATUS_INVALID
    try:
        if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
            return None, STATUS_NAIVE
        dt = dt.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None, STATUS_INVALID
    if dt > now + timedelta(minutes=future_tolerance_minutes):
        return None, STATUS_FUTURE
    return dt, STATUS_VALID
