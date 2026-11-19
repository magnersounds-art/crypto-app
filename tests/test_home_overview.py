"""Tests for logic/home_overview.py category rules."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "logic"))
import home_overview as ho

MD = {
    "fear_greed": {"value": 26, "label": "Fear", "previous": 37, "week_ago": 48},
    "global": {
        "btc_dominance": 59.2, "eth_dominance": 10.6, "stable_dominance": 9.5,
        "stable_parts": {"USDT": 6.8, "USDC": 2.7},
        "total_mcap": "$2.62T", "mcap_change_24h": -1.2, "total_volume": "$98B",
    },
    "btc": {"price": 90000, "change_24h": -0.6, "volume_24h": 4e10},
    "eth": {"price": 3000, "change_24h": -0.7, "volume_24h": 2e10},
    "btc_vol_30d": {"ratio": 0.92, "label": "Near average"},
}
COINS = [
    {"id": "solana", "symbol": "sol", "price_change_percentage_24h": 2.0, "market_cap": 1e10},
    {"id": "dogecoin", "symbol": "doge", "price_change_percentage_24h": -3.0, "market_cap": 1e9},
]


def test_seven_categories():
    cats = ho.build_categories(MD, COINS)
    assert len(cats) == 7
    titles = [c["title"] for c in cats]
    assert titles == [
        "Market Direction", "Trading Activity & Volume", "Market Breadth",
        "Market Capitalisation", "Market Dominance", "Support & Resistance",
        "Market Sentiment",
    ]


def test_no_total_mcap_in_direction():
    cats = ho.build_categories(MD, COINS)
    labels = [t["label"] for t in cats[0]["key"] + cats[0]["all"]]
    assert not any("Total Market Cap" in L for L in labels)


def test_total_mcap_only_in_capitalisation():
    cats = ho.build_categories(MD, COINS)
    labels = [t["label"] for t in cats[3]["key"] + cats[3]["all"]]
    assert any("Total Market Cap" in L for L in labels)


def test_sentiment_has_no_trending():
    cats = ho.build_categories(MD, COINS)
    labels = [t["label"] for t in cats[6]["key"] + cats[6]["all"]]
    assert not any("Trend" in L for L in labels)


def test_btc_vs_alts_mixed_neutral():
    # BTC down, alts up on average → mixed
    periods = {"btc": {"chg_24h": -1.0}, "eth": {"chg_24h": -0.5}, "alts": {"chg_24h": 2.5}}
    cats = ho.build_categories(MD, [], periods=periods)
    vs = cats[2]["key"][1]
    assert vs["tone"] == "neutral"
    assert "lines" in vs


def test_overall_summary_not_empty():
    s = ho.overall_market_summary(MD, COINS)
    assert len(s) > 20
    assert "F&G" in s or "majors" in s.lower() or "session" in s.lower()
