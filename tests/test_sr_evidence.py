"""
Tests for sr_evidence (pure helpers) and the evidence-based build_transparent_analysis.
All offline: network functions are mocked.

Run:  python -m unittest test_sr_evidence -v      (also works under pytest)
"""
from __future__ import annotations

import math
import sys
import unittest
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, ".")

import sr_analysis
from sr_evidence import (
    cluster_swings, daily_zones_with_members, match_existing, zone_reactions,
    reaction_volume_confirmation, volume_at_band, classify_level_source,
    previous_calendar_periods, fibonacci_from_candles, unselected_candidates,
    choose_level_profile,
)

DAY_MS = 86_400_000
H4_MS = 4 * 3_600_000


def _ms(y, m, d):
    return int(datetime(y, m, d, tzinfo=timezone.utc).timestamp() * 1000)


def _synthetic(n, step_ms, start_ms, base=60_000.0, amp=0.15, period=60):
    """Deterministic zig-zag candles that contain large, genuine swings."""
    rows = []
    prev = base
    for i in range(n):
        c = base * (1 + amp * math.sin(2 * math.pi * i / period)) + 40 * math.sin(i * 1.7)
        o = prev
        # distinct wicks (open == previous close would otherwise create tied highs/lows, which the
        # existing swing rule correctly rejects)
        h = max(o, c) * (1.004 + 0.0007 * abs(math.sin(i * 2.3)))
        l = min(o, c) * (0.996 - 0.0007 * abs(math.cos(i * 3.1)))
        rows.append([start_ms + i * step_ms, o, h, l, c, 1000 + 300 * (1 + math.sin(i / 3.0))])
        prev = c
    return rows


# ── Clustering ───────────────────────────────────────────────────────────────────────────────────
class TestClusterSwings(unittest.TestCase):
    def test_groups_within_tolerance_and_reports_bounds(self):
        pts = [(1, 100.0), (5, 100.5), (9, 100.9), (12, 120.0)]
        cl = cluster_swings(pts, 0.01)
        self.assertEqual(len(cl), 2)
        c = cl[0]
        self.assertEqual((c["min"], c["max"]), (100.0, 100.9))
        self.assertAlmostEqual(c["midpoint"], 100.45)
        self.assertAlmostEqual(c["width_usd"], 0.9)
        self.assertEqual(c["n_swings"], 3)
        self.assertEqual(c["tolerance_pct"], 0.01)

    def test_tolerance_is_anchored_to_lowest_member(self):
        # 100 -> 101 is inside 1%; 102 is not (102 > 100*1.01) even though it is within 1% of 101.
        cl = cluster_swings([(0, 100.0), (1, 101.0), (2, 102.0)], 0.01)
        self.assertEqual([c["n_swings"] for c in cl], [2, 1])

    def test_members_carry_real_index_and_date(self):
        ts = [_ms(2026, 1, 1) + i * DAY_MS for i in range(10)]
        cl = cluster_swings([(3, 50.0)], 0.01, ts)
        self.assertEqual(cl[0]["members"][0]["idx"], 3)
        self.assertEqual(cl[0]["members"][0]["date"], "2026-01-04")

    def test_empty_input(self):
        self.assertEqual(cluster_swings([], 0.01), [])


