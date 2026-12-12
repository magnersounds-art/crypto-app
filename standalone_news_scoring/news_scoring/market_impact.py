"""Market impact (0-25): potential effect on crypto markets."""
from __future__ import annotations

from . import config as C
from . import lexicon as L
from .events import EventAnalysis
from .models import ComponentResult

NAME = "market_impact"
MAX = C.MAX_POINTS[NAME]


def _scope(a: EventAnalysis):
    ids = set(a.entity_ids)
    kinds = {e.kind for e in a.entities}
    low = a.title.lower()
    classes = {m.id for m in a.matches}
    gov_class = bool(classes & {"regulatory_final", "regulatory_proceeding", "central_bank"})

    if "central_bank" in classes:
        return "market_wide", "central-bank decisions move all risk assets, including crypto"
    m = L.MARKET_WIDE_RE.search(low)
    if m:
        return "market_wide", "market-wide wording (%r)" % m.group(0)
    if gov_class and L.GENERIC_CRYPTO_TERM_RE.search(low):
        if not any(e.kind in L.ASSET_KINDS for e in a.entities):
            return "market_wide", "government action aimed at crypto generally, no single asset named"
    if L.TOP_ASSETS <= ids:
        return "btc_and_eth", "Bitcoin and Ethereum both named"
    if ids & L.TOP_ASSETS:
        return "btc_or_eth", "%s named" % "/".join(sorted(ids & L.TOP_ASSETS))
    if ids & L.MAJOR_STABLECOINS:
        return "major_stablecoin", "major stablecoin named (%s)" % ", ".join(sorted(ids & L.MAJOR_STABLECOINS))
    if "exchange" in kinds:
        return "major_exchange", "major exchange named (%s)" % ", ".join(e.id for e in a.entities if e.kind == "exchange")
    if "exchange_failure" in classes and a.major_cue:
        return "major_exchange", "exchange/platform with 'major/largest' wording"
    if any(e.kind == "asset" for e in a.entities):
        return "large_alt", "large-cap altcoin named (%s)" % ", ".join(e.id for e in a.entities if e.kind == "asset")
    if a.crypto_context or a.entities:
        return "single_project", "no market-wide, BTC/ETH, major stablecoin or major exchange named: treated as one project"
    return "none", "no crypto asset or market named in the headline"


def _mechanism(a: EventAnalysis, scope_key: str):
    classes = {m.id: m for m in a.matches}
    low = a.title.lower()
    if "etf_decision" in classes or "etf_flows" in classes:
        return "ETF approval/flows"
    if "market_stress" in classes:
        return "liquidations/forced selling"
    if "exchange_failure" in classes or "network_failure" in classes:
        return "exchange or network suspension/failure"
    if "stablecoin_event" in classes or L.STABLE_LIQUIDITY_RE.search(low):
        return "stablecoin/liquidity development"
    if "institutional_move" in classes and (a.major_actor or a.max_amount >= 1e8):
        return "major institutional buying/selling"
    if (set(classes) & {"regulatory_final", "regulatory_proceeding", "central_bank"}) and scope_key == "market_wide":
        return "market-wide regulatory consequence"
    return None


def score_market_impact(a: EventAnalysis) -> ComponentResult:
    ev = []
    details = {"routine": a.is_routine, "analysed_headline": a.title}
    scope_key, scope_why = _scope(a)
    scope_pts = C.SCOPE_POINTS[scope_key]
    ev.append("Scope: %s = %d points (%s)." % (scope_key.replace("_", " "), scope_pts, scope_why))
    pts = scope_pts
    details["scope"] = scope_key

    mag = 0
    for threshold, val in C.MAGNITUDE_POINTS:
        if a.max_amount >= threshold:
            mag = val
            break
    if mag:
        ev.append("+%d magnitude: stated amount about $%s%s." % (
            mag, format(int(a.max_amount), ","), " (from summary)" if a.amounts_from_summary else ""))
    else:
        ev.append("+0 magnitude: no stated dollar amount of $10M or more.")
    pts += mag

    mech = _mechanism(a, scope_key)
    if mech:
        pts += C.MECHANISM_BONUS
        ev.append("+%d market mechanism: %s." % (C.MECHANISM_BONUS, mech))
    else:
        ev.append("+0 market mechanism: no ETF-flow, liquidation, suspension, stablecoin-liquidity, institutional or market-wide regulatory mechanism detected.")
    details["mechanism"] = mech

    if a.cues["speculative"]:
        pts -= C.MARKET_SPECULATIVE_PENALTY
        ev.append("-%d speculative/unconfirmed wording (%r)." % (C.MARKET_SPECULATIVE_PENALTY, a.cue_evidence["speculative"]))

    raw = pts
    if a.is_routine and pts > C.ROUTINE_MARKET_IMPACT_CAP:
        pts = C.ROUTINE_MARKET_IMPACT_CAP
        ev.append("Routine story: market impact capped at %d (was %d)." % (C.ROUTINE_MARKET_IMPACT_CAP, raw))
        details["cap_applied"] = True
    pts = max(0, min(MAX, pts))
    if pts != raw and not details.get("cap_applied"):
        ev.append("Clamped from %d to %d (range 0-%d)." % (raw, pts, MAX))
    details["raw_points"] = raw
    return ComponentResult(NAME, pts, MAX, ev, details)
