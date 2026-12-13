"""
sr_display.py - display-only refinement of the existing S/R table rows (support_resistance.py is NOT touched and
sr["major_support"] etc. keep their values; only the table text shown in the UI changes).

Why: when the daily calculation loaded but found no qualifying daily zone on a side of price, the existing table
fell back to the 4h value and labelled it "(1d unavailable)", which is wrong (the daily data is available), and the 4h
"major" is a quarter-way pick that can skip the extreme wick. Here:
  * Major support, daily loaded but no daily zone below price -> show the LOWEST confirmed 4h swing low below price
    (from the evidence layer's 4h swing list) with an accurate label.
  * Any other "(1d unavailable)" label while daily is loaded -> relabelled "(no qualifying daily zone on this side of price)".
  * Daily failed to load -> rows are left exactly as they were (the existing "4h" label is then accurate).
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List

NO_ZONE_LABEL = "(no qualifying daily zone on this side of price)"


def refine_major_rows(rows: List[List[Any]], sr: Dict[str, Any], fmt: Callable[[Any], str]) -> List[List[Any]]:
    out = [list(r) for r in rows]
    d1 = (sr or {}).get("daily") or {}
    if not d1:
        return out
    price = sr.get("price")
    swings = (((sr.get("analysis") or {}).get("4h_analysis") or {}).get("swing_lows")) or []
    below = [x.get("price") for x in swings
             if isinstance(x, dict) and isinstance(x.get("price"), (int, float)) and isinstance(price, (int, float)) and x["price"] < price]
    for r in out:
        if r[0] == "Major support" and d1.get("major_support") is None and below:
            r[1] = fmt(min(below))
            r[2] = f"4h lowest confirmed swing {NO_ZONE_LABEL}"
        elif "(1d unavailable)" in str(r[2]):
            r[2] = str(r[2]).replace("(1d unavailable)", NO_ZONE_LABEL)
    return out
