"""
market_data.py

Macro market data feed for the Home page.

  - Fear & Greed Index          -> alternative.me   (free, no key)
  - BTC + ETH spot price + 24h change -> CoinGecko simple/price, ONE call (free, no key)
  - BTC dominance / total mcap / total volume -> CoinGecko /global (free, no key)

Home redesign additions (no extra API calls): BTC/ETH/TOTAL3/stablecoin market caps are derived from the
single /global response, and BTC volume vs 7d/30d averages plus the daily closes used for support/resistance
all come from ONE /coins/bitcoin/market_chart request (90 daily points).

Public entry point: fetch_market_data() -> dict matching the exact shape
0_home.py's load_market_data() stub already returns, so it can be dropped
in as a one-line wrapper with no other changes to 0_home.py.
"""

import logging
import time
import requests

from fng_cache import describe as _fng_describe, load_last_good as _fng_last_good, save_last_good as _fng_save

logger = logging.getLogger(__name__)

FNG_URL              = "https://api.alternative.me/fng/?limit=1"
COINGECKO_GLOBAL_URL = "https://api.coingecko.com/api/v3/global"
COINGECKO_PRICE_URL  = "https://api.coingecko.com/api/v3/simple/price"
TIMEOUT = 10


# ── Fear & Greed ──────────────────────────────────────────────────────────
def _fng_colour(value):
    if value is None:
        return "#888888"
    if value <= 24:  return "#FF3131"   # Extreme Fear
    if value <= 44:  return "#FF5F1F"   # Fear
    if value <= 55:  return "#FFD700"   # Neutral
    if value <= 75:  return "#39FF14"   # Greed
    return "#00FFFF"                    # Extreme Greed


def get_fear_greed():
    """Alternative.me Fear & Greed. Returns current value plus previous day and ~7d context."""
    try:
        r = requests.get("https://api.alternative.me/fng/?limit=8", timeout=TIMEOUT)
        r.raise_for_status()
        series = r.json()["data"]
        entry = series[0]
        value = int(entry["value"])
        prev = int(series[1]["value"]) if len(series) > 1 else None
        week = int(series[7]["value"]) if len(series) > 7 else (int(series[-1]["value"]) if len(series) > 1 else None)
        _fng_save(series)          # remember this LIVE reading (with its real retrieval time) for outages
        return {
            "value":  value,
            "colour": _fng_colour(value),
            "label":  entry["value_classification"],
            "previous": prev,
            "week_ago": week,
            "source": "alternative.me",
            "stale": False,
        }
    except Exception as e:
        logger.warning(f"Fear & Greed fetch failed: {e}")
        out = {"value": None, "colour": "#888888", "label": "Unavailable",
               "previous": None, "week_ago": None, "source": "alternative.me",
               "stale": False, "last_known": None}
        # Last-known-good is reference information ONLY. "value" stays None so no consumer can
        # mistake an old reading for a live one; the stale reading and its ORIGINAL retrieval
        # time are carried separately.
        last = _fng_last_good()
        if last:
            out["stale"] = True
            out["last_known"] = last
            out["note"] = "Live Fear & Greed feed unavailable; " + _fng_describe(last)
        return out


# ── Global market data (BTC dominance, total mcap) ──────────────────────────
def _fmt_mcap(n):
    """Return a display-ready string, e.g. '$2.41T'. 0_home.py renders
    glbl['total_mcap'] directly with no further formatting, so it must
    already be a string (or None)."""
    if n is None:
        return None
    if n >= 1_000_000_000_000:
        return f"${n / 1_000_000_000_000:.2f}T"
    if n >= 1_000_000_000:
        return f"${n / 1_000_000_000:.1f}B"
    if n >= 1_000_000:
        return f"${n / 1_000_000:.1f}M"
    return f"${n:,.0f}"


def derive_caps(total, btc_pct, eth_pct, stable_pct):
    """Market-cap breakdown derived from the one /global response.

    total      -> total crypto market cap (USD)
    *_pct      -> share of total market cap, in percent (None when unknown)
    TOTAL3     = total - BTC mcap - ETH mcap   (stablecoins are NOT excluded)
    TOTAL3 dom = TOTAL3 / total * 100
    Stablecoin mcap / dominance is the share of total market cap held by the tracked stablecoins."""
    out = {"btc_mcap_raw": None, "eth_mcap_raw": None, "stable_mcap_raw": None,
           "total3_raw": None, "total3_dominance": None}
    if not total or total <= 0:
        return out
    if btc_pct is not None:
        out["btc_mcap_raw"] = total * btc_pct / 100.0
    if eth_pct is not None:
        out["eth_mcap_raw"] = total * eth_pct / 100.0
    if stable_pct is not None:
        out["stable_mcap_raw"] = total * stable_pct / 100.0
    if out["btc_mcap_raw"] is not None and out["eth_mcap_raw"] is not None:
        out["total3_raw"] = total - out["btc_mcap_raw"] - out["eth_mcap_raw"]
        out["total3_dominance"] = round(out["total3_raw"] / total * 100.0, 1)
    return out


