"""Orchestrator: raw article dicts -> scored, classified, explained stories.

Independent of Streamlit and of the existing Crypto App.  Deterministic: the
current time is always passed in as ``now``.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from . import config as C
from .articles import Article, parse_article
from .classification import classify
from .clustering import Cluster, cluster_articles
from .confirmation import assess_confirmation, score_confirmation
from .credibility import score_credibility
from .market_impact import score_market_impact
from .models import ScoredStory, ScoringReport
from .novelty import score_novelty
from .popularity import compute_popularity
from .recency import earliest_valid, score_recency
from .significance import score_significance
from .sources import SourceRegistry

LIMITATIONS = [
    "Scores are derived from headlines (plus optional summary dollar amounts) only; article body text is not analysed.",
    "Event detection is pattern-based: unusual wording can be missed or misread, and scope is inferred from named entities.",
    "Dollar amounts are read in USD only; token-denominated amounts (e.g. '10,000 BTC') are not converted.",
    "Independence of publishers is inferred from URLs, attribution and declared syndication fields, not from article text.",
]

_STATUS_ORDER = {C.LABEL_BREAKING: 0, C.LABEL_HIGH: 1, C.LABEL_TRENDING: 2, C.LABEL_GENERAL: 3, C.LABEL_ROUTINE: 4}


def _age_text(age_hours: Optional[float]) -> str:
    if age_hours is None:
        return "publication time unknown"
    if age_hours < 1:
        return "published %d min ago" % round(age_hours * 60)
    return "published %.1f h ago" % age_hours


def _score_cluster(cluster: Cluster, now, history, registry, external_signals, s) -> Dict[str, Any]:
    members = cluster.articles
    # Representative headline = member with the strongest event evidence.
    scored = []
    for m in members:
        sig, mk = score_significance(m.analysis), score_market_impact(m.analysis)
        scored.append((sig.points + mk.points, m, sig, mk))
    best = max(scored, key=lambda t: (t[0], -members.index(t[1])))
    _, rep, sig, mkt = best

    conf = assess_confirmation(members, s)
    cred = score_credibility(conf)
    confc = score_confirmation(conf)
    rec, window, age_h = score_recency(members, now, s)
    earliest = earliest_valid(members)
    nov = score_novelty(members, rep, history, earliest, now, s)
    pop = compute_popularity(members, external_signals, registry, s)

    comps = {"significance": sig, "market_impact": mkt, "source_credibility": cred,
             "independent_confirmation": confc, "novelty": nov, "recency": rec}
    total = max(0, min(C.TOTAL_MAX_POINTS, sum(c.points for c in comps.values())))
    cls = classify(significance=sig.points, market_impact=mkt.points, novelty=nov.points,
                   is_routine=rep.analysis.is_routine, independent_publishers=conf.effective_n,
                   top_tier_source=conf.top_tier_present, popularity_score=pop["score"], settings=s)
    return dict(rep=rep, conf=conf, comps=comps, total=total, cls=cls, pop=pop, window=window,
                age_h=age_h, earliest=earliest, hist=bool(history))


def _build_story(cluster: Cluster, d: Dict[str, Any]) -> ScoredStory:
    members, rep, conf, comps, cls, pop = cluster.articles, d["rep"], d["conf"], d["comps"], d["cls"], d["pop"]
    a = rep.analysis
    orig = conf.original
    headline = orig.title if orig is not None else rep.title

    statuses = conf.status
    syndicated = sum(1 for v in statuses.values() if v[0] == "syndicated_copy")
    same_pub = sum(1 for v in statuses.values() if v[0] == "same_publisher_duplicate")

    ent_ids = sorted({e for m in members for e in m.analysis.entity_ids})
    sup_ents = sorted({e for m in members for e in m.supplied_entities})
    sup_topic = next((m.supplied_topic for m in members if m.supplied_topic), "")

    unc = list(conf.uncertainty)
    if not d["hist"]:
        unc.append("No history supplied: novelty is unverified and capped at %d." % C.NOVELTY_NEW_UNVERIFIED)
    if d["window"] == "unknown_date":
        unc.append("No valid publication time: recency is 0 and novelty is capped at %d." % C.NOVELTY_CAP_UNDATED)
    if conf.n == 1:
        unc.append("Single independent publisher: the story is not independently confirmed in the supplied data.")
    for m in members:
        for note in m.publisher.notes:
            if note.startswith("feed name"):
                unc.append("%s: %s." % (m.title, note))
    if a.amounts_from_summary:
        unc.append("Dollar amount was taken from the article summary, not the headline.")
    unc = list(dict.fromkeys(unc))

    n = conf.n
    parts = ["%s (%d/100)" % (cls.label, d["total"]), a.primary.label.lower() if not a.is_routine else "routine reporting"]
    if comps["market_impact"].details.get("scope"):
        parts.append("market scope: %s" % comps["market_impact"].details["scope"].replace("_", " "))
    parts.append("%d independent publisher%s%s" % (n, "" if n == 1 else "s", " incl. primary source" if conf.primary_names else ""))
    parts.append("novelty: %s" % comps["novelty"].details.get("status", "").replace("_", " "))
    parts.append(_age_text(d["age_h"]))
    explanation = "; ".join(parts) + ". Gate result: " + cls.reason + "."

    arts = []
    for m in conf.ordered:
        st, why = statuses[m.index]
        arts.append({"title": m.title, "link": m.link or None, "source": m.source,
                     "publisher": m.publisher.display, "publisher_id": m.publisher.id, "tier": m.publisher.tier,
                     "published_at": m.pub_dt, "date_status": m.date_status, "role": st, "reasons": why})
    sid = hashlib.sha1("|".join(sorted(m.features.key for m in members)).encode("utf-8")).hexdigest()[:12]
    age_min = int(round(d["age_h"] * 60)) if d["age_h"] is not None else None
    link = orig.link if orig is not None and orig.link and orig.link != "#" else None
    return ScoredStory(
        story_id=sid, headline=headline, score=d["total"], components=comps,
        classification=cls.label, classification_detail=cls.to_dict(), explanation=explanation, popularity=pop,
        independent_publishers=conf.n, independent_publisher_names=conf.counted_names,
        independent_publishers_conservative=conf.n_conservative, confirmation_confidence=conf.confidence,
        original_publisher=orig.publisher.display if orig is not None else None, original_link=link,
        original_published_at=orig.pub_dt if orig is not None else None,
        primary_source=", ".join(conf.primary_names) or None,
        article_count=len(members), duplicate_article_count=syndicated + same_pub,
        syndicated_count=syndicated, same_publisher_duplicates=same_pub,
        entities=ent_ids, supplied_entities=sup_ents, topic=a.primary.topic, supplied_topic=sup_topic,
        event_class=a.primary.id, routine=a.is_routine,
        in_window={"in_window": True, "outside_window": False}.get(d["window"]), window_status=d["window"],
        age_minutes=age_min, articles=arts, cluster_evidence=list(cluster.evidence),
        uncertainty=unc, limitations=list(LIMITATIONS))


def run_scoring(articles: Iterable[Dict[str, Any]], external_signals: Optional[Dict[str, Any]] = None, *,
                now: datetime, history: Optional[Iterable[Dict[str, Any]]] = None,
                registry: Optional[SourceRegistry] = None, settings: C.Settings = C.DEFAULT_SETTINGS,
                include_out_of_window: bool = False, include_undated: bool = True) -> ScoringReport:
    """Score a batch of articles.  ``now`` is required and must be timezone-aware."""
    if not isinstance(now, datetime) or now.tzinfo is None or now.tzinfo.utcoffset(now) is None:
        raise ValueError("`now` must be a timezone-aware datetime")
    registry = registry or SourceRegistry.default()
    report = ScoringReport(stories=[], warnings=list(registry.warnings))

    parsed: List[Article] = []
    for i, raw in enumerate(list(articles or [])):
        art = parse_article(raw, i, now, registry, settings.future_tolerance_minutes)
        if art is None:
            report.skipped_inputs.append("input %d skipped: not a dict with a non-empty string title" % i)
        else:
            parsed.append(art)
    hist: List[Article] = []
    for i, raw in enumerate(list(history or [])):
        art = parse_article(raw, 100000 + i, now, registry, settings.future_tolerance_minutes)
        if art is None:
            report.skipped_inputs.append("history item %d skipped: no usable title" % i)
        else:
            hist.append(art)

    stories = []
    for cl in cluster_articles(parsed, settings):
        d = _score_cluster(cl, now, hist, registry, external_signals, settings)
        if d["window"] == "outside_window" and not include_out_of_window:
            report.excluded_out_of_window += 1
            continue
        if d["window"] == "unknown_date" and not include_undated:
            report.excluded_undated += 1
            continue
        stories.append(_build_story(cl, d))
        report.warnings.extend(w for w in d["pop"]["warnings"] if w not in report.warnings)
    stories.sort(key=lambda st: (-st.score, _STATUS_ORDER[st.classification], st.headline.lower(), st.story_id))
    report.stories = stories
    return report


def score_stories(articles, external_signals=None, *, now, **kwargs) -> List[ScoredStory]:
    """Convenience wrapper returning just the ranked stories."""
    return run_scoring(articles, external_signals, now=now, **kwargs).stories
