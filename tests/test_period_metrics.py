"""Tests for period metrics: alt basket, volume groups, BTC/ETH periods."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "logic"))
import period_metrics as pm

def test_alt_basket_excludes_btc_eth():
    coins = [
        {"id": "bitcoin", "price_change_percentage_24h": 5, "total_volume": 1e9},
        {"id": "ethereum", "price_change_percentage_24h": 5, "total_volume": 1e9},
        {"id": "solana", "price_change_percentage_24h": 1, "total_volume": 1e8},
        {"id": "ripple", "price_change_percentage_24h": 3, "total_volume": 2e8},
    ]
    s = pm.alt_basket_stats(coins)
    assert s["n"] == 2
    assert s["vol_24h"] == 3e8

def test_volume_groups_table_shape():
    periods = {"btc": {"vol_24h": 1e9, "vol_avg_30d": 9e8, "vol_ratio_30d": 1.11, "vol_pct_vs_avg": 11.0},
               "eth": {"vol_24h": 5e8, "vol_avg_30d": 5e8, "vol_ratio_30d": 1.0, "vol_pct_vs_avg": 0.0}}
    alts = {"vol_24h": 3e8, "vol_note": "note"}
    stables = {"vol_24h": 1e8, "vol_avg_30d": 1.1e8, "vol_ratio_30d": 0.91, "vol_pct_vs_avg": -9.0, "note": "stables"}
    t = pm.volume_groups_table(periods, alts, stables)
    assert len(t["rows"]) == 4
    assert t["rows"][0][0] == "BTC"

def test_binance_vol_helper_handles_failure(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(pm.requests, "get", boom)
    v = pm._binance_vol_vs_30d("BTCUSDT")
    assert v["current"] is None


class _Resp:
    def __init__(self, data, status=200):
        self._d, self.status_code, self.text = data, status, ""

    def json(self):
        return self._d

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("HTTP %s" % self.status_code)


def _fake_get(url, *args, **kwargs):
    """Stands in for requests.get: canned CoinPaprika and Binance answers, no network."""
    if "/tickers/" in url:
        mcap = 1.2e12 if "btc-bitcoin" in url else 3e11
        usd = {"percent_change_24h": 2.5, "percent_change_7d": -1.0, "percent_change_30d": 5.0,
               "market_cap": mcap, "price": 100.0, "volume_24h": 3e10}
        return _Resp({"quotes": {"USD": usd}})
    if url.endswith("/global"):
        return _Resp({"market_cap_usd": 2e12, "volume_24h_usd": 1e11,
                      "bitcoin_dominance_percentage": 55.0, "market_cap_change_24h": -0.5})
    if "/api/v3/klines" in url:
        return _Resp([[0, "1", "1", "1", "100", "10", 0, "1000000", 0, 0, 0, 0] for _ in range(35)])
    if "/api/v3/ticker/24hr" in url:
        return _Resp({"quoteVolume": "2000000"})
    return _Resp({}, status=404)


def test_fetch_btc_eth_periods_has_changes_and_mcap(monkeypatch):
    """Mocked CoinPaprika/Binance: no network."""
    monkeypatch.setattr(pm.requests, "get", _fake_get)
    p = pm.fetch_btc_eth_periods()
    assert p["btc"]["chg_24h"] == 2.5
    assert p["btc"]["mcap"] == 1.2e12
    assert p["eth"]["mcap"] == 3e11
    assert p["global"]["total_mcap"] == 2e12
    assert p["global"]["btc_dominance"] == 55.0


def test_home_overview_direction_table_populated():
    import home_overview as ho
    periods = {
        "btc": {"chg_24h": 1.0, "chg_7d": -2.0, "chg_30d": -5.0, "mcap": 1e12},
        "eth": {"chg_24h": 0.5, "chg_7d": -1.0, "chg_30d": -4.0, "mcap": 3e11},
        "alts": {"chg_24h": -1.0, "chg_7d": -3.0, "chg_30d": -8.0},
        "global": {"total_mcap": 2e12, "btc_dominance": 50.0, "eth_dominance": 15.0,
                   "stable_dominance": 10.0, "stable_mcap": 2e11, "mcap_change_24h": -0.5},
    }
    cats = ho.build_categories({}, [], periods=periods)
    direction = cats[0]
    assert direction["table"]["rows"][0][1] != "—"
    cap = [c for c in cats if c["title"] == "Market Capitalisation"][0]
    # sentences should mention mcap change
    assert any("market cap" in s.lower() or "TOTAL3" in s for s in cap["sentences"])
    dom = [c for c in cats if c["title"] == "Market Dominance"][0]
    assert "BTC dominance" in dom["sentences"][0] or "dominance" in dom["sentences"][0].lower()