def get_global_data():
    try:
        r = requests.get(COINGECKO_GLOBAL_URL, timeout=TIMEOUT)
        r.raise_for_status()
        d = r.json()["data"]
        pct = d.get("market_cap_percentage") or {}
        btc_dom    = pct.get("btc")
        eth_dom    = pct.get("eth")
        # Broader stablecoin set (not only USDT+USDC)
        _STABLE_KEYS = ("usdt", "usdc", "dai", "fdusd", "usde", "usds", "tusd", "usdp", "frax", "lusd", "gusd")
        stable_parts = {}
        stable_dom = 0.0
        for k in _STABLE_KEYS:
            v = pct.get(k)
            if v is not None:
                stable_parts[k.upper()] = round(float(v), 2)
                stable_dom += float(v)
        stable_raw = stable_dom if stable_parts else None
        stable_dom = round(stable_dom, 1) if stable_parts else None
        total_mcap = d.get("total_market_cap", {}).get("usd")
        mcap_chg   = d.get("market_cap_change_percentage_24h_usd")
        total_vol  = d.get("total_volume", {}).get("usd")
        return {
            "btc_dominance":   round(btc_dom, 1) if btc_dom is not None else None,
            "eth_dominance":   round(eth_dom, 1) if eth_dom is not None else None,
            "stable_dominance": stable_dom,
            "stable_parts":    stable_parts,  # e.g. {"USDT": 6.8, "USDC": 2.7, ...}
            "total_mcap":      _fmt_mcap(total_mcap),
            "mcap_change_24h": round(mcap_chg, 2) if mcap_chg is not None else None,
            "total_volume":    _fmt_mcap(total_vol),
            # Raw numbers for the Home redesign (derived, no extra API call)
            "total_mcap_raw":   total_mcap,
            "total_volume_raw": total_vol,
            **derive_caps(total_mcap, btc_dom, eth_dom, stable_raw),
        }
    except Exception as e:
        logger.warning(f"Global market data fetch failed: {e}")
        return {"btc_dominance": None, "eth_dominance": None, "stable_dominance": None,
                "stable_parts": {}, "total_mcap": None, "mcap_change_24h": None, "total_volume": None,
                "total_mcap_raw": None, "total_volume_raw": None,
                **derive_caps(None, None, None, None)}


# ── BTC + ETH price ──────────────────────────────────────────────────────
_EMPTY_PRICE = {"price": None, "change_24h": None, "volume_24h": None}


def _price_entry(d):
    change = d.get("usd_24h_change")
    return {
        "price":      d.get("usd"),
        "change_24h": round(change, 2) if change is not None else None,
        "volume_24h": d.get("usd_24h_vol"),
    }


