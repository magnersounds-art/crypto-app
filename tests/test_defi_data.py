"""Unit tests for logic/defi_data.py — formatting + parsing with mocked responses."""
import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "logic"))
sys.path.insert(0, str(ROOT))

import defi_data as dd


def test_fmt_usd():
    assert dd.fmt_usd(None) == "—"
    assert dd.fmt_usd(80_719_670_408).startswith("$80.7B")
    assert dd.fmt_usd(1_500_000_000_000).startswith("$1.50T")
    assert dd.fmt_usd(2_500_000).startswith("$2.5M")


def test_fmt_pct():
    assert dd.fmt_pct(None) == "—"
    assert dd.fmt_pct(-5.097) == "-5.1%"
    assert dd.fmt_pct(2.8) == "+2.8%"


def test_series_stats_computes_changes():
    now = datetime.now(timezone.utc).timestamp()
    # 10 points: 8 days of history ending today
    series = []
    base = 100_000_000_000
    for i in range(10):
        # i=0 is oldest (9 days ago), i=9 is latest
        days_ago = 9 - i
        tvl = base * (1.0 - 0.01 * days_ago)  # rising toward present
        series.append({"date": now - days_ago * 86400, "tvl": tvl})
    stats = dd._series_stats(series)
    assert stats is not None
    assert stats["latest"] == pytest.approx(base)
    assert stats["change_1d_pct"] is not None
    assert stats["change_7d_pct"] is not None


def test_series_stats_rejects_stale():
    old = datetime(2020, 1, 1, tzinfo=timezone.utc).timestamp()
    series = [{"date": old - i * 86400, "tvl": 1e9} for i in range(15)]
    assert dd._series_stats(series) is None


def test_fetch_defi_overview_partial_on_failure(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("network down")
    monkeypatch.setattr(dd, "_get", boom)
    out = dd.fetch_defi_overview()
    assert out["ok"] is False
    assert out["tvl"] is None
    assert out["error"]


def test_fetch_defi_overview_happy_path(monkeypatch):
    now = datetime.now(timezone.utc).timestamp()

    def fake_get(path, params=None):
        if path == "/v2/historicalChainTvl":
            return [{"date": now - (9 - i) * 86400, "tvl": 80e9 * (1 + 0.001 * i)} for i in range(10)]
        if path.startswith("/v2/historicalChainTvl/"):
            return [{"date": now - (9 - i) * 86400, "tvl": 40e9 * (1 + 0.001 * i)} for i in range(10)]
        if path == "/overview/dexs":
            return {"total24h": 11e9, "total7d": 60e9, "change_1d": 2.5, "change_7d": -10.0}
        if path.startswith("/overview/dexs/"):
            return {"total24h": 2e9, "change_1d": 1.0}
        raise AssertionError(path)

    monkeypatch.setattr(dd, "_get", fake_get)
    out = dd.fetch_defi_overview()
    assert out["ok"] is True
    assert out["tvl"] is not None
    assert out["dex_24h"] == 11e9
    assert "Ethereum" in out["chains"]
    assert "Solana" in out["chains"]
    assert out["chains"]["Ethereum"]["tvl"] is not None