# ── Daily zones must equal the existing calculation ──────────────────────────────────────────────
class TestDailyZonesMatchExisting(unittest.TestCase):
    def test_rebuilt_zones_reproduce_existing_zone_prices(self):
        from support_resistance import major_levels_from_candles
        rows = _synthetic(500, DAY_MS, _ms(2025, 1, 1))
        highs, lows = [r[2] for r in rows], [r[3] for r in rows]
        ts = [r[0] for r in rows]
        existing = major_levels_from_candles(highs, lows, rows[-1][4])
        self.assertTrue(existing["support_zones"] and existing["resistance_zones"], "fixture must yield zones")
        sup = daily_zones_with_members(highs, lows, ts, find_high=False)
        res = daily_zones_with_members(highs, lows, ts, find_high=True)
        self.assertTrue(match_existing(sup, existing["support_zones"])["matches_existing"])
        self.assertTrue(match_existing(res, existing["resistance_zones"])["matches_existing"])

    def test_members_are_real_pivots_with_dates(self):
        rows = _synthetic(500, DAY_MS, _ms(2025, 1, 1))
        highs, lows, ts = [r[2] for r in rows], [r[3] for r in rows], [r[0] for r in rows]
        for z in daily_zones_with_members(highs, lows, ts, find_high=False):
            for m in z["members"]:
                self.assertEqual(m["price"], lows[m["idx"]])  # exact candle low, nothing invented
                self.assertIsNotNone(m["date"])
            self.assertEqual(z["min"], min(m["price"] for m in z["members"]))

    def test_mismatch_is_detected(self):
        self.assertFalse(match_existing([{"price": 1.0, "qualifies": True}], [{"price": 2.0}])["matches_existing"])


# ── Reactions ────────────────────────────────────────────────────────────────────────────────────
class TestReactions(unittest.TestCase):
    ZONE = {"midpoint": 100.0, "price": 100.0, "width_usd": 0.0, "members": []}

    def test_bounce_is_counted(self):
        lows = [105, 104, 100.2, 101, 103, 106, 107, 108]
        highs = [x + 2 for x in lows]
        closes = [x + 1 for x in lows]
        r = zone_reactions(self.ZONE, closes, highs, lows, None, True)
        self.assertEqual(r["total"], 1)

    def test_revisit_that_breaks_through_is_not_a_reaction(self):
        # touches ~100 then keeps falling well below: not a rejection
        lows = [105, 101, 100.1, 97, 94, 92, 90, 88]
        highs = [x + 2 for x in lows]
        closes = [x + 0.5 for x in lows]
        r = zone_reactions(self.ZONE, closes, highs, lows, None, True)
        self.assertEqual(r["total"], 0)

    def test_formation_swing_is_split_from_independent(self):
        lows = [105, 104, 100.2, 101, 103, 106, 107, 108] + [110] * 10 + [105, 100.1, 101.5, 104, 108, 109, 110, 111]
        highs = [x + 2 for x in lows]
        closes = [x + 1 for x in lows]
        zone = {**self.ZONE, "members": [{"idx": 2, "price": 100.2}]}  # the first low formed the zone
        r = zone_reactions(zone, closes, highs, lows, None, True)
        self.assertEqual(r["total"], 2)
        self.assertEqual(r["independent"], 1)
        self.assertTrue(r["events"][0]["is_formation_swing"])
        self.assertFalse(r["events"][1]["is_formation_swing"])

    def test_resistance_mirror(self):
        highs = [95, 96, 99.8, 98, 96, 93, 92, 91]
        lows = [x - 2 for x in highs]
        closes = [x - 1 for x in highs]
        r = zone_reactions(self.ZONE, closes, highs, lows, None, False)
        self.assertEqual(r["total"], 1)

    def test_no_level_or_candles(self):
        self.assertFalse(zone_reactions({"midpoint": None}, [], [], [], None, True)["ok"])

    def test_volume_confirmation_skips_events_without_history(self):
        vols = [100.0] * 30
        vols[25] = 400.0
        out = reaction_volume_confirmation([{"idx": 5}, {"idx": 25}], vols, window=20, mult=1.5)
        self.assertEqual(out["checked"], 1)       # idx 5 has < 20 prior candles: skipped, not guessed
        self.assertEqual(out["confirmed"], 1)


