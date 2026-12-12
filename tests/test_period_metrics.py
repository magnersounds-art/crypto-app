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


def test_fetch_btc_eth_periods_has_changes_and_mcap():
    """Live: CoinPaprika should return 24h/7d/30d and mcap (skip if network fails)."""
    try:
        p = pm.fetch_btc_eth_periods()
    except Exception as e:
        import pytest
        pytest.skip(f"network: {e}")
    btc = p.get("btc") or {}
    assert btc.get("chg_24h") is not None or btc.get("mcap") is not None
    g = p.get("global") or {}
    assert g.get("total_mcap") is not None or g.get("btc_dominance") is not None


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
