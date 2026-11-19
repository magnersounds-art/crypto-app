
"""Prove sentiment_payload reaches the Market Sentiment category."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "logic"))
import home_overview as ho

def test_sentiment_payload_reaches_category():
    md = {
        "fear_greed": {"value": 25, "label": "Extreme Fear", "previous": 28, "week_ago": 30},
        "global": {}, "btc": {}, "eth": {},
    }
    payload = {
        "overall": "BEARISH",
        "summary": "Overall BEARISH · emotion 25 (Extreme Fear).",
        "table": {
            "headers": ["Indicator", "Current Reading", "Direction", "Interpretation"],
            "rows": [
                ["Fear & Greed", "25 (Extreme Fear)", "deteriorating", "Extreme fear"],
                ["Funding rate (BTC)", "+0.01%", "balanced", "Flat funding"],
            ],
            "note": "test note",
        },
        "indicators": [],
        "score": -0.3,
        "coverage": 0.8,
    }
    cats = ho.build_categories(
        md, [], periods={"btc": {}, "eth": {}, "alts": {}}, sentiment_payload=payload,
    )
    sent = [c for c in cats if c["title"] == "Market Sentiment"][0]
    assert "BEARISH" in sent["sentences"][0]
    assert sent["table"] is not None
    assert len(sent["table"]["rows"]) == 2
    assert sent["table"]["rows"][0][0] == "Fear & Greed"


def test_without_payload_falls_back_to_fng():
    md = {
        "fear_greed": {"value": 25, "label": "Extreme Fear", "previous": 28, "week_ago": 30},
        "global": {}, "btc": {}, "eth": {},
    }
    cats = ho.build_categories(md, [], periods={"btc": {}, "eth": {}, "alts": {}})
    sent = [c for c in cats if c["title"] == "Market Sentiment"][0]
    blob = " ".join(sent["sentences"])
    assert "25" in blob or "Fear" in blob
