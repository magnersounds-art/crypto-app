"""
sentiment_score.py — rule-based overall market sentiment from indicator scores.

Only indicators with available=True AND score is not None contribute.
Missing data is never treated as neutral.

Weights are applied to scores in [-1, +1]. Classification thresholds:
  >= 0.55  EXTREME BULLISH
  >= 0.20  BULLISH
  > -0.20  NEUTRAL
  > -0.55  BEARISH
  else     EXTREME BEARISH

If coverage (scored weight / max possible weight of known series) < 0.25 → INSUFFICIENT DATA.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple


CLASS_ORDER = [
    "EXTREME BEARISH",
    "BEARISH",
    "NEUTRAL",
    "BULLISH",
    "EXTREME BULLISH",
    "INSUFFICIENT DATA",
]


def classify(weighted: float, coverage: float) -> str:
    if coverage < 0.25:
        return "INSUFFICIENT DATA"
    if weighted >= 0.55:
        return "EXTREME BULLISH"
    if weighted >= 0.20:
        return "BULLISH"
    if weighted > -0.20:
        return "NEUTRAL"
    if weighted > -0.55:
        return "BEARISH"
    return "EXTREME BEARISH"


def aggregate(indicators: List[dict]) -> dict:
    scored = [i for i in indicators if i.get("available") and i.get("score") is not None]
    available = [i for i in indicators if i.get("available")]
    total_w = sum(float(i.get("weight") or 1.0) for i in scored)
    # Coverage = weight of indicators that actually produced a score / weight of every indicator that is
    # designed to produce one. Unavailable feeds lower coverage; they are never counted as neutral.
    scoreable_ids = {"fear_greed", "funding", "long_short", "dvol", "pc_oi", "pc_vol"}
    pot_w = sum(float(i.get("weight") or 1.0) for i in indicators if i.get("id") in scoreable_ids)
    scored_in_set_w = sum(float(i.get("weight") or 1.0) for i in scored if i.get("id") in scoreable_ids)
    cov = (scored_in_set_w / pot_w) if pot_w else 0.0

    if total_w <= 0:
        return {
            "classification": "INSUFFICIENT DATA",
            "score": None,
            "coverage": 0.0,
            "summary": "Not enough scored sentiment inputs are available for a reliable overall call.",
            "contributions": [],
            "n_available": len(available),
            "n_scored": 0,
        }

    weighted = sum(float(i["score"]) * float(i.get("weight") or 1.0) for i in scored) / total_w
    label = classify(weighted, cov)

    contrib = sorted(
        [
            {
                "id": i["id"],
                "label": i["label"],
                "score": round(float(i["score"]), 3),
                "weight": float(i.get("weight") or 1.0),
                "contribution": round(float(i["score"]) * float(i.get("weight") or 1.0) / total_w, 3),
            }
            for i in scored
        ],
        key=lambda x: -abs(x["contribution"]),
    )

    # Relational summary (rule-based, not a raw listing)
    by_id = {i.get("id"): i for i in indicators if i.get("available")}
    clauses = []
    fg = by_id.get("fear_greed")
    if fg and fg.get("value") is not None:
        v = fg["value"]
        if v <= 30:
            clauses.append("Fear & Greed is defensive (fear zone)")
        elif v >= 70:
            clauses.append("Fear & Greed shows elevated greed")
        else:
            clauses.append("Fear & Greed is mid-range")
    fund = by_id.get("funding")
    if fund:
        sc = fund.get("score") or 0
        if abs(sc) < 0.15:
            clauses.append("funding is relatively balanced")
        elif sc > 0:
            clauses.append("funding leans long (longs paying shorts)")
        else:
            clauses.append("funding leans short")
    ls = by_id.get("long_short")
    if ls and ls.get("value") is not None:
        if ls["value"] >= 1.2:
            clauses.append("account positioning is skewed long")
        elif ls["value"] <= 0.85:
            clauses.append("account positioning is skewed short")
    pc = by_id.get("pc_oi")
    if pc and pc.get("value") is not None:
        if pc["value"] >= 1.1:
            clauses.append("options put OI exceeds calls (downside hedges)")
        elif pc["value"] <= 0.7:
            clauses.append("options call OI dominates (upside positioning)")
    dvol = by_id.get("dvol")
    if dvol and dvol.get("value") is not None:
        if dvol["value"] >= 55:
            clauses.append("options-implied volatility is elevated")
        elif dvol["value"] <= 30:
            clauses.append("options-implied volatility is subdued")

    head = f"Overall {label}"
    if not clauses:
        summary = head + " — limited scored inputs available."
    else:
        body = "; ".join(clauses) + "."
        # Conflict flag
        scores = [float(i["score"]) for i in scored]
        if scores and max(scores) - min(scores) >= 1.0:
            body += " Signals conflict across emotion, leverage and options — treat as mixed."
        summary = head + " — " + body
    if cov < 0.5:
        summary += " Coverage of scoreable feeds is limited."

    return {
        "classification": label,
        "score": round(weighted, 3),
        "coverage": round(cov, 3),
        "summary": summary,
        "contributions": contrib,
        "n_available": len(available),
        "n_scored": len(scored),
    }


def build_sentiment_payload(indicators: List[dict]) -> dict:
    agg = aggregate(indicators)
    table_rows = []
    for i in indicators:
        table_rows.append([
            i.get("label") or i.get("id"),
            i.get("display") or "—",
            i.get("direction") or "n/a",
            i.get("interpretation") or "",
        ])
    return {
        "overall": agg["classification"],
        "score": agg["score"],
        "coverage": agg["coverage"],
        "summary": agg["summary"],
        "contributions": agg["contributions"],
        "indicators": indicators,
        "table": {
            "headers": ["Indicator", "Current Reading", "Direction", "Interpretation"],
            "rows": table_rows,
            "note": (
                f"Rule-based score {agg['score']} · coverage {agg['coverage']:.0%} of scoreable inputs. "
                "Unavailable feeds are excluded (not treated as neutral). "
                f"Sources timestamped per row · scored {agg['n_scored']}/{agg['n_available']} available."
            ),
        },
    }
