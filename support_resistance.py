"""
support_resistance.py — BTC support/resistance from Binance OHLCV.

Daily (1d): major structure from swing highs/lows of daily high/low.
4-hour (4h): nearer-term structure from 4h high/low swings.

Primary host: api.binance.com, then data-api.binance.vision as fallback (the vision host was timing out).
Levels are not invented; on failure returns ok=False.
"""
from __future__ import annotations

import logging
from typing import List, Optional, Tuple

import requests

logger = logging.getLogger(__name__)
TIMEOUT = 15
HEADERS = {"User-Agent": "crypto-app-home/1.0"}
BINANCE_KLINES = "https://api.binance.com/api/v3/klines"
BINANCE_KLINES_FALLBACK = "https://data-api.binance.vision/api/v3/klines"   # tried only if the primary host fails
SYMBOL = "BTCUSDT"


def _swings_hl(highs: List[float], lows: List[float], left: int = 2, right: int = 2):
    """Swing highs from high series, swing lows from low series."""
    sh, sl = [], []
    n = len(highs)
    for i in range(left, n - right):
        hw = highs[i - left: i + right + 1]
        lw = lows[i - left: i + right + 1]
        if highs[i] == max(hw) and hw.count(highs[i]) == 1:
            sh.append((i, highs[i]))
        if lows[i] == min(lw) and lw.count(lows[i]) == 1:
            sl.append((i, lows[i]))
    return sh, sl


def _nearest_below(price, levels):
    below = [x for x in levels if x < price]
    return max(below) if below else None


def _nearest_above(price, levels):
    above = [x for x in levels if x > price]
    return min(above) if above else None


