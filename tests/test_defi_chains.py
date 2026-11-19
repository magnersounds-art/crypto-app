"""DeFi chain TVL history: real 7d/30d comparisons, no estimates, no double counting, traction tags."""
import sys, time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "logic"):
    sys.path.insert(0, str(p))
import defi_data as dd

NOW = time.time()
DAY = 86400


def series(now_val, v7=None, v30=None, days=45, stale_h=0, skip=()):
    """Daily points ending `stale_h` hours ago. v7/v30 pin the values 7 / 30 days before the last point."""
    last = NOW - stale_h * 3600
    pts = []
    for k in range(days, -1, -1):
        if k in skip:
            continue
        v = now_val if k == 0 else v7 if (k == 7 and v7 is not None) else v30 if (k == 30 and v30 is not None) else now_val * 0.9
        pts.append({"date": last - k * DAY, "tvl": v})
    return pts


def test_history_uses_real_points_and_math_is_exact():
    st = dd.chain_history_stats(series(120.0, v7=100.0, v30=60.0))
    r = dd._row("X", st)
    assert r["tvl_7d"] == 100.0 and r["chg_7d_usd"] == 20.0 and r["chg_7d_pct"] == 20.0
    assert r["tvl_30d"] == 60.0 and r["chg_30d_usd"] == 60.0 and r["chg_30d_pct"] == 100.0


def test_missing_history_is_none_not_estimated():
    st = dd.chain_history_stats(series(120.0, v7=100.0, skip=(29, 30, 31)))   # no point near 30 days ago
    r = dd._row("X", st)
    assert r["tvl_30d"] is None and r["chg_30d_usd"] is None and r["chg_30d_pct"] is None
    assert r["tvl_7d"] == 100.0
    young = dd.chain_history_stats(series(50.0, days=10))                      # chain only 10 days old
    assert dd._row("Y", young)["tvl_30d"] is None


def test_stale_series_is_dropped():
    assert dd.chain_history_stats(series(100.0, stale_h=100)) is None


def _fake_get(path, params=None):
    if path == "/v2/chains":
        return [
            {"name": "Ethereum", "tvl": 70e9}, {"name": "Solana", "tvl": 10e9},
            {"name": "BSC", "tvl": 6e9}, {"name": "Binance", "tvl": 5.9e9},        # same chain listed twice
            {"name": "Hyperliquid L1", "tvl": 2e9},
            {"name": "Tiny", "tvl": 2e6},                                          # below the significance bar
            {"name": "Rocket", "tvl": 300e6},                                      # small and surging
            {"name": "Broken", "tvl": 900e6},                                      # request will fail
            {"name": "DeadChain", "tvl": 800e6},                                   # stale series
        ]
    chain = path.rsplit("/", 1)[1].replace("%20", " ")
    table = {
        "Ethereum": series(70e9, v7=68e9, v30=60e9),
        "Solana": series(10e9, v7=10.5e9, v30=9e9),
        "BSC": series(6e9, v7=5.8e9, v30=5.5e9),
        "Binance": series(5.9e9, v7=5.8e9, v30=5.5e9),
        "Hyperliquid L1": series(2e9, v7=1.9e9, v30=1.2e9),
        "Tiny": series(2e6, v7=1e6, v30=1e6),
        "Rocket": series(300e6, v7=250e6, v30=150e6),
        "DeadChain": series(800e6, stale_h=200),
    }
    if chain == "Broken":
        raise RuntimeError("boom")
    return table[chain]


def test_table_ranking_dedupe_and_signals():
    with mock.patch.object(dd, "_get", _fake_get):
        out = dd.fetch_chain_tvl_table()
    assert out["ok"]
    names = [r["chain"] for r in out["rows"]]
    assert names == ["Ethereum", "Solana", "BSC", "Hyperliquid", "Rocket"]      # ranked by TVL
    assert names.count("BSC") == 1 and "Binance" not in names                  # no double counting
    assert "Tiny" not in names and "DeadChain" not in names and out["failed"] == 1
    sol = next(r for r in out["rows"] if r["chain"] == "Solana")
    assert round(sol["chg_7d_pct"], 2) == -4.76 and sol["chg_7d_usd"] == 10e9 - 10.5e9
    g = out["groups"]
    assert [r["chain"] for r in g["emerging"]] == ["Rocket"]                    # <$1B, +100% 30d, +20% 7d
    assert "Ethereum" in [r["chain"] for r in g["sustained"]]
    assert "Solana" in [r["chain"] for r in g["lose_7d"]]
    assert set(out["missing_core"]) >= {"Base", "Tron", "Bitcoin", "Sui", "TON"}  # reported, never invented


def test_all_three_figures_use_one_series():
    calls = []
    def spy(path, params=None):
        calls.append(path)
        return _fake_get(path, params)
    with mock.patch.object(dd, "_get", spy):
        dd.fetch_chain_tvl_table()
    assert sum(p == "/v2/chains" for p in calls) == 1                           # listing only; TVLs come from series
    assert all(p.startswith("/v2/historicalChainTvl/") for p in calls if p != "/v2/chains")


def test_listing_failure_is_reported():
    with mock.patch.object(dd, "_get", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))):
        out = dd.fetch_chain_tvl_table()
    assert out["ok"] is False and "down" in out["error"]
