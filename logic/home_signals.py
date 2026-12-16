"""
home_signals.py — Market Movers and Early Attention for the Home page.

Pure functions, no Streamlit, no network:
  * top_movers(coins)              -> top gainers / losers from the coin list the page ALREADY downloads
  * news_attention(coins, articles) -> coins whose headline coverage is rising, from the RSS articles the
                                       page ALREADY loads and scores
  * trends_attention(coins, guard)  -> coins whose Google Trends interest is rising, read ONLY from the
                                       TrendsGuard stored results via guard.lookup() (which "never sends a
                                       request"); terms nobody has loaded on the Coin Scanner are simply absent
  * early_attention(...)            -> merge of the two
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone

# ── Market Movers ─────────────────────────────────────────────────────────────
def _pct(c):
    v = c.get("price_change_percentage_24h")
    return float(v) if isinstance(v, (int, float)) and v == v else None


def _fmt_mcap(n):
    if n is None:
        return "—"
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "—"
    if n >= 1_000_000_000_000:
        return f"${n / 1_000_000_000_000:.2f}T"
    if n >= 1_000_000_000:
        return f"${n / 1_000_000_000:.1f}B"
    if n >= 1_000_000:
        return f"${n / 1_000_000:.1f}M"
    return f"${n:,.0f}"


logger = logging.getLogger(__name__)

# Data-quality rules for Market Movers. A coin is excluded only when its OWN data contradicts itself or
# cannot be trusted. There is no cap on how large a real move may be.
MIN_VOLUME_USD = 10_000        # below this the quote is not a real market
RANGE_TOLERANCE = 0.10         # price may sit this far outside its own 24h high/low (data lag)
MAX_QUOTE_AGE_HOURS = 6        # older last_updated = stale
UNUSUAL_GAIN_PCT = 100.0        # verified moves this big are flagged in the log, never hidden
UNUSUAL_LOSS_PCT = -50.0


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def _parse_ts(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def assess_coin(c, now=None):
    """Reasons this coin's 24h change cannot be trusted ([] = usable). A check runs only if its field is
    present on the row, so rows without these fields are not judged."""
    now = now or datetime.now(timezone.utc)
    bad = []
    price = None
    if "current_price" in c:
        price = _num(c["current_price"])
        if price is None or price <= 0:
            bad.append("no valid price")
    if "market_cap" in c:
        m = _num(c["market_cap"])
        if m is None or m <= 0:
            bad.append("no market cap")
    if "total_volume" in c:
        v = _num(c["total_volume"])
        if v is None or v < MIN_VOLUME_USD:
            bad.append("low volume")
    hi, lo = _num(c.get("high_24h")), _num(c.get("low_24h"))
    if price and hi and lo and hi > 0 and lo > 0:
        if price > hi * (1 + RANGE_TOLERANCE) or price < lo * (1 - RANGE_TOLERANCE):
            bad.append("price outside 24h range")
    if "last_updated" in c:
        ts = _parse_ts(c["last_updated"])
        if ts is None or now - ts > timedelta(hours=MAX_QUOTE_AGE_HOURS):
            bad.append("stale quote")
    return bad


def validate_movers(coins, now=None):
    """Split coins (that have a 24h change) into (valid, [(coin, reasons), ...])."""
    valid, excluded = [], []
    for c in coins or []:
        if _pct(c) is None:
            continue
        reasons = assess_coin(c, now)
        if reasons:
            excluded.append((c, reasons))
        else:
            valid.append(c)
    return valid, excluded


def top_movers(coins, n=5, now=None):
    """Top-n gainers (change > 0) and losers (change < 0) over 24h, from coins whose data passes
    assess_coin(). Each row: {"name", "symbol", "change", "mcap"} (+ "unusual": True for verified moves
    of 100% or more). Coins without a 24h change are ignored; fewer than n rows are returned if the data
    has fewer positive / negative movers."""
    valid, excluded = validate_movers(coins, now)
    for c, reasons in excluded:
        logger.warning("Market Movers: excluded %s (%+.2f%%): %s",
                       c.get("id") or c.get("name"), _pct(c), ", ".join(reasons))
    rows = []
    for c in valid:
        ch = _pct(c)
        row = {
            "name": c.get("name") or c.get("id") or "?",
            "symbol": str(c.get("symbol") or "").upper(),
            "change": round(ch, 2),
            "mcap": _fmt_mcap(c.get("market_cap")),
        }
        if ch >= UNUSUAL_GAIN_PCT or ch <= UNUSUAL_LOSS_PCT:
            row["unusual"] = True
            logger.info("Market Movers: unusual but verified move %s %+.2f%%", c.get("id") or c.get("name"), ch)
        rows.append(row)
    gainers = sorted((r for r in rows if r["change"] > 0), key=lambda r: r["change"], reverse=True)[:n]
    losers = sorted((r for r in rows if r["change"] < 0), key=lambda r: r["change"])[:n]
    return gainers, losers


# ── coin name matching ────────────────────────────────────────────────────────
# Coin names that are also ordinary words: matching the NAME would produce false hits ("a dash to the
# exit", "secret talks", "sky news"), so these coins only match on their UPPER-CASE ticker.
AMBIGUOUS = {"sky", "dash", "beam", "grass", "secret", "pixels", "gala", "quant", "near", "iota",
             "brett", "mantra", "ocean", "stellar", "cosmos", "helium", "render"}
_GENERIC_TAIL = {"network", "protocol", "token", "coin", "finance", "exchange", "dao"}


def _name_patterns(coin):
    """Compiled patterns for one coin: name variants (case-insensitive, whole word) and the ticker
    (UPPER-CASE only, >= 3 letters). A name variant that is an ordinary word is skipped, so
    "Ocean Protocol" matches in full but a bare "Ocean" does not."""
    name = (coin.get("name") or "").strip()
    sym = (coin.get("symbol") or "").strip()
    pats = []
    if name:
        variants = {name}
        words = name.split()
        while len(words) > 1 and words[-1].lower() in _GENERIC_TAIL:
            words = words[:-1]
            variants.add(" ".join(words))
        for v in variants:
            if len(v) >= 3 and v.lower() not in AMBIGUOUS:
                pats.append(re.compile(r"(?<![A-Za-z0-9])" + re.escape(v) + r"(?![A-Za-z0-9])", re.I))
    if len(sym) >= 3:
        pats.append(re.compile(r"(?<![A-Za-z0-9])" + re.escape(sym.upper()) + r"(?![A-Za-z0-9])"))   # exact case
    return pats


def _mentions(patterns, title):
    return any(p.search(title) for p in patterns)


# ── news attention ────────────────────────────────────────────────────────────
def news_attention(coins, articles, now=None, recent_h=6, window_h=24, min_recent=2, min_sources=2, ratio=1.5):
    """Coins whose headline coverage is picking up.

    Looks at article titles from the last `window_h` hours: RECENT = newest `recent_h` hours, BASELINE = the
    rest of the window. A coin qualifies when
        recent >= min_recent  AND  >= min_sources distinct outlets in RECENT  AND
        (baseline == 0  OR  recent/recent_h >= ratio * baseline/(window_h-recent_h)).
    Articles with no publish time are ignored. Returns rows sorted by strength:
        {"id","name","symbol","recent","baseline","sources","ratio"}   (ratio None when baseline is 0)"""
    now = now or datetime.now(timezone.utc)
    t_recent = now - timedelta(hours=recent_h)
    t_start = now - timedelta(hours=window_h)
    base_h = max(window_h - recent_h, 1)
    arts = [a for a in (articles or []) if a.get("pub_dt") and t_start <= a["pub_dt"] <= now and a.get("title")]
    out = []
    for c in coins or []:
        pats = _name_patterns(c)
        if not pats:
            continue
        rec, base, srcs = 0, 0, set()
        for a in arts:
            if not _mentions(pats, a["title"]):
                continue
            if a["pub_dt"] >= t_recent:
                rec += 1
                srcs.add(a.get("source") or a.get("link") or "?")
            else:
                base += 1
        if rec < min_recent or len(srcs) < min_sources:
            continue
        r = (rec / recent_h) / (base / base_h) if base else None
        if base and r < ratio:
            continue
        out.append({"id": c.get("id"), "name": c.get("name"), "symbol": str(c.get("symbol") or "").upper(),
                    "recent": rec, "baseline": base, "sources": len(srcs), "ratio": round(r, 1) if r else None,
                    "recent_h": recent_h, "base_h": base_h})
    return sorted(out, key=lambda r: (r["ratio"] is None, -(r["ratio"] or 0), -r["recent"]))


# ── cached Google Trends (read-only) ──────────────────────────────────────────
def trends_attention(coins, guard, min_ratio=1.25, min_points=3, min_abs=5.0, max_age_s=7 * 86400):
    """Coins whose Google Trends interest is rising, using ONLY results already stored by the guard.

    guard.lookup(term) returns the stored result or None and never sends a request. We look up the coin
    name (the Coin Scanner's default term). A term counts as rising when the 7-day average is at least
    `min_ratio` x the ~30-day average AND at least `min_abs` index points higher, with >= `min_points`
    daily points in the 7-day window. Results older than `max_age_s` are ignored.
    Returns (rows, checked) where checked = number of coins that had any stored Trends result."""
    rows, checked = [], 0
    if guard is None:
        return rows, checked
    for c in coins or []:
        name = (c.get("name") or "").strip()
        if not name:
            continue
        try:
            entry = guard.lookup(name)
        except Exception:
            continue
        if not entry:
            continue
        checked += 1
        if entry.get("age_s", 0) > max_age_s:
            continue
        sec = ((entry.get("result") or {}).get("sections") or {}).get("interest") or {}
        if sec.get("state") != "ok":
            continue
        a7, a30, n7 = sec.get("avg7"), sec.get("avg_period"), sec.get("n7") or 0
        if a7 is None or not a30 or n7 < min_points:
            continue
        if a7 >= a30 * min_ratio and (a7 - a30) >= min_abs:
            rows.append({"id": c.get("id"), "name": name, "symbol": str(c.get("symbol") or "").upper(),
                         "avg7": a7, "avg30": a30, "change_pct": round((a7 / a30 - 1) * 100),
                         "age_s": int(entry.get("age_s", 0)), "term": name})
    rows.sort(key=lambda r: r["change_pct"], reverse=True)
    return rows, checked


# ── merge ─────────────────────────────────────────────────────────────────────
def early_attention(coins, articles, guard, now=None, limit=6):
    """Merge news + Trends signals per coin. Returns {"rows": [...], "trends_checked": int}.
    Each row: {"id","name","symbol","news": row|None,"trends": row|None}. Coins flagged by BOTH come first."""
    news = {r["id"]: r for r in news_attention(coins, articles, now=now)}
    tr_rows, checked = trends_attention(coins, guard)
    trends = {r["id"]: r for r in tr_rows}
    merged = []
    for cid in list(dict.fromkeys(list(news) + list(trends))):
        base = news.get(cid) or trends.get(cid)
        merged.append({"id": cid, "name": base["name"], "symbol": base["symbol"],
                       "news": news.get(cid), "trends": trends.get(cid)})
    merged.sort(key=lambda r: (-(r["news"] is not None) - (r["trends"] is not None),
                               -((r["news"] or {}).get("recent", 0)),
                               -((r["trends"] or {}).get("change_pct", 0))))
    return {"rows": merged[:limit], "trends_checked": checked}