# ── Volume at price ──────────────────────────────────────────────────────────────────────────────
class TestVolumeAtBand(unittest.TestCase):
    BINS = [{"price_mid": 100 + i, "volume": v} for i, v in enumerate([1, 1, 10, 1, 1, 1])]

    def test_heavy_band_is_above_average_density(self):
        v = volume_at_band(self.BINS, 101.5, 102.5)
        self.assertAlmostEqual(v["volume"], 10.0)
        self.assertAlmostEqual(v["pct_of_profile"], 100 * 10 / 15)
        self.assertGreater(v["density_vs_average"], 1.0)

    def test_light_band_is_below_average(self):
        self.assertLess(volume_at_band(self.BINS, 104.5, 105.5)["density_vs_average"], 1.0)

    def test_single_price_uses_one_bin(self):
        self.assertAlmostEqual(volume_at_band(self.BINS, 102.0, 102.0)["volume"], 10.0)

    def test_partial_overlap_is_proportional(self):
        # 101.5-103.0 = all of the 102 bin (10) + half of the 103 bin (0.5)
        self.assertAlmostEqual(volume_at_band(self.BINS, 101.5, 103.0)["volume"], 10.5)

    def test_band_narrower_than_one_bin_is_measured_as_one_bin_width(self):
        v = volume_at_band(self.BINS, 102.0, 102.5)
        self.assertAlmostEqual(v["band_hi"] - v["band_lo"], v["bin_width"])

    def test_empty_or_bad_inputs_return_none(self):
        self.assertIsNone(volume_at_band([], 1, 2))
        self.assertIsNone(volume_at_band(self.BINS, 5, 1))
        self.assertIsNone(volume_at_band([{"price_mid": 1, "volume": 1}], 1, 2))


# ── Volume profile: POC / VAH / VAL (candle estimate and trades) ─────────────────────────────────
class TestPocVahVal(unittest.TestCase):
    def test_trade_profile_poc_inside_value_area(self):
        trades = [{"p": 100 + (i % 5) * 0.1, "q": 5.0, "T": i} for i in range(200)]       # heavy cluster ~100
        trades += [{"p": 110.0, "q": 0.5, "T": 999}, {"p": 90.0, "q": 0.5, "T": 1000}]   # thin tails
        vp = sr_analysis.volume_profile_from_trades(trades, n_bins=40)
        self.assertTrue(vp["ok"])
        self.assertLessEqual(vp["val"], vp["poc"])
        self.assertGreaterEqual(vp["vah"], vp["poc"])
        self.assertTrue(99.5 <= vp["poc"] <= 100.6)
        self.assertEqual(vp["coverage"]["n_trades"], 202)

    def test_value_area_holds_at_least_70pct(self):
        trades = [{"p": 100 + i * 0.5, "q": 1.0 + (i % 7), "T": i} for i in range(60)]
        vp = sr_analysis.volume_profile_from_trades(trades, n_bins=30)
        inside = sum(b["volume"] for b in vp["bins"] if vp["val"] <= b["price_mid"] <= vp["vah"])
        self.assertGreaterEqual(inside / vp["total_volume"], 0.70 - 1e-6)

    def test_candle_profile_is_labelled_estimate(self):
        vp = sr_analysis.volume_profile_from_candles([101, 102, 103], [99, 100, 101], [10, 20, 30], n_bins=10)
        self.assertIn("estimate", vp["method"])

    def test_no_trades_is_not_invented(self):
        vp = sr_analysis.volume_profile_from_trades([])
        self.assertFalse(vp["ok"])
        self.assertIsNone(vp["poc"])


class TestChooseLevelProfile(unittest.TestCase):
    CANDLE = {"ok": True, "poc": 1}

    def test_short_trade_window_does_not_replace_long_range_profile(self):
        trade = {"ok": True, "coverage": {"span_minutes": 5.0}}
        c = choose_level_profile(trade, self.CANDLE)
        self.assertEqual(c["basis"], "candle_estimate")
        self.assertIn("too short", c["reason"])

    def test_week_of_trades_is_used(self):
        trade = {"ok": True, "coverage": {"span_minutes": 8 * 24 * 60}}
        self.assertEqual(choose_level_profile(trade, self.CANDLE)["basis"], "trades")

    def test_no_trades_falls_back_with_reason(self):
        c = choose_level_profile({"ok": False}, self.CANDLE)
        self.assertEqual(c["basis"], "candle_estimate")
        self.assertIn("no trade data", c["reason"])


