"""Recency (0-10): age of the story's earliest valid publication time."""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import List, Optional, Tuple

from . import config as C
from .articles import Article
from .models import ComponentResult

NAME = "recency"
MAX = C.MAX_POINTS[NAME]


def earliest_valid(members: List[Article]) -> Optional[datetime]:
    ds = [a.pub_dt for a in members if a.pub_dt is not None]
    return min(ds) if ds else None


def score_recency(members: List[Article], now: datetime, s: C.Settings) -> Tuple[ComponentResult, str, Optional[float]]:
    """Return (component, window_status, age_hours).

    window_status: 'in_window' | 'outside_window' | 'unknown_date'.
    The EARLIEST valid time is used so that late syndicated copies cannot
    refresh an old story's clock.
    """
    earliest = earliest_valid(members)
    statuses = Counter(a.date_status for a in members)
    desc = ", ".join("%s x%d" % (k, v) for k, v in sorted(statuses.items()))
    if earliest is None:
        ev = ["No valid publication time (%s): recency is 0. An unknown time is never treated as newly published." % desc]
        return ComponentResult(NAME, 0, MAX, ev, {"date_statuses": dict(statuses), "age_hours": None}), "unknown_date", None
    age_h = max(0.0, (now - earliest).total_seconds() / 3600.0)
    pts = 0
    for limit, val in C.RECENCY_STEPS:
        if age_h <= limit:
            pts = val
            break
    if age_h > s.window_hours:
        pts = 0
    ev = ["Earliest valid publication time %s is %.2f hours before now (%s)." % (earliest.isoformat(), age_h, now.isoformat())]
    if age_h > s.window_hours:
        ev.append("Older than the %g-hour window: recency 0." % s.window_hours)
    else:
        ev.append("Within the %g-hour window: %d point(s) from the age table." % (s.window_hours, pts))
    invalid = sum(v for k, v in statuses.items() if k != "valid")
    if invalid:
        ev.append("%d article(s) had missing/invalid times (%s) and were ignored for recency." % (invalid, desc))
    window = "in_window" if age_h <= s.window_hours else "outside_window"
    return ComponentResult(NAME, pts, MAX, ev, {"date_statuses": dict(statuses), "age_hours": round(age_h, 4)}), window, age_h
