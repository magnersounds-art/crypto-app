"""
sr_evidence.py — pure, offline-testable evidence helpers for the S/R transparency panel.

Nothing here changes any existing level. Every function takes plain lists/dicts and returns plain
dicts, so it can be unit-tested without network access.

Design rules (from the spec):
  * Show what ACTUALLY produced a level (same pivots / same window as support_resistance.py).
  * Never invent members, volumes or dates. Missing data -> ok=False with a reason.
  * Keep "calculated" results apart from "supporting" indicators, and do not count one piece of
    price information twice as independent confirmation.
"""
from __future__ import annotations

from datetime import datetime, timezone, date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

# ── Evidence tiers (rendered in the panel so indicators are not presented as equals) ──────────────
EVIDENCE_TIERS: List[Dict[str, Any]] = [
    {
        "tier": "1 · CALCULATED — selects the level",
        "items": ["4h confirmed swings (nearest levels)", "Daily multi-scale pivot zones (major levels)"],
    },
    {
        "tier": "2 · EVIDENCE — measured at the level, does not select it",
        "items": ["Independent reaction count", "Volume at the level", "Volume on reaction candles"],
    },
    {
        "tier": "3 · CONTEXT — supporting only, not independent",
        "items": ["POC / VAH / VAL / HVN / LVN", "VWAP", "Fibonacci", "Previous week / month range"],
    },
    {
        "tier": "4 · INDEPENDENT CROSS-CHECK — price agreement only",
        "items": ["Coinbase / Kraken price comparison"],
    },
]

INDEPENDENCE_NOTES: List[str] = [
    "A swing low/high is itself a reversal, so 'swings' and 'reactions' overlap. "
    "'Independent reactions' excludes reversals within ±5 candles of a swing that formed the zone.",
    "Volume Profile, VWAP, HVN/LVN and volume spikes all derive from the same Binance volume — "
    "treat them as one source, not several confirmations.",
    "Weekly/monthly ranges and Fibonacci are derived from the same highs/lows as the swings.",
    "Coinbase/Kraken confirm that prices agree across venues; they do not show that a level matters.",
]


# ── Time helpers ──────────────────────────────────────────────────────────────────────────────────
def fmt_day(ms: Optional[int]) -> Optional[str]:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def fmt_dt(ms: Optional[int]) -> Optional[str]:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _at(ts: Optional[Sequence[int]], i: int, with_time: bool) -> Optional[str]:
    if not ts or not (0 <= i < len(ts)):
        return None
    return fmt_dt(ts[i]) if with_time else fmt_day(ts[i])


# ── Swing clustering with real members ────────────────────────────────────────────────────────────
def cluster_swings(
    points: Sequence[Tuple[int, float]],
    tolerance_pct: float,
    ts: Optional[Sequence[int]] = None,
    with_time: bool = False,
) -> List[Dict[str, Any]]:
    """
    Group (idx, price) swing points. Rule (same as support_resistance._zones): sort by price; a point
    joins the current cluster while price <= cluster_lowest * (1 + tolerance_pct).
    Each cluster lists its real member swings with candle index and date.
    """
    pts = sorted(((float(p), int(i)) for i, p in points), key=lambda t: t[0])
    groups: List[List[Tuple[float, int]]] = []
    for p in pts:
        if groups and p[0] <= groups[-1][0][0] * (1 + tolerance_pct):
            groups[-1].append(p)
        else:
            groups.append([p])
    out = []
    for g in groups:
        prices = [p for p, _ in g]
        mn, mx = min(prices), max(prices)
        out.append({
            "min": mn,
            "max": mx,
            "midpoint": (mn + mx) / 2.0,
            "width_usd": mx - mn,
            "n_swings": len(g),
            "tolerance_pct": tolerance_pct,
            "members": [{"idx": i, "price": p, "date": _at(ts, i, with_time)} for p, i in sorted(g, key=lambda t: t[1])],
        })
    return out


