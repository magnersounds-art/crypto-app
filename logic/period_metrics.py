"""
period_metrics.py — multi-timeframe returns, market caps, dominance, volumes.

Primary: CoinPaprika (free, no key) for BTC/ETH changes + mcaps + global dominance.
Volume vs 30d: Binance daily klines via api.binance.com (data-api.binance.vision as fallback).
CoinGecko is NOT required (avoids 429s on Home).
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional

import requests

logger = logging.getLogger(__name__)
TIMEOUT = 15
HEADERS = {"User-Agent": "crypto-app-home/1.0"}
PAPRIKA = "https://api.coinpaprika.com/v1"
# api.binance.com first (data-api.binance.vision was timing out); vision is the secondary fallback.
BINANCE_HOSTS = ("https://api.binance.com", "https://data-api.binance.vision")
BINANCE_KLINES = BINANCE_HOSTS[0] + "/api/v3/klines"   # kept for compatibility; requests use _binance_get()
_binance_first = 0   # index of the host that last answered, so a dead host is not retried first every call


def _binance_get(path: str, params: dict):
    """GET a public Binance spot market-data path, trying api.binance.com then data-api.binance.vision.

    Returns the first HTTP-200 ``requests.Response``, or None if no host gave one (network error or
    non-200 on every host). Request parameters, headers and timeout are unchanged from before.
    """
    global _binance_first
    n = len(BINANCE_HOSTS)
    for k in range(n):
        idx = (_binance_first + k) % n
        url = BINANCE_HOSTS[idx] + path
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
        except Exception as e:
            logger.warning("binance %s failed on %s: %s", path, BINANCE_HOSTS[idx], e)
            continue
        if r.status_code == 200:
            _binance_first = idx
            return r
        logger.warning("binance %s HTTP %s on %s", path, r.status_code, BINANCE_HOSTS[idx])
    return None


def _chg_from_binance_klines(symbol: str) -> dict:
    """24h/7d/30d % change from Binance daily closes (fallback when Paprika fails)."""
    try:
        r = _binance_get("/api/v3/klines", {"symbol": symbol, "interval": "1d", "limit": 35})
        if r is None:
            return {"chg_24h": None, "chg_7d": None, "chg_30d": None}
        rows = r.json()
        closes = [float(x[4]) for x in rows]
        if len(closes) < 2:
            return {"chg_24h": None, "chg_7d": None, "chg_30d": None}
        last = closes[-1]
        def pct(prev):
            if prev is None or prev == 0:
                return None
            return round((last / prev - 1.0) * 100, 2)
        return {
            "chg_24h": pct(closes[-2] if len(closes) >= 2 else None),
            "chg_7d": pct(closes[-8] if len(closes) >= 8 else None),
            "chg_30d": pct(closes[-31] if len(closes) >= 31 else closes[0]),
        }
    except Exception as e:
        logger.warning("binance chg %s failed: %s", symbol, e)
        return {"chg_24h": None, "chg_7d": None, "chg_30d": None}


def _price_binance(symbol: str):
    try:
        r = _binance_get("/api/v3/ticker/price", {"symbol": symbol})
        if r is not None:
            return float(r.json()["price"])
    except Exception:
        pass
    return None


STABLE_BINANCE = ("USDCUSDT", "FDUSDUSDT", "TUSDUSDT", "DAIUSDT", "USDPUSDT")


def _get(url, params=None):
    r = requests.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


_VOL_EMPTY = {"current": None, "avg_30d": None, "ratio": None, "pct_vs_avg": None}


def _binance_vol_vs_30d(symbol: str) -> dict:
    """Binance quote-volume (USDT) — current rolling 24h vs the average of the last 30 COMPLETED daily candles.

    Both sides are full 24h windows from the same exchange, so the ratio is like-for-like. (The in-progress
    UTC day is excluded from the average, and is never used as "current": a half-finished day would
    understate volume against a full-day average.) Returns all-None values if either side is unavailable.
    """
    import time as _time
    try:
        r = _binance_get("/api/v3/klines", {"symbol": symbol, "interval": "1d", "limit": 32})
        if r is None:
            return dict(_VOL_EMPTY)
        rows = r.json()
        if not isinstance(rows, list) or len(rows) < 5:
            return dict(_VOL_EMPTY)
        now_ms = _time.time() * 1000
        done = [row for row in rows if float(row[6]) < now_ms]      # row[6] = close time (ms)
        hist = [float(row[7]) for row in done][-30:]                 # row[7] = quote volume
        if len(hist) < 5:
            return dict(_VOL_EMPTY)
        avg = sum(hist) / len(hist)

        t = _binance_get("/api/v3/ticker/24hr", {"symbol": symbol})
        if t is None:
            return {"current": None, "avg_30d": avg, "ratio": None, "pct_vs_avg": None}
        current = float(t.json()["quoteVolume"])                      # rolling 24h
        if not avg or avg <= 0:
            return {"current": current, "avg_30d": None, "ratio": None, "pct_vs_avg": None}
        ratio = current / avg
        return {
            "current": current,
            "avg_30d": avg,
            "ratio": round(ratio, 2),
            "pct_vs_avg": round((ratio - 1.0) * 100, 1),
        }
    except Exception as e:
        logger.warning("binance vol %s failed: %s", symbol, e)
        return dict(_VOL_EMPTY)


def _paprika_ticker(coin_id: str) -> dict:
    """Return chg_24h/7d/30d, mcap, price from CoinPaprika."""
    empty = {"chg_24h": None, "chg_7d": None, "chg_30d": None, "mcap": None, "price": None}
    try:
        d = _get(f"{PAPRIKA}/tickers/{coin_id}")
        q = (d.get("quotes") or {}).get("USD") or {}
        return {
            "chg_24h": q.get("percent_change_24h"),
            "chg_7d": q.get("percent_change_7d"),
            "chg_30d": q.get("percent_change_30d"),
            "mcap": q.get("market_cap"),
            "price": q.get("price"),
            "vol_24h": q.get("volume_24h"),
        }
    except Exception as e:
        logger.warning("paprika ticker %s failed: %s", coin_id, e)
        return empty


def fetch_global_market() -> dict:
    """Total mcap, BTC dominance, 24h mcap change from CoinPaprika global."""
    try:
        d = _get(f"{PAPRIKA}/global")
        return {
            "total_mcap": d.get("market_cap_usd"),
            "total_volume": d.get("volume_24h_usd"),
            "btc_dominance": d.get("bitcoin_dominance_percentage"),
            "mcap_change_24h": d.get("market_cap_change_24h"),
            "source": "coinpaprika",
        }
    except Exception as e:
        logger.warning("paprika global failed: %s", e)
        return {
            "total_mcap": None, "total_volume": None, "btc_dominance": None,
            "mcap_change_24h": None, "source": None,
        }


def fetch_btc_eth_periods() -> dict:
    out = {
        "btc": {"chg_24h": None, "chg_7d": None, "chg_30d": None, "mcap": None,
                "vol_24h": None, "vol_ratio_30d": None, "vol_pct_vs_avg": None, "vol_avg_30d": None},
        "eth": {"chg_24h": None, "chg_7d": None, "chg_30d": None, "mcap": None,
                "vol_24h": None, "vol_ratio_30d": None, "vol_pct_vs_avg": None, "vol_avg_30d": None},
        "global": fetch_global_market(),
    }
    from concurrent.futures import ThreadPoolExecutor
    _pool = ThreadPoolExecutor(max_workers=4)   # modest: CoinPaprika free tier is rate limited
    _stable_ids_all = [
        "usdt-tether", "usdc-usd-coin", "dai-dai", "fdusd-first-digital-usd",
        "usde-ethena-usde", "usds-usds",
    ]
    _f_tick = {pid: _pool.submit(_paprika_ticker, pid) for pid in ["btc-bitcoin", "eth-ethereum"] + _stable_ids_all}
    _f_vol = {sym: _pool.submit(_binance_vol_vs_30d, sym) for sym in ("BTCUSDT", "ETHUSDT")}
    for key, pid in (("btc", "btc-bitcoin"), ("eth", "eth-ethereum")):
        t = _f_tick[pid].result()
        out[key]["chg_24h"] = t.get("chg_24h")
        out[key]["chg_7d"] = t.get("chg_7d")
        out[key]["chg_30d"] = t.get("chg_30d")
        out[key]["mcap"] = t.get("mcap")
        if t.get("vol_24h") is not None:
            out[key]["vol_24h"] = t["vol_24h"]

    # Volume vs 30d: BOTH current and average must share the same source (Binance
    # daily quote volume). Do not mix CoinPaprika global volume with Binance averages.
    # Fall back to Binance for any missing change fields
    for key, sym in (("btc", "BTCUSDT"), ("eth", "ETHUSDT")):
        if out[key]["chg_24h"] is None or out[key]["chg_7d"] is None or out[key]["chg_30d"] is None:
            ch = _chg_from_binance_klines(sym)
            for f in ("chg_24h", "chg_7d", "chg_30d"):
                if out[key][f] is None:
                    out[key][f] = ch.get(f)

    for key, sym in (("btc", "BTCUSDT"), ("eth", "ETHUSDT")):
        v = _f_vol[sym].result()
        out[key]["vol_24h"] = v.get("current")
        out[key]["vol_avg_30d"] = v.get("avg_30d")
        out[key]["vol_ratio_30d"] = v.get("ratio")
        out[key]["vol_pct_vs_avg"] = v.get("pct_vs_avg")
        out[key]["vol_source"] = "binance_daily_quote"

    # ETH dominance from mcaps if global total known
    g = out["global"]
    if g.get("total_mcap") and out["eth"].get("mcap"):
        try:
            out["global"]["eth_dominance"] = round(
                100.0 * float(out["eth"]["mcap"]) / float(g["total_mcap"]), 2
            )
        except (TypeError, ValueError, ZeroDivisionError):
            out["global"]["eth_dominance"] = None
    else:
        out["global"]["eth_dominance"] = None

    # Stablecoin dominance approximation: sum major stable mcaps / total
    # Use paprika tickers for major stables when possible
    stable_ids = [
        "usdt-tether", "usdc-usd-coin", "dai-dai", "fdusd-first-digital-usd",
        "usde-ethena-usde", "usds-usds",
    ]
    stable_sum = 0.0
    stable_n = 0
    for sid in stable_ids:
        try:
            t = _f_tick[sid].result()
            if t.get("mcap"):
                stable_sum += float(t["mcap"])
                stable_n += 1
        except Exception:
            pass
    if stable_n and g.get("total_mcap"):
        out["global"]["stable_dominance"] = round(100.0 * stable_sum / float(g["total_mcap"]), 2)
        out["global"]["stable_mcap"] = stable_sum
        out["global"]["stable_parts_n"] = stable_n
    else:
        out["global"]["stable_dominance"] = None
        out["global"]["stable_mcap"] = None
        out["global"]["stable_parts_n"] = 0

    _pool.shutdown(wait=False)
    return out


def alt_basket_stats(sector_coins: Optional[List[dict]]) -> dict:
    alts = [c for c in (sector_coins or []) if c.get("id") not in ("bitcoin", "ethereum")]

    def avg(field):
        vals = [float(c[field]) for c in alts
                if isinstance(c.get(field), (int, float)) and c[field] == c[field]]
        return round(sum(vals) / len(vals), 2) if vals else None

    # Aggregated from INDIVIDUAL coins (alt_volume): combined mcap, combined 24h volume, and a 30d average
    # built from stored daily per-coin history. No estimates: coins without enough history are left out of the
    # average/comparison and the coverage is reported.
    import alt_volume
    av = alt_volume.stats(sector_coins)
    if av["n_hist"]:
        note = f"Basket mcap {_short_usd(av['mcap'])} · 30d avg over {av['n_hist']}/{av['n_total']} coins"
    else:
        note = (f"Basket mcap {_short_usd(av['mcap'])} · 30d avg building "
                f"(per-coin daily history stored as it loads; 0/{av['n_total']} coins ready)")
    return {
        "chg_24h": avg("price_change_percentage_24h"),
        "chg_7d": avg("price_change_percentage_7d_in_currency"),
        "chg_30d": avg("price_change_percentage_30d_in_currency"),
        "mcap": av["mcap"],
        "vol_24h": av["vol_24h"],
        "vol_ratio_30d": av["vol_ratio_30d"],
        "vol_pct_vs_avg": av["vol_pct_vs_avg"],
        "vol_avg_30d": av["vol_avg_30d"],
        "n": len(alts),
        "n_with_24h": sum(1 for c in alts if isinstance(c.get("price_change_percentage_24h"), (int, float))),
        "n_hist": av["n_hist"],
        "vol_note": note,
    }


def _short_usd(n) -> str:
    if n is None:
        return "—"
    n = float(n)
    if abs(n) >= 1e9:
        return f"${n / 1e9:.1f}B"
    if abs(n) >= 1e6:
        return f"${n / 1e6:.1f}M"
    return f"${n:,.0f}"


def fetch_stablecoin_volume() -> dict:
    """Stablecoin/USDT pair volume on Binance. Current and 30d average are summed over the SAME coins only:
    a coin missing either side is dropped from both, so the ratio never compares different baskets."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(STABLE_BINANCE)) as ex:
        results = list(ex.map(_binance_vol_vs_30d, STABLE_BINANCE))
    matched = [(sym, v) for sym, v in zip(STABLE_BINANCE, results)
               if v.get("current") is not None and v.get("avg_30d") is not None]
    if not matched:
        return {
            "vol_24h": None, "vol_avg_30d": None, "vol_ratio_30d": None,
            "vol_pct_vs_avg": None, "basket": [],
            "note": "Stablecoin volume unavailable — Binance data incomplete.",
        }
    used = [sym.replace("USDT", "") for sym, _ in matched]
    cur = sum(v["current"] for _, v in matched)
    avg_sum = sum(v["avg_30d"] for _, v in matched)
    ratio = round(cur / avg_sum, 2) if avg_sum else None
    pct = round((ratio - 1.0) * 100, 1) if ratio is not None else None
    skipped = [s.replace("USDT", "") for s in STABLE_BINANCE if s.replace("USDT", "") not in used]
    note = f"Stablecoin basket on Binance (vs USDT, quote volume): {', '.join(used)}."
    if skipped:
        note += f" Excluded (incomplete data): {', '.join(skipped)}."
    return {
        "vol_24h": cur, "vol_avg_30d": avg_sum, "vol_ratio_30d": ratio,
        "vol_pct_vs_avg": pct, "basket": used, "note": note,
    }