# ── Weekly / monthly / Fibonacci ─────────────────────────────────────────────────────────────────
class TestPreviousPeriods(unittest.TestCase):
    def _daily(self, start, n):
        ts = [start + i * DAY_MS for i in range(n)]
        highs = [100.0 + i for i in range(n)]
        lows = [90.0 + i for i in range(n)]
        return ts, highs, lows

    def test_previous_week_and_month_are_complete_calendar_periods(self):
        ts, hi, lo = self._daily(_ms(2026, 9, 1), 75)      # 2026-09-01 .. 2026-11-14
        out = previous_calendar_periods(ts, hi, lo)
        # last candle 2026-11-14 is a Saturday; its week starts Mon 2026-11-09
        self.assertEqual(out["previous_week"]["start"], "2026-11-02")
        self.assertEqual(out["previous_week"]["end"], "2026-11-08")
        self.assertEqual(out["previous_month"]["start"], "2026-10-01")
        self.assertEqual(out["previous_month"]["end"], "2026-10-31")
        self.assertTrue(out["previous_month"]["ok"])
        # high rises daily, so the high is on the period's last day and the low on its first
        self.assertEqual(out["previous_month"]["high_date"], "2026-10-31")
        self.assertEqual(out["previous_month"]["low_date"], "2026-10-01")

    def test_missing_days_are_reported_not_guessed(self):
        ts, hi, lo = self._daily(_ms(2026, 10, 20), 25)    # October is only partly covered
        out = previous_calendar_periods(ts, hi, lo)
        self.assertFalse(out["previous_month"]["ok"])
        self.assertIn("missing", out["previous_month"]["reason"])

    def test_empty(self):
        self.assertFalse(previous_calendar_periods([], [], [])["ok"])


class TestFibonacciDirection(unittest.TestCase):
    def _series(self, low_first):
        n = 40
        if low_first:   # low at idx 5, high at idx 30
            highs = [100 + (i - 5) * 2 if i <= 30 else 150 - (i - 30) for i in range(n)]
        else:           # high at idx 5, low at idx 30
            highs = [200 - (i - 5) * 2 if i <= 30 else 150 + (i - 30) for i in range(n)]
        lows = [h - 1 for h in highs]
        return highs, lows

    def test_upswing_measures_down_from_high(self):
        h, l = self._series(True)
        f = fibonacci_from_candles(h, l, None, lookback=40)
        self.assertTrue(f["ok"])
        self.assertIn("up-swing", f["direction"])
        self.assertAlmostEqual(f["levels"]["0"], f["swing_high"])
        self.assertAlmostEqual(f["levels"]["1"], f["swing_low"])
        self.assertAlmostEqual(f["levels"]["0.5"], (f["swing_high"] + f["swing_low"]) / 2)

    def test_downswing_measures_up_from_low(self):
        h, l = self._series(False)
        f = fibonacci_from_candles(h, l, None, lookback=40)
        self.assertIn("down-swing", f["direction"])
        self.assertAlmostEqual(f["levels"]["0"], f["swing_low"])
        self.assertAlmostEqual(f["levels"]["1"], f["swing_high"])
        self.assertGreater(f["levels"]["0.618"], f["levels"]["0.382"])  # rises from the low

    def test_too_little_data(self):
        self.assertFalse(fibonacci_from_candles([1, 2], [0, 1])["ok"])


# ── Breakout / retest ────────────────────────────────────────────────────────────────────────────
class TestBreakoutRetest(unittest.TestCase):
    def test_resistance_break_then_retest_from_above_counts(self):
        closes = [95, 96, 97, 103, 106, 104, 101.2, 103, 106]
        highs = [c + 1 for c in closes]
        lows = [c - 1 for c in closes]
        out = sr_analysis.breakout_retest_history(closes, highs, lows, 100.0, is_resistance=True)
        self.assertGreaterEqual(out["count"], 1)

    def test_no_break_no_events(self):
        closes = [95, 96, 97, 96, 95, 96]
        out = sr_analysis.breakout_retest_history(closes, [c + 1 for c in closes], [c - 1 for c in closes], 120.0, is_resistance=True)
        self.assertEqual(out["count"], 0)


