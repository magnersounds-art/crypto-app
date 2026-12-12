"""Central constants for the standalone news scoring system.

Everything that decides a number lives here or in ``lexicon.py`` so the
rules can be audited in one place.  Component *maxima* and the BREAKING /
HIGH_IMPORTANCE gates are fixed by the project brief and must not be changed
casually.  Sub-point values are documented in docs/SCORING_RULES.md.
"""
from __future__ import annotations

from dataclasses import dataclass

# --------------------------------------------------------------------------
# Component maxima (fixed by the brief).  Six components, 100 points total.
# --------------------------------------------------------------------------
MAX_POINTS = {
    "significance": 30,
    "market_impact": 25,
    "source_credibility": 15,
    "independent_confirmation": 10,
    "novelty": 10,
    "recency": 10,
}
TOTAL_MAX_POINTS = sum(MAX_POINTS.values())
assert TOTAL_MAX_POINTS == 100, "component maxima must total 100"

# --------------------------------------------------------------------------
# Classification gates (fixed by the brief).
# --------------------------------------------------------------------------
BREAKING_MIN_SIGNIFICANCE = 20
BREAKING_MIN_MARKET_IMPACT = 15
BREAKING_MIN_NOVELTY = 6
BREAKING_MIN_INDEPENDENT_PUBLISHERS = 2
BREAKING_TOP_TIERS = ("P", "1")          # Tier P (primary) and Tier 1 (financial/wire)
HIGH_MIN_SIGNIFICANCE = 15
ROUTINE_SIGNIFICANCE_CAP = 5             # fixed by the brief
ROUTINE_MARKET_IMPACT_CAP = 5            # design decision (see SCORING_RULES.md)

LABEL_BREAKING = "BREAKING"
LABEL_HIGH = "HIGH_IMPORTANCE"
LABEL_TRENDING = "TRENDING"
LABEL_ROUTINE = "ROUTINE"
LABEL_GENERAL = "GENERAL"

# --------------------------------------------------------------------------
# Significance (0-30)
# --------------------------------------------------------------------------
# class id -> (base when major actor/cue present, base otherwise)
SIGNIFICANCE_BASES = {
    "etf_decision": (22, 22),
    "regulatory_final": (22, 14),
    "central_bank": (20, 20),
    "exchange_failure": (22, 12),
    "network_failure": (20, 10),
    "stablecoin_event": (18, 10),
    "protocol_upgrade": (15, 8),
    "institutional_move": (12, 6),
    "regulatory_proceeding": (12, 6),
    "market_structure": (12, 6),
    "market_stress": (10, 10),
    "etf_flows": (8, 8),
    "announcement": (6, 6),
    "unclassified": (3, 3),
}
# Security exploits are scaled by the stated dollar loss instead.
SECURITY_BASES = [(1e8, 22), (1e7, 16), (1e6, 10)]   # (min USD, base)
SECURITY_BASE_DEFAULT = 6
MAJOR_ACTOR_BONUS = 4
FIRST_CUE_BONUS = 2
SIG_AMOUNT_BONUS = [(1e8, 4), (1e7, 2)]
SIG_SPECULATIVE_PENALTY = 4
ROUTINE_BASE = 2
ROUTINE_MAJOR_ENTITY_BONUS = 1

# --------------------------------------------------------------------------
# Market impact (0-25)
# --------------------------------------------------------------------------
SCOPE_POINTS = {
    "market_wide": 15,
    "btc_and_eth": 15,
    "btc_or_eth": 12,
    "major_stablecoin": 12,
    "major_exchange": 12,
    "large_alt": 8,
    "single_project": 3,
    "none": 0,
}
MAGNITUDE_POINTS = [(1e9, 6), (1e8, 4), (1e7, 2)]
MECHANISM_BONUS = 4
MARKET_SPECULATIVE_PENALTY = 3

# --------------------------------------------------------------------------
# Source credibility (0-15)
# --------------------------------------------------------------------------
TIER_POINTS = {"P": 15, "1": 13, "2": 11, "3": 7, "unknown": 4}
TIER_LABELS = {
    "P": "official primary source",
    "1": "established financial/wire publisher",
    "2": "established crypto publisher",
    "3": "less established publisher",
    "unknown": "unrated publisher",
}

# --------------------------------------------------------------------------
# Independent confirmation (0-10)
# --------------------------------------------------------------------------
CONFIRMATION_POINTS = {0: 0, 1: 2, 2: 6, 3: 8}   # 4 or more -> 10
CONFIRMATION_FULL_AT = 4
PRIMARY_ALONE_POINTS = 8                           # primary source, no other publisher

# --------------------------------------------------------------------------
# Novelty (0-10)
# --------------------------------------------------------------------------
NOVELTY_NEW_VERIFIED = 10        # new, and checked against supplied history
NOVELTY_NEW_UNVERIFIED = 8       # new, but no history supplied to check against
NOVELTY_FOLLOW_UP = 7            # matches earlier coverage but adds new facts
NOVELTY_RECYCLED_CUE = 3         # recycled wording, no history match
NOVELTY_REPEAT = 2               # matches earlier coverage, nothing new
NOVELTY_RECYCLED_MATCH = 1       # recycled wording AND matches earlier coverage
NOVELTY_CAP_OVER_24H = 5
NOVELTY_CAP_OVER_48H = 2
NOVELTY_CAP_UNDATED = 5

# --------------------------------------------------------------------------
# Recency (0-10): (max age in hours, points)
# --------------------------------------------------------------------------
RECENCY_STEPS = [(1, 10), (2, 9), (4, 8), (6, 7), (9, 6), (12, 5), (16, 4), (20, 2), (24, 1)]


@dataclass(frozen=True)
class Settings:
    """Run-time tunables.  Defaults implement the agreed design."""

    window_hours: float = 24.0
    future_tolerance_minutes: float = 5.0

    # clustering
    cluster_jaccard: float = 0.50
    cluster_containment: float = 0.75
    cluster_min_shared_anchors: int = 2
    cluster_containment_min_shared: int = 3
    cluster_candidate_jaccard: float = 0.30
    cluster_candidate_containment: float = 0.60
    class_conflict_jaccard: float = 0.60
    amount_tolerance: float = 0.15
    near_identical_jaccard: float = 0.85

    # popularity (separate from importance)
    trending_threshold: float = 50.0
    max_popularity: float = 100.0
    default_external_signal_score: float = 25.0

    # confirmation: if True, publishers whose headline is near-identical to the
    # original are NOT counted (conservative).  Default False = count them and
    # report the uncertainty.
    conservative_confirmation: bool = False


DEFAULT_SETTINGS = Settings()
