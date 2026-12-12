"""
sentiment_sources.py — fetch independent market-sentiment indicators.

Public / free endpoints only. Each fetcher returns a normalised dict:
  {id, label, value, display, direction, interpretation, weight, available, ts, source, detail}

Missing data is available=False — never treated as neutral in the scorer.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

try:
    from fng_cache import describe as _fng_describe, load_last_good as _fng_last_good, save_last_good as _fng_save
except ImportError:      # logic/ imported without the repo root on sys.path
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from fng_cache import describe as _fng_describe, load_last_good as _fng_last_good, save_last_good as _fng_save

logger = logging.getLogger(__name__)
TIMEOUT = 12
H = {"User-Agent": "crypto-app-sentiment/1.0"}
_CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache_sentiment"
_CACHE_DIR.mkdir(exist_ok=True)
_OI_CACHE = _CACHE_DIR / "btc_oi.json"
_TRENDS_CACHE = _CACHE_DIR / "google_trends_btc.json"


def _ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _get(url, params=None):
    r = requests.get(url, params=params, headers=H, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def fetch_fear_greed() -> dict:
    try:
        data = _get("https://api.alternative.me/fng/", {"limit": 8})["data"]
        cur = int(data[0]["value"])
        _fng_save(data)            # remember this LIVE reading (with its real retrieval time) for outages
        label = data[0]["value_classification"]
        prev = int(data[1]["value"]) if len(data) > 1 else None
        week = int(data[7]["value"]) if len(data) > 7 else (int(data[-1]["value"]) if len(data) > 1 else None)
        if prev is not None and cur > prev + 2:
            direction = "improving"
        elif prev is not None and cur < prev - 2:
            direction = "deteriorating"
        else:
            direction = "stable"
        if cur <= 24:
            interp = "Extreme fear — capitulation-style emotion"
        elif cur <= 44:
            interp = "Fear — defensive market emotion"
        elif cur <= 55:
            interp = "Neutral emotion"
        elif cur <= 75:
            interp = "Greed — risk appetite elevated"
        else:
            interp = "Extreme greed — euphoric emotion"
        display = f"{cur} ({label})"
        if prev is not None:
            display += f" · yday {prev}"
        if week is not None:
            display += f" · 7d ago {week}"
        # score component -1..+1
        score = (cur - 50) / 50.0
        return dict(id="fear_greed", label="Fear & Greed", value=cur, display=display,
                    direction=direction, interpretation=interp, weight=1.2,
                    available=True, ts=_ts(), source="alternative.me",
                    detail={"previous": prev, "week_ago": week, "stale": False},
                    score=max(-1, min(1, score)))
    except Exception as e:
        logger.warning("F&G failed: %s", e)
        out = _unavail("fear_greed", "Fear & Greed", 1.2, str(e))
        # A cached reading is NEVER scored and never shown as live: the indicator stays
        # available=False / value=None (so the scorer treats it as missing, not neutral). The stale
        # reading and its original retrieval time are surfaced only in the explanatory text/detail.
        last = _fng_last_good()
        if last:
            out["interpretation"] = f"Unavailable: live feed failed ({e}); {_fng_describe(last)}. Not scored."
            out["detail"] = {"stale": True, "last_known": last}
        return out


def _unavail(id_, label, weight, err=""):
    return dict(id=id_, label=label, value=None, display="—", direction="n/a",
                interpretation=f"Unavailable{(': ' + err) if err else ''}",
                weight=weight, available=False, ts=_ts(), source=None, detail={}, score=None)


def fetch_funding_multi() -> dict:
    """Aggregate BTC funding from OKX, Bitget, Bybit, Binance (whichever respond)."""
    rates = {}
    errors = []

    # OKX
    try:
        d = _get("https://www.okx.com/api/v5/public/funding-rate", {"instId": "BTC-USDT-SWAP"})
        if d.get("code") == "0" and d.get("data"):
            rates["OKX"] = float(d["data"][0]["fundingRate"])
    except Exception as e:
        errors.append(f"OKX:{e}")

    # Bitget
    try:
        d = _get("https://api.bitget.com/api/v2/mix/market/current-fund-rate",
                 {"symbol": "BTCUSDT", "productType": "USDT-FUTURES"})
        if str(d.get("code")) in ("00000", "0") and d.get("data"):
            row = d["data"][0] if isinstance(d["data"], list) else d["data"]
            rates["Bitget"] = float(row["fundingRate"])
    except Exception as e:
        errors.append(f"Bitget:{e}")

    # Bybit
    try:
        d = _get("https://api.bybit.com/v5/market/tickers", {"category": "linear", "symbol": "BTCUSDT"})
        if d.get("retCode") == 0 and d.get("result", {}).get("list"):
            rates["Bybit"] = float(d["result"]["list"][0]["fundingRate"])
    except Exception as e:
        errors.append(f"Bybit:{e}")

    # Binance (often geo-blocked)
    try:
        d = _get("https://fapi.binance.com/fapi/v1/premiumIndex", {"symbol": "BTCUSDT"})
        if "lastFundingRate" in d:
            rates["Binance"] = float(d["lastFundingRate"])
    except Exception as e:
        errors.append(f"Binance:{e}")

    # Prefer existing exchange_intel if importable
    try:
        import exchange_intel  # type: ignore
        extra = getattr(exchange_intel, "btc_funding_rates", None)
        if callable(extra):
            for k, v in (extra() or {}).items():
                if k not in rates and v is not None:
                    rates[k] = float(v)
    except Exception:
        pass

    if not rates:
        return _unavail("funding", "Funding rate (agg.)", 1.0, "; ".join(errors[:2]) or "no exchange responded")

    avg = sum(rates.values()) / len(rates)
    # 8h funding: ~0.01% = 0.0001 is mild; 0.1% = 0.001 is high
    pct = avg * 100
    if avg > 0.0003:
        direction, interp = "rising leverage longs", "Positive funding — longs pay shorts; crowded long risk if extreme"
        score = min(1.0, avg / 0.001)
    elif avg < -0.0003:
        direction, interp = "rising leverage shorts", "Negative funding — shorts pay longs; crowded short bias"
        score = max(-1.0, avg / 0.001)
    else:
        direction, interp = "balanced", "Funding near flat — leverage not strongly one-sided"
        score = avg / 0.001

    detail = {k: round(v * 100, 4) for k, v in rates.items()}  # percent
    hist_note = ""
    try:
        hd = _get("https://www.okx.com/api/v5/public/funding-rate-history",
                  {"instId": "BTC-USDT-SWAP", "limit": "6"})
        if hd.get("code") == "0" and hd.get("data"):
            hist = [float(x["fundingRate"]) for x in hd["data"]]
            detail["okx_history_pct"] = [round(x * 100, 4) for x in hist]
            if hist:
                hist_note = f" · OKX last {len(hist)} settlings avg {sum(hist)/len(hist)*100:+.4f}%"
    except Exception:
        pass
    display = f"{pct:+.4f}% avg · {', '.join(f'{k} {rates[k]*100:+.4f}%' for k in rates)}{hist_note}"
    return dict(id="funding", label="Funding rate (BTC)", value=avg, display=display,
                direction=direction, interpretation=interp, weight=1.0,
                available=True, ts=_ts(), source="+".join(rates.keys()), detail=detail,
                score=max(-1, min(1, score)))


def fetch_open_interest() -> dict:
    """BTC perpetual OI from OKX (USD). 24h change from local prior snapshot."""
    import json
    oi_usd = None
    src = None
    try:
        d = _get("https://www.okx.com/api/v5/public/open-interest",
                 {"instType": "SWAP", "instId": "BTC-USDT-SWAP"})
        if d.get("code") == "0" and d.get("data"):
            oi_usd = float(d["data"][0].get("oiUsd") or 0)
            src = "OKX BTC-USDT-SWAP"
    except Exception as e:
        logger.debug("OKX OI: %s", e)
    if oi_usd is None:
        return _unavail("open_interest", "Open interest (BTC)", 0.8, "no OI feed")

    chg_24h = None
    direction = "n/a"
    try:
        prev = json.loads(_OI_CACHE.read_text()) if _OI_CACHE.exists() else None
        now_ts = time.time()
        if prev and prev.get("oi_usd") and (now_ts - float(prev.get("ts", 0))) >= 3600:
            age_h = (now_ts - float(prev["ts"])) / 3600.0
            if age_h >= 12:
                chg_24h = (oi_usd - float(prev["oi_usd"])) / float(prev["oi_usd"]) * 100.0
                direction = "rising" if chg_24h > 1 else ("falling" if chg_24h < -1 else "stable")
        if not prev or (now_ts - float(prev.get("ts", 0))) >= 3600:
            _OI_CACHE.write_text(json.dumps({"oi_usd": oi_usd, "ts": now_ts}))
    except Exception as e:
        logger.debug("OI cache: %s", e)

    display = f"${oi_usd/1e9:.2f}B"
    if chg_24h is not None:
        display += f" · {chg_24h:+.1f}% vs prior snapshot"
    interp = "OKX BTC perpetual open interest (USD notional)."
    if chg_24h is None:
        interp += " 24h change appears after a prior Home snapshot is stored."
    else:
        interp += " Rising OI with price up often confirms trend; rising OI with price down can signal short build-up."

    return dict(id="open_interest", label="Open interest (BTC)", value=oi_usd, display=display,
                direction=direction, interpretation=interp, weight=0.6,
                available=True, ts=_ts(), source=src, detail={"chg_pct": chg_24h}, score=None)


def fetch_long_short_ratio() -> dict:
    """BTC long/short account ratio. Prefer OKX rubik public API; Binance futures as fallback."""
    # OKX: long-short account ratio (accounts), period 1H
    try:
        d = _get(
            "https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio",
            {"ccy": "BTC", "period": "1H"},
        )
        if d.get("code") == "0" and d.get("data"):
            rows = d["data"]
            # rows: [ts, ratio] ratio = longs/shorts accounts
            cur = float(rows[0][1])
            prev = float(rows[1][1]) if len(rows) > 1 else None
            direction = "n/a"
            if prev is not None:
                if cur > prev * 1.02:
                    direction = "rising"
                elif cur < prev * 0.98:
                    direction = "falling"
                else:
                    direction = "stable"
            if cur >= 1.2:
                interp = "Account positioning skewed long (crowded long risk if price falters)"
            elif cur <= 0.85:
                interp = "Account positioning skewed short"
            else:
                interp = "Account long/short ratio near balanced"
            display = f"{cur:.2f} longs/shorts (accounts)"
            if prev is not None:
                display += f" · prior {prev:.2f}"
            score = max(-1.0, min(1.0, (cur - 1.0) * 0.8))
            return dict(
                id="long_short", label="Long/short ratio (BTC)", value=cur, display=display,
                direction=direction, interpretation=interp, weight=0.8, available=True,
                ts=_ts(), source="OKX rubik (account ratio)", detail={"prev": prev}, score=score,
            )
    except Exception as e:
        logger.debug("OKX long/short: %s", e)

    # Binance fallback (often geo-blocked)
    try:
        d = _get(
            "https://fapi.binance.com/futures/data/globalLongShortAccountRatio",
            {"symbol": "BTCUSDT", "period": "1h", "limit": 2},
        )
        if isinstance(d, list) and d:
            cur = float(d[0]["longShortRatio"])
            prev = float(d[1]["longShortRatio"]) if len(d) > 1 else None
            direction = "n/a"
            if prev is not None:
                direction = "rising" if cur > prev * 1.02 else ("falling" if cur < prev * 0.98 else "stable")
            display = f"{cur:.2f} (Binance accounts)"
            if cur >= 1.2:
                interp_b = "Account positioning skewed long (Binance global account ratio)"
            elif cur <= 0.85:
                interp_b = "Account positioning skewed short (Binance global account ratio)"
            else:
                interp_b = "Binance global account long/short ratio near balanced"
            return dict(
                id="long_short", label="Long/short ratio (BTC)", value=cur, display=display,
                direction=direction, interpretation=interp_b,
                weight=0.8, available=True, ts=_ts(), source="Binance futures data", detail={},
                score=max(-1.0, min(1.0, (cur - 1.0) * 0.8)),
            )
    except Exception as e:
        logger.debug("Binance long/short: %s", e)

    return _unavail("long_short", "Long/short ratio (BTC)", 0.8, "long/short feeds unavailable")



def fetch_deribit_options() -> List[dict]:
    """DVOL + put/call OI and volume ratios from Deribit public API."""
    out = []
    # DVOL
    try:
        end = int(time.time() * 1000)
        start = end - 86400000 * 10
        res = _get("https://www.deribit.com/api/v2/public/get_volatility_index_data",
                   {"currency": "BTC", "resolution": 86400,
                    "end_timestamp": end, "start_timestamp": start})["result"]
        series = res.get("data") or []
        # each point [ts, open, high, low, close]
        closes = [float(p[4]) for p in series if len(p) >= 5]
        if len(closes) >= 2:
            cur, prev = closes[-1], closes[-2]
            direction = "rising" if cur > prev + 0.5 else ("falling" if cur < prev - 0.5 else "stable")
            if cur >= 60:
                interp, score = "Elevated DVOL — high uncertainty / risk premium", -0.5
            elif cur >= 45:
                interp, score = "Moderate-high DVOL — uncertainty present", -0.2
            elif cur <= 30:
                interp, score = "Low DVOL — complacency / calm options market", 0.3
            else:
                interp, score = "Mid-range DVOL", 0.0
            out.append(dict(
                id="dvol", label="DVOL (BTC)", value=cur,
                display=f"{cur:.1f}" + (f" · prev {prev:.1f}" if prev else ""),
                direction=direction, interpretation=interp, weight=1.0,
                available=True, ts=_ts(), source="Deribit", detail={"previous": prev},
                score=score,
            ))
        else:
            out.append(_unavail("dvol", "DVOL (BTC)", 1.0, "short series"))
    except Exception as e:
        out.append(_unavail("dvol", "DVOL (BTC)", 1.0, str(e)))

    # Put/call from option book summary
    try:
        books = _get("https://www.deribit.com/api/v2/public/get_book_summary_by_currency",
                     {"currency": "BTC", "kind": "option"})["result"]
        oi_p = oi_c = vol_p = vol_c = 0.0
        for b in books or []:
            name = b.get("instrument_name") or ""
            oi = float(b.get("open_interest") or 0)
            vol = float(b.get("volume") or 0)
            # Deribit names: BTC-…-C / BTC-…-P
            if name.endswith("-P"):
                oi_p += oi
                vol_p += vol
            elif name.endswith("-C"):
                oi_c += oi
                vol_c += vol
        if oi_c > 0:
            pc_oi = oi_p / oi_c
            if pc_oi >= 1.1:
                interp, score = "Put OI > call OI — demand for downside protection", -0.4
            elif pc_oi <= 0.7:
                interp, score = "Call OI dominates — upside positioning heavier", 0.3
            else:
                interp, score = "Put/call OI balanced", 0.0
            out.append(dict(
                id="pc_oi", label="Put/call OI ratio", value=pc_oi,
                display=f"{pc_oi:.2f}", direction="n/a", interpretation=interp,
                weight=0.9, available=True, ts=_ts(), source="Deribit options",
                detail={"put_oi": oi_p, "call_oi": oi_c}, score=score,
            ))
        else:
            out.append(_unavail("pc_oi", "Put/call OI ratio", 0.9, "no call OI"))
        if vol_c > 0:
            pc_vol = vol_p / vol_c
            if pc_vol >= 1.1:
                interp, score = "Put volume elevated vs calls — hedging / bearish flow", -0.3
            elif pc_vol <= 0.7:
                interp, score = "Call volume leads — bullish options flow", 0.25
            else:
                interp, score = "Put/call volume balanced", 0.0
            out.append(dict(
                id="pc_vol", label="Put/call volume ratio", value=pc_vol,
                display=f"{pc_vol:.2f}", direction="n/a", interpretation=interp,
                weight=0.7, available=True, ts=_ts(), source="Deribit options",
                detail={"put_vol": vol_p, "call_vol": vol_c}, score=score,
            ))
        else:
            out.append(_unavail("pc_vol", "Put/call volume ratio", 0.7, "no call volume"))
    except Exception as e:
        out.append(_unavail("pc_oi", "Put/call OI ratio", 0.9, str(e)))
        out.append(_unavail("pc_vol", "Put/call volume ratio", 0.7, str(e)))
    return out


def fetch_ssr(btc_mcap=None, stable_mcap=None) -> dict:
    """Stablecoin supply ratio = BTC market cap / stablecoin market cap. Free: both numbers already come from
    CoinPaprika for the Home dominance figures. Display-only (no invented score thresholds)."""
    try:
        b, st_ = float(btc_mcap), float(stable_mcap)
        if b > 0 and st_ > 0:
            ratio = b / st_
            return dict(
                id="ssr", label="Stablecoin supply ratio", value=ratio, display=f"{ratio:.1f}",
                direction="n/a",
                interpretation="BTC market cap ÷ major-stablecoin market cap. Lower = more stablecoin buying power "
                               "relative to BTC. Context only — not scored.",
                weight=0.6, available=True, ts=_ts(), source="CoinPaprika", detail={}, score=None,
            )
    except (TypeError, ValueError):
        pass
    return _unavail("ssr", "Stablecoin supply ratio", 0.6, "market cap data unavailable")


def fetch_google_trends() -> dict:
    """BTC Google Trends via Home file cache (12h). Independent of Coin Scanner."""
    import json
    now = time.time()
    try:
        if _TRENDS_CACHE.exists():
            cached = json.loads(_TRENDS_CACHE.read_text())
            if now - float(cached.get("ts", 0)) < 12 * 3600 and cached.get("value") is not None:
                return dict(
                    id="google_trends", label="Google Trends (BTC)", value=cached.get("value"),
                    display=str(cached.get("display") or cached.get("value")),
                    direction=cached.get("direction") or "n/a",
                    interpretation=cached.get("interpretation") or "Cached retail search interest",
                    weight=0.5, available=True, ts=cached.get("ts_label") or _ts(),
                    source="google_trends_cache", detail=cached.get("detail") or {}, score=None,
                )
    except Exception:
        pass
    try:
        from pytrends.request import TrendReq
        pt = TrendReq(hl="en-US", tz=0)
        pt.build_payload(["Bitcoin"], timeframe="today 3-m")
        df = pt.interest_over_time()
        if df is not None and not df.empty and "Bitcoin" in df.columns:
            series = [int(x) for x in df["Bitcoin"].tolist() if x == x]
            cur = series[-1]
            prev = series[-8] if len(series) > 8 else series[0]
            direction = "rising" if cur > prev + 5 else ("falling" if cur < prev - 5 else "stable")
            interp = "Retail Google search interest for Bitcoin (~3 month series)."
            display = f"{cur} (vs ~1w ago {prev})"
            payload = {"ts": now, "ts_label": _ts(), "value": cur, "display": display,
                       "direction": direction, "interpretation": interp,
                       "detail": {"prev_weekish": prev, "n": len(series)}}
            try:
                _TRENDS_CACHE.write_text(json.dumps(payload))
            except Exception:
                pass
            return dict(id="google_trends", label="Google Trends (BTC)", value=cur, display=display,
                        direction=direction, interpretation=interp, weight=0.5, available=True,
                        ts=_ts(), source="pytrends", detail=payload["detail"], score=None)
    except Exception as e:
        logger.debug("pytrends failed: %s", e)
    # Live fetch failed (rate limit, library missing, offline): fall back to the last stored reading, labelled
    # with its age, rather than dropping the indicator. Shown as available but display-only (never scored).
    try:
        if _TRENDS_CACHE.exists():
            cached = json.loads(_TRENDS_CACHE.read_text())
            if cached.get("value") is not None:
                age_h = max(0, int((now - float(cached.get("ts", 0))) / 3600))
                return dict(
                    id="google_trends", label="Google Trends (BTC)", value=cached.get("value"),
                    display=f"{cached.get('display') or cached.get('value')} · stored {age_h}h ago",
                    direction=cached.get("direction") or "n/a",
                    interpretation=(cached.get("interpretation") or "Retail search interest")
                                   + f" (last stored reading, {age_h}h old — live refresh failed).",
                    weight=0.5, available=True, ts=cached.get("ts_label") or _ts(),
                    source="google_trends_cache (stale)", detail=cached.get("detail") or {}, score=None,
                )
    except Exception:
        pass
    return _unavail("google_trends", "Google Trends (BTC)", 0.5,
                    "Install pytrends for Home-side Trends, or wait for cache")


def collect_all_indicators(btc_mcap=None, stable_mcap=None) -> List[dict]:
    """Only indicators with a free public source. (MVRV, exchange netflows, social volume/sentiment were
    removed: they need paid API keys.)"""
    rows = []
    rows.append(fetch_fear_greed())
    rows.append(fetch_funding_multi())
    rows.append(fetch_open_interest())
    rows.append(fetch_long_short_ratio())
    rows.extend(fetch_deribit_options())
    rows.append(fetch_ssr(btc_mcap, stable_mcap))
    rows.append(fetch_google_trends())
    return rows
