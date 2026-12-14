"""
sr_analysis.py — Transparent, independently verifiable support/resistance analysis.

This module computes ADDITIONAL evidence behind the existing levels from
support_resistance.py. It does NOT replace or alter the nearest/major levels
returned by fetch_btc_support_resistance().

All volume-profile figures derived from candles are labelled as estimates.
Trade-based figures are used only when actual trade data is available.
Missing data is reported as None / empty — never invented.
"""
from __future__ import annotations

import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple

import requests

logger = logging.getLogger(__name__)

TIMEOUT = 15
HEADERS = {"User-Agent": "crypto-app-home/1.0"}
# api.binance.com first (data-api.binance.vision was timing out); vision kept as the fallback.
BINANCE_KLINES = "https://api.binance.com/api/v3/klines"
BINANCE_KLINES_FALLBACK = "https://data-api.binance.vision/api/v3/klines"
# NOTE: depth / aggTrades are NOT requested from this module — they go through
# binance_gate.request() (market_collect.py), whose host order is set in binance_gate.HOSTS.
# These two constants are unused here and are updated only so they cannot point at the failing host.
BINANCE_DEPTH = "https://api.binance.com/api/v3/depth"
BINANCE_AGG_TRADES = "https://api.binance.com/api/v3/aggTrades"
SYMBOL = "BTCUSDT"

# Secondary sources (public, no key)
COINBASE_CANDLES = "https://api.exchange.coinbase.com/products/BTC-USD/candles"
KRAKEN_OHLC = "https://api.kraken.com/0/public/OHLC"

# Cache (process-level; Streamlit cache_data wraps the public entry points)
_CACHE: Dict[str, Tuple[float, Any]] = {}
_CACHE_TTL = 300  # 5 minutes for historical analysis


def _cache_get(key: str):
    item = _CACHE.get(key)
    if item and (time.time() - item[0]) < _CACHE_TTL:
        return item[1]
    return None


def _cache_set(key: str, value: Any):
    _CACHE[key] = (time.time(), value)


# ── Data fetch helpers ───────────────────────────────────────────────────────

def _fetch_binance_klines(interval: str, limit: int) -> Optional[List[list]]:
    """Return raw kline rows (OHLCV) or None. Includes volume (index 5)."""
    cache_key = f"klines:{interval}:{limit}"
    hit = _cache_get(cache_key)
    if hit is not None:
        return hit
    for url in (BINANCE_KLINES, BINANCE_KLINES_FALLBACK):
        try:
            r = requests.get(
                url,
                params={"symbol": SYMBOL, "interval": interval, "limit": limit},
                headers=HEADERS,
                timeout=TIMEOUT,
            )
            if r.status_code != 200:
                logger.warning("klines %s HTTP %s (%s)", interval, r.status_code, url)
                continue
            rows = r.json()
            if isinstance(rows, list) and len(rows) >= 10:
                # basic integrity
                ok = True
                for row in rows:
                    try:
                        h, lo, c, v = float(row[2]), float(row[3]), float(row[4]), float(row[5])
                        if not (0 < lo <= c <= h) or v < 0:
                            ok = False
                            break
                    except (TypeError, ValueError, IndexError):
                        ok = False
                        break
                if ok:
                    _cache_set(cache_key, rows)
                    return rows
        except Exception as e:
            logger.warning("klines %s failed on %s: %s", interval, url, e)
    return None


def _parse_ohlcv(rows: List[list]) -> Dict[str, List[float]]:
    """Extract open, high, low, close, volume, timestamps (ms)."""
    return {
        "open": [float(r[1]) for r in rows],
        "high": [float(r[2]) for r in rows],
        "low": [float(r[3]) for r in rows],
        "close": [float(r[4]) for r in rows],
        "volume": [float(r[5]) for r in rows],
        "ts": [int(r[0]) for r in rows],
    }


