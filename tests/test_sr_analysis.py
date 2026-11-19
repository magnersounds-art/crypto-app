"""
Tests for sr_analysis pure calculation functions and integration guards.

Run:  python -m pytest test_sr_analysis.py -v
  or: python test_sr_analysis.py
"""
from __future__ import annotations

import math
import sys
import unittest

# Allow running from the crypto_app directory
sys.path.insert(0, ".")

from sr_analysis import (
    detect_swings,
    count_reactions,
    cluster_prices,
    volume_profile_from_candles,
    vwap_from_candles,
    fibonacci_levels,
    breakout_retest_history,
    period_extremes,
    rejection_strength,
)


class TestDetectSwings(unittest.TestCase):
    def test_simple_peak_trough(self):
        # flat, peak, flat, trough, flat
        highs = [10, 11, 12, 11, 10, 10, 10, 9, 10, 11]
        lows = [9, 10, 11, 10, 9, 9, 8, 7, 8, 9]
        sh, sl = detect_swings(highs, lows, left=2, right=2)
        self.assertTrue(any(abs(p - 12) < 1e-9 for _, p in sh))
        self.assertTrue(any(abs(p - 7) < 1e-9 for _, p in sl))

    def test_insufficient_length(self):
        sh, sl = detect_swings([1, 2], [1, 2], left=2, right=2)
        self.assertEqual(sh, [])
        self.assertEqual(sl, [])


class TestClusterPrices(unittest.TestCase):
    def test_cluster_nearby(self):
        prices = [100.0, 100.5, 101.0, 110.0, 110.2]
        clusters = cluster_prices(prices, tolerance_pct=0.02)
        self.assertEqual(len(clusters), 2)
        self.assertEqual(clusters[0]["n_swings"], 3)
        self.assertAlmostEqual(clusters[0]["min"], 100.0)
        self.assertAlmostEqual(clusters[0]["max"], 101.0)
        self.assertAlmostEqual(clusters[0]["midpoint"], 100.5)
        self.assertAlmostEqual(clusters[0]["width_usd"], 1.0)
        self.assertEqual(clusters[0]["tolerance_pct"], 0.02)

    def test_empty(self):
        self.assertEqual(cluster_prices([]), [])

    def test_single(self):
        c = cluster_prices([42.0])
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["n_swings"], 1)
        self.assertEqual(c[0]["min"], 42.0)


class TestVolumeProfile(unittest.TestCase):
    def test_basic_poc_in_range(self):
        highs = [110, 112, 115, 113, 111]
        lows = [100, 102, 105, 103, 101]
        vols = [10, 50, 10, 10, 10]  # volume concentrated on second candle
        vp = volume_profile_from_candles(highs, lows, vols, n_bins=20)
        self.assertTrue(vp["ok"])
        self.assertEqual(vp["method"].startswith("candle-estimate"), True)
        self.assertIsNotNone(vp["poc"])
        self.assertIsNotNone(vp["vah"])
        self.assertIsNotNone(vp["val"])
        self.assertGreaterEqual(vp["vah"], vp["val"])
        # POC should sit inside the high-volume candle's range
        self.assertGreaterEqual(vp["poc"], 102)
        self.assertLessEqual(vp["poc"], 112)

    def test_empty_data(self):
        vp = volume_profile_from_candles([], [], [])
        self.assertFalse(vp["ok"])
        self.assertIsNone(vp["poc"])

    def test_zero_volume(self):
        vp = volume_profile_from_candles([10, 11], [9, 10], [0, 0])
        self.assertFalse(vp["ok"])


class TestVWAP(unittest.TestCase):
    def test_simple(self):
        # typical price = (h+l+c)/3
        highs = [12, 14]
        lows = [8, 10]
        closes = [10, 12]
        vols = [100, 100]
        # tp1 = 10, tp2 = 12 → vwap = 11
        v = vwap_from_candles(highs, lows, closes, vols)
        self.assertAlmostEqual(v, 11.0)

    def test_empty(self):
        self.assertIsNone(vwap_from_candles([], [], [], []))


class TestFibonacci(unittest.TestCase):
    def test_levels(self):
        levels = fibonacci_levels(100, 0)
        self.assertAlmostEqual(levels["0.0"], 100)
        self.assertAlmostEqual(levels["1.0"], 0)
        self.assertAlmostEqual(levels["0.5"], 50)
        self.assertAlmostEqual(levels["0.618"], 100 - 61.8, places=5)

    def test_invalid(self):
        self.assertEqual(fibonacci_levels(10, 20), {})
        self.assertEqual(fibonacci_levels(None, 1), {})


class TestReactions(unittest.TestCase):
    def test_support_reaction_counted(self):
        # price approaches 100 and bounces
        closes = [105, 102, 100.5, 103, 106, 108]
        highs = [106, 103, 102, 104, 107, 109]
        lows = [104, 101, 99.8, 102, 105, 107]
        r = count_reactions(closes, highs, lows, level=100.0, is_support=True, tol_pct=0.01)
        self.assertGreaterEqual(r["count"], 1)
        self.assertEqual(r["method"], "approach + rejection (not mere revisit)")

    def test_no_false_positive_on_break(self):
        # price slices through support without bounce
        closes = [105, 102, 98, 95, 92]
        highs = [106, 103, 100, 97, 94]
        lows = [104, 101, 97, 94, 91]
        r = count_reactions(closes, highs, lows, level=100.0, is_support=True, tol_pct=0.005)
        # should not count a clean break as a reaction
        self.assertEqual(r["count"], 0)


class TestBreakoutRetest(unittest.TestCase):
    def test_resistance_to_support(self):
        # break above 100, later retest from above
        closes = [98, 99, 101, 103, 102, 100.5, 101.5, 104]
        highs = [99, 100, 102, 104, 103, 101.5, 102.5, 105]
        lows = [97, 98, 100, 102, 101, 100.2, 101, 103]
        br = breakout_retest_history(closes, highs, lows, level=100.0, is_resistance=True, tol_pct=0.01)
        self.assertGreaterEqual(br["count"], 1)
        self.assertEqual(br["events"][0]["type"], "resistance_to_support")


class TestPeriodExtremes(unittest.TestCase):
    def test_weekly(self):
        highs = list(range(20, 30))
        lows = list(range(10, 20))
        closes = list(range(15, 25))
        ts = list(range(10))
        pe = period_extremes(highs, lows, closes, ts, 7)
        self.assertEqual(pe["high"], 29)
        self.assertEqual(pe["low"], 13)  # lows[-7:] starts at index 3 → 13
        self.assertEqual(pe["n"], 7)


class TestRejectionStrength(unittest.TestCase):
    def test_strong_lower_wick(self):
        # long lower wick at support
        s = rejection_strength(high=105, low=95, open_=104, close=103, level=96, is_support=True)
        self.assertIsNotNone(s)
        self.assertGreater(s, 0.5)

    def test_far_from_level(self):
        s = rejection_strength(high=120, low=115, open_=118, close=117, level=100, is_support=True)
        self.assertIsNone(s)


class TestExistingLevelsUnchanged(unittest.TestCase):
    """Guard: levels_from_closes (test helper) still returns expected shape."""
    def test_levels_from_closes_shape(self):
        from support_resistance import levels_from_closes
        closes = [100 + i * 0.5 + (5 if i == 10 else 0) - (4 if i == 20 else 0) for i in range(40)]
        out = levels_from_closes(closes)
        self.assertTrue(out["ok"])
        self.assertIn("nearest_support", out)
        self.assertIn("nearest_resistance", out)
        self.assertIn("major_support", out)
        self.assertIn("major_resistance", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
