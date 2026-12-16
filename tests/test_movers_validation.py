"""test_movers_validation.py - data-quality rules for Market Movers (no network)."""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "logic"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import home_signals as hs  # noqa: E402

NOW = datetime(2026, 12, 15, 22, 0, tzinfo=timezone.utc)
FRESH = "2026-12-15T21:55:00.000Z"
STALE = "2026-12-15T10:00:00.000Z"


def row(cid, chg, price=1.0, hi=None, lo=None, vol=5_000_000, mcap=50_000_000, upd=FRESH):
    return {"id": cid, "name": cid.title(), "symbol": cid[:4], "price_change_percentage_24h": chg,
            "current_price": price,
            "high_24h": hi if hi is not None else price * 1.05,
            "low_24h": lo if lo is not None else price * 0.95,
            "total_volume": vol, "market_cap": mcap, "last_updated": upd}


def reasons_for(c):
    _, excluded = hs.validate_movers([c], now=NOW)
    return excluded[0][1] if excluded else []


def test_brett_style_false_extreme_is_excluded():
    bad = row("brett-bad", 4280.56, price=0.0025089, hi=5.763e-05, lo=5.596e-05, vol=1.27, mcap=2508828)
    g, l = hs.top_movers([bad, row("real", 5.0)], n=5, now=NOW)
    assert [r["name"] for r in g] == ["Real"] and l == []
    assert "price outside 24h range" in reasons_for(bad)


def test_price_outside_own_range_alone_is_enough():
    c = row("rangeonly", 900.0, price=0.0025, hi=5.76e-05, lo=5.6e-05)
    assert reasons_for(c) == ["price outside 24h range"]


def test_stale_price_excluded():
    c = row("old", 40.0, upd=STALE)
    assert reasons_for(c) == ["stale quote"]
    assert hs.top_movers([c], now=NOW) == ([], [])


def test_low_liquidity_excluded():
    c = row("thin", 60.0, vol=500)
    assert reasons_for(c) == ["low volume"]
    assert hs.top_movers([c], now=NOW) == ([], [])


def test_missing_or_zero_market_cap_excluded():
    assert reasons_for(row("nomcap", 25.0, mcap=0.0)) == ["no market cap"]
    assert reasons_for(row("nullcap", 25.0, mcap=None)) == ["no market cap"]


def test_invalid_price_excluded():
    assert "no valid price" in reasons_for(row("zeroprice", 10.0, price=0.0, hi=0.0, lo=0.0))


def test_legitimate_large_gain_kept_and_flagged():
    pump = row("pump", 350.0, price=2.0, hi=2.05, lo=0.44, vol=8_000_000, mcap=60_000_000)
    g, _ = hs.top_movers([pump, row("small", 3.0)], now=NOW)
    assert g[0]["name"] == "Pump" and g[0]["change"] == 350.0 and g[0]["unusual"] is True
    assert "unusual" not in g[1]


def test_legitimate_large_loss_kept_and_flagged():
    crash = row("crash", -60.0, price=0.4, hi=1.02, lo=0.39)
    _, l = hs.top_movers([crash], now=NOW)
    assert l[0]["name"] == "Crash" and l[0]["unusual"] is True


def test_no_name_blacklist_a_valid_brett_is_ranked():
    ok = row("based-brett", 12.0, price=0.0025, hi=0.0026, lo=0.0022, vol=3_100_000, mcap=25_000_000)
    ok["name"], ok["symbol"] = "Brett", "brett"
    g, _ = hs.top_movers([ok], now=NOW)
    assert g[0]["name"] == "Brett" and g[0]["change"] == 12.0


def test_bad_coin_does_not_displace_real_movers():
    bad = row("bad", 9000.0, price=1.0, hi=0.01, lo=0.009, vol=1)
    real = [row(f"r{i}", float(i + 1)) for i in range(6)]
    g, _ = hs.top_movers([bad] + real, n=5, now=NOW)
    assert [r["change"] for r in g] == [6.0, 5.0, 4.0, 3.0, 2.0]


def test_rows_without_quality_fields_are_not_judged():
    plain = {"id": "a", "name": "A", "symbol": "a", "price_change_percentage_24h": 7.0}
    g, _ = hs.top_movers([plain], now=NOW)
    assert g[0]["change"] == 7.0
