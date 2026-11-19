"""Prove RSI/sentiment are not required to build overview categories."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "logic"))
import home_overview as ho

def test_categories_build_without_rsi_or_sentiment():
    periods = {
        "btc": {"chg_24h": 1.0, "chg_7d": -1.0, "chg_30d": -5.0, "mcap": 1e12},
        "eth": {"chg_24h": 0.5, "chg_7d": -1.0, "chg_30d": -4.0, "mcap": 3e11},
        "alts": {"chg_24h": -1.0},
        "global": {"total_mcap": 2e12, "btc_dominance": 50.0, "eth_dominance": 15.0,
                   "stable_dominance": 10.0, "mcap_change_24h": -0.5},
    }
    cats = ho.build_categories({}, [], periods=periods, rsi_rows=None, sentiment_payload=None)
    assert len(cats) == 7
    titles = [c["title"] for c in cats]
    assert "Market Breadth" in titles and "Market Sentiment" in titles

def test_open_state_gate_logic():
    """Document the intended session-state gate (mirrors 0_home behaviour)."""
    open_state = {"Market Breadth": False, "Market Sentiment": False}
    def should_load_rsi():
        return open_state["Market Breadth"] is True
    def should_load_sentiment():
        return open_state["Market Sentiment"] is True
    assert should_load_rsi() is False
    assert should_load_sentiment() is False
    open_state["Market Breadth"] = True
    assert should_load_rsi() is True
    assert should_load_sentiment() is False
