"""Tests for the Home accuracy fixes: S/R candle validation, volume consistency, matched stablecoin
data, sentiment scoring (missing feeds are never neutral), Google Trends stale fallback."""
import sys, time, json
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "logic"):
    sys.path.insert(0, str(p))

import support_resistance as sr
import period_metrics as pm
import sentiment_score as ss
import sentiment_sources as src


class _Resp:
    def __init__(self, payload, status=200):
        self._p, self.status_code = payload, status
    def json(self): return self._p
    def raise_for_status(self):
        if self.status_code >= 400: raise RuntimeError(self.status_code)


def _candles(n, base=100.0):
    # open, high, low, close ... valid OHLC saw-tooth
    return [[0, 0, base + 6 + (i % 5), base - 2 - (i % 3), base + (i % 4)] for i in range(n)]


# ---------------- Support & Resistance ----------------
def test_sr_rejects_non_genuine_candles():
    bad = _candles(40); bad[10][3] = bad[10][2] + 5      # low above high
    assert sr._valid_candles(bad) is None
    assert sr._valid_candles(_candles(10)) is None        # too few candles
    assert sr._valid_candles(_candles(40)) is not None

def test_sr_falls_back_to_second_host():
    seen = []
    def fake_get(url, **kw):
        seen.append(url)
        return _Resp(None, 451) if url == sr.BINANCE_KLINES else _Resp(_candles(60))   # primary (api.binance.com) fails
    with mock.patch.object(sr.requests, "get", fake_get):
        assert sr._fetch_ohlc("1d", 60) is not None
    assert seen[0] == sr.BINANCE_KLINES and seen[1] == sr.BINANCE_KLINES_FALLBACK

def test_sr_unavailable_is_reported_not_invented():
    with mock.patch.object(sr.requests, "get", lambda *a, **k: _Resp(None, 500)):
        out = sr.fetch_btc_support_resistance()
    assert out["ok"] is False and out["nearest_support"] is None

def test_sr_timeframe_labels_never_mislabel_daily_as_4h():
    import home_overview
    d1 = {"nearest_support": 90.0, "nearest_resistance": 110.0, "major_support": 80.0, "major_resistance": 120.0}
    srd = {"ok": True, "price": 100.0, "daily": d1, "h4": None, "summary": "x", "method": "m"}
    cats = home_overview.build_categories({}, [], sr_data=srd)
    rows = next(c for c in cats if c["title"] == "Support & Resistance")["table"]["rows"]
    assert rows[0][2] == "1d (4h unavailable)"


# ---------------- Volume ----------------
def _vol_get(day_vols, ticker_vol, now_ms):
    rows = []
    for i, v in enumerate(day_vols):
        close_t = now_ms - (len(day_vols) - 1 - i) * 86_400_000 + (3_600_000 if i == len(day_vols) - 1 else -3_600_000)
        rows.append([0, 0, 0, 0, 0, 0, close_t, str(v)])
    def fake(url, **kw):
        if "ticker/24hr" in url:
            return _Resp({"quoteVolume": str(ticker_vol)}) if ticker_vol is not None else _Resp(None, 500)
        return _Resp(rows)
    return fake

def test_volume_uses_completed_days_and_rolling_24h():
    now_ms = time.time() * 1000
    vols = [100.0] * 31 + [5.0]            # 31 completed days of 100, plus an in-progress day of 5
    with mock.patch.object(pm.requests, "get", _vol_get(vols, 150.0, now_ms)):
        v = pm._binance_vol_vs_30d("BTCUSDT")
    assert v["avg_30d"] == 100.0           # in-progress day excluded, exactly 30 completed days
    assert v["current"] == 150.0           # rolling 24h, not the partial candle
    assert v["ratio"] == 1.5 and v["pct_vs_avg"] == 50.0

def test_volume_unavailable_when_ticker_missing():
    now_ms = time.time() * 1000
    with mock.patch.object(pm.requests, "get", _vol_get([100.0] * 32, None, now_ms)):
        v = pm._binance_vol_vs_30d("BTCUSDT")
    assert v["current"] is None and v["ratio"] is None