def volume_groups_table(periods: dict, alts: dict, stables: dict) -> dict:
    def _fmt_usd(n):
        if n is None:
            return "—"
        n = float(n)
        if abs(n) >= 1e9:
            return f"${n / 1e9:.1f}B"
        if abs(n) >= 1e6:
            return f"${n / 1e6:.1f}M"
        return f"${n:,.0f}"

    def row(name, d, note=""):
        vol, avg, ratio, pct = d.get("vol_24h"), d.get("vol_avg_30d"), d.get("vol_ratio_30d"), d.get("vol_pct_vs_avg")
        return [
            name, _fmt_usd(vol), _fmt_usd(avg),
            f"{ratio:.2f}×" if ratio is not None else "—",
            f"{pct:+.1f}%" if pct is not None else "—",
            note,
        ]

    btc, eth = periods.get("btc") or {}, periods.get("eth") or {}
    return {
        "headers": ["Group", "Volume 24h", "30d avg", "vs 30d", "% vs avg", "Notes"],
        "rows": [
            row("BTC", btc),
            row("ETH", eth),
            row("Alts (monitored basket)", alts, alts.get("vol_note") or ""),
            row("Stablecoins", stables, stables.get("note") or ""),
        ],
        "note": "BTC/ETH/Stablecoin 30d averages from Binance daily quote volume. "
                "Price/mcap periods from CoinPaprika. Alt volume: sum of individual coins (CoinGecko), 30d avg from stored daily history.",
    }