def daily_zones_with_members(
    highs: Sequence[float],
    lows: Sequence[float],
    ts: Sequence[int],
    find_high: bool,
) -> List[Dict[str, Any]]:
    """
    Rebuild the daily major-level zones using the SAME functions and constants as
    support_resistance.py (multi-scale ±7/±14-day pivots, 1% clustering, minimum score) and keep the
    members that the existing code discards. `price` is the existing representative level, so it can be
    compared with the existing zone prices (see `match_existing`).
    """
    try:
        from support_resistance import _pivot_weights, CLUSTER_PCT, MIN_ZONE_SCORE, STRONG_N, MEDIUM_N
    except Exception:  # pragma: no cover - existing module missing
        return []
    values = list(highs if find_high else lows)
    weights = _pivot_weights(list(highs), list(lows), find_high)
    pts = sorted(((values[i], i, w) for i, w in weights.items()), key=lambda t: t[0])
    groups: List[list] = []
    for p in pts:
        if groups and p[0] <= groups[-1][0][0] * (1 + CLUSTER_PCT):
            groups[-1].append(p)
        else:
            groups.append([p])
    zones = []
    for g in groups:
        rep = max(g, key=lambda t: (t[2], t[1]))  # strongest pivot, then most recent (as existing code)
        prices = [t[0] for t in g]
        score = sum(t[2] for t in g)
        zones.append({
            "price": rep[0],
            "min": min(prices),
            "max": max(prices),
            "midpoint": (min(prices) + max(prices)) / 2.0,
            "width_usd": max(prices) - min(prices),
            "n_swings": len(g),
            "score": score,
            "qualifies": score >= MIN_ZONE_SCORE,
            "min_score": MIN_ZONE_SCORE,
            "tolerance_pct": CLUSTER_PCT,
            "pivot_rule": f"extreme of ±{MEDIUM_N}d (weight 1) / ±{STRONG_N}d (weight 2) window with minimum swing size",
            "members": [
                {"idx": t[1], "price": t[0], "weight": t[2], "date": _at(ts, t[1], False)}
                for t in sorted(g, key=lambda t: t[1])
            ],
        })
    return zones


