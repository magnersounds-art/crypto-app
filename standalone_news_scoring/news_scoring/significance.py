"""Significance (0-30): what actually happened."""
from __future__ import annotations

from . import config as C
from .events import EventAnalysis
from .models import ComponentResult

NAME = "significance"
MAX = C.MAX_POINTS[NAME]


def score_significance(a: EventAnalysis) -> ComponentResult:
    ev = []
    details = {"event_class": a.primary.id, "routine": a.is_routine, "analysed_headline": a.title}

    if a.is_routine:
        pts = C.ROUTINE_BASE + (C.ROUTINE_MAJOR_ENTITY_BONUS if a.major_entity else 0)
        pts = min(pts, C.ROUTINE_SIGNIFICANCE_CAP)
        ev.append("Routine reporting: %s." % a.routine_reason)
        ev.append("Routine stories are capped at %d significance points; awarded %d." % (C.ROUTINE_SIGNIFICANCE_CAP, pts))
        details["cap_applied"] = True
        return ComponentResult(NAME, pts, MAX, ev, details)

    p = a.primary
    pts = p.base
    if p.id == "unclassified":
        ev.append("No recognised event pattern in the headline: base %d." % p.base)
    else:
        note = (" [%s]" % p.scale_note) if p.scale_note else ""
        ev.append("Event class: %s (base %d, matched %r)%s." % (p.label, p.base, p.snippet, note))
    others = [m for m in a.matches if m.id != p.id]
    if others:
        ev.append("Other patterns also matched (not additive): " +
                  ", ".join("%s(%d)" % (m.id, m.base) for m in others) + ".")

    if a.major_actor:
        pts += C.MAJOR_ACTOR_BONUS
        ev.append("+%d major actor named: %s." % (C.MAJOR_ACTOR_BONUS,
                  ", ".join(e.id for e in a.entities if e.kind in ("institution", "exchange", "regulator", "central_bank", "government"))))
    if a.cues["first"]:
        pts += C.FIRST_CUE_BONUS
        ev.append("+%d first/record/landmark wording (%r)." % (C.FIRST_CUE_BONUS, a.cue_evidence["first"]))
    if p.id != "security_exploit":
        for threshold, bonus in C.SIG_AMOUNT_BONUS:
            if a.max_amount >= threshold:
                pts += bonus
                ev.append("+%d stated amount of about $%s%s." % (
                    bonus, format(int(a.max_amount), ","), " (from summary)" if a.amounts_from_summary else ""))
                break
    else:
        ev.append("Security loss is already reflected in the base score (no separate amount bonus).")
    if a.cues["speculative"]:
        pts -= C.SIG_SPECULATIVE_PENALTY
        ev.append("-%d speculative/unconfirmed wording (%r)." % (C.SIG_SPECULATIVE_PENALTY, a.cue_evidence["speculative"]))

    raw = pts
    pts = max(0, min(MAX, pts))
    if raw != pts:
        ev.append("Clamped from %d to %d (range 0-%d)." % (raw, pts, MAX))
    details["raw_points"] = raw
    return ComponentResult(NAME, pts, MAX, ev, details)
