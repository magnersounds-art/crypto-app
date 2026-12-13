"""
sr_recent.py — Recent daily low / high detection (UNCONFIRMED extremes shown separately from confirmed swings).

Pure functions. Nothing here touches support_resistance.py's two-candle swing confirmation, nearest-level
fallbacks or major zones. A recent level reported here is NEVER a confirmed support/resistance level; it says
"what price did most recently" and how many more daily closes are needed before the existing +/-2 rule
would accept it.

Rule for a recent daily LOW at candle i (highs mirrored):
  1. low[i] < current price                                   (a level below price)
  2. low[i] is the unique lowest low from candle i-2 up to and including the latest candle
     (left side as in the existing rule; nothing since has undercut it)
  3. meaningful: max(high[i-5..i-1]) - low[i] >= PROMINENCE_ATR_MULT * ATR14   (noise filter)
  4. within the last MAX_LOOKBACK_CANDLES candles
The most recent candle satisfying 1-4 is reported.

Completeness: a candle is complete when open_time + interval <= now. The latest candle is usually still forming.
candles_needed = (1 if the candle itself is still forming) + max(0, 2 - completed candles after it).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

DAY_MS = 86_400_000
LEFT, RIGHT = 2, 2                 # same as the existing confirmed-swing rule
PROMINENCE_ATR_MULT = 1.5          # noise filter; 1.0 would pass almost every local low (a typical swing is ~1 ATR)
PROMINENCE_LOOKBACK = 5
ATR_PERIOD = 14
MAX_LOOKBACK_CANDLES = 60
TABLE_ROWS = 10
MIN_CANDLES = ATR_PERIOD + PROMINENCE_LOOKBACK + 2

RULE_TEXT = (
    f"Recent low/high = most recent daily candle whose low (high) is the unique extreme from {LEFT} candles before it "
    f"through the latest candle, lies below (above) the current price, and stands out by >= {PROMINENCE_ATR_MULT} x ATR{ATR_PERIOD} "
    f"versus the previous {PROMINENCE_LOOKBACK} candles. It is UNCONFIRMED until {RIGHT} completed daily candles follow it."
)


def fmt_day(ms: Optional[int]) -> Optional[str]:
    return None if ms is None else datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def fmt_dt(ms: Optional[int]) -> Optional[str]:
    return None if ms is None else datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def atr(highs: List[float], lows: List[float], closes: List[float], period: int = ATR_PERIOD) -> Optional[float]:
    """Simple average true range of the last `period` candles; None if there is not enough data."""
    n = len(closes)
    if n < period + 1:
        return None
    trs = [max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])) for i in range(1, n)]
    return sum(trs[-period:]) / period


def recent_daily_extremes(daily: Dict[str, List[float]], now_ms: int, interval_ms: int = DAY_MS) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "ok": False, "interval": "1d", "rule": RULE_TEXT,
        "settings": {"left": LEFT, "right": RIGHT, "prominence_atr_mult": PROMINENCE_ATR_MULT,
                     "prominence_lookback": PROMINENCE_LOOKBACK, "atr_period": ATR_PERIOD,
                     "max_lookback_candles": MAX_LOOKBACK_CANDLES},
        "price": None, "atr14": None, "stale": None, "latest_candle": None,
        "recent_low": None, "recent_high": None, "recent_candles": [],
        "warnings": [], "notes": [], "error": None,
    }
    try:
        hi = [float(x) for x in daily["high"]]
        lo = [float(x) for x in daily["low"]]
        cl = [float(x) for x in daily["close"]]
        op = [float(x) for x in daily.get("open") or cl]
        ts = [int(x) for x in daily["ts"]]
    except Exception as e:
        out["error"] = f"daily candles missing or malformed: {e}"
        return out
    n = len(cl)
    if not (len(hi) == len(lo) == len(ts) == n) or n < MIN_CANDLES:
        out["error"] = f"not enough daily candles (have {n}, need >= {MIN_CANDLES}) or inconsistent array lengths"
        return out

    complete = [ts[i] + interval_ms <= now_ms for i in range(n)]
    price = cl[-1]
    out["price"] = price
    n_c = n if complete[-1] else n - 1
    a = atr(hi[:n_c], lo[:n_c], cl[:n_c])
    out["atr14"] = a
    if a is None or a <= 0:
        out["error"] = "ATR14 unavailable, so the 'meaningful' filter cannot be applied; no recent levels reported"
        return out

    age_ms = now_ms - ts[-1]
    out["stale"] = age_ms >= 2 * interval_ms
    if ts[-1] > now_ms:
        out["warnings"].append("latest daily candle has an open time in the future (clock or data problem)")
    if out["stale"]:
        out["warnings"].append(
            f"STALE: latest daily candle opened {fmt_day(ts[-1])}, {age_ms / interval_ms:.1f} days before the data time used; "
            "recent levels may be out of date")
    for i in range(max(1, n - MAX_LOOKBACK_CANDLES), n):
        if ts[i] - ts[i - 1] != interval_ms:
            out["warnings"].append(f"gap or irregular spacing in daily candles before {fmt_day(ts[i])}")
            break

    out["latest_candle"] = {
        "date": fmt_day(ts[-1]), "open": op[-1], "high": hi[-1], "low": lo[-1], "close": cl[-1],
        "complete": complete[-1], "closes_at": fmt_dt(ts[-1] + interval_ms),
        "note": None if complete[-1] else "INCOMPLETE: this candle is still forming; its close is the live price",
    }

    first = max(LEFT, PROMINENCE_LOOKBACK, n - MAX_LOOKBACK_CANDLES)

    def _find(is_low: bool) -> Optional[Dict[str, Any]]:
        vals = lo if is_low else hi
        for i in range(n - 1, first - 1, -1):
            v = vals[i]
            if (is_low and not v < price) or ((not is_low) and not v > price):
                continue
            win = vals[i - LEFT:]
            ext = min(win) if is_low else max(win)
            if v != ext or win.count(v) != 1:
                continue
            prom = (max(hi[i - PROMINENCE_LOOKBACK:i]) - v) if is_low else (v - min(lo[i - PROMINENCE_LOOKBACK:i]))
            if prom < PROMINENCE_ATR_MULT * a:
                continue
            after = sum(1 for j in range(i + 1, n) if complete[j])
            needed = (0 if complete[i] else 1) + max(0, RIGHT - after)
            kind = "low" if is_low else "high"
            confirmed = needed == 0
            status = "CONFIRMED (2 completed candles follow; also a normal confirmed swing)" if confirmed else \
                f"UNCONFIRMED - needs {needed} more daily close{'s' if needed != 1 else ''}"
            return {
                "kind": kind, "date": fmt_day(ts[i]), "ts_ms": ts[i], "idx": i, "price": v,
                "candle_complete": complete[i], "completed_candles_since": after,
                "confirmed": confirmed, "candles_needed": needed, "status": status,
                "prominence_usd": round(prom, 2), "prominence_atr": round(prom / a, 2),
                "distance_pct": round(100.0 * abs(price - v) / price, 3),
                "label": f"Recent daily {kind} ${v:,.0f} ({fmt_day(ts[i])}) - {status}",
            }
        return None

    out["recent_low"] = _find(True)
    out["recent_high"] = _find(False)
    if out["recent_low"] is None:
        out["notes"].append(f"no meaningful recent daily low below price in the last {MAX_LOOKBACK_CANDLES} candles")
    if out["recent_high"] is None:
        out["notes"].append(f"no meaningful recent daily high above price in the last {MAX_LOOKBACK_CANDLES} candles")
    marks = {}
    if out["recent_low"]:
        marks[out["recent_low"]["idx"]] = "RECENT LOW"
    if out["recent_high"]:
        marks[out["recent_high"]["idx"]] = "RECENT HIGH"
    out["recent_candles"] = [
        {"date": fmt_day(ts[i]), "high": hi[i], "low": lo[i], "close": cl[i], "complete": complete[i], "mark": marks.get(i)}
        for i in range(max(0, n - TABLE_ROWS), n)
    ]
    out["ok"] = True
    return out


def ui_timeframe_text(level: Optional[Dict[str, Any]]) -> str:
    """Short text for the Timeframe column of the existing S/R table."""
    if not level:
        return "1d - none found"
    tag = "confirmed" if level.get("confirmed") else f"UNCONFIRMED, {level['candles_needed']} more close(s)"
    return f"1d {level['date']} - {tag}"