def match_existing(zones: Sequence[Dict[str, Any]], existing_zones: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Verify rebuilt zones reproduce the existing zone prices (qualifying zones only)."""
    mine = sorted(round(z["price"], 8) for z in zones if z.get("qualifies"))
    theirs = sorted(round(float(z["price"]), 8) for z in existing_zones or [])
    return {"matches_existing": mine == theirs, "rebuilt": len(mine), "existing": len(theirs)}


# ── Reactions (confirmed, with an independence split) ─────────────────────────────────────────────
def zone_reactions(
    zone: Dict[str, Any],
    closes: Sequence[float],
    highs: Sequence[float],
    lows: Sequence[float],
    ts: Optional[Sequence[int]],
    is_support: bool,
    volumes: Optional[Sequence[float]] = None,
    look_ahead: int = 5,
    with_time: bool = False,
) -> Dict[str, Any]:
    """
    Confirmed reactions across a zone, using sr_analysis.count_reactions (approach + rejection; a plain
    revisit is not counted). Tolerance = max(0.5%, half the zone width) around the zone midpoint.
    Events within ±look_ahead candles of a member swing are the reversals that FORMED the zone, so they
    are reported separately: `independent` is the count that is not just the zone's own swings.
    """
    from sr_analysis import count_reactions

    mid = zone.get("midpoint") or zone.get("price")
    if not mid or mid <= 0 or not closes:
        return {"ok": False, "note": "No level or no candles"}
    half = (zone.get("width_usd") or 0.0) / 2.0
    tol = max(0.005, half / mid)
    res = count_reactions(list(closes), list(highs), list(lows), mid, is_support, tol_pct=tol, look_ahead=look_ahead)
    member_idx = [m["idx"] for m in zone.get("members", [])]
    events = []
    for e in res["events"]:
        near_member = any(abs(e["idx"] - mi) <= look_ahead for mi in member_idx)
        events.append({
            "idx": e["idx"],
            "date": _at(ts, e["idx"], with_time),
            "price": e["price"],
            "is_formation_swing": near_member,
        })
    indep = [e for e in events if not e["is_formation_swing"]]
    out = {
        "ok": True,
        "total": len(events),
        "independent": len(indep),
        "events": events,
        "tolerance_pct_used": round(tol * 100, 3),
        "method": res.get("method"),
    }
    if volumes:
        out["volume_confirmation"] = reaction_volume_confirmation(events, volumes)
    return out


def reaction_volume_confirmation(
    events: Sequence[Dict[str, Any]],
    volumes: Sequence[float],
    window: int = 20,
    mult: float = 1.5,
) -> Dict[str, Any]:
    """How many reaction candles traded >= mult × the mean volume of the preceding `window` candles."""
    checked = confirmed = 0
    for e in events:
        i = e["idx"]
        if i < window or i >= len(volumes):
            continue  # not enough history: skip rather than guess
        base = sum(volumes[i - window:i]) / window
        if base <= 0:
            continue
        checked += 1
        if volumes[i] >= mult * base:
            confirmed += 1
    return {"checked": checked, "confirmed": confirmed, "window": window, "multiple": mult,
            "note": "Reactions without enough prior candles are skipped, not assumed."}


# ── Volume at price ───────────────────────────────────────────────────────────────────────────────
def volume_at_band(bins: Sequence[Dict[str, Any]], lo: float, hi: float) -> Optional[Dict[str, Any]]:
    """
    Volume inside [lo, hi] from a volume-profile bin list ({price_mid, volume}). Bin width is the
    smallest gap between listed bins (zero-volume bins are not listed). `density_vs_average` > 1 means
    the band trades more volume per dollar than the profile average.
    """
    if not bins or lo is None or hi is None or hi < lo:
        return None
    mids = sorted(float(b["price_mid"]) for b in bins)
    gaps = [b - a for a, b in zip(mids, mids[1:]) if b - a > 0]
    if not gaps:
        return None
    w = min(gaps)
    total = sum(float(b["volume"]) for b in bins)
    if total <= 0:
        return None
    if hi - lo < w:  # a single price: measure the bin that contains it
        c = (lo + hi) / 2.0
        lo, hi = c - w / 2.0, c + w / 2.0
    vol = 0.0
    for b in bins:
        b_lo, b_hi = float(b["price_mid"]) - w / 2.0, float(b["price_mid"]) + w / 2.0
        overlap = max(0.0, min(hi, b_hi) - max(lo, b_lo))
        vol += float(b["volume"]) * overlap / w
    span = (mids[-1] - mids[0]) + w
    density = (vol / (hi - lo)) / (total / span)
    return {
        "volume": vol,
        "pct_of_profile": 100.0 * vol / total,
        "density_vs_average": density,
        "band_lo": lo,
        "band_hi": hi,
        "bin_width": w,
    }


# ── Level provenance ──────────────────────────────────────────────────────────────────────────────
def classify_level_source(level: Optional[float], swing_prices: Sequence[float]) -> Dict[str, Any]:
    """Was the selected level a confirmed swing, a raw-candle fallback, or not found in this data?"""
    if level is None:
        return {"source": None, "label": "no level"}
    if any(abs(level - p) < 1e-9 for p in swing_prices):
        return {"source": "confirmed_swing", "label": "confirmed swing"}
    return {"source": "fallback_or_not_in_window",
            "label": "not a confirmed swing in the analysed window (existing code falls back to the raw "
                     "candle high/low when no swing exists, or the data has refreshed since)"}


# ── Weekly / monthly (previous COMPLETE calendar periods) ─────────────────────────────────────────
def _day_map(ts: Sequence[int], highs: Sequence[float], lows: Sequence[float]) -> Dict[date, Tuple[float, float]]:
    return {datetime.fromtimestamp(t / 1000, tz=timezone.utc).date(): (h, l) for t, h, l in zip(ts, highs, lows)}


def _range_over(dmap: Dict[date, Tuple[float, float]], start: date, end: date) -> Dict[str, Any]:
    days = [start + timedelta(days=k) for k in range((end - start).days + 1)]
    missing = [d for d in days if d not in dmap]
    if missing:
        return {"ok": False, "start": str(start), "end": str(end),
                "reason": f"{len(missing)} of {len(days)} daily candles missing"}
    hi_d = max(days, key=lambda d: dmap[d][0])
    lo_d = min(days, key=lambda d: dmap[d][1])
    return {"ok": True, "start": str(start), "end": str(end),
            "high": dmap[hi_d][0], "high_date": str(hi_d), "low": dmap[lo_d][1], "low_date": str(lo_d)}


def previous_calendar_periods(ts: Sequence[int], highs: Sequence[float], lows: Sequence[float]) -> Dict[str, Any]:
    """Previous complete ISO week (Mon–Sun UTC) and previous complete calendar month, from daily candles."""
    if not ts:
        return {"ok": False, "reason": "no daily candles"}
    dmap = _day_map(ts, highs, lows)
    today = max(dmap)  # latest candle's date (may be a partial day)
    week_start = today - timedelta(days=today.weekday())
    prev_week = _range_over(dmap, week_start - timedelta(days=7), week_start - timedelta(days=1))
    month_start = today.replace(day=1)
    prev_month_end = month_start - timedelta(days=1)
    prev_month = _range_over(dmap, prev_month_end.replace(day=1), prev_month_end)
    return {"ok": True, "previous_week": prev_week, "previous_month": prev_month,
            "note": "Previous COMPLETE UTC calendar week/month. Rolling 7/30-day ranges are shown separately."}


# ── Fibonacci (direction-aware) ───────────────────────────────────────────────────────────────────
MIN_FIB_CANDLES = 30
_FIB_RATIOS = (0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0)


def fibonacci_from_candles(
    highs: Sequence[float],
    lows: Sequence[float],
    ts: Optional[Sequence[int]] = None,
    lookback: int = 120,
) -> Dict[str, Any]:
    """
    Retracements between the highest high and lowest low of the lookback window, measured from the
    END of the move: after an up-swing (low first) levels fall from the high; after a down-swing
    (high first) levels rise from the low. This is the highest/lowest pair, not a judged 'significant'
    swing — compare with your own TradingView Fib.
    """
    h = list(highs)[-lookback:]
    l = list(lows)[-lookback:]
    if len(h) < MIN_FIB_CANDLES or len(l) < MIN_FIB_CANDLES:
        return {"ok": False, "reason": f"not enough candles (need ≥ {MIN_FIB_CANDLES} for a meaningful swing)"}
    off = len(highs) - len(h)
    hi_i, lo_i = h.index(max(h)), l.index(min(l))
    hi, lo = h[hi_i], l[lo_i]
    if hi <= lo or hi_i == lo_i:
        return {"ok": False, "reason": "degenerate range"}
    diff = hi - lo
    if lo_i < hi_i:
        direction = "up-swing (low → high): retracements measured down from the high"
        levels = {f"{r:g}": hi - r * diff for r in _FIB_RATIOS}
    else:
        direction = "down-swing (high → low): retracements measured up from the low"
        levels = {f"{r:g}": lo + r * diff for r in _FIB_RATIOS}
    return {
        "ok": True,
        "direction": direction,
        "swing_high": hi, "swing_high_date": _at(ts, off + hi_i, False),
        "swing_low": lo, "swing_low_date": _at(ts, off + lo_i, False),
        "levels": levels,
        "lookback_candles": len(h),
        "note": "Highest high / lowest low of the lookback window.",
    }


# ── Candidates not selected ───────────────────────────────────────────────────────────────────────
def unselected_candidates(
    zones: Sequence[Dict[str, Any]],
    selected: Optional[float],
    price: Optional[float],
    is_support: bool,
    limit: int = 4,
    default_reason: str = "qualifies, but a nearer qualifying level was selected",
) -> List[Dict[str, Any]]:
    """Zones on the correct side of price that were not the selected level, nearest first, with a reason."""
    if price is None:
        return []
    out = []
    for z in zones:
        lo, hi = z.get("min", z.get("price")), z.get("max", z.get("price"))
        if selected is not None and lo - 1e-9 <= selected <= hi + 1e-9:
            continue  # this is the selected zone
        ref = z.get("price", z.get("midpoint"))
        if (is_support and ref >= price) or (not is_support and ref <= price):
            continue
        if z.get("qualifies") is False:
            reason = f"score {z.get('score')} below minimum {z.get('min_score')}"
        else:
            reason = default_reason
        out.append({
            "price": ref, "min": lo, "max": hi, "n_swings": z.get("n_swings"), "score": z.get("score"),
            "distance_pct": round(100.0 * abs(price - ref) / price, 3), "reason": reason,
        })
    out.sort(key=lambda d: d["distance_pct"])
    return out[:limit]


# ── Volume-profile selection ──────────────────────────────────────────────────────────────────────
MIN_TRADE_SPAN_MINUTES_FOR_LEVELS = 7 * 24 * 60


def choose_level_profile(trade_vp: Optional[Dict[str, Any]], candle_vp: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Pick the profile to compare with multi-day levels. A trade profile spanning minutes/hours must not
    replace a long-range profile, so trades are used only if they cover >= 7 days.
    """
    span = ((trade_vp or {}).get("coverage") or {}).get("span_minutes")
    if trade_vp and trade_vp.get("ok") and span is not None and span >= MIN_TRADE_SPAN_MINUTES_FOR_LEVELS:
        return {"profile": trade_vp, "basis": "trades",
                "reason": f"trade data spans {span:.0f} min (≥ 7 days)"}
    why = "no trade data" if not (trade_vp and trade_vp.get("ok")) else \
        f"trade window is only {span if span is not None else '?'} min — too short to compare with multi-day levels"
    return {"profile": candle_vp, "basis": "candle_estimate", "reason": why}
