"""
sr_zones.py - USER-DEFINED zones (e.g. an order block you marked by hand). Pure analysis of the existing daily candles.

The zone bounds come from sr_user_zones.json (repo root):
    {"zones": [{"name": "Order block Jun-Dec 2026", "low": 57900, "high": 60156, "note": "free text"}]}
Nothing here is a confirmed support/resistance level and nothing here feeds best-fit scoring. For each zone it reports,
from real candles only: where price is, the touch clusters, deviations (a wick well beyond the zone that closed back on
the other side), the final exit candle with its volume, the role the zone now plays, and the role-reversal history.

Definitions (daily candles, completed candles only):
  touch        a candle whose range overlaps the zone; touches within CLUSTER_GAP_DAYS of each other form one cluster
  deviation    wick beyond the zone by >= DEVIATION_PCT of the edge, yet the candle closed back at/inside that edge
  exit         the first candle of the CURRENT unbroken run of closes beyond the zone on price's side
  volume mult  candle volume / mean volume of the previous 20 candles
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

DAY_MS = 86_400_000
DEVIATION_PCT = 0.02
CLUSTER_GAP_DAYS = 5
DEFAULT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sr_user_zones.json")


def _day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def load_zones(path: Optional[str] = None) -> Tuple[List[Dict[str, Any]], List[str]]:
    """(valid zones, problems). A missing file is not an error (no zones); invalid entries are reported, never silently dropped."""
    path = path or DEFAULT_PATH
    if not os.path.exists(path):
        return [], []
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception as e:
        return [], [f"{os.path.basename(path)} unreadable: {e}"]
    items = raw.get("zones") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return [], [f"{os.path.basename(path)}: 'zones' must be a list"]
    zones, errs = [], []
    for i, z in enumerate(items, 1):
        try:
            lo, hi = float(z["low"]), float(z["high"])
            if not (0 < lo < hi):
                raise ValueError("need 0 < low < high")
            zones.append({"name": str(z.get("name") or f"Zone {i}"), "low": lo, "high": hi, "note": str(z.get("note") or "")})
        except Exception as e:
            errs.append(f"zone #{i} ignored: {type(e).__name__}: {e}")
    return zones, errs


def analyse_zone(z: Dict[str, Any], daily: Optional[Dict[str, List[float]]], price: Optional[float], now_ms: int,
                 interval_ms: int = DAY_MS) -> Dict[str, Any]:
    lo, hi = z["low"], z["high"]
    mid = (lo + hi) / 2.0
    out: Dict[str, Any] = {
        "name": z["name"], "low": lo, "high": hi, "mid": mid, "width_pct": round(100 * (hi - lo) / mid, 2), "note": z.get("note", ""),
        "ok": False, "error": None, "position": None, "distance_pct": None, "clusters": [], "deviations": [],
        "exit": None, "role": None, "flip_held": None, "flip_detail": None, "ui_text": None,
        "settings": {"deviation_pct": DEVIATION_PCT, "cluster_gap_days": CLUSTER_GAP_DAYS},
    }
    try:
        H = [float(x) for x in daily["high"]]; L = [float(x) for x in daily["low"]]; C = [float(x) for x in daily["close"]]
        V = [float(x) for x in daily["volume"]]; T = [int(x) for x in daily["ts"]]
    except Exception as e:
        out["error"] = f"daily candles missing or malformed: {e}"
        return out
    n = len(C)
    if price is None or n < 30 or not (len(H) == len(L) == len(V) == len(T) == n):
        out["error"] = "no price, fewer than 30 daily candles, or inconsistent arrays"
        return out
    nc = n if T[-1] + interval_ms <= now_ms else n - 1          # completed candles only
    mult = lambda i: (V[i] / (sum(V[i - 20:i]) / 20.0)) if i >= 20 and sum(V[i - 20:i]) > 0 else None

    out["position"] = "below" if price < lo else "above" if price > hi else "inside"
    out["distance_pct"] = round(100 * (lo - price) / price, 2) if price < lo else round(100 * (price - hi) / price, 2) if price > hi else 0.0

    touch = [i for i in range(nc) if L[i] <= hi and H[i] >= lo]
    groups: List[List[int]] = []
    for i in touch:
        if groups and i - groups[-1][-1] <= CLUSTER_GAP_DAYS:
            groups[-1].append(i)
        else:
            groups.append([i])
    for g in groups:
        ms_ = [m for m in (mult(i) for i in g) if m is not None]
        out["clusters"].append({"start": _day(T[g[0]]), "end": _day(T[g[-1]]), "days": len(g), "max_vol_mult": round(max(ms_), 2) if ms_ else None})

    for i in range(nc):
        if L[i] < lo * (1 - DEVIATION_PCT) and C[i] >= lo:
            kind, ext, beyond = "below", L[i], 100 * (lo - L[i]) / lo
        elif H[i] > hi * (1 + DEVIATION_PCT) and C[i] <= hi:
            kind, ext, beyond = "above", H[i], 100 * (H[i] - hi) / hi
        else:
            continue
        m = mult(i)
        out["deviations"].append({"type": kind, "date": _day(T[i]), "extreme": ext, "close": C[i], "pct_beyond": round(beyond, 2),
                                  "vol_mult": round(m, 2) if m is not None else None})

    side = "below" if C[nc - 1] < lo else "above" if C[nc - 1] > hi else None
    if side:
        j = nc - 1
        while j - 1 >= 0 and ((C[j - 1] < lo) if side == "below" else (C[j - 1] > hi)):
            j -= 1
        if j > 0:
            peak = [m for m in (mult(k) for k in range(j, min(j + 3, nc))) if m is not None]
            since = C[j:nc]
            out["exit"] = {
                "side": side, "date": _day(T[j]), "close": C[j], "change_pct": round(100 * (C[j] / C[j - 1] - 1), 2),
                "vol_mult": round(mult(j), 2) if mult(j) is not None else None,
                "peak_vol_mult_3d": round(max(peak), 2) if peak else None, "days_since": nc - 1 - j,
                "closes_since_extreme": max(since) if side == "below" else min(since),
            }
    pos = out["position"]
    if pos == "inside":
        out["role"] = "price is inside the zone"
    elif pos == "below":
        out["role"] = "acting as resistance (broken down through)" if out["exit"] else "overhead zone, no close below it yet"
    else:
        out["role"] = "acting as support (broken up through)" if out["exit"] else "underlying zone, no close above it yet"
    if pos != "inside":
        try:
            from sr_bestfit import flip_history
            held, detail, _ = flip_history({"close": C[:nc], "high": H[:nc], "low": L[:nc], "ts": T[:nc]}, lo, hi, is_support_cand=(pos == "above"))
            out["flip_held"], out["flip_detail"] = held, detail
        except Exception as e:
            out["flip_detail"] = f"role-reversal history unavailable: {type(e).__name__}: {e}"

    ex = out["exit"]
    if pos == "inside":
        out["ui_text"] = "price inside the zone"
    else:
        t = f"price {out['distance_pct']:.1f}% {pos} the zone"
        if ex:
            t += (f"; broke {'down' if ex['side'] == 'below' else 'up'} {ex['date']}"
                  + (f" on {ex['vol_mult']:.1f}x volume" if ex["vol_mult"] else "")
                  + f"; now {'resistance' if ex['side'] == 'below' else 'support'}")
        else:
            t += "; no close beyond it yet"
        out["ui_text"] = t
    out["ok"] = True
    return out


def build_user_zones(daily, price, now_ms, path: Optional[str] = None) -> Dict[str, Any]:
    zones, errs = load_zones(path)
    return {"source": path or DEFAULT_PATH, "errors": errs, "zones": [analyse_zone(z, daily, price, now_ms) for z in zones],
            "note": "manual zones: NOT confirmed support/resistance and not part of best-fit scoring"}


def zone_rows(user_zones: Optional[Dict[str, Any]], fmt: Callable[[Any], str]) -> List[List[str]]:
    rows = []
    for z in (user_zones or {}).get("zones") or []:
        txt = z["ui_text"] if z.get("ok") else f"unavailable: {z.get('error')}"
        rows.append([f"Zone (manual): {z['name']}", f"{fmt(z['low'])} - {fmt(z['high'])}", f"1d - {txt}; 50% {fmt(z['mid'])}"])
    return rows


def report_lines(user_zones: Optional[Dict[str, Any]]) -> List[str]:
    if not isinstance(user_zones, dict):
        return ["  MISSING: user zones (not computed)"]
    L = [f"  source: {user_zones.get('source')}  ({user_zones.get('note')})"]
    L += [f"  PROBLEM: {e}" for e in user_zones.get("errors") or []]
    if not user_zones.get("zones") and not user_zones.get("errors"):
        L.append("  none defined")
    for z in user_zones.get("zones") or []:
        L.append(f"  [{z['name']}] ${z['low']:,.0f} - ${z['high']:,.0f}  (50% ${z['mid']:,.0f}, width {z['width_pct']}%)" + (f"  note: {z['note']}" if z.get("note") else ""))
        if not z.get("ok"):
            L.append(f"    MISSING: analysis ({z.get('error')})")
            continue
        L.append(f"    position: price {z['position']} the zone ({z['distance_pct']}% from the nearest edge); role: {z['role']}")
        L.append("    touch clusters: " + ("; ".join(f"{c['start']}..{c['end']} ({c['days']}d, max vol {c['max_vol_mult']}x)" for c in z["clusters"][-8:]) or "none"))
        for d in z["deviations"][-6:]:
            L.append(f"    deviation {d['type']}: {d['date']} wick {d['pct_beyond']}% beyond, closed {d['close']:,.0f}, vol {d['vol_mult']}x")
        ex = z.get("exit")
        if ex:
            L.append(f"    exit: first close {ex['side']} the zone {ex['date']} at ${ex['close']:,.0f} ({ex['change_pct']}% day, vol {ex['vol_mult']}x, "
                     f"peak {ex['peak_vol_mult_3d']}x over 3 days); {ex['days_since']} day(s) ago; best close since ${ex['closes_since_extreme']:,.0f}")
        else:
            L.append("    exit: none (no unbroken run of closes beyond the zone)")
        L.append(f"    role reversal: {z['flip_held']} - {z['flip_detail']}" if z.get("flip_detail") else "    role reversal: n/a (price inside zone)")
    return L