def _major_below(price, levels):
    below = sorted(x for x in levels if x < price)
    if not below:
        return None
    if len(below) == 1:
        return below[0]
    return below[max(0, len(below) // 4)]


def _major_above(price, levels):
    above = sorted(x for x in levels if x > price)
    if not above:
        return None
    if len(above) == 1:
        return above[0]
    return above[min(len(above) - 1, (3 * len(above)) // 4)]


def fmt_level(x: Optional[float]) -> str:
    if x is None:
        return "—"
    if x >= 1000:
        return f"${x:,.0f}"
    return f"${x:,.2f}"


def _valid_candles(rows) -> Optional[Tuple[List[float], List[float], List[float]]]:
    """Return (highs, lows, closes) only if every candle is genuine OHLC: 0 < low <= close <= high."""
    if not isinstance(rows, list) or len(rows) < 20:
        return None
    highs, lows, closes = [], [], []
    try:
        for row in rows:
            h, lo, c = float(row[2]), float(row[3]), float(row[4])
            if not (0 < lo <= c <= h):
                return None
            highs.append(h)
            lows.append(lo)
            closes.append(c)
    except (TypeError, ValueError, IndexError):
        return None
    return highs, lows, closes


def _fetch_ohlc(interval: str, limit: int):
    """Binance BTCUSDT candles. Primary host (api.binance.com) first, then data-api.binance.vision. None if neither gives clean data."""
    for url in (BINANCE_KLINES, BINANCE_KLINES_FALLBACK):
        try:
            r = requests.get(
                url,
                params={"symbol": SYMBOL, "interval": interval, "limit": limit},
                headers=HEADERS,
                timeout=TIMEOUT,
            )
            if r.status_code != 200:
                logger.warning("Binance klines %s HTTP %s (%s)", interval, r.status_code, url)
                continue
            ohlc = _valid_candles(r.json())
            if ohlc:
                return ohlc
        except Exception as e:
            logger.warning("Binance klines %s failed on %s: %s", interval, url, e)
    return None


def _levels_for_tf(interval: str, limit: int, left: int = 2, right: int = 2) -> Optional[dict]:
    ohlc = _fetch_ohlc(interval, limit)
    if not ohlc:
        return None
    highs, lows, closes = ohlc
    price = closes[-1]
    sh, sl = _swings_hl(highs, lows, left=left, right=right)
    res = [h for _, h in sh]
    sup = [lo for _, lo in sl]
    ns = _nearest_below(price, sup)
    nr = _nearest_above(price, res)
    ms = _major_below(price, sup)
    mr = _major_above(price, res)
    # If no confirmed swing low sits below price (common after a sharp break),
    # use genuine candle lows from the same series — still OHLC structure, not invented %.
    # Prefer the closest low below price for nearest; period minimum for major if missing.
    lows_below = [x for x in lows if x < price]
    if ns is None and lows_below:
        ns = max(lows_below)  # closest below = highest low still under price
    if ms is None and lows_below:
        ms = min(lows_below)  # period floor among lows under price
    highs_above = [x for x in highs if x > price]
    if nr is None and highs_above:
        nr = min(highs_above)
    if mr is None and highs_above:
        mr = max(highs_above)
    return {
        "price": price,
        "nearest_support": ns,
        "nearest_resistance": nr,
        "major_support": ms,
        "major_resistance": mr,
        "n_candles": len(closes),
        "interval": interval,
    }


def levels_from_closes(closes: List[float]) -> dict:
    """Backward-compatible helper used by tests (close-only swings). """
    highs = lows = closes
    price = closes[-1]
    sh, sl = _swings_hl(highs, lows, left=2, right=2)
    res = [h for _, h in sh]
    sup = [lo for _, lo in sl]
    return {
        "ok": True,
        "price": price,
        "nearest_support": _nearest_below(price, sup),
        "nearest_resistance": _nearest_above(price, res),
        "major_support": _major_below(price, sup),
        "major_resistance": _major_above(price, res),
        "summary": f"BTC last close {fmt_level(price)}.",
        "method": "close swings (test helper)",
        "source": "test",
        "levels_support": [],
        "levels_resistance": [],
    }


# ── Daily MAJOR levels ────────────────────────────────────────────────────────────────────────
# Significant historical turning points, not minor fluctuations:
#   * 500 daily candles (~16 months) instead of ~90 days
#   * a pivot must be the extreme of its neighbourhood (STRONG = ±14 days, weight 2; MEDIUM = ±7 days, weight 1)
#     and the swing around it must be large (>=7% / >=3.5% high-to-low range), so noise is ignored
#   * pivots within CLUSTER_PCT of each other are one zone; a zone qualifies with weight >= MIN_ZONE_SCORE
#     (one strong pivot, or two medium touches)
#   * major support = nearest qualifying swing-low zone BELOW price; major resistance = nearest qualifying
#     swing-high zone ABOVE price. The level is the strongest pivot's actual candle high/low.
DAILY_LIMIT = 500
STRONG_N, MEDIUM_N = 14, 7
CLUSTER_PCT = 0.01
MIN_ZONE_SCORE = 2


PROM_STRONG, PROM_MEDIUM = 0.07, 0.035      # swing size (high-to-low range inside the pivot's window)


def _pivot_weights(highs: List[float], lows: List[float], find_high: bool) -> dict:
    """index -> weight (2 strong, 1 medium) for confirmed pivots on one series. A pivot must be the extreme of
    its +/-N-day window AND the window's high-to-low range must be large enough (prominence), which is what
    separates real turning points from day-to-day noise."""
    values = highs if find_high else lows
    out = {}
    for n, w, prom in ((MEDIUM_N, 1, PROM_MEDIUM), (STRONG_N, 2, PROM_STRONG)):
        for i in range(n, len(values) - n):
            win = values[i - n: i + n + 1]
            ext = max(win) if find_high else min(win)
            if values[i] != ext or win.count(values[i]) != 1:
                continue
            if find_high:
                swing = (highs[i] - min(lows[i - n: i + n + 1])) / highs[i]
            else:
                swing = (max(highs[i - n: i + n + 1]) - lows[i]) / lows[i]
            if swing >= prom:
                out[i] = max(out.get(i, 0), w)
    return out


def _zones(values: List[float], weights: dict) -> List[dict]:
    pts = sorted(((values[i], i, w) for i, w in weights.items()), key=lambda t: t[0])
    zones, cur = [], []
    for p in pts:
        if cur and p[0] <= cur[0][0] * (1 + CLUSTER_PCT):
            cur.append(p)
        else:
            if cur:
                zones.append(cur)
            cur = [p]
    if cur:
        zones.append(cur)
    out = []
    for z in zones:
        rep = max(z, key=lambda t: (t[2], t[1]))          # strongest pivot, then most recent
        out.append({"price": rep[0], "score": sum(t[2] for t in z), "touches": len(z), "last_idx": max(t[1] for t in z)})
    return out


def major_levels_from_candles(highs: List[float], lows: List[float], price: float) -> dict:
    res_z = [z for z in _zones(highs, _pivot_weights(highs, lows, True)) if z["score"] >= MIN_ZONE_SCORE]
    sup_z = [z for z in _zones(lows, _pivot_weights(highs, lows, False)) if z["score"] >= MIN_ZONE_SCORE]
    below = [z for z in sup_z if z["price"] < price]
    above = [z for z in res_z if z["price"] > price]
    return {
        "major_support": max(below, key=lambda z: z["price"])["price"] if below else None,
        "major_resistance": min(above, key=lambda z: z["price"])["price"] if above else None,
        "support_zones": sorted(sup_z, key=lambda z: -z["price"]),
        "resistance_zones": sorted(res_z, key=lambda z: z["price"]),
    }


def _daily_levels() -> Optional[dict]:
    """Daily levels. nearest_* keep the previous behaviour (±2-day swings over the last ~120 candles);
    major_* use the multi-scale zone method above over the full history."""
    ohlc = _fetch_ohlc("1d", DAILY_LIMIT)
    if not ohlc:
        return None
    highs, lows, closes = ohlc
    price = closes[-1]
    rh, rl = highs[-120:], lows[-120:]
    sh, sl = _swings_hl(rh, rl, left=2, right=2)
    ns = _nearest_below(price, [lo for _, lo in sl])
    nr = _nearest_above(price, [h for _, h in sh])
    lows_below = [x for x in rl if x < price]
    highs_above = [x for x in rh if x > price]
    if ns is None and lows_below:
        ns = max(lows_below)
    if nr is None and highs_above:
        nr = min(highs_above)
    maj = major_levels_from_candles(highs, lows, price)
    return {
        "price": price,
        "nearest_support": ns,
        "nearest_resistance": nr,
        "major_support": maj["major_support"],
        "major_resistance": maj["major_resistance"],
        "support_zones": maj["support_zones"],
        "resistance_zones": maj["resistance_zones"],
        "n_candles": len(closes),
        "interval": "1d",
    }


def fetch_btc_support_resistance(days: int = 90) -> dict:
    empty = {
        "ok": False, "price": None,
        "nearest_support": None, "nearest_resistance": None,
        "major_support": None, "major_resistance": None,
        "summary": "BTC support/resistance unavailable — Binance history did not load.",
        "method": "Binance BTCUSDT swing highs/lows",
        "source": None, "levels_support": [], "levels_resistance": [],
        "daily": None, "h4": None,
        "analysis": None,
    }
    try:
        daily = _daily_levels()
        h4 = _levels_for_tf("4h", limit=90, left=3, right=3)
    except Exception as e:
        logger.warning("S/R fetch failed: %s", e)
        empty["summary"] = f"BTC support/resistance unavailable — {e}."
        return empty

    if not daily and not h4:
        return empty

    price = (daily or h4)["price"]
    # Prefer 4h for nearest, daily for major
    ns = (h4 or {}).get("nearest_support") or (daily or {}).get("nearest_support")
    nr = (h4 or {}).get("nearest_resistance") or (daily or {}).get("nearest_resistance")
    if daily:                       # daily loaded: its major levels stand on their own (None = no qualifying zone)
        ms, mr = daily.get("major_support"), daily.get("major_resistance")
    else:                           # daily failed to load: fall back to 4h (labelled as 4h in the table)
        ms, mr = (h4 or {}).get("major_support"), (h4 or {}).get("major_resistance")

    bits = [f"BTC last price {fmt_level(price)} (Binance {SYMBOL})."]
    if ns or nr:
        bits.append(f"Nearer-term (4h) range {fmt_level(ns)} – {fmt_level(nr)}.")
    if ms or mr:
        bits.append(f"Daily structure {fmt_level(ms)} – {fmt_level(mr)}.")

    result = {
        "ok": True,
        "price": price,
        "nearest_support": ns,
        "nearest_resistance": nr,
        "major_support": ms,
        "major_resistance": mr,
        "summary": " ".join(bits),
        "method": "Binance BTCUSDT: 4h swings (near) + 1d major zones (±7/±14-day pivots, 500 candles)",
        "source": "binance",
        "daily": daily,
        "h4": h4,
        "levels_support": [],
        "levels_resistance": [],
        "analysis": None,
    }

    # Transparent analysis is additive only — never alters the levels above.
    try:
        from sr_analysis import build_transparent_analysis
        result["analysis"] = build_transparent_analysis(result)
    except Exception as e:
        logger.warning("S/R transparency analysis failed (levels still valid): %s", e)
        result["analysis"] = None

    return result

