"""Round-2 Home changes: Direction/Breadth cleanup, Market Cap & Dominance history, altcoin volume history,
Daily major S/R. History tests use a temp store — nothing real is touched."""
import sys, json, random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "logic"):
    sys.path.insert(0, str(p))

import home_overview, home_history, alt_volume, support_resistance as sr


def _day(n):
    return (datetime.now(timezone.utc) - timedelta(days=n)).strftime("%Y-%m-%d")


def _cats(**kw):
    md = {"global": {"total_mcap": 3.0e12, "btc_dominance": 60.0, "eth_dominance": 10.0,
                     "stable_dominance": 9.0, "stable_mcap": 270e9, "stable_parts": {"USDT": 7.1, "USDC": 2.8}}}
    periods = {"btc": {"mcap": 1.8e12, "chg_24h": 1.0}, "eth": {"mcap": 3.0e11, "chg_24h": 1.0}}
    coins = [{"id": f"c{i}", "price_change_percentage_24h": 1.0 if i % 2 else -1.0} for i in range(52)]
    return {c["title"]: c for c in home_overview.build_categories(md, coins, periods=periods, **kw)}


# ---------- 1. Market Direction ----------
def test_direction_has_no_arrows_or_alts_explanation():
    c = _cats()["Market Direction"]
    assert c["arrow"] == ""
    assert not any(ch in c["sentences"][0] for ch in "↑↓→")
    assert "TOTAL3 index" not in json.dumps(c) and not c["table"]["note"]


# ---------- 2. Market Breadth ----------
def test_breadth_counts_whole_monitored_basket_and_has_no_rsi_text():
    c = _cats()["Market Breadth"]
    assert "26/52" in c["sentences"][0]               # all 52 coins, not only Binance-listed ones
    assert c["rsi_note"] == ""


# ---------- 3. Market Capitalisation ----------
def test_market_cap_order_and_history_columns():
    hist = {"7d": {"total_mcap": 2.8e12, "btc_mcap": 1.6e12, "eth_mcap": 3.3e11, "stable_mcap": 250e9, "total3_mcap": 0.87e12},
            "30d": {"total_mcap": 3.3e12}}
    t = _cats(history=hist)["Market Capitalisation"]["table"]
    assert [r[0] for r in t["rows"]] == ["Total Market Cap", "BTC Market Cap", "ETH Market Cap",
                                         "Stablecoin Market Cap", "TOTAL3 Market Cap"]
    total = t["rows"][0]
    assert total[2] == "$2.80T" or total[2].startswith("$2.8")       # 7d ago
    assert total[3] == "+7.1%"                                       # 3.0 vs 2.8
    assert total[5] == "-9.1%"                                       # 3.0 vs 3.3
    assert t["rows"][1][4] == "—" and t["rows"][1][5] == "—"          # no 30d BTC history -> dash, not invented


# ---------- 4. Market Dominance ----------
def test_dominance_table_keeps_usdt_usdc_breakdown_and_history():
    hist = {"7d": {"btc_dom": 58.0, "stable_dom": 8.5}, "30d": {}}
    t = _cats(history=hist)["Market Dominance"]["table"]
    rows = {r[0]: r for r in t["rows"]}
    assert rows["Stablecoin Dominance"][4] == "USDT 7.1% + USDC 2.8%"
    assert rows["BTC Dominance"][1] == "60.0%" and rows["BTC Dominance"][2] == "58.0% (+2.0pp)"
    assert rows["BTC Dominance"][3] == "—"


# ---------- history store ----------
def test_history_store_freezes_past_days_and_never_invents(tmp_path):
    with mock.patch.object(home_history, "STORE", tmp_path / "h.json"):
        home_history.record_snapshot({"btc_mcap": 100.0, "total_mcap": 500.0})
        assert home_history.get_day(7) == {}                          # nothing stored for 7d ago
        d = home_history._load()
        d["days"][_day(7)] = {"btc_mcap": 90.0, "total_mcap": 450.0, "eth_mcap": 40.0, "_src": {}}
        home_history._save(d)
        g = home_history.get_day(7)
        assert g["btc_mcap"] == 90.0 and abs(g["btc_dom"] - 20.0) < 1e-9       # dominance derived arithmetically
        assert abs(g["total3_mcap"] - 320.0) < 1e-9
        home_history.record_snapshot({"btc_mcap": 101.0})            # only today's entry changes
        assert home_history.get_day(7)["btc_mcap"] == 90.0

