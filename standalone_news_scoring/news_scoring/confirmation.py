"""Independent confirmation (0-10): count distinct ORIGINAL publishers.

Never counted as independent:
  * a second article from the same publisher (or ownership group)
  * a copy with hard evidence of syndication (same long URL slug on another
    domain, a canonical URL on another domain, a ``syndicated_from`` field
    naming another publisher, or attribution such as "via CoinDesk"/"according
    to The Block" naming another non-primary publisher in the cluster)
  * a publisher whose identity cannot be determined
  * an external ranking appearance (those only feed popularity)

Headline-only data cannot prove that two similar stories are independent.  A
counted publisher whose headline is near-identical to an earlier one is listed
as *possible undetected syndication* and the uncertainty is reported.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import config as C
from .articles import Article
from .models import ComponentResult
from .sources import norm_name
from .urls import domain_of, url_slug

NAME = "independent_confirmation"
MAX = C.MAX_POINTS[NAME]

ST_ORIGINAL, ST_INDEPENDENT = "original", "independent"
ST_SYNDICATED, ST_SAME_PUB, ST_UNIDENTIFIED = "syndicated_copy", "same_publisher_duplicate", "unidentified_publisher"

_ATTR_PREFIX = (r"(?:via|per|according to|reported by|reports? from|citing|as reported by|first reported by|"
                r"originally (?:published|reported) (?:by|on|in)|source:?|h/t|hat tip)")


@dataclass
class ConfirmationResult:
    ordered: List[Article]
    status: Dict[int, Tuple[str, List[str]]]
    counted: List[Article]
    original: Optional[Article]
    original_uncertain: bool
    primary_names: List[str]
    top_tier_present: bool
    n: int
    n_conservative: int
    effective_n: int
    possible_undetected: List[str]
    confidence: str
    uncertainty: List[str] = field(default_factory=list)

    @property
    def counted_names(self) -> List[str]:
        return [a.publisher.display for a in self.counted]


def _names_of(pub_articles: List[Article]) -> List[str]:
    names = set()
    for a in pub_articles:
        names.add(a.publisher.display)
        names.update(a.publisher.aliases)
        if a.source:
            names.add(a.source)
        root = domain_of(a.link).split(".")[0] if domain_of(a.link) else ""
        if len(root) >= 4:
            names.add(root)
    return sorted((n for n in names if len(n.strip()) >= 3), key=len, reverse=True)


def _own_keys(a: Article) -> set:
    keys = {norm_name(a.publisher.display), norm_name(a.source)}
    keys.update(norm_name(x) for x in a.publisher.aliases)
    dom = domain_of(a.link)
    if dom:
        keys.add(norm_name(dom))
        keys.add(norm_name(dom.split(".")[0]))
    return {k for k in keys if k}


def _copy_evidence(a: Article, pos: Dict[int, int], others: List[Article]) -> List[str]:
    reasons = []
    sa = url_slug(a.link)
    if sa:
        for o in others:
            if url_slug(o.link) == sa and domain_of(o.link) != domain_of(a.link) and pos[o.index] < pos[a.index]:
                reasons.append("same long URL slug as the earlier article on %s" % domain_of(o.link))
                break
    if a.canonical_url and domain_of(a.canonical_url) and domain_of(a.canonical_url) != domain_of(a.link):
        reasons.append("canonical URL points to another domain (%s)" % domain_of(a.canonical_url))
    if a.syndicated_from:
        sf = norm_name(a.syndicated_from)
        sf_dom = norm_name(a.syndicated_from.split("/")[0]) if "." in a.syndicated_from else ""
        own = _own_keys(a)
        if sf not in own and sf_dom not in own and not any(sf.startswith(k) or k.startswith(sf) for k in own if len(k) >= 4 and len(sf) >= 4):
            reasons.append("declares it was syndicated from %r" % a.syndicated_from)
    text = (a.title + " " + a.summary).lower()
    by_pub: Dict[str, List[Article]] = {}
    for o in others:
        if o.publisher.tier != "P" and o.publisher.id:
            by_pub.setdefault(o.publisher.id, []).append(o)
    for pid in sorted(by_pub):
        for name in _names_of(by_pub[pid]):
            n = re.escape(name.lower())
            if re.search(r"\b%s\s+(?:the\s+)?%s\b" % (_ATTR_PREFIX, n), text) or \
               re.search(r"\b%s\s+(?:reports?|reported|says|said|confirms?|confirmed)\b" % n, text):
                reasons.append("attributes the story to %s" % by_pub[pid][0].publisher.display)
                break
    return reasons


def assess_confirmation(members: List[Article], settings: C.Settings) -> ConfirmationResult:
    ordered = sorted(members, key=lambda x: x.sort_key())
    pos = {a.index: i for i, a in enumerate(ordered)}
    status: Dict[int, Tuple[str, List[str]]] = {}
    seen_groups: Dict[str, str] = {}
    counted: List[Article] = []
    unc: List[str] = []

    for a in ordered:
        pub = a.publisher
        if pub.id is None:
            status[a.index] = (ST_UNIDENTIFIED, ["no source name or usable link: publisher cannot be identified"])
            continue
        gkey = pub.group or pub.id
        if gkey in seen_groups:
            why = "same publisher" if not pub.group else "same ownership group (%s)" % pub.group
            status[a.index] = (ST_SAME_PUB, ["%s as an earlier article (%s)" % (why, seen_groups[gkey])])
            continue
        seen_groups[gkey] = pub.display
        others = [o for o in ordered if o is not a and (o.publisher.group or o.publisher.id) != gkey]
        reasons = [] if pub.tier == "P" else _copy_evidence(a, pos, others)
        if reasons:
            status[a.index] = (ST_SYNDICATED, reasons)
        else:
            counted.append(a)
            status[a.index] = (ST_ORIGINAL if not counted[:-1] else ST_INDEPENDENT, [])

    n_unident = sum(1 for v in status.values() if v[0] == ST_UNIDENTIFIED)
    if n_unident:
        unc.append("%d article(s) have no identifiable publisher and were not counted." % n_unident)

    # original
    dated = [a for a in ordered if a.pub_dt is not None]
    original, orig_unc = None, False
    if len(ordered) == 1:
        original = ordered[0] if status[ordered[0].index][0] in (ST_ORIGINAL, ST_INDEPENDENT, ST_SYNDICATED) else None
    elif dated:
        first = dated[0]
        original = first
        if status[first.index][0] in (ST_SYNDICATED, ST_SAME_PUB, ST_UNIDENTIFIED):
            cand = next((c for c in counted if c.pub_dt is not None), None)
            original, orig_unc = cand, True
            unc.append("Earliest article is flagged as a copy/duplicate; the true original may be outside the supplied data.")
        if len(dated) < len(ordered):
            orig_unc = True
            unc.append("%d undated article(s) could be earlier than the identified original." % (len(ordered) - len(dated)))
        ties = [a for a in dated if a.pub_dt == dated[0].pub_dt and a.publisher.id != dated[0].publisher.id]
        if ties:
            orig_unc = True
            unc.append("Several publishers share the earliest timestamp; the original is a deterministic tie-break, not proven.")
    else:
        orig_unc = True
        unc.append("No article has a valid publication time: the original publisher cannot be identified.")

    # possible undetected syndication (near-identical headlines)
    flagged: List[str] = []
    for i, a in enumerate(counted):
        if a.publisher.tier == "P":
            continue
        for e in counted[:i]:
            ta, te = a.features.tokens, e.features.tokens
            union = ta | te
            jac = len(ta & te) / len(union) if union else 0.0
            if a.features.key == e.features.key or jac >= settings.near_identical_jaccard:
                flagged.append(a.publisher.display)
                unc.append("%s has a headline near-identical to %s (similarity %.2f): possible undetected syndication; counted as independent unless it is a verified copy."
                           % (a.publisher.display, e.publisher.display, 1.0 if a.features.key == e.features.key else jac))
                break

    n = len(counted)
    n_cons = max(1, n - len(flagged)) if n else 0
    eff = n_cons if settings.conservative_confirmation else n
    if n <= 1:
        confidence = "not_applicable"
    elif flagged or n_unident or (len(dated) < len(ordered)):
        confidence = "medium"
    else:
        confidence = "high"
    primary = [a.publisher.display for a in counted if a.publisher.tier == "P"]
    top = any(a.publisher.tier in C.BREAKING_TOP_TIERS for a in counted)
    return ConfirmationResult(ordered, status, counted, original, orig_unc, primary, top, n, n_cons, eff,
                              flagged, confidence, unc)


def score_confirmation(res: ConfirmationResult) -> ComponentResult:
    ev = []
    n = res.effective_n
    primary = bool(res.primary_names)
    if res.n == 0:
        pts = 0
        ev.append("No identifiable independent publisher: 0 points.")
    else:
        table = C.CONFIRMATION_POINTS.get(n, 10) if n < C.CONFIRMATION_FULL_AT else 10
        pts = table
        ev.append("%d independent publisher(s) counted: %s." % (res.n, ", ".join(res.counted_names)))
        ev.append("Table: 1 publisher=2, 2=6, 3=8, 4+=10 -> %d point(s) for %d." % (table, n))
        if primary:
            pts = 10 if n >= 2 else max(table, C.PRIMARY_ALONE_POINTS)
            ev.append("Primary source present (%s): %s -> %d points." % (
                ", ".join(res.primary_names), "plus another publisher: full marks" if n >= 2 else "primary alone: minimum %d" % C.PRIMARY_ALONE_POINTS, pts))
    excluded = [(a, v) for a in res.ordered for v in [res.status[a.index]] if v[0] != ST_ORIGINAL and v[0] != ST_INDEPENDENT]
    for a, (st, why) in excluded:
        ev.append("Not counted: %s article from %s (%s) - %s." % (st.replace("_", " "), a.publisher.display, a.source or "no source", "; ".join(why)))
    if res.possible_undetected:
        ev.append("Uncertainty: possible undetected syndication by %s (conservative count %d)." % (
            ", ".join(res.possible_undetected), res.n_conservative))
    ev.append("External ranking appearances are never counted as confirmation.")
    return ComponentResult(NAME, pts, MAX, ev, {
        "independent_publishers": res.n, "conservative_count": res.n_conservative,
        "effective_count_used": res.effective_n, "confidence": res.confidence,
        "primary_source_present": primary})
