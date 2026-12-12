"""Popularity / attention indicator (0-100).  SEPARATE from importance.

This module is never consulted by the importance components.  It sums the
configured weight of each DISTINCT ranking publisher whose headline strictly
matches the story, so one publisher listed on several pages counts once and a
publisher that also appears in RSS is not counted twice anywhere.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

from . import config as C
from .articles import Article, build_features
from .clustering import relation
from .events import analyze
from .sources import SourceRegistry


def _clean_score(v, default: float, cap: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if math.isnan(f) or math.isinf(f):
        return default
    return max(0.0, min(cap, f))


def compute_popularity(members: List[Article], external_signals: Optional[Dict[str, Any]],
                       registry: SourceRegistry, s: C.Settings) -> Dict[str, Any]:
    out = {"score": 0, "level": "none", "threshold": s.trending_threshold, "publishers": [],
           "note": "Popularity is a separate attention indicator and is never added to the importance score.",
           "warnings": []}
    if not external_signals:
        return out
    if not isinstance(external_signals, dict):
        out["warnings"].append("external_signals ignored: expected a dict of {site: {headlines, score, signal_type}}")
        return out
    rss_ids = {m.publisher.id for m in members if m.publisher.id}
    best: Dict[str, Dict[str, Any]] = {}
    for site in sorted(external_signals, key=str):
        sig = external_signals[site]
        if not isinstance(sig, dict) or not isinstance(sig.get("headlines"), (list, tuple)):
            out["warnings"].append("external signal %r skipped: malformed" % (site,))
            continue
        pub = registry.resolve_name(site)
        if pub.id is None:
            continue
        score = _clean_score(sig.get("score"), s.default_external_signal_score, s.max_popularity)
        matched = None
        for h in sig["headlines"]:
            if not isinstance(h, str) or not h.strip():
                continue
            feats = build_features(h, analyze(h))
            if any(relation(feats, m.features, s).verdict == "same" for m in members):
                matched = h
                break
        if matched is None:
            continue
        key = pub.group or pub.id
        entry = {"publisher": pub.display, "publisher_id": pub.id, "site": str(site),
                 "signal_type": str(sig.get("signal_type", "")), "points": score,
                 "matched_headline": matched, "also_in_rss": pub.id in rss_ids}
        if key not in best or score > best[key]["points"]:
            best[key] = entry
    entries = [best[k] for k in sorted(best)]
    total = min(s.max_popularity, sum(e["points"] for e in entries))
    out["publishers"] = entries
    out["score"] = round(total, 2)
    out["level"] = "trending" if total >= s.trending_threshold else ("low" if total > 0 else "none")
    return out
