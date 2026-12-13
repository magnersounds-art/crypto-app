"""
sr_bestfit.py — transparent "best-fit" support / resistance selection (additive; changes no existing level).

Support candidates (below price) and resistance candidates (above price) are ranked INDEPENDENTLY.
Only CONFIRMED structure is ever ranked: daily major zones, confirmed daily +/-2 swings (whose confirming
candles have all closed) and confirmed 4h +/-3 swings. Recent/provisional levels and raw-candle fallbacks are
never passed in and are rejected if they are.

Evidence score (0-100) = 100 * sum(weight*value) / sum(weight of factors that could be computed)
  confirmation           15  strongest pivot tier: +/-14d=1.0, +/-7d=0.6, +/-2d or 4h swing only=0.3
  zone_strength          20  existing daily zone score (else 0.5 per distinct swing event), capped at 6
  independent_reactions  20  independent reactions (not the pivots that formed the zone), capped at 4
  volume_confirmation     8  share of reaction candles with >=1.5x volume (shrunk toward 0.5 for small samples)
  volume_density          7  volume-profile density in the zone band vs profile average, capped at 2x
  recency                15  0.5 ** (age_days / 90) of the newest pivot / independent reaction
  distance               15  1 / (1 + d / (2 * ATR14))
  role_reversal          10  opposite-role reactions BEFORE the level broke (a resistance that held as support, or the
                             reverse), capped at 3. 0 = no such history (not "missing"); only unavailable data is missing.
A factor that cannot be computed is reported as missing (never scored 0); coverage = available weight / 100 and a
candidate with coverage < MIN_COVERAGE is shown but not eligible.

Relevance window: a candidate more than max_distance_pct (default 20%) from price is listed under `out_of_range`
but never ranked - a very strong level 70% away is not a relevant support/resistance.

Selection: best total among eligible candidates; every eligible candidate within TIE_MARGIN points of the best
forms a tie group and the CLOSEST to price in that group wins. The nearest level is never selected just for being nearest.

No double counting: one historical event is one (UTC day, price within 0.5%) key across daily/4h/+/-2/major sources;
a zone's existing score is used once; reactions are measured on ONE timeframe's candles (daily if the zone has any daily
evidence, otherwise 4h) and the independent count excludes reactions within 5 candles of a member pivot.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

DAY_MS = 86_400_000
H4_MS = 4 * 3_600_000

DEFAULT_CFG: Dict[str, Any] = {
    "weights": {"confirmation": 15, "zone_strength": 20, "independent_reactions": 20,
                "volume_confirmation": 8, "volume_density": 7, "recency": 15, "distance": 15, "role_reversal": 10},
    "flip_cap": 3,
    "tier": {2: 1.0, 1: 0.6}, "tier_default": 0.3,
    "strength_cap": 6.0, "event_points": 0.5, "reaction_cap": 4, "density_cap": 2.0,
    "half_life_days": 90.0, "distance_atr_mult": 2.0, "fallback_distance_pct": 0.02,
    "tie_margin": 6.0, "min_coverage": 0.6, "max_distance_pct": 0.20, "merge_pct": 0.005, "event_dedup_pct": 0.005,
}
UNCONFIRMED_BASES = {"recent_unconfirmed", "candle_fallback", "provisional"}


def _cfg(over: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    c = copy.deepcopy(DEFAULT_CFG)
    if over:
        c.update(copy.deepcopy(over))
    return c


def _usd(p: Optional[float]) -> str:
    if p is None:
        return "n/a"
    return f"${p:,.0f}" if abs(p) >= 1000 else f"${p:,.2f}"


def _day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


# ── events, de-duplication, merging ───────────────────────────────────────────────────────────────
def dedupe_members(members: List[Dict[str, Any]], pct: float) -> List[Dict[str, Any]]:
    """Collapse members describing the same historical event (same UTC day, price within pct). The strongest
    weight is kept; every timeframe that saw the event is recorded in `tfs` / `idx_by_tf`."""
    kept: List[Dict[str, Any]] = []
    for m in sorted(members, key=lambda m: (m["ts"], m["price"])):
        hit = next((k for k in kept if _day(k["ts"]) == _day(m["ts"]) and abs(m["price"] - k["price"]) / k["price"] <= pct), None)
        if hit is None:
            kept.append({"ts": m["ts"], "date": _day(m["ts"]), "price": m["price"], "weight": m.get("weight"),
                         "tfs": [m["tf"]], "idx_by_tf": {m["tf"]: m.get("idx")}})
            continue
        if (m.get("weight") or 0) > (hit.get("weight") or 0):
            hit["weight"], hit["price"] = m.get("weight"), m["price"]
        if m["tf"] not in hit["tfs"]:
            hit["tfs"].append(m["tf"])
        hit["idx_by_tf"].setdefault(m["tf"], m.get("idx"))
    return kept


def merge_candidates(cands: List[Dict[str, Any]], merge_pct: float = DEFAULT_CFG["merge_pct"],
                     dedup_pct: float = DEFAULT_CFG["event_dedup_pct"], is_support: Optional[bool] = None) -> List[Dict[str, Any]]:
    """Merge candidates whose bands touch (anchored on the lowest band's top, so merges cannot chain) into one.
    A merged level without a major zone is priced at a REAL swing price - the member nearest to price from the
    side price approaches (support: highest low; resistance: lowest high) - never at a band midpoint that never traded.
    (is_support=None keeps the midpoint, for callers that do not know the side.)"""
    groups: List[Dict[str, Any]] = []
    for c in sorted(cands, key=lambda c: (c["min"], c["max"])):
        if groups and c["min"] <= groups[-1]["anchor_max"] * (1 + merge_pct):
            groups[-1]["parts"].append(c)
        else:
            groups.append({"anchor_max": c["max"], "parts": [c]})
    out = []
    for g in groups:
        parts = g["parts"]
        majors = [p for p in parts if p.get("major_score") is not None]
        mn, mx = min(p["min"] for p in parts), max(p["max"] for p in parts)
        members = dedupe_members([m for p in parts for m in p["members"]], dedup_pct)
        if majors:
            rep_price = max(majors, key=lambda p: p["major_score"])["price"]
        elif is_support is None:
            rep_price = (mn + mx) / 2.0
        else:
            rep_price = max(m["price"] for m in members) if is_support else min(m["price"] for m in members)
        out.append({
            "min": mn, "max": mx,
            "price": rep_price,
            "major_score": sum(p["major_score"] for p in majors) if majors else None,   # each major zone counted once
            "members": members,
            "tfs": sorted({t for p in parts for t in p.get("tfs", [])}),
            "sources": sorted({s for p in parts for s in p.get("sources", [])}),
            "confirmed": all(p.get("confirmed", True) for p in parts),
        })
    return out


# ── scoring ───────────────────────────────────────────────────────────────────────────────────────
def score_candidate(c: Dict[str, Any], price: float, atr_val: Optional[float], now_ms: int, cfg: Dict[str, Any]) -> Dict[str, Any]:
    w = cfg["weights"]
    raw: Dict[str, Optional[float]] = {}
    det: Dict[str, str] = {}

    mw = max([(m.get("weight") or 0) for m in c["members"]] or [0])
    tier = cfg["tier"].get(mw, cfg["tier_default"])
    raw["confirmation"] = tier
    det["confirmation"] = (f"strongest pivot weight {mw} (+/-{14 if mw == 2 else 7}d) -> tier {tier:g}" if mw else
                           f"+/-2d or 4h swing only -> tier {tier:g}")

    ms = c.get("major_score")
    n_ev = len(c["members"])
    pts = ms if ms is not None else cfg["event_points"] * n_ev
    raw["zone_strength"] = min(pts, cfg["strength_cap"]) / cfg["strength_cap"]
    det["zone_strength"] = (f"daily zone score {pts:g}" if ms is not None else f"{n_ev} distinct swing event(s) x {cfg['event_points']:g} = {pts:g}") \
        + f" (cap {cfg['strength_cap']:g})"

    ind, tot = c.get("reactions_independent"), c.get("reactions_total")
    if ind is None:
        raw["independent_reactions"], det["independent_reactions"] = None, "reactions unavailable"
    else:
        raw["independent_reactions"] = min(ind, cfg["reaction_cap"]) / cfg["reaction_cap"]
        det["independent_reactions"] = f"{ind} independent of {tot} recorded (cap {cfg['reaction_cap']}); measured on {c.get('reaction_tf', '?')} candles"

    chk, conf = c.get("vol_checked"), c.get("vol_confirmed")
    if not chk:
        raw["volume_confirmation"], det["volume_confirmation"] = None, "no reaction candle had enough prior volume history"
    else:
        raw["volume_confirmation"] = (conf + 0.5) / (chk + 1.0)
        det["volume_confirmation"] = f"{conf}/{chk} reaction candles >=1.5x volume (shrunk toward 0.5)"

    dens = c.get("density")
    if dens is None:
        raw["volume_density"], det["volume_density"] = None, "volume profile unavailable for this band"
    else:
        raw["volume_density"] = min(max(dens, 0.0), cfg["density_cap"]) / cfg["density_cap"]
        det["volume_density"] = f"{dens:.2f}x profile-average density (cap {cfg['density_cap']:g}x)"

    last = c.get("last_event_ms")
    if last is None:
        raw["recency"], det["recency"] = None, "no dated event"
    else:
        age = max(0.0, (now_ms - last) / DAY_MS)
        raw["recency"] = 0.5 ** (age / cfg["half_life_days"])
        det["recency"] = f"newest event {_day(last)} ({age:.0f}d ago, half-life {cfg['half_life_days']:g}d)"

    fh = c.get("flip_held")
    if fh is None:
        raw["role_reversal"], det["role_reversal"] = None, c.get("flip_detail") or "role-reversal history unavailable"
    else:
        raw["role_reversal"] = min(fh, cfg["flip_cap"]) / cfg["flip_cap"]
        det["role_reversal"] = c.get("flip_detail") or f"{fh} opposite-role reaction(s) before the level broke"

    d = abs(price - c["price"])
    if atr_val and atr_val > 0:
        scale, sb = cfg["distance_atr_mult"] * atr_val, f"2 x ATR14 = {_usd(cfg['distance_atr_mult'] * atr_val)}"
    else:
        scale, sb = cfg["fallback_distance_pct"] * price, f"{cfg['fallback_distance_pct'] * 100:g}% of price (ATR14 unavailable)"
    raw["distance"] = 1.0 / (1.0 + d / scale)
    det["distance"] = f"{_usd(d)} away ({100 * d / price:.2f}%); scale {sb}"

    avail = sum(w[k] for k, v in raw.items() if v is not None)
    total = 100.0 * sum(w[k] * v for k, v in raw.items() if v is not None) / avail if avail else 0.0
    s = dict(c)
    s["factors"] = {k: {"weight": w[k], "value": None if v is None else round(v, 4),
                        "points": None if v is None else round(w[k] * v, 3), "detail": det[k]} for k, v in raw.items()}
    s.update({"total": round(total, 3), "coverage": round(avail / sum(w.values()), 3),
              "distance_usd": d, "distance_pct": round(100 * d / price, 3)})
    return s


def _explain(sel, nearest, scored, tie, top, cfg, is_support) -> List[str]:
    kind = "support" if is_support else "resistance"
    if sel is None:
        return [f"No eligible confirmed {kind} candidate (see excluded list and coverage)."]
    L = [f"Best-fit {kind} {_usd(sel['price'])}: evidence score {sel['total']:.1f}/100 at {sel['coverage'] * 100:.0f}% factor coverage."]
    if len(tie) > 1:
        top_c = max(tie, key=lambda s: s["total"])
        L.append(f"{len(tie)} eligible candidates scored within {cfg['tie_margin']:g} points of the top score ({top:.1f}); "
                 f"the closest to price was chosen" + ("" if top_c is sel else f" over higher scorer {_usd(top_c['price'])} ({top_c['total']:.1f})") + ".")
    if sel is nearest:
        others = sorted([s for s in scored if s is not sel], key=lambda s: -s["total"])
        L.append("It is also the nearest confirmed level." + (f" Runner-up: {_usd(others[0]['price'])} scored {others[0]['total']:.1f}." if others else ""))
        return L
    L.append(f"Nearest confirmed {kind} {_usd(nearest['price'])} ({nearest['distance_pct']:.2f}% away) scored {nearest['total']:.1f}"
             + ("" if nearest["coverage"] >= cfg["min_coverage"] else " but is ineligible (coverage too low)")
             + f" versus {sel['total']:.1f} for the selected level ({sel['distance_pct']:.2f}% away).")
    diffs = []
    for k, f in sel["factors"].items():
        g = nearest["factors"][k]
        if f["points"] is not None and g["points"] is not None:
            diffs.append((f["points"] - g["points"], k, f["detail"], g["detail"]))
    for dp, k, a, b in sorted(diffs, key=lambda t: -abs(t[0]))[:3]:
        if abs(dp) >= 0.05:
            L.append(f"  {k}: {dp:+.1f} pts vs nearest ({a}; nearest: {b}).")
    ru = sorted([s for s in scored if s is not sel and s is not nearest], key=lambda s: -s["total"])
    if ru:
        L.append(f"Runner-up (other than nearest): {_usd(ru[0]['price'])} scored {ru[0]['total']:.1f}.")
    return L


def rank_side(cands: List[Dict[str, Any]], price: float, atr_val: Optional[float], now_ms: int,
              is_support: bool, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Score and select for ONE side. Wrong-side and unconfirmed candidates are never ranked."""
    cfg = _cfg(cfg)
    pool, excluded, wrong, far = [], [], 0, []
    for c in cands:
        if (not c.get("confirmed", True)) or c.get("basis") in UNCONFIRMED_BASES:
            excluded.append({"price": c.get("price"), "reason": "not a confirmed level - provisional levels are never ranked"})
            continue
        if (is_support and c["price"] >= price) or ((not is_support) and c["price"] <= price):
            wrong += 1
            continue
        dpct = abs(c["price"] - price) / price
        if dpct > cfg["max_distance_pct"]:
            far.append({"price": c["price"], "distance_pct": round(100 * dpct, 2)})
            continue
        pool.append(c)
    scored = sorted((score_candidate(c, price, atr_val, now_ms, cfg) for c in pool),
                    key=lambda s: (-s["total"], s["distance_usd"]))
    side = "sup" if is_support else "res"
    for s in scored:
        s["id"] = f"{side}-{round(s['price'])}"
        s["eligible"] = s["coverage"] >= cfg["min_coverage"]
        if not s["eligible"]:
            excluded.append({"price": s["price"], "reason": f"factor coverage {s['coverage'] * 100:.0f}% < {cfg['min_coverage'] * 100:.0f}% - shown, not eligible"})
    eligible = [s for s in scored if s["eligible"]]
    nearest = min(scored, key=lambda s: s["distance_usd"]) if scored else None
    sel, tie, top = None, [], None
    if eligible:
        top = max(s["total"] for s in eligible)
        tie = [s for s in eligible if top - s["total"] <= cfg["tie_margin"] + 1e-9]
        sel = min(tie, key=lambda s: s["distance_usd"])
    expl = (_explain(sel, nearest, scored, tie, top, cfg, is_support) if scored else
            [f"No confirmed {'support below' if is_support else 'resistance above'} price within {cfg['max_distance_pct'] * 100:.0f}% of price"
             + (f" ({len(far)} beyond the window)." if far else ".")])
    if far and scored:
        expl.append(f"{len(far)} further confirmed level(s) lie beyond {cfg['max_distance_pct'] * 100:.0f}% of price and were not ranked.")
    return {
        "candidates": scored, "selected_id": sel["id"] if sel else None, "nearest_id": nearest["id"] if nearest else None,
        "tie_group_ids": [s["id"] for s in tie], "top_score": top, "pool_size": len(scored),
        "excluded": excluded, "excluded_wrong_side": wrong,
        "out_of_range": sorted(far, key=lambda x: x["distance_pct"]), "max_distance_pct": cfg["max_distance_pct"],
        "explanation": expl,
    }


def flip_history(arr: Optional[Dict[str, List[float]]], lo_band: float, hi_band: float, is_support_cand: bool,
                 member_idx: Optional[List[int]] = None, look_ahead: int = 5):
    """Role reversal. For a RESISTANCE candidate: support reactions (touch from above + bounce) that happened before
    price closed below the band. For a SUPPORT candidate: resistance reactions before price closed above it.
    Returns (held_count | None, detail, break_date). Reactions within `look_ahead` candles of a member pivot are
    excluded (formation events); each reaction is a distinct event because count_reactions skips past each one."""
    from sr_analysis import count_reactions
    if not arr or not arr.get("close"):
        return None, "role-reversal history unavailable (no candles)", None
    mid = (lo_band + hi_band) / 2.0
    tol = max(0.005, ((hi_band - lo_band) / 2.0) / mid)
    res = count_reactions(list(arr["close"]), list(arr["high"]), list(arr["low"]), mid,
                          is_support=not is_support_cand, tol_pct=tol, look_ahead=look_ahead)
    mem = member_idx or []
    ev = [e for e in res["events"] if not any(abs(e["idx"] - m) <= look_ahead for m in mem)]
    if not ev:
        return 0, "no opposite-role reactions in this history", None
    closes = arr["close"]
    brk = next((i for i in range(ev[0]["idx"] + 1, len(closes))
                if (closes[i] < lo_band * (1 - tol) if is_support_cand is False else closes[i] > hi_band * (1 + tol))), None)
    if brk is None:
        return 0, "opposite-role reactions exist but the level has not been broken through, so no flip", None
    held = [e for e in ev if e["idx"] < brk]
    role, other = ("resistance", "support") if not is_support_cand else ("support", "resistance")
    bd = _day(arr["ts"][brk])
    dates = ", ".join(_day(arr["ts"][e["idx"]]) for e in held[:3])
    return len(held), f"{len(held)} {other} reaction(s) ({dates}) before price broke through on {bd}; now acting as {role}", bd


# ── adapter: builds candidates from the app's own calculations (reuses sr_evidence / sr_analysis) ──
def _completed(ts, idx, right, interval_ms, now_ms) -> bool:
    j = idx + right
    return j < len(ts) and ts[j] + interval_ms <= now_ms


def build_best_fit(daily: Optional[Dict[str, List[float]]], h4: Optional[Dict[str, List[float]]], price: Optional[float],
                   now_ms: int, daily_vp: Optional[dict] = None, h4_vp: Optional[dict] = None,
                   existing_sr: Optional[Dict[str, Any]] = None, cfg: Optional[Dict[str, Any]] = None,
                   h4_window: int = 90, daily_swing_window: int = 120) -> Dict[str, Any]:
    from sr_analysis import detect_swings
    from sr_evidence import cluster_swings, daily_zones_with_members, zone_reactions, volume_at_band, classify_level_source
    from sr_recent import atr

    cfg = _cfg(cfg)
    out: Dict[str, Any] = {"ok": False, "error": None, "price": price, "notes": [], "config": {
        k: (v if k not in ("tier",) else {str(a): b for a, b in v.items()}) for k, v in cfg.items()}}
    if price is None or not (daily or h4):
        out["error"] = "no price or no candles available"
        return out

    a = None
    if daily:
        n_c = len(daily["close"]) - (0 if daily["ts"][-1] + DAY_MS <= now_ms else 1)
        a = atr(daily["high"][:n_c], daily["low"][:n_c], daily["close"][:n_c])
    out["atr14_daily"] = a
    if a is None:
        out["notes"].append("daily ATR14 unavailable: distance factor uses a % of price scale")

    w4 = {k: v[-h4_window:] for k, v in h4.items()} if h4 else None
    swing_prices: List[float] = []
    if daily:
        out["daily_latest_ts_ms"], out["daily_latest_close"] = daily["ts"][-1], daily["close"][-1]
    if w4:
        out["h4_latest_ts_ms"], out["h4_latest_close"] = w4["ts"][-1], w4["close"][-1]
    out["headline_price_vs_daily_close_pct"] = round(100 * abs(price - daily["close"][-1]) / price, 3) if daily else None

    for is_support in (True, False):
        side = "support" if is_support else "resistance"
        cands: List[Dict[str, Any]] = []
        if daily:
            for z in daily_zones_with_members(daily["high"], daily["low"], daily["ts"], find_high=not is_support):
                if not z["qualifies"]:
                    continue
                cands.append({"min": z["min"], "max": z["max"], "price": z["price"], "major_score": z["score"],
                              "tfs": ["1d"], "sources": ["daily major zone"],
                              "members": [{"tf": "1d", "idx": m["idx"], "ts": daily["ts"][m["idx"]], "price": m["price"], "weight": m["weight"]} for m in z["members"]]})
            off = max(0, len(daily["close"]) - daily_swing_window)
            sh, sl = detect_swings(daily["high"][off:], daily["low"][off:], 2, 2)
            pts = [(i + off, p) for i, p in (sl if is_support else sh) if _completed(daily["ts"], i + off, 2, DAY_MS, now_ms)]
            swing_prices += [p for _, p in (sl if is_support else sh)]
            for z in cluster_swings(pts, 0.01, daily["ts"]):
                cands.append({"min": z["min"], "max": z["max"], "price": z["midpoint"], "major_score": None, "tfs": ["1d"],
                              "sources": ["daily +/-2 swing"],
                              "members": [{"tf": "1d", "idx": m["idx"], "ts": daily["ts"][m["idx"]], "price": m["price"], "weight": None} for m in z["members"]]})
        if w4:
            sh, sl = detect_swings(w4["high"], w4["low"], 3, 3)
            pts = [(i, p) for i, p in (sl if is_support else sh) if _completed(w4["ts"], i, 3, H4_MS, now_ms)]
            swing_prices += [p for _, p in (sl if is_support else sh)]
            for z in cluster_swings(pts, 0.008, w4["ts"]):
                cands.append({"min": z["min"], "max": z["max"], "price": z["midpoint"], "major_score": None, "tfs": ["4h"],
                              "sources": ["4h +/-3 swing"],
                              "members": [{"tf": "4h", "idx": m["idx"], "ts": w4["ts"][m["idx"]], "price": m["price"], "weight": None} for m in z["members"]]})

        merged = [m for m in merge_candidates(cands, cfg["merge_pct"], cfg["event_dedup_pct"], is_support)]
        for c in merged:
            tf = "1d" if ("1d" in c["tfs"] and daily) else "4h"
            arr, vp = (daily, daily_vp) if tf == "1d" else (w4, h4_vp)
            c["reaction_tf"] = tf
            idxs = [m["idx_by_tf"][tf] for m in c["members"] if m["idx_by_tf"].get(tf) is not None]
            zone = {"min": c["min"], "max": c["max"], "midpoint": (c["min"] + c["max"]) / 2.0, "width_usd": c["max"] - c["min"],
                    "price": c["price"], "members": [{"idx": i} for i in idxs]}
            rx = zone_reactions(zone, arr["close"], arr["high"], arr["low"], arr["ts"], is_support, arr["volume"], with_time=False) if arr else {"ok": False}
            last = max(m["ts"] for m in c["members"])
            if rx.get("ok"):
                c["reactions_total"], c["reactions_independent"] = rx["total"], rx["independent"]
                ind_idx = [e["idx"] for e in rx["events"] if not e["is_formation_swing"]]
                if ind_idx:
                    last = max(last, arr["ts"][max(ind_idx)])
                vc = rx.get("volume_confirmation") or {}
                c["vol_checked"], c["vol_confirmed"] = vc.get("checked"), vc.get("confirmed")
            band = volume_at_band((vp or {}).get("bins") or [], c["min"], c["max"]) if vp and vp.get("ok") else None
            c["density"] = band["density_vs_average"] if band else None
            fa, ftf = (daily, "1d") if daily else (w4, "4h")        # flips need long history: daily first
            fidx = [m["idx_by_tf"][ftf] for m in c["members"] if m["idx_by_tf"].get(ftf) is not None]
            c["flip_held"], c["flip_detail"], c["flip_break_date"] = flip_history(fa, c["min"], c["max"], is_support, fidx)
            c["last_event_ms"] = last
            c["n_events"] = len(c["members"])
        out[side] = rank_side(merged, price, a, now_ms, is_support, cfg)

    if existing_sr:
        hl = {}
        for k in ("nearest_support", "nearest_resistance"):
            lvl = existing_sr.get(k)
            try:
                hl[k] = {"level": lvl, "source": classify_level_source(lvl, swing_prices)}
            except Exception as e:  # provenance is informational only
                hl[k] = {"level": lvl, "source": f"unavailable: {e}"}
        out["headline"] = hl
    out["ok"] = True
    return out