# ── Candidates + provenance ──────────────────────────────────────────────────────────────────────
class TestCandidatesAndProvenance(unittest.TestCase):
    ZONES = [
        {"price": 95.0, "min": 95.0, "max": 95.0, "n_swings": 2, "score": 2, "qualifies": True, "min_score": 2},
        {"price": 90.0, "min": 90.0, "max": 90.0, "n_swings": 1, "score": 1, "qualifies": False, "min_score": 2},
        {"price": 80.0, "min": 80.0, "max": 80.0, "n_swings": 3, "score": 4, "qualifies": True, "min_score": 2},
        {"price": 110.0, "min": 110.0, "max": 110.0, "n_swings": 2, "score": 2, "qualifies": True, "min_score": 2},
    ]

    def test_selected_and_wrong_side_excluded_nearest_first_with_reasons(self):
        out = unselected_candidates(self.ZONES, 95.0, 100.0, True)
        self.assertEqual([c["price"] for c in out], [90.0, 80.0])
        self.assertIn("below minimum", out[0]["reason"])
        self.assertIn("nearer", out[1]["reason"])

    def test_source_classification(self):
        self.assertEqual(classify_level_source(100.0, [99.0, 100.0])["source"], "confirmed_swing")
        self.assertEqual(classify_level_source(101.0, [99.0, 100.0])["source"], "fallback_or_not_in_window")
        self.assertIsNone(classify_level_source(None, [])["source"])


# ── End-to-end with mocked network ───────────────────────────────────────────────────────────────
def _existing_sr(daily_rows, h4_rows):
    from support_resistance import major_levels_from_candles, _swings_hl, _nearest_below, _nearest_above
    highs, lows = [r[2] for r in daily_rows], [r[3] for r in daily_rows]
    price = h4_rows[-1][4]
    maj = major_levels_from_candles(highs, lows, price)
    h4w = h4_rows[-90:]
    sh, sl = _swings_hl([r[2] for r in h4w], [r[3] for r in h4w], 3, 3)
    return {
        "ok": True, "price": price,
        "nearest_support": _nearest_below(price, [p for _, p in sl]),
        "nearest_resistance": _nearest_above(price, [p for _, p in sh]),
        "major_support": maj["major_support"], "major_resistance": maj["major_resistance"],
        "daily": {"support_zones": maj["support_zones"], "resistance_zones": maj["resistance_zones"]},
    }


