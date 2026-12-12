"""Story classification.  Deliberately independent of the 0-100 score:
``classify`` receives component values and flags, never the total."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict

from . import config as C


@dataclass
class Classification:
    label: str
    reason: str
    breaking_gates: Dict[str, Dict[str, Any]]
    high_gate: Dict[str, Any]
    trending_gate: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {"label": self.label, "reason": self.reason, "breaking_gates": self.breaking_gates,
                "high_importance_gate": self.high_gate, "trending_gate": self.trending_gate}


def classify(*, significance: int, market_impact: int, novelty: int, is_routine: bool,
             independent_publishers: int, top_tier_source: bool, popularity_score: float,
             settings: C.Settings = C.DEFAULT_SETTINGS) -> Classification:
    two_pub = independent_publishers >= C.BREAKING_MIN_INDEPENDENT_PUBLISHERS
    gates = {
        "significance": {"passed": significance >= C.BREAKING_MIN_SIGNIFICANCE, "value": significance,
                         "required": ">= %d" % C.BREAKING_MIN_SIGNIFICANCE},
        "market_impact": {"passed": market_impact >= C.BREAKING_MIN_MARKET_IMPACT, "value": market_impact,
                          "required": ">= %d" % C.BREAKING_MIN_MARKET_IMPACT},
        "novelty": {"passed": novelty >= C.BREAKING_MIN_NOVELTY, "value": novelty,
                    "required": ">= %d" % C.BREAKING_MIN_NOVELTY},
        "not_routine": {"passed": not is_routine, "value": "routine" if is_routine else "not routine",
                        "required": "not routine"},
        "source_support": {"passed": two_pub or top_tier_source,
                           "value": {"independent_publishers": independent_publishers, "primary_or_tier1_source": top_tier_source},
                           "required": ">= %d independent publishers OR a Tier P/Tier 1 source" % C.BREAKING_MIN_INDEPENDENT_PUBLISHERS},
    }
    high = {"passed": significance >= C.HIGH_MIN_SIGNIFICANCE and not is_routine,
            "value": {"significance": significance, "routine": is_routine},
            "required": "significance >= %d and not routine" % C.HIGH_MIN_SIGNIFICANCE}
    trend = {"passed": popularity_score >= settings.trending_threshold, "value": popularity_score,
             "required": "popularity >= %g" % settings.trending_threshold}

    failed = [k for k, g in gates.items() if not g["passed"]]
    if not failed:
        label, reason = C.LABEL_BREAKING, "all BREAKING gates passed"
    elif high["passed"]:
        label = C.LABEL_HIGH
        reason = "significance %d and not routine; BREAKING gate(s) failed: %s" % (significance, ", ".join(failed))
    elif trend["passed"]:
        label = C.LABEL_TRENDING
        reason = "popularity %g >= %g (attention only; says nothing about importance)" % (popularity_score, settings.trending_threshold)
    elif is_routine:
        label, reason = C.LABEL_ROUTINE, "routine reporting"
    else:
        label, reason = C.LABEL_GENERAL, "significance %d is below %d and popularity is below the trending threshold" % (
            significance, C.HIGH_MIN_SIGNIFICANCE)
    return Classification(label, reason, gates, high, trend)
