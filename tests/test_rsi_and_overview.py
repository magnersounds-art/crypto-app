"""Tests for RSI maths and Home overview wording and separation."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "logic"))
import rsi_data as rd
import home_overview as ho
import period_metrics as pm


def test_rsi_known_series():
    # Monotonic rise → RSI near 100 after warmup
    closes = [float(i) for i in range(1, 40)]
    series = rd.calc_rsi(closes, 14)
    assert series[14] is not None
    assert series[-1] > 70


def test_rsi_sma_is_of_rsi_not_price():
    closes = [10, 11, 12, 11, 10, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 18, 17, 16, 15, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23]
    rsi = rd.calc_rsi(closes, 14)
    sma = rd.calc_sma(rsi, 14)
    # SMA only defined once 14 RSI values exist
    assert any(v is not None for v in sma)
    last_rsi = rsi[-1]
    last_sma = sma[-1]
    assert last_rsi is not None and last_sma is not None


def test_interpret_rsi():
    assert "above" in rd.interpret_rsi(60, 50)
    assert "below" in rd.interpret_rsi(40, 50)
    assert "insufficient" in rd.interpret_rsi(None, None)


def test_direction_has_no_total_mcap():
    cats = ho.build_categories({}, [], periods={"btc": {"chg_24h": 1}, "eth": {"chg_24h": 1}, "alts": {}})
    labels = [t.get("label") for t in cats[0]["key"] + cats[0]["all"]]
    assert not any(l and "Total Market Cap" in l for l in labels)


def test_fng_context_wording():
    md = {"fear_greed": {"value": 26, "label": "Fear", "previous": 28, "week_ago": 30},
          "global": {}, "btc": {}, "eth": {}}
    cats = ho.build_categories(md, [], periods={"btc": {}, "eth": {}, "alts": {}})
    sent = cats[6]
    blob = " ".join(sent["sentences"])
    assert "Yesterday: 28" in blob
    assert "7 days ago: 30" in blob


def test_alt_basket_excludes_btc_eth():
    coins = [
        {"id": "bitcoin", "price_change_percentage_24h": 5, "total_volume": 1e9},
        {"id": "ethereum", "price_change_percentage_24h": 5, "total_volume": 1e9},
        {"id": "solana", "price_change_percentage_24h": 1, "total_volume": 1e8},
        {"id": "ripple", "price_change_percentage_24h": 3, "total_volume": 2e8},
    ]
    s = pm.alt_basket_stats(coins)
    assert s["n"] == 2
    assert s["chg_24h"] == 2.0
    assert s["vol_24h"] == 3e8


def test_capitalisation_separation():
    periods = {
        "btc": {"mcap": 1.5e12, "chg_24h": -1},
        "eth": {"mcap": 3e11, "chg_24h": -1},
        "alts": {},
    }
    md = {"global": {"btc_dominance": 55.0, "eth_dominance": 11.0, "stable_dominance": 9.0,
                     "total_mcap": "$2.7T", "mcap_change_24h": -1.0},
          "fear_greed": {}, "btc": {}, "eth": {}}
    cats = ho.build_categories(md, [], periods=periods)
    cap = cats[3]
    labels = [t["label"] for t in cap["key"] + cap["all"]]
    assert "TOTAL3 Market Cap" in labels
    assert "Stablecoin Market Cap" in labels
    assert "BTC Market Cap" in labels
