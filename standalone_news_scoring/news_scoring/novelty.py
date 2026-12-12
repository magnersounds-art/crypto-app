"""Novelty (0-10): is this genuinely new information?

Needs earlier coverage to judge properly.  The caller may supply ``history``
(earlier articles, same dict shape as inputs).  Without it the score can never
reach 10 and the limitation is stated in the evidence.
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from . import config as C
from .articles import Article
from .clustering import relation
from .models import ComponentResult

NAME = "novelty"
MAX = C.MAX_POINTS[NAME]


def _new_facts(rep: Article, matched: List[Article], s: C.Settings) -> List[str]:
    facts = []
    hist_amounts = [x for h in matched for x in h.features.amounts]
    for x in rep.features.amounts:
        if not any(abs(x - y) <= s.amount_tolerance * max(x, y) for y in hist_amounts):
            facts.append("new amount $%s" % format(int(x), ","))
    new_actions = rep.features.actions - frozenset(a for h in matched for a in h.features.actions)
    if new_actions:
        facts.append("new development (%s)" % ", ".join(sorted(new_actions)))
    hist_ents = {e for h in matched for e in h.analysis.entity_ids}
    new_ents = [e for e in rep.analysis.entity_ids if e not in hist_ents]
    if new_ents:
        facts.append("new entity (%s)" % ", ".join(new_ents))
    if rep.analysis.primary.id not in ("unclassified", "routine") and \
            rep.analysis.primary.id not in {h.analysis.primary.id for h in matched}:
        facts.append("new event type (%s)" % rep.analysis.primary.id)
    return facts


def score_novelty(members: List[Article], rep: Article, history: Optional[List[Article]],
                  earliest: Optional[datetime], now: datetime, s: C.Settings) -> ComponentResult:
    ev, details = [], {}
    history = history or []
    supplied = len(history) > 0
    details["history_supplied"] = supplied
    member_urls = {m.norm_url for m in members if m.norm_url}
    matched: List[Article] = []
    for h in history:
        if h.norm_url and h.norm_url in member_urls:
            continue
        if earliest is not None and h.pub_dt is not None and h.pub_dt > earliest:
            continue
        if any(relation(h.features, m.features, s).verdict == "same" for m in members):
            matched.append(h)
    recycled = [m for m in members if m.analysis.cues["recycled"]]
    details["matched_history"] = [h.title for h in matched]

    if matched:
        facts = _new_facts(rep, matched, s)
        titles = "; ".join("%r (%s)" % (h.title, h.publisher.display) for h in matched[:3])
        ev.append("Matches earlier coverage: %s." % titles)
        if recycled:
            pts, status = C.NOVELTY_RECYCLED_MATCH, "recycled_match"
            ev.append("Recycled wording (%r) and nothing new beyond earlier coverage." % recycled[0].analysis.cue_evidence["recycled"])
        elif facts:
            pts, status = C.NOVELTY_FOLLOW_UP, "follow_up_new_facts"
            ev.append("Follow-up adding new facts: %s." % "; ".join(facts))
        else:
            pts, status = C.NOVELTY_REPEAT, "repeat_no_new_facts"
            ev.append("Repeats earlier coverage with no new amount, development, entity or event type.")
        details["new_facts"] = facts
    elif recycled:
        pts, status = C.NOVELTY_RECYCLED_CUE, "recycled_cue"
        ev.append("Recycled-story wording (%r); no earlier coverage supplied to confirm." % recycled[0].analysis.cue_evidence["recycled"])
    elif supplied:
        pts, status = C.NOVELTY_NEW_VERIFIED, "new_verified"
        ev.append("No match among %d supplied earlier article(s): treated as a new event." % len(history))
    else:
        pts, status = C.NOVELTY_NEW_UNVERIFIED, "new_unverified"
        ev.append("LIMITATION: no history supplied, so newness could not be checked against earlier coverage; maximum is %d, not %d." % (
            C.NOVELTY_NEW_UNVERIFIED, C.NOVELTY_NEW_VERIFIED))

    cap = None
    if earliest is None:
        cap, why = C.NOVELTY_CAP_UNDATED, "no valid publication time, so the age of the story is unknown"
    else:
        age_h = max(0.0, (now - earliest).total_seconds() / 3600.0)
        if age_h > 48:
            cap, why = C.NOVELTY_CAP_OVER_48H, "story is %.1f hours old (>48h)" % age_h
        elif age_h > 24:
            cap, why = C.NOVELTY_CAP_OVER_24H, "story is %.1f hours old (>24h)" % age_h
    if cap is not None and pts > cap:
        ev.append("Age cap: novelty limited to %d because %s." % (cap, why))
        pts = cap
    details["status"] = status
    return ComponentResult(NAME, pts, MAX, ev, details)
