"""
fng_cache.py — last-known-good store for the Alternative.me Fear & Greed series.

Purpose: when api.alternative.me is unreachable, callers can still tell the user what the
LAST SUCCESSFULLY RETRIEVED reading was — clearly labelled stale, with the time it was really
retrieved. It never fabricates a value, never refreshes the stored retrieval time on a failed
fetch, and callers must never present a cached value as a live reading.

Only series that came from a successful live response are ever written.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Same git-ignored folder the sentiment module already uses for its caches.
CACHE_PATH = Path(__file__).resolve().parent / ".cache_sentiment" / "fear_greed.json"
# Fear & Greed is published once a day. A cached reading older than this is discarded
# (reported as unavailable) rather than shown, even labelled stale.
MAX_STALE_HOURS = 48.0


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def valid_series(series: Any) -> bool:
    """True only for a non-empty list of entries holding an integer 0-100 value and a text classification."""
    if not isinstance(series, list) or not series:
        return False
    for e in series:
        try:
            v = int(e["value"])
            if not (0 <= v <= 100) or not isinstance(e["value_classification"], str):
                return False
        except (TypeError, ValueError, KeyError):
            return False
    return True


def summarise(series: List[dict]) -> Dict[str, Any]:
    """Current / previous / ~7d-ago values from an Alternative.me series (newest first) — same
    selection rules the live code paths use."""
    cur = int(series[0]["value"])
    prev = int(series[1]["value"]) if len(series) > 1 else None
    week = int(series[7]["value"]) if len(series) > 7 else (int(series[-1]["value"]) if len(series) > 1 else None)
    return {"value": cur, "label": series[0]["value_classification"], "previous": prev, "week_ago": week}


def save_last_good(series: List[dict], path: Optional[Path] = None, now: Optional[datetime] = None) -> bool:
    """Persist a series that was JUST retrieved live. Returns False (and writes nothing) if invalid or on I/O error.
    A cache failure must never break a live reading, so errors are logged, not raised."""
    if not valid_series(series):
        return False
    path = Path(path) if path else CACHE_PATH
    payload = {
        "retrieved_at": (now or _utcnow()).astimezone(timezone.utc).isoformat(),
        "source": "alternative.me",
        "data": [{"value": str(e["value"]), "value_classification": e["value_classification"],
                  "timestamp": str(e.get("timestamp", ""))} for e in series],
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".fng_", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        os.replace(tmp, path)          # atomic: a crash mid-write cannot leave a half-written cache
        return True
    except Exception as e:
        logger.warning("Fear & Greed cache write failed: %s", e)
        return False


def load_last_good(path: Optional[Path] = None, now: Optional[datetime] = None,
                   max_age_hours: float = MAX_STALE_HOURS) -> Optional[Dict[str, Any]]:
    """Return the last-known-good reading, or None if there is none / it is unreadable / it is too old.

    The result's ``retrieved_at`` is the ORIGINAL retrieval time (never "now"), ``age_hours`` is how old that is,
    and ``stale`` is always True — anything returned from here is, by definition, not a live reading.
    """
    path = Path(path) if path else CACHE_PATH
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        series = raw["data"]
        retrieved = datetime.fromisoformat(raw["retrieved_at"])
        if retrieved.tzinfo is None or not valid_series(series):
            return None
        age_h = ((now or _utcnow()) - retrieved).total_seconds() / 3600.0
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if age_h < -0.1 or age_h > max_age_hours:      # future-dated (clock problem) or too old: do not use
        return None
    out = summarise(series)
    reading_date = None
    try:
        reading_date = datetime.fromtimestamp(int(series[0].get("timestamp")), timezone.utc).date().isoformat()
    except (TypeError, ValueError, OSError, OverflowError):
        pass
    out.update({"stale": True, "retrieved_at": retrieved.astimezone(timezone.utc).isoformat(),
                "age_hours": round(max(0.0, age_h), 1), "reading_date": reading_date, "source": "alternative.me (cached)"})
    return out


def describe(last: Dict[str, Any]) -> str:
    """One-line human text for a cached reading — always says it is stale and when it was retrieved."""
    when = last["retrieved_at"][:16].replace("T", " ") + " UTC"
    return (f"last known reading {last['value']} ({last['label']}), retrieved {when} "
            f"({last['age_hours']:.1f}h ago) — STALE, not a live reading")