def _fetch_coinbase_daily(limit: int = 90) -> Optional[Dict[str, List[float]]]:
    """Coinbase BTC-USD daily candles for cross-check. Granularity 86400."""
    cache_key = f"cb:1d:{limit}"
    hit = _cache_get(cache_key)
    if hit is not None:
        return hit
    try:
        # Coinbase returns newest first; request enough and reverse
        r = requests.get(
            COINBASE_CANDLES,
            params={"granularity": 86400},
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        if r.status_code != 200:
            return None
        rows = r.json()
        if not isinstance(rows, list) or len(rows) < 10:
            return None
        rows = sorted(rows, key=lambda x: x[0])[-limit:]
        out = {
            "ts": [int(x[0]) * 1000 for x in rows],
            "low": [float(x[1]) for x in rows],
            "high": [float(x[2]) for x in rows],
            "open": [float(x[3]) for x in rows],
            "close": [float(x[4]) for x in rows],
            "volume": [float(x[5]) for x in rows],
        }
        _cache_set(cache_key, out)
        return out
    except Exception as e:
        logger.warning("Coinbase candles failed: %s", e)
        return None


def _fetch_kraken_daily(limit: int = 90) -> Optional[Dict[str, List[float]]]:
    """Kraken XXBTZUSD daily OHLC for cross-check."""
    cache_key = f"kr:1d:{limit}"
    hit = _cache_get(cache_key)
    if hit is not None:
        return hit
    try:
        r = requests.get(
            KRAKEN_OHLC,
            params={"pair": "XBTUSD", "interval": 1440},
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        if r.status_code != 200:
            return None
        data = r.json()
        result = data.get("result") or {}
        # key may be XXBTZUSD or XBTUSD
        rows = None
        for k, v in result.items():
            if k != "last" and isinstance(v, list):
                rows = v
                break
        if not rows or len(rows) < 10:
            return None
        rows = rows[-limit:]
        out = {
            "ts": [int(x[0]) * 1000 for x in rows],
            "open": [float(x[1]) for x in rows],
            "high": [float(x[2]) for x in rows],
            "low": [float(x[3]) for x in rows],
            "close": [float(x[4]) for x in rows],
            "volume": [float(x[6]) for x in rows],
        }
        _cache_set(cache_key, out)
        return out
    except Exception as e:
        logger.warning("Kraken OHLC failed: %s", e)
        return None


# ── Swing & reaction analysis ────────────────────────────────────────────────

def detect_swings(
    highs: List[float],
    lows: List[float],
    left: int = 2,
    right: int = 2,
) -> Tuple[List[Tuple[int, float]], List[Tuple[int, float]]]:
    """Confirmed swing highs / lows. Same logic as support_resistance._swings_hl."""
    sh, sl = [], []
    n = len(highs)
    for i in range(left, n - right):
        hw = highs[i - left : i + right + 1]
        lw = lows[i - left : i + right + 1]
        if highs[i] == max(hw) and hw.count(highs[i]) == 1:
            sh.append((i, highs[i]))
        if lows[i] == min(lw) and lw.count(lows[i]) == 1:
            sl.append((i, lows[i]))
    return sh, sl


def count_reactions(
    closes: List[float],
    highs: List[float],
    lows: List[float],
    level: float,
    is_support: bool,
    tol_pct: float = 0.005,
    look_ahead: int = 5,
) -> Dict[str, Any]:
    """
    Count confirmed reactions at a level.
    A reaction is counted only when price approaches within tol_pct and then
    reverses (for support: subsequent low does not break significantly lower
    and a higher close follows; mirror for resistance).
    Simple revisits without rejection are NOT counted.
    """
    if level is None or level <= 0:
        return {"count": 0, "events": [], "method": "approach + rejection"}
    events = []
    n = len(closes)
    i = 0
    while i < n - 1:
        if is_support:
            # approach: low comes within tol of level from above
            if lows[i] <= level * (1 + tol_pct) and lows[i] >= level * (1 - tol_pct):
                # look for rejection: next few candles do not close much below, and show bounce
                end = min(n, i + look_ahead + 1)
                window_lows = lows[i:end]
                window_closes = closes[i:end]
                if min(window_lows) >= level * (1 - tol_pct * 2):
                    # bounce: a later close is higher than the approach close
                    if max(window_closes) > closes[i] * 1.002:
                        events.append({"idx": i, "price": lows[i], "type": "support_reaction"})
                        i = end  # skip past this reaction
                        continue
        else:
            if highs[i] >= level * (1 - tol_pct) and highs[i] <= level * (1 + tol_pct):
                end = min(n, i + look_ahead + 1)
                window_highs = highs[i:end]
                window_closes = closes[i:end]
                if max(window_highs) <= level * (1 + tol_pct * 2):
                    if min(window_closes) < closes[i] * 0.998:
                        events.append({"idx": i, "price": highs[i], "type": "resistance_reaction"})
                        i = end
                        continue
        i += 1
    return {"count": len(events), "events": events, "method": "approach + rejection (not mere revisit)"}


# ── Clustering ───────────────────────────────────────────────────────────────

def cluster_prices(
    prices: List[float],
    tolerance_pct: float = 0.01,
) -> List[Dict[str, Any]]:
    """
    Group nearby historical swing prices into zones.
    Returns list of clusters with min, max, midpoint, width, members, count.
    """
    if not prices:
        return []
    sorted_p = sorted(prices)
    clusters: List[List[float]] = []
    cur = [sorted_p[0]]
    for p in sorted_p[1:]:
        if p <= cur[0] * (1 + tolerance_pct):
            cur.append(p)
        else:
            clusters.append(cur)
            cur = [p]
    clusters.append(cur)

    out = []
    for c in clusters:
        mn, mx = min(c), max(c)
        mid = (mn + mx) / 2.0
        out.append({
            "min": mn,
            "max": mx,
            "midpoint": mid,
            "width_usd": mx - mn,
            "members": c,
            "n_swings": len(c),
            "tolerance_pct": tolerance_pct,
        })
    return out


# ── Volume Profile (candle-based estimate) ───────────────────────────────────

def volume_profile_from_candles(
    highs: List[float],
    lows: List[float],
    volumes: List[float],
    n_bins: int = 50,
    value_area_pct: float = 0.70,
) -> Dict[str, Any]:
    """
    Approximate Volume Profile by distributing each candle's volume uniformly
    across its high-low range into price bins.

    IMPORTANT: This is a CANDLE-BASED ESTIMATE. True trade-based VP requires
    individual trades. Results are labelled as such.
    """
    if not highs or not volumes or len(highs) != len(volumes):
        return {
            "ok": False,
            "method": "candle-estimate",
            "note": "Insufficient OHLC+volume data",
            "poc": None, "vah": None, "val": None,
            "hvn": [], "lvn": [], "bins": [],
        }

    price_min = min(lows)
    price_max = max(highs)
    if price_max <= price_min:
        return {"ok": False, "method": "candle-estimate", "note": "Degenerate price range",
                "poc": None, "vah": None, "val": None, "hvn": [], "lvn": [], "bins": []}

    bin_size = (price_max - price_min) / n_bins
    bin_vol = [0.0] * n_bins
    bin_mid = [price_min + (i + 0.5) * bin_size for i in range(n_bins)]

    for h, lo, v in zip(highs, lows, volumes):
        if h <= lo or v <= 0:
            continue
        # distribute volume across bins that overlap [lo, h]
        start = max(0, int((lo - price_min) / bin_size))
        end = min(n_bins - 1, int((h - price_min) / bin_size))
        span = end - start + 1
        if span <= 0:
            continue
        per = v / span
        for i in range(start, end + 1):
            bin_vol[i] += per

    total = sum(bin_vol)
    if total <= 0:
        return {"ok": False, "method": "candle-estimate", "note": "Zero total volume",
                "poc": None, "vah": None, "val": None, "hvn": [], "lvn": [], "bins": []}

    # POC = bin with highest volume
    poc_idx = max(range(n_bins), key=lambda i: bin_vol[i])
    poc = bin_mid[poc_idx]

    # Value Area: expand from POC until value_area_pct of volume is covered
    target = total * value_area_pct
    covered = bin_vol[poc_idx]
    lo_i = hi_i = poc_idx
    while covered < target and (lo_i > 0 or hi_i < n_bins - 1):
        left = bin_vol[lo_i - 1] if lo_i > 0 else -1
        right = bin_vol[hi_i + 1] if hi_i < n_bins - 1 else -1
        if right >= left:
            hi_i += 1
            covered += bin_vol[hi_i]
        else:
            lo_i -= 1
            covered += bin_vol[lo_i]
    vah = bin_mid[hi_i] + bin_size / 2
    val = bin_mid[lo_i] - bin_size / 2

    # HVN / LVN: simple relative to median volume
    median_v = sorted(bin_vol)[n_bins // 2]
    hvn = [{"price": bin_mid[i], "volume": bin_vol[i]} for i in range(n_bins) if bin_vol[i] >= median_v * 1.5]
    lvn = [{"price": bin_mid[i], "volume": bin_vol[i]} for i in range(n_bins) if 0 < bin_vol[i] <= median_v * 0.4]

    bins = [
        {"price_mid": bin_mid[i], "volume": round(bin_vol[i], 4), "pct": round(100 * bin_vol[i] / total, 2)}
        for i in range(n_bins) if bin_vol[i] > 0
    ]

    return {
        "ok": True,
        "method": "candle-estimate (volume distributed uniformly across each candle's high-low range)",
        "note": "Not trade-based. Cross-check with TradingView Fixed/Visible Range VP.",
        "poc": poc,
        "vah": vah,
        "val": val,
        "hvn": hvn[:8],
        "lvn": lvn[:8],
        "total_volume": total,
        "n_bins": n_bins,
        "value_area_pct": value_area_pct,
        "bins": bins,
    }


# ── VWAP ─────────────────────────────────────────────────────────────────────

def vwap_from_candles(
    highs: List[float],
    lows: List[float],
    closes: List[float],
    volumes: List[float],
) -> Optional[float]:
    """Session-style VWAP approximation using typical price * volume."""
    if not volumes or len(volumes) != len(closes):
        return None
    num = den = 0.0
    for h, lo, c, v in zip(highs, lows, closes, volumes):
        typical = (h + lo + c) / 3.0
        num += typical * v
        den += v
    if den <= 0:
        return None
    return num / den


# ── Fibonacci from significant swing ─────────────────────────────────────────

def fibonacci_levels(swing_high: float, swing_low: float) -> Dict[str, float]:
    """Standard retracement levels between two swing extremes."""
    if swing_high is None or swing_low is None or swing_high <= swing_low:
        return {}
    diff = swing_high - swing_low
    ratios = {
        "0.0": swing_high,
        "0.236": swing_high - 0.236 * diff,
        "0.382": swing_high - 0.382 * diff,
        "0.5": swing_high - 0.5 * diff,
        "0.618": swing_high - 0.618 * diff,
        "0.786": swing_high - 0.786 * diff,
        "1.0": swing_low,
    }
    return ratios


# ── Weekly / monthly extremes ────────────────────────────────────────────────

def period_extremes(highs: List[float], lows: List[float], closes: List[float], ts: List[int], days: int) -> Dict[str, Any]:
    """High/low over the last `days` calendar days (approx by candle count for daily)."""
    if not highs:
        return {"high": None, "low": None, "n": 0}
    # for daily data, last `days` candles
    n = min(days, len(highs))
    return {
        "high": max(highs[-n:]),
        "low": min(lows[-n:]),
        "n": n,
        "last_close": closes[-1] if closes else None,
    }


# ── Breakout / retest detection (simple) ─────────────────────────────────────

def breakout_retest_history(
    closes: List[float],
    highs: List[float],
    lows: List[float],
    level: float,
    is_resistance: bool,
    tol_pct: float = 0.008,
) -> Dict[str, Any]:
    """
    Detect whether a level was broken and later retested (role reversal).
    Returns events list; empty if none found.
    """
    if level is None:
        return {"events": [], "count": 0}
    events = []
    broken = False
    break_idx = None
    for i in range(len(closes)):
        if not broken:
            if is_resistance and closes[i] > level * (1 + tol_pct):
                broken = True
                break_idx = i
            elif not is_resistance and closes[i] < level * (1 - tol_pct):
                broken = True
                break_idx = i
        else:
            # look for retest: price returns near the level from the other side
            if is_resistance:
                # now acting as support: low comes near level and bounces
                if lows[i] <= level * (1 + tol_pct) and lows[i] >= level * (1 - tol_pct * 1.5):
                    if i + 1 < len(closes) and closes[i + 1] > closes[i]:
                        events.append({
                            "type": "resistance_to_support",
                            "break_idx": break_idx,
                            "retest_idx": i,
                            "level": level,
                        })
                        broken = False  # reset for further potential
            else:
                if highs[i] >= level * (1 - tol_pct) and highs[i] <= level * (1 + tol_pct * 1.5):
                    if i + 1 < len(closes) and closes[i + 1] < closes[i]:
                        events.append({
                            "type": "support_to_resistance",
                            "break_idx": break_idx,
                            "retest_idx": i,
                            "level": level,
                        })
                        broken = False
    return {"events": events, "count": len(events)}


# ── Candle rejection strength ────────────────────────────────────────────────

def rejection_strength(high: float, low: float, open_: float, close: float, level: float, is_support: bool) -> Optional[float]:
    """
    Measure wick rejection at a level (0–1). Higher = stronger rejection.
    For support: long lower wick relative to body near the level.
    """
    rng = high - low
    if rng <= 0:
        return None
    body = abs(close - open_)
    if is_support:
        lower_wick = min(open_, close) - low
        if low > level * 1.01:  # not near level
            return None
        return min(1.0, lower_wick / rng)
    else:
        upper_wick = high - max(open_, close)
        if high < level * 0.99:
            return None
        return min(1.0, upper_wick / rng)


# ── Cross-exchange price comparison ──────────────────────────────────────────

def cross_check_levels(
    binance_price: float,
    cb: Optional[Dict],
    kr: Optional[Dict],
) -> Dict[str, Any]:
    """Compare recent closes / highs / lows across exchanges."""
    out = {
        "binance_last": binance_price,
        "coinbase_last": None,
        "kraken_last": None,
        "max_divergence_pct": None,
        "note": "Public spot prices; small differences expected (USD vs USDT, fees, lag).",
    }
    prices = [binance_price]
    if cb and cb.get("close"):
        out["coinbase_last"] = cb["close"][-1]
        prices.append(cb["close"][-1])
    if kr and kr.get("close"):
        out["kraken_last"] = kr["close"][-1]
        prices.append(kr["close"][-1])
    if len(prices) >= 2:
        mx, mn = max(prices), min(prices)
        if mn > 0:
            out["max_divergence_pct"] = round(100 * (mx - mn) / mn, 3)
    return out


# ── Main analysis entry point ────────────────────────────────────────────────

def build_transparent_analysis(
    existing_sr: Dict[str, Any],
    daily_limit: int = 500,
    h4_limit: int = 180,
) -> Dict[str, Any]:
    """
    Produce the full transparency payload for the UI dropdown.
    Does not modify existing_sr levels.
    """
    retrieved_at = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())

    # ── Collect + persist market data (klines, aggTrades, depth) ──
    collect_summary: Dict[str, Any] = {}
    try:
        from market_collect import ensure_recent_data
        collect_summary = ensure_recent_data(SYMBOL, kline_intervals=["1d", "4h"])
    except Exception as e:
        logger.warning("market_collect failed (falling back to direct klines): %s", e)
        collect_summary = {"error": str(e)}

    # Prefer stored/fetched klines from collect; else legacy direct fetch
    daily_rows = None
    h4_rows = None
    if collect_summary.get("klines", {}).get("1d", {}).get("ok"):
        daily_rows = collect_summary["klines"]["1d"].get("rows")
    if collect_summary.get("klines", {}).get("4h", {}).get("ok"):
        h4_rows = collect_summary["klines"]["4h"].get("rows")
    if not daily_rows:
        daily_rows = _fetch_binance_klines("1d", daily_limit)
    if not h4_rows:
        h4_rows = _fetch_binance_klines("4h", h4_limit)

    daily = _parse_ohlcv(daily_rows) if daily_rows else None
    h4 = _parse_ohlcv(h4_rows) if h4_rows else None

    cb = _fetch_coinbase_daily(90)
    kr = _fetch_kraken_daily(90)

    # Trade-based VP from collected aggTrades
    trade_vp: Dict[str, Any] = {"ok": False, "source": "trades", "note": "No trade data"}
    agg = collect_summary.get("agg") or {}
    if agg.get("ok") and agg.get("trades"):
        trade_vp = volume_profile_from_trades(agg["trades"])
    else:
        # try store
        try:
            import market_store as _ms
            stored = _ms.get_agg_trades(SYMBOL, limit=5000)
            if stored:
                trade_vp = volume_profile_from_trades(stored)
        except Exception as e:
            logger.warning("stored trades VP failed: %s", e)

    # Order book analysis
    book_analysis: Dict[str, Any] = {"ok": False, "note": "No depth snapshot"}
    depth = collect_summary.get("depth") or {}
    if depth.get("ok") and depth.get("bids") and depth.get("asks"):
        prev = []
        try:
            import market_store as _ms
            prev = _ms.get_depth_snapshots(SYMBOL, limit=10)
        except Exception:
            pass
        book_analysis = analyse_order_book(
            depth["bids"],
            depth["asks"],
            mid_price=existing_sr.get("price"),
            ts_ms=depth.get("ts_ms"),
            previous_snapshots=prev[1:] if len(prev) > 1 else [],  # exclude current
        )

    analysis: Dict[str, Any] = {
        "data_source": {
            "exchange": "Binance",
            "trading_pair": SYMBOL,
            "market_type": "Spot",
            "last_retrieval_utc": retrieved_at,
            "daily_candles": len(daily_rows) if daily_rows else 0,
            "h4_candles": len(h4_rows) if h4_rows else 0,
            "agg_trades_fetched": agg.get("fetched"),
            "agg_trades_coverage": agg.get("coverage") or trade_vp.get("coverage"),
            "depth_snapshot_ts_ms": depth.get("ts_ms"),
            "secondary": {
                "coinbase": "BTC-USD daily" if cb else "unavailable",
                "kraken": "XBTUSD daily" if kr else "unavailable",
            },
            "collect": {
                "klines_1d": (collect_summary.get("klines") or {}).get("1d", {}).get("ok"),
                "klines_4h": (collect_summary.get("klines") or {}).get("4h", {}).get("ok"),
                "agg_ok": agg.get("ok"),
                "depth_ok": depth.get("ok"),
            },
        },
        "4h_analysis": {},
        "daily_analysis": {},
        "volume_profile": {},
        "volume_profile_trades": trade_vp,
        "order_book": book_analysis,
        "additional_confirmation": {},
        "other_candidates": {"support": [], "resistance": [], "h4_support": [], "h4_resistance": []},
        "method_notes": [
            "Existing nearest/major levels are unchanged; this panel only explains them.",
            "Daily zones are rebuilt with the same functions and constants as the existing calculation; "
            "'rebuild check' confirms the rebuilt zone prices equal the displayed ones.",
            "4h evidence uses the same latest-90-candle window and ±3 swing rule as the existing 4h levels.",
            "Reaction counts require approach + rejection; simple revisits are not counted.",
            "Trade-based Volume Profile (Binance aggTrades) is used for level comparison only if it covers ≥ 7 days; "
            "otherwise the daily candle estimate (labelled as an estimate) is used and the short trade window is shown separately.",
            "Order-book walls and imbalance are snapshot-based; persistent walls need multiple snapshots over time.",
        ],
    }


    price = existing_sr.get("price")
    if price is None and daily:
        price = daily["close"][-1]
    if price is None and h4:
        price = h4["close"][-1]

    # ── Evidence layer (additive; existing levels are only EXPLAINED, never altered) ──
    from sr_evidence import (
        cluster_swings, daily_zones_with_members, match_existing, zone_reactions, volume_at_band,
        classify_level_source, previous_calendar_periods, fibonacci_from_candles,
        unselected_candidates, choose_level_profile, fmt_dt, EVIDENCE_TIERS, INDEPENDENCE_NOTES,
    )
    H4_WINDOW = 90  # existing 4h levels use the latest 90 four-hour candles (support_resistance._levels_for_tf)

    analysis["evidence_tiers"] = EVIDENCE_TIERS
    analysis["independence_notes"] = INDEPENDENCE_NOTES

    candle_vp = (
        volume_profile_from_candles(daily["high"], daily["low"], daily["volume"], n_bins=48) if daily else None
    )
    choice = choose_level_profile(trade_vp, candle_vp)

    def _level_evidence(level, is_support, zones, arr, vp, with_time, zone_prices=None):
        """Everything that explains ONE selected level: provenance, zone, reactions, volume, distance."""
        if level is None:
            return {"price": None}
        zone = next((z for z in zones if z["min"] - 1e-9 <= level <= z["max"] + 1e-9), None)
        if zone is None:
            zone = {"min": level, "max": level, "midpoint": level, "width_usd": 0.0, "n_swings": 0,
                    "members": [], "tolerance_pct": None}
        member_prices = zone_prices if zone_prices is not None else [m["price"] for z in zones for m in z["members"]]
        rx = zone_reactions(zone, arr["close"], arr["high"], arr["low"], arr["ts"], is_support,
                            arr["volume"], with_time=with_time)
        rx["count"] = rx.get("total")  # backward-compatible key
        band = volume_at_band((vp or {}).get("bins") or [], zone["min"], zone["max"]) if vp and vp.get("ok") else None
        return {
            "price": level,
            "source": classify_level_source(level, member_prices),
            "zone": zone,
            "reactions": rx,
            "volume_at_level": band,
            "distance_pct": round(100 * abs(price - level) / price, 3) if price else None,
        }

    # ── 4h analysis (same 90-candle window and ±3 swing rule as the existing 4h levels) ──
    if h4:
        w = {k: v[-H4_WINDOW:] for k, v in h4.items()}
        sh, sl = detect_swings(w["high"], w["low"], left=3, right=3)
        res_clusters = cluster_swings(sh, 0.008, w["ts"], with_time=True)
        sup_clusters = cluster_swings(sl, 0.008, w["ts"], with_time=True)
        h4_vp = volume_profile_from_candles(w["high"], w["low"], w["volume"], n_bins=40)
        ns = existing_sr.get("nearest_support")
        nr = existing_sr.get("nearest_resistance")
        sup_ev = _level_evidence(ns, True, sup_clusters, w, h4_vp, True, [p for _, p in sl])
        res_ev = _level_evidence(nr, False, res_clusters, w, h4_vp, True, [p for _, p in sh])
        analysis["4h_analysis"] = {
            "n_candles": len(w["close"]),
            "window": f"latest {len(w['close'])} four-hour candles ({fmt_dt(w['ts'][0])} → {fmt_dt(w['ts'][-1])})",
            "swing_rule": "confirmed swing = extreme of ±3 candles",
            "swing_highs": [{"idx": i, "price": p, "date": fmt_dt(w["ts"][i])} for i, p in sh],
            "swing_lows": [{"idx": i, "price": p, "date": fmt_dt(w["ts"][i])} for i, p in sl],
            "support_clusters": sup_clusters,
            "resistance_clusters": res_clusters,
            "nearest_support": sup_ev,
            "nearest_resistance": res_ev,
            "volume_spikes": _volume_spikes(w["volume"]),
            "volume_basis": "candle estimate — 4h volume spread across each candle's range",
        }
        analysis["other_candidates"]["h4_support"] = unselected_candidates(
            sup_clusters, ns, price, True, default_reason="swing cluster farther from price than the selected nearest support")
        analysis["other_candidates"]["h4_resistance"] = unselected_candidates(
            res_clusters, nr, price, False, default_reason="swing cluster farther from price than the selected nearest resistance")

    # ── Daily analysis (rebuilt with the SAME pivot method as the existing daily major levels) ──
    if daily:
        d1 = existing_sr.get("daily") or {}
        res_zones = daily_zones_with_members(daily["high"], daily["low"], daily["ts"], True)
        sup_zones = daily_zones_with_members(daily["high"], daily["low"], daily["ts"], False)
        ms = existing_sr.get("major_support")
        mr = existing_sr.get("major_resistance")
        sup_check = match_existing(sup_zones, d1.get("support_zones") or [])
        res_check = match_existing(res_zones, d1.get("resistance_zones") or [])
        qual_sup = [z for z in sup_zones if z["qualifies"]]
        qual_res = [z for z in res_zones if z["qualifies"]]
        sh, sl = detect_swings(daily["high"], daily["low"], left=2, right=2)
        level_vp = choice["profile"]

        def _zone_ev(z, is_support):
            ev = _level_evidence(z["price"], is_support, [z], daily, level_vp, False, [z["price"]])
            ev["zone"] = {**z, "reactions": ev["reactions"], "volume_at_level": ev["volume_at_level"]}
            return ev["zone"]

        analysis["daily_analysis"] = {
            "n_candles": len(daily["close"]),
            "window": f"{len(daily['close'])} daily candles ({fmt_dt(daily['ts'][0])[:10]} → {fmt_dt(daily['ts'][-1])[:10]})",
            "method": "multi-scale pivots (±7/±14-day extremes with minimum swing size), clustered at 1%, "
                      "a zone qualifies at score ≥ 2 — identical to the existing daily calculation",
            "rebuild_check": {"support": sup_check, "resistance": res_check},
            "swing_highs_sample": [{"idx": i, "price": p, "date": fmt_dt(daily["ts"][i])[:10]} for i, p in sh[-15:]],
            "swing_lows_sample": [{"idx": i, "price": p, "date": fmt_dt(daily["ts"][i])[:10]} for i, p in sl[-15:]],
            "support_zones_detailed": [_zone_ev(z, True) for z in sorted(qual_sup, key=lambda z: -z["price"])[:6]],
            "resistance_zones_detailed": [_zone_ev(z, False) for z in sorted(qual_res, key=lambda z: z["price"])[:6]],
            "major_support": _level_evidence(ms, True, sup_zones, daily, level_vp, False, [z["price"] for z in qual_sup]),
            "major_resistance": _level_evidence(mr, False, res_zones, daily, level_vp, False, [z["price"] for z in qual_res]),
            "volume_spikes": _volume_spikes(daily["volume"]),
            "volume_basis": ("trade-based" if choice["basis"] == "trades" else "candle estimate") + f" — {choice['reason']}",
        }
        analysis["other_candidates"]["support"] = unselected_candidates(
            sup_zones, ms, price, True, default_reason="qualifies, but a nearer qualifying level was selected")
        analysis["other_candidates"]["resistance"] = unselected_candidates(
            res_zones, mr, price, False, default_reason="qualifies, but a nearer qualifying level was selected")

    # ── Volume profile: long-range profile is primary; a short trade window is shown separately ──
    if candle_vp is not None:
        analysis["volume_profile_candles"] = candle_vp
    primary = choice["profile"]
    if primary:
        analysis["volume_profile"] = {
            **primary,
            "basis": choice["basis"],
            "basis_reason": choice["reason"],
            "source": "trades" if choice["basis"] == "trades" else "candles",
            "range_label": (analysis.get("daily_analysis") or {}).get("window"),
        }
    if trade_vp.get("ok"):
        analysis["volume_profile_recent_trades"] = trade_vp

    # ── Supporting context (tier 3) — not independent confirmation ──
    if daily:
        n_vwap = min(30, len(daily["close"]))
        analysis["additional_confirmation"]["vwap_30d_est"] = vwap_from_candles(
            daily["high"][-n_vwap:], daily["low"][-n_vwap:], daily["close"][-n_vwap:], daily["volume"][-n_vwap:],
        )
        analysis["additional_confirmation"]["weekly"] = period_extremes(daily["high"], daily["low"], daily["close"], daily["ts"], 7)
        analysis["additional_confirmation"]["monthly"] = period_extremes(daily["high"], daily["low"], daily["close"], daily["ts"], 30)
        analysis["additional_confirmation"]["quarterly"] = period_extremes(daily["high"], daily["low"], daily["close"], daily["ts"], 90)
        analysis["additional_confirmation"]["previous_periods"] = previous_calendar_periods(daily["ts"], daily["high"], daily["low"])
        analysis["additional_confirmation"]["fibonacci"] = fibonacci_from_candles(daily["high"], daily["low"], daily["ts"], 120)
        if ms:
            analysis["additional_confirmation"]["breakout_retest_support"] = breakout_retest_history(
                daily["close"], daily["high"], daily["low"], ms, is_resistance=False)
        if mr:
            analysis["additional_confirmation"]["breakout_retest_resistance"] = breakout_retest_history(
                daily["close"], daily["high"], daily["low"], mr, is_resistance=True)

    # ── Data timing: what the data covers, separate from when this analysis ran ──
    ds = analysis["data_source"]
    ds["analysis_computed_utc"] = retrieved_at
    ds["latest_daily_candle_utc"] = fmt_dt(daily["ts"][-1]) if daily else None
    ds["latest_4h_candle_utc"] = fmt_dt(h4["ts"][-1]) if h4 else None
    ds["daily_range"] = (analysis.get("daily_analysis") or {}).get("window")
    ds["h4_range"] = (analysis.get("4h_analysis") or {}).get("window")
    ds["volume_profile_basis"] = f"{choice['basis']} — {choice['reason']}"

    # Cross-check
    analysis["additional_confirmation"]["cross_exchange"] = cross_check_levels(price, cb, kr)

    # ── Recent daily extremes + best-fit (additive; each guarded so a failure can never affect the levels) ──
    _now_ms = int(time.time() * 1000)
    try:
        from sr_recent import recent_daily_extremes
        analysis["recent_daily"] = recent_daily_extremes(daily, _now_ms) if daily else {"ok": False, "error": "no daily candles loaded"}
    except Exception as e:
        logger.warning("recent daily extremes failed: %s", e)
        analysis["recent_daily"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    try:
        from sr_bestfit import build_best_fit
        analysis["best_fit"] = build_best_fit(
            daily, h4, price, _now_ms,
            daily_vp=choice["profile"], h4_vp=(h4_vp if h4 else None), existing_sr=existing_sr)
    except Exception as e:
        logger.warning("best-fit failed: %s", e)
        analysis["best_fit"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    try:
        from sr_zones import build_user_zones
        analysis["user_zones"] = build_user_zones(daily, price, _now_ms)
    except Exception as e:
        logger.warning("user zones failed: %s", e)
        analysis["user_zones"] = {"zones": [], "errors": [f"{type(e).__name__}: {e}"], "source": None, "note": "failed"}

    return analysis


def _volume_spikes(volumes: List[float], window: int = 20, mult: float = 2.0) -> List[Dict[str, Any]]:
    """Indices where volume >= mult × trailing average."""
    if len(volumes) < window + 1:
        return []
    spikes = []
    for i in range(window, len(volumes)):
        avg = sum(volumes[i - window : i]) / window
        if avg > 0 and volumes[i] >= mult * avg:
            spikes.append({"idx": i, "volume": volumes[i], "avg": avg, "ratio": round(volumes[i] / avg, 2)})
    return spikes[-8:]  # most recent


# ── Trade-based Volume Profile ───────────────────────────────────────────────

def volume_profile_from_trades(
    trades: List[dict],
    n_bins: int = 50,
    value_area_pct: float = 0.70,
) -> Dict[str, Any]:
    """
    Volume Profile from actual aggregate trades.
    Each trade: price + qty (Binance aggTrade: p, q or stored price, qty).
    """
    if not trades:
        return {
            "ok": False,
            "source": "trades",
            "method": "trade-based",
            "note": "No trades available",
            "poc": None, "vah": None, "val": None,
            "hvn": [], "lvn": [], "bins": [],
            "coverage": {},
        }

    prices, qtys = [], []
    times = []
    for t in trades:
        try:
            p = float(t.get("p") if "p" in t else t.get("price"))
            q = float(t.get("q") if "q" in t else t.get("qty"))
            if p <= 0 or q <= 0:
                continue
            prices.append(p)
            qtys.append(q)
            tm = t.get("T") if "T" in t else t.get("time_ms")
            if tm is not None:
                times.append(int(tm))
        except (TypeError, ValueError):
            continue

    if not prices:
        return {
            "ok": False, "source": "trades", "method": "trade-based",
            "note": "No valid trade prices", "poc": None, "vah": None, "val": None,
            "hvn": [], "lvn": [], "bins": [], "coverage": {},
        }

    price_min, price_max = min(prices), max(prices)
    if price_max <= price_min:
        price_max = price_min * 1.0001

    bin_size = (price_max - price_min) / n_bins
    bin_vol = [0.0] * n_bins
    bin_mid = [price_min + (i + 0.5) * bin_size for i in range(n_bins)]

    for p, q in zip(prices, qtys):
        idx = int((p - price_min) / bin_size)
        idx = max(0, min(n_bins - 1, idx))
        bin_vol[idx] += q

    total = sum(bin_vol)
    if total <= 0:
        return {
            "ok": False, "source": "trades", "method": "trade-based",
            "note": "Zero total quantity", "poc": None, "vah": None, "val": None,
            "hvn": [], "lvn": [], "bins": [], "coverage": {},
        }

    poc_idx = max(range(n_bins), key=lambda i: bin_vol[i])
    poc = bin_mid[poc_idx]

    target = total * value_area_pct
    covered = bin_vol[poc_idx]
    lo_i = hi_i = poc_idx
    while covered < target and (lo_i > 0 or hi_i < n_bins - 1):
        left = bin_vol[lo_i - 1] if lo_i > 0 else -1
        right = bin_vol[hi_i + 1] if hi_i < n_bins - 1 else -1
        if right >= left:
            hi_i += 1
            covered += bin_vol[hi_i]
        else:
            lo_i -= 1
            covered += bin_vol[lo_i]
    vah = bin_mid[hi_i] + bin_size / 2
    val = bin_mid[lo_i] - bin_size / 2

    median_v = sorted(bin_vol)[n_bins // 2]
    hvn = [{"price": bin_mid[i], "volume": bin_vol[i]} for i in range(n_bins) if bin_vol[i] >= median_v * 1.5]
    lvn = [{"price": bin_mid[i], "volume": bin_vol[i]} for i in range(n_bins) if 0 < bin_vol[i] <= median_v * 0.4]

    coverage = {
        "n_trades": len(prices),
        "total_qty": total,
        "price_min": price_min,
        "price_max": price_max,
        "first_ms": min(times) if times else None,
        "last_ms": max(times) if times else None,
    }
    if coverage["first_ms"] and coverage["last_ms"]:
        coverage["span_minutes"] = round((coverage["last_ms"] - coverage["first_ms"]) / 60_000, 1)

    bins = [
        {"price_mid": bin_mid[i], "volume": round(bin_vol[i], 6), "pct": round(100 * bin_vol[i] / total, 2)}
        for i in range(n_bins) if bin_vol[i] > 0
    ]

    return {
        "ok": True,
        "source": "trades",
        "method": "trade-based (Binance aggTrades quantity at execution price)",
        "note": "Actual traded quantity. Coverage limited to fetched trade window.",
        "poc": poc,
        "vah": vah,
        "val": val,
        "hvn": hvn[:8],
        "lvn": lvn[:8],
        "total_volume": total,
        "n_bins": n_bins,
        "value_area_pct": value_area_pct,
        "bins": bins,
        "coverage": coverage,
    }


# ── Order book intelligence ──────────────────────────────────────────────────

def analyse_order_book(
    bids: List[List[float]],
    asks: List[List[float]],
    mid_price: Optional[float] = None,
    wall_mult: float = 3.0,
    ts_ms: Optional[int] = None,
    previous_snapshots: Optional[List[dict]] = None,
) -> Dict[str, Any]:
    """
    Bid/ask imbalance, liquidity walls, distance from mid.
    previous_snapshots: list of prior {bids, asks, ts_ms} for persistence check.
    """
    if not bids or not asks:
        return {
            "ok": False,
            "note": "Empty order book",
            "imbalance": None,
            "walls": [],
            "ts_ms": ts_ms,
        }

    bid_vol = sum(q for _, q in bids)
    ask_vol = sum(q for _, q in asks)
    total = bid_vol + ask_vol
    imbalance = (bid_vol - ask_vol) / total if total > 0 else 0.0

    best_bid = bids[0][0] if bids else None
    best_ask = asks[0][0] if asks else None
    if mid_price is None and best_bid and best_ask:
        mid_price = (best_bid + best_ask) / 2.0

    # Median size for wall detection
    all_sizes = [q for _, q in bids] + [q for _, q in asks]
    all_sizes.sort()
    median_sz = all_sizes[len(all_sizes) // 2] if all_sizes else 0.0
    wall_threshold = median_sz * wall_mult if median_sz > 0 else 0.0

    walls = []
    for side_name, side in (("bid", bids), ("ask", asks)):
        for price, qty in side:
            if wall_threshold > 0 and qty >= wall_threshold:
                dist_pct = None
                if mid_price and mid_price > 0:
                    dist_pct = round(100 * (price - mid_price) / mid_price, 3)
                walls.append({
                    "side": side_name,
                    "price": price,
                    "qty": qty,
                    "distance_pct": dist_pct,
                })

    # Sort walls by absolute distance
    walls.sort(key=lambda w: abs(w["distance_pct"] or 0))

    # Persistence: levels that appear in previous snapshots near same price
    persistent = []
    if previous_snapshots and walls:
        for w in walls[:15]:
            hits = 0
            for snap in previous_snapshots:
                side = snap.get("bids") if w["side"] == "bid" else snap.get("asks")
                if not side:
                    continue
                for p, q in side:
                    if abs(p - w["price"]) / w["price"] < 0.0005 and q >= wall_threshold * 0.7:
                        hits += 1
                        break
            if hits >= max(1, len(previous_snapshots) // 2):
                persistent.append({**w, "seen_in_snapshots": hits})

    stale_sec = None
    if ts_ms:
        stale_sec = round((time.time() * 1000 - ts_ms) / 1000.0, 1)

    return {
        "ok": True,
        "ts_ms": ts_ms,
        "stale_seconds": stale_sec,
        "best_bid": best_bid,
        "best_ask": best_ask,
        "mid": mid_price,
        "bid_volume": bid_vol,
        "ask_volume": ask_vol,
        "imbalance": round(imbalance, 4),  # + = bid heavy, - = ask heavy
        "imbalance_label": (
            "bid-heavy" if imbalance > 0.15 else
            "ask-heavy" if imbalance < -0.15 else
            "balanced"
        ),
        "wall_threshold_qty": wall_threshold,
        "walls": walls[:12],
        "persistent_walls": persistent[:8],
        "n_levels_bid": len(bids),
        "n_levels_ask": len(asks),
        "note": "Snapshot-based. Walls = size >= 3× median level. Persistent = present in ≥50% of recent snapshots.",
    }


# ── Formatting helpers for UI ────────────────────────────────────────────────

def fmt_price(x: Optional[float]) -> str:
    if x is None:
        return "—"
    if abs(x) >= 1000:
        return f"${x:,.0f}"
    return f"${x:,.2f}"



def analysis_to_html(analysis: Dict[str, Any]) -> str:
    """Render the transparency dropdown body as safe HTML fragments."""
    if not analysis:
        return "<div style='color:#A0A0A0;font-size:13px;'>Analysis unavailable.</div>"

    def _sec(title: str, body: str, tag: str = "") -> str:
        tag_html = f" <span style='font-weight:400;letter-spacing:0;color:#A0A0A0;font-size:11px;'>{_esc(tag)}</span>" if tag else ""
        return (
            f"<div style='margin:14px 0 6px 0;font-size:13px;font-weight:700;letter-spacing:.06em;"
            f"color:#00FFFF;border-bottom:1px solid #333;'>{title}{tag_html}</div>{body}"
        )

    def _kv(k: str, v: str) -> str:
        return f"<div style='font-size:13px;color:#EDEDED;margin:2px 0;'><span style='color:#A0A0A0;'>{k}:</span> {v}</div>"

    def _sub(t: str) -> str:
        return f"<div style='font-size:12px;color:#A0A0A0;margin:2px 0 2px 12px;'>{t}</div>"

    def _members(z: Dict[str, Any], limit: int = 10) -> str:
        ms = z.get("members") or []
        if not ms:
            return "no swing members (single price)"
        shown = ", ".join(f"{_esc(m.get('date') or '?')} {fmt_price(m['price'])}" for m in ms[:limit])
        return shown + (f" … +{len(ms) - limit} more" if len(ms) > limit else "")

    def _reactions_txt(rx: Dict[str, Any]) -> str:
        if not rx or not rx.get("ok"):
            return "reactions: unavailable"
        txt = (f"reactions: {rx['total']} confirmed · {rx['independent']} independent of the zone's own swings "
               f"(tol ±{rx['tolerance_pct_used']}%)")
        vc = rx.get("volume_confirmation") or {}
        if vc.get("checked"):
            txt += f" · {vc['confirmed']}/{vc['checked']} on ≥{vc['multiple']}× volume"
        return txt

    def _vol_txt(v: Optional[Dict[str, Any]], basis: str) -> str:
        if not v:
            return f"volume at level: unavailable ({_esc(basis)})"
        return (f"volume at level: {v['pct_of_profile']:.1f}% of profile · {v['density_vs_average']:.2f}× average density "
                f"({_esc(basis)})")

    def _zone_html(z: Dict[str, Any], basis: str) -> str:
        tol = z.get("tolerance_pct")
        tol_s = f"{tol * 100:.2f}%" if isinstance(tol, (int, float)) else "n/a"
        head = (f"{fmt_price(z['min'])} – {fmt_price(z['max'])} · mid {fmt_price(z['midpoint'])} · "
                f"width ${z['width_usd']:,.0f} · {z.get('n_swings', 0)} swing(s) · clustering tolerance {tol_s}")
        if z.get("score") is not None:
            head += f" · score {z['score']}"
        out = f"<div style='font-size:13px;color:#EDEDED;margin:6px 0 0 0;'>{head}</div>"
        out += _sub(f"swings: {_members(z)}")
        if z.get("reactions") is not None:
            out += _sub(_reactions_txt(z["reactions"]))
            out += _sub(_vol_txt(z.get("volume_at_level"), basis))
        return out

    def _level_html(label: str, ev: Dict[str, Any], basis: str) -> str:
        if not ev or ev.get("price") is None:
            return _kv(label, "no level")
        src = (ev.get("source") or {}).get("label", "")
        out = _kv(label, f"<b>{fmt_price(ev['price'])}</b> · {ev.get('distance_pct')}% from price · {_esc(src)}")
        z = ev.get("zone") or {}
        out += _sub(
            f"zone {fmt_price(z.get('min'))} – {fmt_price(z.get('max'))} · mid {fmt_price(z.get('midpoint'))} · "
            f"width ${z.get('width_usd', 0):,.0f} · {z.get('n_swings', 0)} swing(s)"
        )
        out += _sub(f"swings: {_members(z)}")
        out += _sub(_reactions_txt(ev.get("reactions") or {}))
        out += _sub(_vol_txt(ev.get("volume_at_level"), basis))
        return out

    parts = []

    # DATA SOURCE
    ds = analysis.get("data_source") or {}
    body = "".join([
        _kv("Exchange", str(ds.get("exchange"))),
        _kv("Trading pair", str(ds.get("trading_pair"))),
        _kv("Market type", str(ds.get("market_type"))),
        _kv("Analysis computed", f"{ds.get('analysis_computed_utc')} <span style='color:#A0A0A0;'>(candles/trades may be served from the local cache)</span>"),
        _kv("Latest daily candle", str(ds.get("latest_daily_candle_utc"))),
        _kv("Latest 4h candle", str(ds.get("latest_4h_candle_utc"))),
        _kv("Daily coverage", f"{ds.get('daily_candles')} candles · {ds.get('daily_range')}"),
        _kv("4h coverage", f"{ds.get('h4_candles')} candles fetched · analysed: {ds.get('h4_range')}"),
        _kv("Trades fetched", str(ds.get("agg_trades_fetched"))),
        _kv("Volume Profile basis", _esc(ds.get("volume_profile_basis") or "—")),
        _kv("Coinbase / Kraken", f"{(ds.get('secondary') or {}).get('coinbase')} / {(ds.get('secondary') or {}).get('kraken')}"),
    ])
    parts.append(_sec("DATA SOURCE", body))

    # 4-HOUR
    h4a = analysis.get("4h_analysis") or {}
    if h4a:
        basis = h4a.get("volume_basis", "candle estimate")
        body = _kv("Window", _esc(h4a.get("window") or "")) + _kv("Swing rule", _esc(h4a.get("swing_rule") or ""))
        sh, sl = h4a.get("swing_highs") or [], h4a.get("swing_lows") or []
        body += _kv("Swing highs", f"{len(sh)} · " + ", ".join(f"{_esc(s['date'])} {fmt_price(s['price'])}" for s in sh[-6:]))
        body += _kv("Swing lows", f"{len(sl)} · " + ", ".join(f"{_esc(s['date'])} {fmt_price(s['price'])}" for s in sl[-6:]))
        body += _level_html("Nearest support", h4a.get("nearest_support") or {}, basis)
        body += _level_html("Nearest resistance", h4a.get("nearest_resistance") or {}, basis)
        for label, key in (("Support clusters", "support_clusters"), ("Resistance clusters", "resistance_clusters")):
            cl = h4a.get(key) or []
            if cl:
                body += _kv(label, f"{len(cl)} total (showing nearest 4)")
                for c in (cl[-4:] if key == "support_clusters" else cl[:4]):
                    body += _zone_html(c, basis)
        parts.append(_sec("4-HOUR ANALYSIS", body, "tier 1 calculated · tier 2 evidence"))

    # DAILY
    d1a = analysis.get("daily_analysis") or {}
    if d1a:
        basis = d1a.get("volume_basis", "")
        rc = d1a.get("rebuild_check") or {}
        ok_s = (rc.get("support") or {}).get("matches_existing")
        ok_r = (rc.get("resistance") or {}).get("matches_existing")
        body = _kv("Window", _esc(d1a.get("window") or "")) + _kv("Method", _esc(d1a.get("method") or ""))
        body += _kv("Rebuild check", f"support zones {'✓ match' if ok_s else '✗ MISMATCH'} · resistance zones {'✓ match' if ok_r else '✗ MISMATCH'} the displayed levels")
        body += _level_html("Major support", d1a.get("major_support") or {}, basis)
        body += _level_html("Major resistance", d1a.get("major_resistance") or {}, basis)
        for label, key in (("Support zones", "support_zones_detailed"), ("Resistance zones", "resistance_zones_detailed")):
            zs = d1a.get(key) or []
            if zs:
                body += _kv(label, f"{len(zs)} qualifying")
                for z in zs:
                    body += _zone_html(z, basis)
        parts.append(_sec("DAILY ANALYSIS", body, "tier 1 calculated · tier 2 evidence"))

    # VOLUME PROFILE
    vp = analysis.get("volume_profile") or {}
    if vp:
        is_trade = vp.get("source") == "trades"
        title = "VOLUME PROFILE (trade-based)" if is_trade else "VOLUME PROFILE (ESTIMATE from daily candles)"
        body = "".join([
            _kv("Range", _esc(vp.get("range_label") or "")),
            _kv("Basis", _esc(f"{vp.get('basis')} — {vp.get('basis_reason')}")),
            _kv("Method", _esc(vp.get("method") or "")),
            _kv("POC", fmt_price(vp.get("poc"))),
            _kv("VAH", fmt_price(vp.get("vah"))),
            _kv("VAL", fmt_price(vp.get("val"))),
        ])
        hvn, lvn = vp.get("hvn") or [], vp.get("lvn") or []
        if hvn:
            body += _kv("HVN", ", ".join(fmt_price(x["price"]) for x in hvn[:6]))
        if lvn:
            body += _kv("LVN", ", ".join(fmt_price(x["price"]) for x in lvn[:6]))
        bins = vp.get("bins") or []
        if bins:
            top = sorted(bins, key=lambda b: -b["volume"])[:5]
            body += _kv("Heaviest price bins", ", ".join(f"{fmt_price(b['price_mid'])} ({b['pct']}%)" for b in top))
        if not is_trade:
            body += _sub("Estimate: each candle's volume is spread evenly across its high–low range. Not actual trades.")
        parts.append(_sec(title, body, "tier 3 context"))

    rt = analysis.get("volume_profile_recent_trades") or {}
    if rt:
        cov = rt.get("coverage") or {}
        span = cov.get("span_minutes")
        body = "".join([
            _kv("Trades", f"{cov.get('n_trades')} Binance aggTrades · span {span} min · range {fmt_price(cov.get('price_min'))}–{fmt_price(cov.get('price_max'))}"),
            _kv("POC / VAH / VAL", f"{fmt_price(rt.get('poc'))} / {fmt_price(rt.get('vah'))} / {fmt_price(rt.get('val'))}"),
            _sub("Actual traded quantity, but only for this short window — not comparable to multi-day levels."),
        ])
        parts.append(_sec("RECENT TRADE WINDOW PROFILE (actual trades)", body, "tier 3 context"))

    # ORDER BOOK
    ob = analysis.get("order_book") or {}
    if ob:
        body = "".join([
            _kv("Snapshot age", f"{ob.get('stale_seconds')}s" if ob.get("stale_seconds") is not None else "—"),
            _kv("Best bid / ask", f"{fmt_price(ob.get('best_bid'))} / {fmt_price(ob.get('best_ask'))}"),
            _kv("Bid vol / Ask vol", f"{ob.get('bid_volume')} / {ob.get('ask_volume')}"),
            _kv("Imbalance", f"{ob.get('imbalance')} ({ob.get('imbalance_label')})"),
            _kv("Wall threshold (qty)", str(ob.get("wall_threshold_qty"))),
            _kv("Note", ob.get("note") or ""),
        ])
        walls = ob.get("walls") or []
        if walls:
            lines = [
                f"{w['side'].upper()} {fmt_price(w['price'])} qty={w['qty']:.4f} dist={w.get('distance_pct')}%"
                for w in walls[:8]
            ]
            body += _kv("Liquidity walls", "<br>".join(lines))
        pw = ob.get("persistent_walls") or []
        if pw:
            lines = [
                f"{w['side'].upper()} {fmt_price(w['price'])} qty={w['qty']:.4f} seen={w.get('seen_in_snapshots')}"
                for w in pw[:6]
            ]
            body += _kv("Persistent walls", "<br>".join(lines))
        elif ob.get("ok"):
            body += _kv("Persistent walls", "Need multiple snapshots over time (collect more samples)")
        parts.append(_sec("ORDER BOOK", body))

    # ADDITIONAL CONFIRMATION
    ac = analysis.get("additional_confirmation") or {}
    body = ""
    if ac.get("vwap_30d_est") is not None:
        body += _kv("VWAP (30 daily candles, estimate)", fmt_price(ac["vwap_30d_est"]))
    pp = ac.get("previous_periods") or {}
    for key, label in (("previous_week", "Previous week"), ("previous_month", "Previous month")):
        p = pp.get(key) or {}
        if p.get("ok"):
            body += _kv(label, f"{_esc(p['start'])} → {_esc(p['end'])} · high {fmt_price(p['high'])} ({_esc(p['high_date'])}) · low {fmt_price(p['low'])} ({_esc(p['low_date'])})")
        elif p:
            body += _kv(label, f"unavailable — {_esc(p.get('reason', ''))}")
    for period, label in (("weekly", "Rolling 7 days"), ("monthly", "Rolling 30 days"), ("quarterly", "Rolling 90 days")):
        pe = ac.get(period) or {}
        if pe.get("high") is not None:
            body += _kv(label, f"high {fmt_price(pe['high'])} · low {fmt_price(pe['low'])}")
    fib = ac.get("fibonacci") or {}
    if fib.get("ok"):
        body += _kv("Fibonacci", _esc(fib["direction"]))
        body += _sub(f"swing high {fmt_price(fib['swing_high'])} ({_esc(fib['swing_high_date'])}) · swing low {fmt_price(fib['swing_low'])} ({_esc(fib['swing_low_date'])})")
        body += _sub(" · ".join(f"{k}={fmt_price(v)}" for k, v in fib["levels"].items()))
    for key, label in (("breakout_retest_support", "Breakout/retest (support)"), ("breakout_retest_resistance", "Breakout/retest (resistance)")):
        br = ac.get(key) or {}
        if br:
            body += _kv(label, f"events={br.get('count', 0)}")
    xe = ac.get("cross_exchange") or {}
    body += _kv(
        "Coinbase / Kraken price comparison",
        f"Binance {fmt_price(xe.get('binance_last'))} · Coinbase {fmt_price(xe.get('coinbase_last'))} · "
        f"Kraken {fmt_price(xe.get('kraken_last'))} · max Δ {xe.get('max_divergence_pct')}%",
    )
    if body:
        parts.append(_sec("ADDITIONAL CONFIRMATION", body, "tier 3 context · tier 4 cross-check"))

    # OTHER CANDIDATES
    oc = analysis.get("other_candidates") or {}
    body = ""
    for key, label in (("support", "Daily support"), ("resistance", "Daily resistance"),
                       ("h4_support", "4h support"), ("h4_resistance", "4h resistance")):
        for c in oc.get(key) or []:
            body += _kv(label, f"{fmt_price(c['price'])} · {c.get('distance_pct')}% from price · {c.get('n_swings')} swing(s) · {_esc(c.get('reason') or '')}")
    if not body and oc:
        body = _kv("None", "no other candidate levels were identified in this data")
    if body:
        parts.append(_sec("OTHER CANDIDATE LEVELS", body, "identified but not selected"))

    # METHOD NOTES
    body = ""
    for t in analysis.get("evidence_tiers") or []:
        body += f"<div style='font-size:12px;color:#EDEDED;margin:4px 0 0 0;'><b>{_esc(t['tier'])}</b>: <span style='color:#A0A0A0;'>{_esc('; '.join(t['items']))}</span></div>"
    body += "<div style='height:6px;'></div>"
    for n in (analysis.get("independence_notes") or []) + (analysis.get("method_notes") or []):
        body += f"<div style='font-size:12px;color:#A0A0A0;margin:2px 0;'>• {_esc(n)}</div>"
    parts.append(_sec("EVIDENCE TIERS & METHOD NOTES", body))

    return "".join(parts)


def _esc(s: str) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
