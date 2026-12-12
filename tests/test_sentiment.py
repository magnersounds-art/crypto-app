"""Tests for sentiment scoring: thresholds, weighting, missing data."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "logic"))
from sentiment_score import classify, aggregate, build_sentiment_payload


def _ind(id_, score, weight=1.0, available=True):
    return {
        "id": id_, "label": id_, "value": score, "display": str(score),
        "direction": "n/a", "interpretation": "", "weight": weight,
        "available": available, "ts": "", "source": "t", "detail": {},
        "score": score if available else None,
    }


def test_classify_thresholds():
    assert classify(0.6, 1.0) == "EXTREME BULLISH"
    assert classify(0.3, 1.0) == "BULLISH"
    assert classify(0.0, 1.0) == "NEUTRAL"
    assert classify(-0.3, 1.0) == "BEARISH"
    assert classify(-0.7, 1.0) == "EXTREME BEARISH"
    assert classify(0.9, 0.1) == "INSUFFICIENT DATA"


def test_missing_not_treated_as_neutral():
    inds = [
        _ind("fear_greed", -0.8, 1.2, available=True),
        _ind("funding", 0.5, 1.0, available=False),  # missing
    ]
    # only fear_greed scores
    agg = aggregate(inds)
    assert agg["n_scored"] == 1
    assert agg["score"] is not None
    assert agg["score"] < 0


def test_weighted_aggregation():
    inds = [
        _ind("fear_greed", 1.0, weight=2.0),
        _ind("dvol", -1.0, weight=1.0),
    ]
    agg = aggregate(inds)
    # (1*2 + -1*1) / 3 = 0.333 → BULLISH
    assert agg["score"] == 0.333
    assert agg["classification"] == "BULLISH"


def test_build_table_includes_unavailable():
    inds = [
        _ind("fear_greed", -0.5),
        {**_ind("mvrv", None, available=False), "display": "—", "interpretation": "Unavailable"},
    ]
    p = build_sentiment_payload(inds)
    assert len(p["table"]["rows"]) == 2
    assert p["table"]["headers"][0] == "Indicator"
