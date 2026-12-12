"""Source credibility (0-15): tier of the best counted publisher."""
from __future__ import annotations

from . import config as C
from .confirmation import ConfirmationResult
from .models import ComponentResult

NAME = "source_credibility"
MAX = C.MAX_POINTS[NAME]
_ORDER = ["P", "1", "2", "3", "unknown"]


def score_credibility(res: ConfirmationResult) -> ComponentResult:
    ev = []
    if not res.counted:
        ev.append("No identifiable counted publisher, so no credibility can be awarded: 0 points.")
        return ComponentResult(NAME, 0, MAX, ev, {"best_tier": None})
    for a in res.counted:
        t = a.publisher.tier
        ev.append("%s: tier %s (%s) = %d points%s." % (
            a.publisher.display, t, C.TIER_LABELS[t], C.TIER_POINTS[t],
            " [matched by %s]" % a.publisher.matched_by if a.publisher.matched_by else ""))
        for note in a.publisher.notes:
            if note.startswith("feed name"):
                ev.append("Note: " + note + ".")
    best = min((a.publisher.tier for a in res.counted), key=_ORDER.index)
    pts = C.TIER_POINTS[best]
    ev.append("Story takes the best counted tier: %s = %d points. Appearing on an external ranking page adds nothing." % (best, pts))
    return ComponentResult(NAME, pts, MAX, ev, {"best_tier": best})