def test_stablecoins_use_matched_coins_only():
    fake = {
        "USDCUSDT":  {"current": 300.0, "avg_30d": 200.0},
        "FDUSDUSDT": {"current": 100.0, "avg_30d": None},     # missing average -> must be dropped from BOTH sums
        "TUSDUSDT":  {"current": None,  "avg_30d": 50.0},     # missing current -> dropped from BOTH
        "DAIUSDT":   {"current": 100.0, "avg_30d": 100.0},
        "USDPUSDT":  {"current": None,  "avg_30d": None},
    }
    with mock.patch.object(pm, "_binance_vol_vs_30d", lambda s: dict(fake[s], ratio=None, pct_vs_avg=None)):
        out = pm.fetch_stablecoin_volume()
    assert out["vol_24h"] == 400.0 and out["vol_avg_30d"] == 300.0
    assert out["vol_ratio_30d"] == round(400 / 300, 2)
    assert out["basket"] == ["USDC", "DAI"]
    assert "Excluded" in out["note"]


# ---------------- Sentiment ----------------
def _ind(id_, score, w, available=True):
    return dict(id=id_, label=id_, value=1, display="x", direction="stable", interpretation="", weight=w,
                available=available, ts="t", source="s", detail={}, score=score)

def test_missing_feeds_are_not_neutral():
    inds = [_ind("fear_greed", -0.6, 1.2), _ind("funding", None, 1.0, available=False),
            _ind("dvol", None, 1.0, available=False)]
    agg = ss.aggregate(inds)
    assert agg["n_scored"] == 1
    assert agg["score"] == -0.6                 # NOT diluted toward 0 by the missing feeds
    assert agg["coverage"] < 0.6

def test_insufficient_data_when_coverage_low():
    inds = [_ind("fear_greed", 0.5, 0.1)] + [_ind(i, None, 1.0, available=False) for i in ("funding", "long_short", "dvol", "pc_oi", "pc_vol")]
    assert ss.aggregate(inds)["classification"] == "INSUFFICIENT DATA"

def test_coverage_never_exceeds_100_percent():
    inds = [_ind(i, 0.1, 1.0) for i in ("fear_greed", "funding", "long_short", "dvol", "pc_oi", "pc_vol", "google_trends")]
    assert ss.aggregate(inds)["coverage"] <= 1.0

def test_binance_long_short_fallback_is_scored():
    def fake_get(url, params=None):
        if "okx" in url: raise RuntimeError("down")
        return [{"longShortRatio": "1.5"}, {"longShortRatio": "1.4"}]
    with mock.patch.object(src, "_get", fake_get):
        r = src.fetch_long_short_ratio()
    assert r["available"] and r["score"] is not None and r["score"] > 0

def test_google_trends_uses_stored_reading_when_live_fetch_fails(tmp_path):
    cache = tmp_path / "gt.json"
    cache.write_text(json.dumps({"ts": time.time() - 30 * 3600, "value": 55, "display": "55 (vs ~1w ago 50)",
                                 "direction": "rising", "interpretation": "Retail interest", "detail": {}}))
    with mock.patch.object(src, "_TRENDS_CACHE", cache), \
         mock.patch.dict(sys.modules, {"pytrends": None, "pytrends.request": None}):
        r = src.fetch_google_trends()
    assert r["available"] is True and r["value"] == 55 and "stored" in r["display"] and r["score"] is None


def test_only_free_indicators_and_ssr():
    with mock.patch.object(src, "fetch_fear_greed", lambda: _ind("fear_greed", 0.1, 1.2)), \
         mock.patch.object(src, "fetch_funding_multi", lambda: _ind("funding", 0.0, 1.0)), \
         mock.patch.object(src, "fetch_open_interest", lambda: _ind("open_interest", None, 0.8)), \
         mock.patch.object(src, "fetch_long_short_ratio", lambda: _ind("long_short", 0.0, 0.8)), \
         mock.patch.object(src, "fetch_deribit_options", lambda: []), \
         mock.patch.object(src, "fetch_google_trends", lambda: _ind("google_trends", None, 0.5)):
        ids = [i["id"] for i in src.collect_all_indicators(2_000_000.0, 300_000.0)]
    assert "ssr" in ids
    assert not ({"mvrv", "exchange_netflow", "social_volume", "social_sentiment"} & set(ids))

def test_ssr_is_ratio_display_only_and_honest_when_missing():
    r = src.fetch_ssr(2_000_000.0, 250_000.0)
    assert r["available"] and abs(r["value"] - 8.0) < 1e-9 and r["score"] is None
    assert src.fetch_ssr(None, 250_000.0)["available"] is False