def get_prices():
    """BTC and ETH from ONE simple/price call. Returns {"btc": {...}, "eth": {...}};
    an asset missing from the response (or a failed call) gives all-None fields."""
    try:
        r = requests.get(
            COINGECKO_PRICE_URL,
            params={
                "ids": "bitcoin,ethereum",
                "vs_currencies": "usd",
                "include_24hr_change": "true",
                "include_24hr_vol": "true",
            },
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        data = r.json()
        return {
            "btc": _price_entry(data["bitcoin"]) if "bitcoin" in data else dict(_EMPTY_PRICE),
            "eth": _price_entry(data["ethereum"]) if "ethereum" in data else dict(_EMPTY_PRICE),
        }
    except Exception as e:
        logger.warning(f"BTC/ETH price fetch failed: {e}")
        return {"btc": dict(_EMPTY_PRICE), "eth": dict(_EMPTY_PRICE)}


_btc_hist_cache = {}
_btc_hist_rate_limited_until = 0.0


def reset_btc_hist_state():
    global _btc_hist_rate_limited_until
    _btc_hist_cache.clear()
    _btc_hist_rate_limited_until = 0.0


def is_btc_hist_rate_limited():
    return time.time() < _btc_hist_rate_limited_until


def get_btc_price_at(target):
    """Return cached historical BTC/USD price, respecting CoinGecko 429 limits."""
    global _btc_hist_rate_limited_until

    from datetime import timezone, timedelta

    if target is None:
        return None

    try:
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        else:
            target = target.astimezone(timezone.utc)

        hour_key = int(target.timestamp()) // 3600

        if hour_key in _btc_hist_cache:
            return _btc_hist_cache[hour_key]

        if is_btc_hist_rate_limited():
            return None

        start = int((target - timedelta(hours=12)).timestamp())
        end = int((target + timedelta(hours=12)).timestamp())

        response = requests.get(
            "https://api.coingecko.com/api/v3/coins/bitcoin/market_chart/range",
            params={"vs_currency": "usd", "from": start, "to": end},
            timeout=TIMEOUT,
        )

        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After", "60")
            try:
                cooldown = max(1, int(retry_after))
            except (TypeError, ValueError):
                cooldown = 60
            _btc_hist_rate_limited_until = time.time() + cooldown
            logger.warning("Historical BTC lookup rate-limited; cooldown %s seconds.", cooldown)
            return None

        response.raise_for_status()
        prices = response.json().get("prices", [])
        if not prices:
            return None

        target_ms = target.timestamp() * 1000
        closest = min(prices, key=lambda item: abs(item[0] - target_ms))
        price = float(closest[1])

        if price <= 0:
            return None

        _btc_hist_cache[hour_key] = price
        return price

    except Exception as exc:
        logger.warning("Historical BTC price fetch failed: %s", exc)
        return None


def get_btc_price():
    """Kept for backwards compatibility; same return shape as before."""
    return get_prices()["btc"]


# ── BTC volume vs 7d / 30d averages + daily closes (ONE request) ────────────
def _vol_label(ratio):
    if ratio >= 1.15:
        return "Above average"
    if ratio <= 0.85:
        return "Below average"
    return "Near average"


def vol_stats(volumes):
    """Current BTC daily volume vs its trailing 7-day and 30-day averages.

    volumes: oldest -> newest daily volumes; the last point is the current (rolling 24h) volume and is
    excluded from the averages. Keys 'current', 'avg_30d', 'ratio', 'label' keep their original meaning;
    'avg_7d', 'ratio_7d', 'label_7d' are new."""
    out = {"current": None, "avg_30d": None, "ratio": None, "label": "Unavailable",
           "avg_7d": None, "ratio_7d": None, "label_7d": "Unavailable"}
    vols = [float(v) for v in (volumes or []) if v is not None]
    if len(vols) < 2:
        return out
    current = vols[-1]
    out["current"] = current
    for key, n in (("30d", 30), ("7d", 7)):
        hist = vols[-(n + 1):-1]
        avg = sum(hist) / len(hist) if hist else None
        if not avg or avg <= 0:
            continue
        ratio = current / avg
        suffix = "" if key == "30d" else "_7d"
        out["avg_" + key] = avg
        out["ratio" + suffix] = round(ratio, 2)
        out["label" + suffix] = _vol_label(ratio)
    return out


def get_btc_chart(days=90):
    """ONE /coins/bitcoin/market_chart call. Returns {"closes": [...], "volumes": [...]} (oldest -> newest);
    empty lists on failure."""
    try:
        r = requests.get(
            "https://api.coingecko.com/api/v3/coins/bitcoin/market_chart",
            params={"vs_currency": "usd", "days": str(days), "interval": "daily"},
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        data = r.json()
        closes = [float(p[1]) for p in (data.get("prices") or []) if p and p[1] is not None]
        vols = [float(v[1]) for v in (data.get("total_volumes") or []) if v and v[1] is not None]
        return {"closes": closes, "volumes": vols}
    except Exception as e:
        logger.warning(f"BTC market chart fetch failed: {e}")
        return {"closes": [], "volumes": []}


def get_btc_vol_vs_30d():
    """Kept for backwards compatibility. Same return shape as before (plus 7-day keys)."""
    return vol_stats(get_btc_chart()["volumes"])


# ── Combined entry point ────────────────────────────────────────────────────
def fetch_market_data():
    prices = get_prices()
    chart = get_btc_chart()
    return {
        "fear_greed": get_fear_greed(),
        "global":     get_global_data(),
        "btc":        prices["btc"],
        "eth":        prices["eth"],
        "btc_vol_30d": vol_stats(chart["volumes"]),
        "btc_closes": chart["closes"],
    }