# ---------- altcoin volume ----------
def _coin(i, vol, mcap=1e9):
    return {"id": f"coin{i}", "total_volume": vol, "market_cap": mcap}

def test_alt_stats_use_matched_coins_only_and_report_coverage(tmp_path):
    coins = [_coin(1, 200.0), _coin(2, 100.0), _coin(3, 50.0), {"id": "bitcoin", "total_volume": 9e9, "market_cap": 1e12}]
    with mock.patch.object(alt_volume, "STORE", tmp_path / "a.json"):
        d = {"coins": {"coin1": {_day(k): 100.0 for k in range(1, 31)},      # full history
                       "coin2": {_day(k): 100.0 for k in range(1, 10)},      # too short -> excluded from avg
                       }, "meta": {}}
        alt_volume._save(d)
        st = alt_volume.stats(coins)
    assert st["n_total"] == 3 and st["n_hist"] == 1                        # BTC excluded; only coin1 qualifies
    assert st["vol_24h"] == 350.0 and st["mcap"] == 3e9
    assert st["vol_avg_30d"] == 100.0 and st["vol_ratio_30d"] == 2.0 and st["vol_pct_vs_avg"] == 100.0

def test_alt_stats_blank_when_no_history_not_estimated(tmp_path):
    with mock.patch.object(alt_volume, "STORE", tmp_path / "a.json"):
        st = alt_volume.stats([_coin(1, 10.0), _coin(2, 20.0)])
    assert st["vol_avg_30d"] is None and st["vol_pct_vs_avg"] is None and st["vol_24h"] == 30.0

# ---------- Daily major support / resistance ----------
def _series_with_planted_levels():
    """Range-bound market: a big, clear low at 67,300 and a big, clear high at 81,125, plus lots of small noise."""
    random.seed(7)
    highs, lows, mid = [], [], 74000.0
    for i in range(400):
        mid += random.uniform(-350, 350)
        mid = min(max(mid, 70000), 78000)           # noise stays well inside the range
        highs.append(mid + 250); lows.append(mid - 250)
    lows[150] = 67300.0; highs[150] = 69000.0       # major low (large swing around it)
    for j in range(144, 157):                       # make the surroundings visibly higher
        if j != 150: lows[j] = max(lows[j], 71000.0)
    for j in range(152, 157):                       # a real bounce off the low (swing >= 7%)
        highs[j] = max(highs[j], 75500.0)
    highs[250] = 81125.0; lows[250] = 79500.0       # major high
    for j in range(252, 257):                       # and a real sell-off from the high
        lows[j] = min(lows[j], 72500.0)
    for j in range(244, 257):
        if j != 250: highs[j] = min(highs[j], 78000.0)
    return highs, lows

def test_daily_major_levels_pick_significant_turning_points_not_noise():
    highs, lows = _series_with_planted_levels()
    price = 74500.0
    res = sr.major_levels_from_candles(highs, lows, price)
    assert abs(res["major_support"] - 67300.0) < 1
    assert abs(res["major_resistance"] - 81125.0) < 1

def test_daily_major_support_is_below_and_resistance_above_price():
    highs, lows = _series_with_planted_levels()
    for price in (72000.0, 76000.0):
        r = sr.major_levels_from_candles(highs, lows, price)
        assert r["major_support"] is None or r["major_support"] < price
        assert r["major_resistance"] is None or r["major_resistance"] > price

def test_4h_logic_untouched():
    import inspect
    src = inspect.getsource(sr._levels_for_tf)
    assert "left: int = 2, right: int = 2" in src and "_major_below(price, sup)" in src