class TestBuildTransparentAnalysis(unittest.TestCase):
    def setUp(self):
        self.daily = _synthetic(500, DAY_MS, _ms(2025, 6, 1))
        self.h4 = _synthetic(180, H4_MS, _ms(2026, 10, 12), period=40)

    def _run(self, daily, h4, cb=None, kr=None, existing=None):
        def klines(interval, limit):
            return daily if interval == "1d" else h4
        with mock.patch.object(sr_analysis, "_fetch_binance_klines", side_effect=klines), \
             mock.patch.object(sr_analysis, "_fetch_coinbase_daily", return_value=cb), \
             mock.patch.object(sr_analysis, "_fetch_kraken_daily", return_value=kr), \
             mock.patch("market_collect.ensure_recent_data", side_effect=RuntimeError("offline")):
            ex = existing if existing is not None else (_existing_sr(daily, h4) if daily and h4 else {"price": None})
            return sr_analysis.build_transparent_analysis(ex)

    def test_levels_are_not_modified(self):
        ex = _existing_sr(self.daily, self.h4)
        before = {k: ex[k] for k in ("nearest_support", "nearest_resistance", "major_support", "major_resistance", "price")}
        self._run(self.daily, self.h4, existing=ex)
        self.assertEqual(before, {k: ex[k] for k in before})

    def test_daily_rebuild_matches_and_levels_have_evidence(self):
        a = self._run(self.daily, self.h4)
        d = a["daily_analysis"]
        self.assertTrue(d["rebuild_check"]["support"]["matches_existing"])
        self.assertTrue(d["rebuild_check"]["resistance"]["matches_existing"])
        ms = d["major_support"]
        if ms.get("price") is not None:
            self.assertEqual(ms["source"]["source"], "confirmed_swing")
            self.assertGreaterEqual(ms["zone"]["n_swings"], 1)
            self.assertIn("independent", ms["reactions"])

    def test_4h_uses_the_same_90_candle_window_as_existing_levels(self):
        a = self._run(self.daily, self.h4)
        self.assertEqual(a["4h_analysis"]["n_candles"], 90)
        self.assertEqual(a["data_source"]["h4_candles"], 180)
        ns = a["4h_analysis"]["nearest_support"]
        if ns.get("price") is not None:
            self.assertEqual(ns["source"]["source"], "confirmed_swing")

    def test_short_trade_window_does_not_become_the_main_profile(self):
        short = {"ok": True, "source": "trades", "coverage": {"span_minutes": 3.0, "n_trades": 5000},
                 "poc": 1.0, "vah": 2.0, "val": 0.5, "bins": [], "hvn": [], "lvn": []}
        with mock.patch.object(sr_analysis, "volume_profile_from_trades", return_value=short), \
             mock.patch("market_store.get_agg_trades", return_value=[{"price": 1, "qty": 1}]):
            a = self._run(self.daily, self.h4)
        self.assertEqual(a["volume_profile"]["basis"], "candle_estimate")
        self.assertEqual(a["volume_profile_recent_trades"]["coverage"]["span_minutes"], 3.0)

    def test_other_candidates_cover_both_timeframes(self):
        a = self._run(self.daily, self.h4)
        for key in ("support", "resistance", "h4_support", "h4_resistance"):
            self.assertIn(key, a["other_candidates"])

    def test_html_contains_every_requested_section_and_estimate_label(self):
        a = self._run(self.daily, self.h4)
        html = sr_analysis.analysis_to_html(a)
        for title in ("DATA SOURCE", "4-HOUR ANALYSIS", "DAILY ANALYSIS", "VOLUME PROFILE",
                      "ADDITIONAL CONFIRMATION", "OTHER CANDIDATE LEVELS", "EVIDENCE TIERS"):
            self.assertIn(title, html)
        self.assertIn("ESTIMATE", html)          # candle-based profile is clearly labelled
        self.assertIn("clustering tolerance", html)
        self.assertIn("independent of the zone", html)

    # missing data / API failures
    def test_all_apis_down_returns_structure_without_inventing_numbers(self):
        a = self._run(None, None, existing={"price": None})
        self.assertEqual(a["daily_analysis"], {})
        self.assertEqual(a["4h_analysis"], {})
        self.assertFalse(a["volume_profile"])            # empty: nothing invented
        html = sr_analysis.analysis_to_html(a)           # must still render
        self.assertIn("DATA SOURCE", html)
        self.assertNotIn("4-HOUR ANALYSIS", html)

    def test_secondary_exchanges_down_is_reported_as_unavailable(self):
        a = self._run(self.daily, self.h4, cb=None, kr=None)
        self.assertEqual(a["data_source"]["secondary"], {"coinbase": "unavailable", "kraken": "unavailable"})
        self.assertIsNone(a["additional_confirmation"]["cross_exchange"]["coinbase_last"])

    def test_daily_only_still_works(self):
        a = self._run(self.daily, None, existing={"price": self.daily[-1][4], "major_support": None, "major_resistance": None})
        self.assertEqual(a["4h_analysis"], {})
        self.assertTrue(a["daily_analysis"])

    def test_too_few_candles_do_not_crash(self):
        tiny = _synthetic(12, DAY_MS, _ms(2026, 11, 1))
        a = self._run(tiny, tiny, existing={"price": tiny[-1][4]})
        sr_analysis.analysis_to_html(a)                  # renders
        fib = a["additional_confirmation"]["fibonacci"]
        self.assertFalse(fib["ok"])
        self.assertIn("not enough candles", fib["reason"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
