"""Tests for support/resistance levels and breadth eligibility."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "logic"))
from support_resistance import _swings_hl, _nearest_below, _nearest_above, fetch_btc_support_resistance, fmt_level, levels_from_closes


def test_swings_detect_peak_trough():
    # flat-ish series with clear peak and trough
    closes = [10, 11, 12, 13, 12, 11, 10, 9, 10, 11, 12, 13, 14, 13, 12]
    highs, lows = _swings_hl(closes, closes, left=2, right=2)
    assert any(h[1] == 13 for h in highs) or len(highs) >= 1
    assert len(lows) >= 1


def test_nearest_levels():
    assert _nearest_below(100, [90, 95, 105]) == 95
    assert _nearest_above(100, [90, 95, 105]) == 105
    assert _nearest_below(80, [90, 95]) is None


def _fake_ohlc(interval, limit):
    """Stands in for Binance candles: a price wave around 60000, no network."""
    import math
    closes = [60000 + 4000 * math.sin(i / 5) for i in range(max(limit, 60))]
    return [c * 1.004 for c in closes], [c * 0.996 for c in closes], closes


def test_live_fetch_structure(monkeypatch):
    import support_resistance as _sr
    monkeypatch.setattr(_sr, "_fetch_ohlc", _fake_ohlc)
    import sr_analysis as _sra

    def _no_net(*a, **k):
        raise ConnectionError("offline (mocked)")

    monkeypatch.setattr(_sra.requests, "get", _no_net)
    sr = fetch_btc_support_resistance(days=90)
    assert sr["ok"]
    assert "ok" in sr and "summary" in sr
    if sr["ok"]:
        assert sr["price"] is not None
        # at least one side of the book should resolve on a 90d window
        assert sr["nearest_support"] is not None or sr["nearest_resistance"] is not None
        assert "$" in fmt_level(sr["price"])


def test_breadth_eligible_requires_binance():
    import home_overview as ho
    coins = [
        {"id": "solana", "price_change_percentage_24h": 1.0},
        {"id": "not-a-real-coin", "price_change_percentage_24h": 5.0},
        {"id": "grass", "price_change_percentage_24h": None},
    ]
    el = ho.eligible_breadth_coins(coins, {"solana": "SOLUSDT"})
    assert len(el) == 1 and el[0]["id"] == "solana"


def test_levels_from_closes_unit():
    closes=[100+i for i in range(50)]
    sr=levels_from_closes(closes)
    assert sr["ok"] and sr["price"]==closes[-1]
