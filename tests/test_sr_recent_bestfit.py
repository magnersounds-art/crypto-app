"""
Tests for sr_recent, sr_bestfit and sr_report, plus a golden check that the EXISTING calculations are unchanged.
Offline (no network). Same style as test_sr_evidence.py.

Run from the repo root:   python -m unittest tests.test_sr_recent_bestfit -v     (or: pytest tests/test_sr_recent_bestfit.py)

Golden check (existing calculations unchanged):
  1. on a clean checkout BEFORE applying the patches:  python tests/test_sr_recent_bestfit.py --record-golden
  2. afterwards the TestExistingCalculationsUnchanged test compares against tests/sr_golden.json.
"""
from __future__ import annotations

import copy
import json
import math
import os
import sys
import unittest
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, ".")

import sr_bestfit as bf
import sr_display as dp
import sr_zones as zn
import sr_recent as rc
import sr_report as rp

DAY = 86_400_000
H4 = 4 * 3_600_000
GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sr_golden.json")


def ms(y, m, d, h=0):
    return int(datetime(y, m, d, h, tzinfo=timezone.utc).timestamp() * 1000)


def synth(n, step, start, base=60_000.0, amp=0.15, period=60):
    """Deterministic zig-zag candles with real swings (dict-of-arrays, like sr_analysis._parse_ohlcv)."""
    o, h, l, c, v, t = [], [], [], [], [], []
    prev = base
    for i in range(n):
        cl = base * (1 + amp * math.sin(2 * math.pi * i / period)) + 40 * math.sin(i * 1.7)
        hi = max(prev, cl) + 150 + 30 * abs(math.sin(i * 0.9))
        lo = min(prev, cl) - 150 - 30 * abs(math.sin(i * 1.3))
        o.append(prev); h.append(hi); l.append(lo); c.append(cl)
        v.append(1000 + 300 * math.sin(i * 0.3) + (i % 17) * 20); t.append(start + i * step)
        prev = cl
    return {"open": o, "high": h, "low": l, "close": c, "volume": v, "ts": t}


def rich(n, step, start, base=60_000.0):
    """Two overlapping cycles -> several distinct swing levels per side (exercises real multi-candidate ranking)."""
    o, h, l, c, v, t = [], [], [], [], [], []
    prev = base
    for i in range(n):
        cl = base * (1 + 0.10 * math.sin(2 * math.pi * i / 83) + 0.07 * math.sin(2 * math.pi * i / 29 + 1)) + 40 * math.sin(i * 1.7)
        hi = max(prev, cl) + 150 + 30 * abs(math.sin(i * 0.9)); lo = min(prev, cl) - 150 - 30 * abs(math.sin(i * 1.3))
        o.append(prev); h.append(hi); l.append(lo); c.append(cl)
        v.append(1000 + 300 * math.sin(i * 0.3) + (i % 17) * 20); t.append(start + i * step)
        prev = cl
    return {"open": o, "high": h, "low": l, "close": c, "volume": v, "ts": t}


def scenario_daily(extra_complete=0):
    """Ranging market, then a drop to a $62,006 low on 2026-11-15; 2026-11-17 is the forming candle."""
    end = ms(2026, 11, 17)
    n = 40
    d = {"open": [], "high": [], "low": [], "close": [], "volume": [], "ts": []}
    for i in range(n):
        c = 66_000 + 1_200 * math.sin(i / 3.0)
        d["open"].append(c); d["high"].append(c + 600); d["low"].append(c - 600); d["close"].append(c)
        d["volume"].append(1000.0); d["ts"].append(end - (n - 1 - i) * DAY)
    tail = [(67200, 65900, 66500), (66800, 65200, 65500), (66000, 64300, 64600), (65000, 63600, 64000),
            (64400, 62800, 63000), (63500, 62006, 63200), (64500, 62900, 64200), (65000, 63900, 64500)]
    for k, (h, l, c) in enumerate(tail):
        i = n - len(tail) + k
        d["high"][i], d["low"][i], d["close"][i], d["open"][i] = h, l, c, c
    for e in range(extra_complete):  # append further candles after the forming one
        i = len(d["ts"])
        d["ts"].append(d["ts"][-1] + DAY)
        d["high"].append(65_500 + 100 * e); d["low"].append(64_000 + 100 * e); d["close"].append(64_800 + 100 * e)
        d["open"].append(64_800); d["volume"].append(1000.0)
    return d


NOW_FORMING = ms(2026, 11, 17, 12)


# ── recent daily low / high ───────────────────────────────────────────────────────────────────────
class TestRecentDaily(unittest.TestCase):
    def test_unconfirmed_recent_low_found_and_flagged(self):
        r = rc.recent_daily_extremes(scenario_daily(), NOW_FORMING)
        self.assertTrue(r["ok"])
        low = r["recent_low"]
        self.assertEqual(low["price"], 62_006)
        self.assertEqual(low["date"], "2026-11-15")
        self.assertFalse(low["confirmed"])
        self.assertEqual(low["candles_needed"], 1)          # 11-16 complete, 11-17 still forming -> one more close
        self.assertIn("UNCONFIRMED", low["status"])
        self.assertTrue(low["candle_complete"])

    def test_latest_candle_is_marked_incomplete(self):
        r = rc.recent_daily_extremes(scenario_daily(), NOW_FORMING)
        self.assertFalse(r["latest_candle"]["complete"])
        self.assertIn("INCOMPLETE", r["latest_candle"]["note"])
        self.assertFalse(r["recent_candles"][-1]["complete"])

    def test_becomes_confirmed_after_enough_closes(self):
        d = scenario_daily(extra_complete=2)   # two more candles after the 11-17 candle
        r = rc.recent_daily_extremes(d, ms(2026, 11, 19, 12))
        low = r["recent_low"]
        self.assertEqual(low["price"], 62_006)
        self.assertTrue(low["confirmed"])
        self.assertEqual(low["candles_needed"], 0)

    def test_forming_candle_itself_is_never_confirmed(self):
        d = scenario_daily()
        d["low"][-1] = 61_000.0; d["close"][-1] = 61_500.0     # forming candle makes a new lower low
        r = rc.recent_daily_extremes(d, NOW_FORMING)
        low = r["recent_low"]
        self.assertEqual(low["price"], 61_000.0)
        self.assertFalse(low["candle_complete"]); self.assertFalse(low["confirmed"])
        self.assertEqual(low["candles_needed"], 3)             # must close, then 2 more candles

    def test_recent_high_mirror(self):
        d = scenario_daily()
        for k in ("high", "low", "close", "open"):
            d[k] = [200_000 - x for x in d[k]]
        d["high"], d["low"] = [200_000 - x for x in scenario_daily()["low"]], [200_000 - x for x in scenario_daily()["high"]]
        r = rc.recent_daily_extremes(d, NOW_FORMING)
        self.assertEqual(r["recent_high"]["price"], 200_000 - 62_006)
        self.assertFalse(r["recent_high"]["confirmed"])

    def test_minor_wiggle_is_not_a_recent_level(self):
        n = 30
        d = {"open": [66_000.0] * n, "high": [66_500.0] * n, "low": [65_500.0] * n, "close": [66_000.0] * n,
             "volume": [1.0] * n, "ts": [ms(2026, 11, 1) + i * DAY for i in range(n)]}
        d["low"][n - 4] = 65_400.0          # prominence 1,100 < 1.5 x ATR(~1,000)
        r = rc.recent_daily_extremes(d, ms(2026, 11, 1) + n * DAY + 1000)
        self.assertIsNone(r["recent_low"])
        self.assertTrue(any("no meaningful recent daily low" in x for x in r["notes"]))

    def test_levels_on_wrong_side_of_price_are_ignored(self):
        d = scenario_daily()
        d["close"][-1] = 62_000.0           # price now below the old low -> that low is no longer "below price"
        d["low"][-1] = 61_900.0
        r = rc.recent_daily_extremes(d, NOW_FORMING)
        if r["recent_low"]:
            self.assertLess(r["recent_low"]["price"], r["price"])

    def test_missing_or_too_little_data_is_reported_not_invented(self):
        self.assertFalse(rc.recent_daily_extremes({}, NOW_FORMING)["ok"])
        self.assertTrue(rc.recent_daily_extremes({}, NOW_FORMING)["error"])
        short = {k: v[:10] for k, v in scenario_daily().items()}
        r = rc.recent_daily_extremes(short, NOW_FORMING)
        self.assertFalse(r["ok"]); self.assertIsNone(r["recent_low"]); self.assertIn("not enough", r["error"])

    def test_stale_data_warns(self):
        r = rc.recent_daily_extremes(scenario_daily(), ms(2026, 11, 25))
        self.assertTrue(r["stale"])
        self.assertTrue(any("STALE" in w for w in r["warnings"]))

    def test_gap_in_candles_warns(self):
        d = scenario_daily()
        d["ts"][30] += DAY // 2
        r = rc.recent_daily_extremes(d, NOW_FORMING)
        self.assertTrue(any("gap" in w for w in r["warnings"]))

    def test_input_not_mutated(self):
        d = scenario_daily(); before = copy.deepcopy(d)
        rc.recent_daily_extremes(d, NOW_FORMING)
        self.assertEqual(d, before)

    def test_recent_level_is_not_in_confirmed_fields(self):
        r = rc.recent_daily_extremes(scenario_daily(), NOW_FORMING)
        self.assertNotIn("nearest_support", r); self.assertNotIn("major_support", r)


# ── best-fit core ─────────────────────────────────────────────────────────────────────────────────
NOW = ms(2026, 12, 1)


def ev(day_offset, price, weight=None, tf="1d"):
    return {"tf": tf, "idx": 0, "ts": NOW - day_offset * DAY, "price": price, "weight": weight}


def cand(price, *, score=None, weight=None, events=1, ind=0, tot=0, chk=0, conf=0, dens=None, age=30, confirmed=True, width=0.0, flip=0):
    members = [ev(age + 5 * k, price, weight if k == 0 else None) for k in range(events)]
    members = bf.dedupe_members(members, 0.005)
    return {"min": price - width, "max": price + width, "price": price, "major_score": score, "members": members,
            "tfs": ["1d"], "sources": ["t"], "confirmed": confirmed, "reactions_independent": ind, "reactions_total": tot,
            "vol_checked": chk, "vol_confirmed": conf, "density": dens, "last_event_ms": NOW - age * DAY, "reaction_tf": "1d",
            "flip_held": flip}


def weak(price, age=20):
    return cand(price, events=1, ind=0, tot=0, chk=0, dens=None, age=age)


def strong(price, age=20):
    return cand(price, score=4, weight=2, events=3, ind=4, tot=5, chk=4, conf=3, dens=1.6, age=age)


class TestBestFitCore(unittest.TestCase):
    P, ATR = 70_000.0, 1_500.0

    def test_nearest_is_not_chosen_when_a_farther_level_has_far_better_evidence(self):
        r = bf.rank_side([weak(69_000), strong(66_000)], self.P, self.ATR, NOW, True)
        self.assertEqual(r["selected_id"], "sup-66000")
        self.assertEqual(r["nearest_id"], "sup-69000")
        text = " ".join(r["explanation"])
        self.assertIn("$66,000", text); self.assertIn("$69,000", text)

    def test_close_scores_prefer_the_closer_level(self):
        a = cand(69_000, score=2.5, weight=1, events=2, ind=1, tot=2, chk=2, conf=1, dens=1.0, age=40)
        b = cand(68_500, score=3.0, weight=1, events=2, ind=1, tot=2, chk=2, conf=1, dens=1.0, age=40)
        r = bf.rank_side([a, b], self.P, self.ATR, NOW, True)
        tops = {c["id"]: c["total"] for c in r["candidates"]}
        self.assertLess(abs(tops["sup-69000"] - tops["sup-68500"]), bf.DEFAULT_CFG["tie_margin"])
        self.assertEqual(r["selected_id"], "sup-69000")      # closer wins inside the margin
        self.assertEqual(len(r["tie_group_ids"]), 2)

    def test_levels_beyond_the_relevance_window_are_listed_but_never_ranked(self):
        far_strong = strong(40_000)                       # 43% below price, much better evidence
        r = bf.rank_side([weak(69_000), far_strong], self.P, self.ATR, NOW, True)
        self.assertEqual(r["selected_id"], "sup-69000")
        self.assertEqual([c["price"] for c in r["candidates"]], [69_000])
        self.assertEqual(r["out_of_range"][0]["price"], 40_000)
        self.assertTrue(any("beyond" in line for line in r["explanation"]))
        wide = bf.rank_side([weak(69_000), far_strong], self.P, self.ATR, NOW, True, {"max_distance_pct": 1.0})
        self.assertEqual(wide["pool_size"], 2)             # the window is configurable

    def test_role_reversal_credit_lifts_a_level_that_held_before_breaking(self):
        plain = cand(66_000, score=2, weight=2, events=1, ind=1, tot=2, chk=2, conf=1, dens=1.0, age=40, flip=0)
        flipped = cand(66_000, score=2, weight=2, events=1, ind=1, tot=2, chk=2, conf=1, dens=1.0, age=40, flip=3)
        a = bf.score_candidate(plain, self.P, self.ATR, NOW, bf._cfg(None))
        b = bf.score_candidate(flipped, self.P, self.ATR, NOW, bf._cfg(None))
        self.assertGreater(b["total"], a["total"])
        self.assertEqual(a["factors"]["role_reversal"]["value"], 0.0)       # no history is 0, not "missing"
        self.assertEqual(b["factors"]["role_reversal"]["value"], 1.0)
        unknown = dict(plain, flip_held=None)
        self.assertIsNone(bf.score_candidate(unknown, self.P, self.ATR, NOW, bf._cfg(None))["factors"]["role_reversal"]["value"])

    def test_flip_history_counts_only_reactions_before_the_break(self):
        n, t0 = 70, ms(2026, 1, 1)
        d = {"open": [110.0] * n, "high": [111.0] * n, "low": [109.0] * n, "close": [110.0] * n, "volume": [1.0] * n,
             "ts": [t0 + i * DAY for i in range(n)]}
        for day in (10, 25):                                 # two touches from above that bounce
            d["low"][day], d["close"][day] = 100.2, 104.0
        for i in range(40, n):                               # break below at day 40, then stay below
            d["close"][i], d["high"][i], d["low"][i] = 90.0, 91.0, 89.0
        d["close"][40] = 95.0
        for i in range(50, 63):                              # price recovers above the band...
            d["close"][i], d["high"][i], d["low"][i] = 108.0, 109.0, 107.0
        d["low"][55], d["close"][55] = 100.2, 104.0          # ...and a later retest bounces: AFTER the break, must not count
        held, detail, bd = bf.flip_history(d, 100.0, 100.0, is_support_cand=False)
        self.assertEqual(held, 2)
        self.assertEqual(bd, bf._day(d["ts"][40]))
        self.assertIn("now acting as resistance", detail)
        d2 = {k: list(v) for k, v in d.items()}              # never broken: stays above
        for i in range(40, n):
            d2["close"][i], d2["high"][i], d2["low"][i] = 110.0, 111.0, 109.0
        self.assertEqual(bf.flip_history(d2, 100.0, 100.0, is_support_cand=False)[0], 0)
        self.assertIsNone(bf.flip_history(None, 100.0, 100.0, False)[0])

    def test_nothing_in_range_says_so(self):
        r = bf.rank_side([strong(40_000)], self.P, self.ATR, NOW, True)
        self.assertIsNone(r["selected_id"]); self.assertIn("within 20%", r["explanation"][0])

    def test_outside_the_tie_margin_the_stronger_wins(self):
        r = bf.rank_side([weak(69_500), strong(68_000)], self.P, self.ATR, NOW, True)
        self.assertEqual(r["selected_id"], "sup-68000")

    def test_tie_margin_is_configurable(self):
        a = cand(69_000, score=2.5, weight=1, events=2, ind=1, tot=2, chk=2, conf=1, dens=1.0, age=40)
        b = cand(68_500, score=3.0, weight=1, events=2, ind=1, tot=2, chk=2, conf=1, dens=1.0, age=40)
        r = bf.rank_side([a, b], self.P, self.ATR, NOW, True, {"tie_margin": 0.0})
        self.assertEqual(r["selected_id"], max(r["candidates"], key=lambda c: c["total"])["id"])

    def test_support_and_resistance_are_separated_by_price(self):
        cs = [weak(69_000), weak(71_000), strong(66_000), strong(74_000)]
        sup = bf.rank_side(cs, self.P, self.ATR, NOW, True)
        res = bf.rank_side(cs, self.P, self.ATR, NOW, False)
        self.assertTrue(all(c["price"] < self.P for c in sup["candidates"]))
        self.assertTrue(all(c["price"] > self.P for c in res["candidates"]))
        self.assertEqual(sup["excluded_wrong_side"], 2); self.assertEqual(res["excluded_wrong_side"], 2)

    def test_level_equal_to_price_is_on_neither_side(self):
        for is_sup in (True, False):
            r = bf.rank_side([weak(self.P)], self.P, self.ATR, NOW, is_sup)
            self.assertEqual(r["pool_size"], 0); self.assertIsNone(r["selected_id"])

    def test_unconfirmed_and_provisional_levels_are_never_ranked(self):
        prov = weak(69_900); prov["confirmed"] = False
        fb = strong(69_800); fb["basis"] = "candle_fallback"
        rec = strong(69_700); rec["basis"] = "recent_unconfirmed"
        r = bf.rank_side([prov, fb, rec, weak(65_000)], self.P, self.ATR, NOW, True)
        self.assertEqual([c["price"] for c in r["candidates"]], [65_000])
        self.assertEqual(len(r["excluded"]), 3)
        self.assertTrue(all("never ranked" in e["reason"] for e in r["excluded"]))

    def test_missing_factors_are_reported_not_scored_as_zero(self):
        c = cand(66_000, score=4, weight=2, events=3, ind=3, tot=4, chk=0, dens=None, age=20)
        s = bf.score_candidate(c, self.P, self.ATR, NOW, bf._cfg(None))
        self.assertIsNone(s["factors"]["volume_confirmation"]["value"])
        self.assertIsNone(s["factors"]["volume_density"]["value"])
        self.assertAlmostEqual(s["coverage"], 95 / 110, places=2)
        avail = sum(f["weight"] for f in s["factors"].values() if f["value"] is not None)
        expect = 100 * sum(f["points"] for f in s["factors"].values() if f["points"] is not None) / avail
        self.assertAlmostEqual(s["total"], expect, places=1)

    def test_low_coverage_is_shown_but_ineligible(self):
        c = cand(66_000, score=4, weight=2, events=1, chk=0, dens=None, age=20)
        c["reactions_independent"] = None; c["reactions_total"] = None; c["last_event_ms"] = None
        r = bf.rank_side([c], self.P, self.ATR, NOW, True)
        self.assertEqual(r["pool_size"], 1); self.assertIsNone(r["selected_id"])
        self.assertFalse(r["candidates"][0]["eligible"])

    def test_empty_pool_says_so(self):
        r = bf.rank_side([], self.P, self.ATR, NOW, True)
        self.assertIsNone(r["selected_id"]); self.assertIn("No confirmed support", r["explanation"][0])

    def test_recency_decays_and_distance_decays(self):
        new = bf.score_candidate(strong(66_000, age=10), self.P, self.ATR, NOW, bf._cfg(None))
        old = bf.score_candidate(strong(66_000, age=400), self.P, self.ATR, NOW, bf._cfg(None))
        self.assertGreater(new["factors"]["recency"]["value"], old["factors"]["recency"]["value"])
        near = bf.score_candidate(strong(69_000), self.P, self.ATR, NOW, bf._cfg(None))
        far = bf.score_candidate(strong(60_000), self.P, self.ATR, NOW, bf._cfg(None))
        self.assertGreater(near["factors"]["distance"]["value"], far["factors"]["distance"]["value"])

    def test_deterministic_and_inputs_not_mutated(self):
        cs = [weak(69_000), strong(66_000)]; before = copy.deepcopy(cs)
        a = bf.rank_side(cs, self.P, self.ATR, NOW, True); b = bf.rank_side(cs, self.P, self.ATR, NOW, True)
        self.assertEqual(cs, before); self.assertEqual(a, b)

    def test_atr_missing_uses_disclosed_fallback_scale(self):
        s = bf.score_candidate(strong(66_000), self.P, None, NOW, bf._cfg(None))
        self.assertIn("ATR14 unavailable", s["factors"]["distance"]["detail"])


class TestDoubleCounting(unittest.TestCase):
    def test_same_event_on_daily_and_4h_is_one_event(self):
        ms_ = [ev(10, 66_000, 2, "1d"), {"tf": "4h", "idx": 7, "ts": NOW - 10 * DAY + 3 * H4, "price": 66_010.0, "weight": None}]
        out = bf.dedupe_members(ms_, 0.005)
        self.assertEqual(len(out), 1)
        self.assertEqual(sorted(out[0]["tfs"]), ["1d", "4h"]); self.assertEqual(out[0]["weight"], 2)

    def test_same_day_but_different_price_or_different_day_are_separate_events(self):
        self.assertEqual(len(bf.dedupe_members([ev(10, 66_000), ev(10, 67_000)], 0.005)), 2)
        self.assertEqual(len(bf.dedupe_members([ev(10, 66_000), ev(11, 66_000)], 0.005)), 2)

    def test_pivot_seen_as_major_zone_and_as_plus_minus_2_swing_counts_once(self):
        major = {"min": 66_000, "max": 66_000, "price": 66_000, "major_score": 2, "tfs": ["1d"], "sources": ["daily major zone"],
                 "members": [ev(30, 66_000, 2)]}
        swing = {"min": 66_000, "max": 66_000, "price": 66_000, "major_score": None, "tfs": ["1d"], "sources": ["daily +/-2 swing"],
                 "members": [ev(30, 66_000, None)]}
        four = {"min": 66_010, "max": 66_010, "price": 66_010, "major_score": None, "tfs": ["4h"], "sources": ["4h +/-3 swing"],
                "members": [{"tf": "4h", "idx": 3, "ts": NOW - 30 * DAY + H4, "price": 66_010.0, "weight": None}]}
        m = bf.merge_candidates([major, swing, four])
        self.assertEqual(len(m), 1)
        self.assertEqual(len(m[0]["members"]), 1)
        self.assertEqual(m[0]["major_score"], 2)                 # existing zone score used once, not 2 + 0.5 + 0.5
        s = bf.score_candidate({**m[0], "reactions_independent": 0, "reactions_total": 0, "vol_checked": 0, "density": None,
                                "last_event_ms": NOW - 30 * DAY}, 70_000, 1_500, NOW, bf._cfg(None))
        self.assertIn("score 2", s["factors"]["zone_strength"]["detail"])

    def test_merged_cluster_is_priced_at_a_real_swing_not_a_midpoint(self):
        def c(price, day):
            return {"min": price, "max": price, "price": price, "major_score": None, "tfs": ["4h"], "sources": [],
                    "members": [{"tf": "4h", "idx": 1, "ts": NOW - day * DAY, "price": price, "weight": None}]}
        pair = [c(48_168.0, 5), c(48_288.0, 1)]
        res = bf.merge_candidates(pair, is_support=False)[0]
        sup = bf.merge_candidates(pair, is_support=True)[0]
        self.assertEqual(res["price"], 48_168.0)       # lowest high: where price first meets resistance
        self.assertEqual(sup["price"], 48_288.0)       # highest low: where price first meets support
        self.assertEqual((res["min"], res["max"]), (48_168.0, 48_288.0))   # the band is unchanged
        self.assertEqual(bf.merge_candidates(pair)[0]["price"], 48_228.0)  # side unknown: legacy midpoint

    def test_two_separate_bands_are_not_merged_and_merging_does_not_chain(self):
        a = {"min": 100.0, "max": 100.0, "price": 100.0, "major_score": None, "tfs": ["1d"], "sources": [], "members": [ev(5, 100.0)]}
        b = {"min": 100.4, "max": 100.4, "price": 100.4, "major_score": None, "tfs": ["1d"], "sources": [], "members": [ev(9, 100.4)]}
        c = {"min": 100.8, "max": 100.8, "price": 100.8, "major_score": None, "tfs": ["1d"], "sources": [], "members": [ev(13, 100.8)]}
        out = bf.merge_candidates([a, b, c], 0.005)
        self.assertEqual([len(x["members"]) for x in out], [2, 1])   # c is >0.5% from the anchor a, so it starts a new zone


# ── report ────────────────────────────────────────────────────────────────────────────────────────
def _sample_sr(with_analysis=True):
    recent = rc.recent_daily_extremes(scenario_daily(), NOW_FORMING)
    sr = {"ok": True, "price": 64_500.0, "nearest_support": 63_739.75, "nearest_resistance": 66_500.0,
          "major_support": 60_000.0, "major_resistance": 70_000.0, "summary": "s", "source": "binance", "method": "m",
          "daily": {"nearest_support": 63_739.75, "nearest_resistance": 66_500.0, "major_support": 60_000.0, "major_resistance": 70_000.0, "n_candles": 500},
          "h4": {"nearest_support": 62_006.0, "nearest_resistance": 66_000.0, "major_support": 61_000.0, "major_resistance": 68_000.0, "n_candles": 90}}
    if with_analysis:
        sr["analysis"] = {
            "data_source": {"last_retrieval_utc": "2026-11-17 12:00:00 UTC", "daily_candles": 40, "h4_candles": 90,
                            "latest_daily_candle_utc": "2026-11-17 00:00 UTC", "latest_4h_candle_utc": "2026-11-17 08:00 UTC",
                            "secondary": {"coinbase": "BTC-USD daily", "kraken": "unavailable"}},
            "daily_analysis": {"window": "w", "rebuild_check": {"support": {"matches_existing": True}, "resistance": {"matches_existing": True}},
                               "major_support": {"price": 60_000.0, "distance_pct": 6.9, "source": {"kind": "confirmed_swing"},
                                                 "zone": {"min": 59_900.0, "max": 60_000.0, "n_swings": 2, "score": 3,
                                                          "members": [{"date": "2026-08-01", "price": 59_900.0, "weight": 2}]},
                                                 "reactions": {"ok": True, "total": 3, "independent": 2, "events": [], "tolerance_pct_used": 0.5},
                                                 "volume_at_level": {"density_vs_average": 1.3, "pct_of_profile": 4.0}},
                               "support_zones_detailed": [], "resistance_zones_detailed": []},
            "recent_daily": recent,
            "best_fit": {"ok": True, "atr14_daily": 1500.0, "headline_price_vs_daily_close_pct": 0.0, "config": {"tie_margin": 3.0},
                         "support": bf.rank_side([weak(63_000), strong(60_000)], 64_500, 1500, NOW, True),
                         "resistance": bf.rank_side([weak(66_000)], 64_500, 1500, NOW, False),
                         "headline": {"nearest_support": {"level": 63_739.75, "source": {"source": "candle_fallback", "label": "raw candle fallback"}}}},
        }
    return sr


class TestReport(unittest.TestCase):
    def test_report_has_every_requested_section_and_real_numbers(self):
        t = rp.build_sr_report(_sample_sr(), NOW_FORMING)
        for h in ("1. PRICE AND DATA TIMESTAMPS", "2. DISPLAYED LEVELS", "3. RECENT DAILY LOW / HIGH", "4. DAILY MAJOR ZONES",
                  "5. 4H STRUCTURE", "6. BEST-FIT", "7. CALCULATION SETTINGS", "8. DATA QUALITY"):
            self.assertIn(h, t)
        self.assertIn("$62,006.00", t); self.assertIn("2026-11-15", t); self.assertIn("UNCONFIRMED", t)
        self.assertIn("$63,739.75", t); self.assertIn("INCOMPLETE", t)
        self.assertIn("independent_reactions", t); self.assertIn("SELECTED", t)

    def test_missing_analysis_is_reported_explicitly(self):
        t = rp.build_sr_report(_sample_sr(with_analysis=False), NOW_FORMING)
        self.assertIn("MISSING: recent daily low/high", t); self.assertIn("MISSING: best-fit", t)
        self.assertIn("transparency analysis missing", t)

    def test_empty_and_none_input_do_not_crash(self):
        for bad in (None, {}, {"ok": False, "summary": "down"}):
            t = rp.build_sr_report(bad, NOW_FORMING)
            self.assertIn("8. DATA QUALITY", t)
        self.assertIn("down", rp.build_sr_report({"ok": False, "summary": "down"}, NOW_FORMING))

    def test_stale_failed_and_mismatched_data_are_flagged(self):
        sr = _sample_sr()
        sr["analysis"]["daily_analysis"]["rebuild_check"]["support"]["matches_existing"] = False
        sr["analysis"]["best_fit"]["headline_price_vs_daily_close_pct"] = 2.0
        sr["analysis"]["best_fit"]["support"]["selected_id"] = None
        sr["analysis"]["recent_daily"] = {"error": "ATR14 unavailable"}
        w = rp.collect_warnings(sr, ms(2026, 11, 20))
        joined = "\n".join(w)
        for needle in ("STALE: newest 4h", "do NOT match", "differs from the evidence data", "no best-fit support selected",
                       "recent daily low/high error", "Kraken cross-check unavailable", "is not a confirmed swing"):
            self.assertIn(needle, joined)

    def test_real_provenance_shape_and_zones_on_the_wrong_side_of_price(self):
        sr = _sample_sr()
        da = sr["analysis"]["daily_analysis"]
        da["major_support"] = {"price": None}
        da["rebuild_check"]["support"]["rebuilt"] = 10
        da["support_zones_detailed"] = [{"min": 70_000.0, "max": 70_000.0, "price": 70_000.0, "score": 2, "n_swings": 1,
                                         "members": [{"date": "2026-01-01", "price": 70_000.0, "weight": 2}]}]
        sr["analysis"]["best_fit"]["headline"] = {"nearest_support": {"level": 63_000.0, "source": {"source": "confirmed_swing", "label": "confirmed swing"}}}
        t = rp.build_sr_report(sr, NOW_FORMING)
        self.assertIn("ABOVE current price", t)
        self.assertIn("showing 1 of 10", t)
        self.assertIn("no qualifying zone", t)
        self.assertNotIn("MISSING: Major support", t)
        self.assertNotIn("is not a confirmed swing", "\n".join(rp.collect_warnings(sr, NOW_FORMING)))

    def test_report_does_not_mutate_input(self):
        sr = _sample_sr(); before = copy.deepcopy(sr)
        rp.build_sr_report(sr, NOW_FORMING)
        self.assertEqual(sr, before)


# ── adapter against the real sr_evidence / sr_analysis functions ──────────────────────────────────
def _have_repo():
    try:
        import sr_analysis, sr_evidence, support_resistance  # noqa: F401
        return True
    except Exception:
        return False


@unittest.skipUnless(_have_repo(), "needs the repo's sr_analysis / sr_evidence / support_resistance")
class TestBuildBestFitIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from sr_analysis import volume_profile_from_candles
        cls.start = ms(2025, 6, 1)
        cls.daily = synth(500, DAY, cls.start)
        cls.h4 = synth(180, H4, cls.daily["ts"][-1] - 180 * H4 + DAY)
        cls.now = cls.daily["ts"][-1] + DAY + 3_600_000          # latest daily candle just closed
        cls.price = cls.daily["close"][-1]
        cls.dvp = volume_profile_from_candles(cls.daily["high"], cls.daily["low"], cls.daily["volume"], n_bins=48)
        cls.hvp = volume_profile_from_candles(cls.h4["high"][-90:], cls.h4["low"][-90:], cls.h4["volume"][-90:], n_bins=40)

    def run_bf(self, **kw):
        a = dict(daily=self.daily, h4=self.h4, price=self.price, now_ms=self.now, daily_vp=self.dvp, h4_vp=self.hvp)
        a.update(kw)
        return bf.build_best_fit(**a)

    def test_sides_never_cross_and_selection_is_a_candidate(self):
        r = self.run_bf(cfg={"max_distance_pct": 1.0})   # this single-cycle series has all its swings >20% from price
        self.assertTrue(r["ok"])
        self.assertTrue(r["support"]["candidates"] and r["resistance"]["candidates"])
        self.assertTrue(all(c["price"] < self.price for c in r["support"]["candidates"]))
        self.assertTrue(all(c["price"] > self.price for c in r["resistance"]["candidates"]))
        for side in ("support", "resistance"):
            ids = {c["id"] for c in r[side]["candidates"]}
            self.assertIn(r[side]["selected_id"], ids)

    def test_independent_reactions_never_exceed_recorded_and_events_are_unique(self):
        r = self.run_bf()
        for side in ("support", "resistance"):
            for c in r[side]["candidates"]:
                if c.get("reactions_total") is not None:
                    self.assertLessEqual(c["reactions_independent"], c["reactions_total"])
                keys = [(m["date"], round(m["price"] / (m["price"] * 0.005))) for m in c["members"]]
                self.assertEqual(len(c["members"]), len({(m["date"], m["price"]) for m in c["members"]}))

    def test_swing_confirmed_only_by_the_forming_candle_is_excluded(self):
        d = scenario_daily()
        d["volume"] = [1000.0] * len(d["ts"])
        h4 = None
        r = bf.build_best_fit(d, h4, d["close"][-1], NOW_FORMING)
        prices = [c["price"] for c in r["support"]["candidates"]]
        self.assertFalse(any(abs(p - 62_006) < 1 for p in prices))      # unconfirmed recent low is never a candidate
        self.assertFalse(any(abs(p - 62_006) < 1 for c in r["support"]["candidates"] for p in [m["price"] for m in c["members"]]))

    def test_no_data_returns_error_not_invented_levels(self):
        r = bf.build_best_fit(None, None, None, NOW)
        self.assertFalse(r["ok"]); self.assertTrue(r["error"]); self.assertNotIn("support", r)

    def test_daily_only_still_works(self):
        r = self.run_bf(h4=None, h4_vp=None)
        self.assertTrue(r["ok"])
        self.assertTrue(all("4h" not in c["tfs"] for c in r["support"]["candidates"]))


    def test_multi_candidate_ranking_end_to_end(self):
        from sr_analysis import volume_profile_from_candles as vp
        d = rich(500, DAY, ms(2025, 6, 1)); h = rich(180, H4, d["ts"][-1] - 180 * H4 + DAY)
        now = d["ts"][-1] + DAY + 3_600_000; p = d["close"][-1]
        r = bf.build_best_fit(d, h, p, now, vp(d["high"], d["low"], d["volume"], n_bins=48),
                              vp(h["high"][-90:], h["low"][-90:], h["volume"][-90:], n_bins=40))
        for side in ("support", "resistance"):
            s = r[side]
            self.assertGreaterEqual(s["pool_size"], 3)
            sel = next(c for c in s["candidates"] if c["id"] == s["selected_id"])
            near = next(c for c in s["candidates"] if c["id"] == s["nearest_id"])
            self.assertEqual(near["distance_usd"], min(c["distance_usd"] for c in s["candidates"]))
            top = max(c["total"] for c in s["candidates"] if c["eligible"])
            self.assertGreaterEqual(sel["total"], top - bf.DEFAULT_CFG["tie_margin"] - 1e-9)   # never worse than the tie margin
            if sel is not near:
                self.assertTrue(any(f"${near['price']:,.0f}" in line for line in s["explanation"]))  # explains vs nearest
        self.assertNotEqual(r["resistance"]["selected_id"], r["resistance"]["nearest_id"])      # nearest is not auto-selected

    def test_every_candidate_has_a_role_reversal_reading(self):
        r = self.run_bf(cfg={"max_distance_pct": 1.0})
        for side in ("support", "resistance"):
            for c in r[side]["candidates"]:
                self.assertIn("role_reversal", c["factors"])
                self.assertIsInstance(c["flip_held"], int)

    def test_inputs_not_mutated(self):
        before = copy.deepcopy((self.daily, self.h4))
        self.run_bf()
        self.assertEqual((self.daily, self.h4), before)


# ── display refinement (existing table rows) ──────────────────────────────────────────────────────
class TestDisplayRefinement(unittest.TestCase):
    ROWS = [["Nearest support", "$46,191", "4h"], ["Nearest resistance", "$48,168", "4h"],
            ["Major support", "$42,000", "4h (1d unavailable)"], ["Major resistance", "$66,956", "1d"], ["Last price", "$47,724", "-"]]
    fmt = staticmethod(lambda x: f"${x:,.0f}")

    def sr(self, **kw):
        base = {"price": 47_724.0, "daily": {"major_support": None, "major_resistance": 66_956.0},
                "analysis": {"4h_analysis": {"swing_lows": [{"price": 46_191.0}, {"price": 40_832.87}, {"price": 42_000.0}, {"price": 49_000.0}]}}}
        base.update(kw)
        return base

    def test_lowest_confirmed_4h_swing_below_price_replaces_the_quarter_way_pick(self):
        out = dp.refine_major_rows(self.ROWS, self.sr(), self.fmt)
        row = next(r for r in out if r[0] == "Major support")
        self.assertEqual(row[1], "$40,833")                  # not $42,000; the $49,000 swing is above price and ignored
        self.assertIn("lowest confirmed swing", row[2]); self.assertNotIn("unavailable", row[2])

    def test_other_rows_and_inputs_are_untouched(self):
        before = copy.deepcopy(self.ROWS)
        out = dp.refine_major_rows(self.ROWS, self.sr(), self.fmt)
        self.assertEqual(self.ROWS, before)
        for i in (0, 1, 3, 4):
            self.assertEqual(out[i], before[i])

    def test_daily_that_failed_to_load_keeps_the_existing_row(self):
        out = dp.refine_major_rows(self.ROWS, self.sr(daily=None), self.fmt)
        self.assertEqual(out, self.ROWS)

    def test_daily_major_support_present_is_never_overridden(self):
        sr = self.sr(); sr["daily"]["major_support"] = 41_000.0
        rows = [["Major support", "$41,000", "1d"]]
        self.assertEqual(dp.refine_major_rows(rows, sr, self.fmt), rows)

    def test_no_4h_swings_only_fixes_the_label(self):
        out = dp.refine_major_rows(self.ROWS, self.sr(analysis=None), self.fmt)
        row = next(r for r in out if r[0] == "Major support")
        self.assertEqual(row[1], "$42,000"); self.assertIn("no qualifying daily zone", row[2])

    def test_resistance_fallback_label_is_corrected_too(self):
        rows = [["Major resistance", "$61,000", "4h (1d unavailable)"]]
        out = dp.refine_major_rows(rows, self.sr(), self.fmt)
        self.assertIn("no qualifying daily zone", out[0][2]); self.assertEqual(out[0][1], "$61,000")


# ── user-defined zones (manual order block etc.) ──────────────────────────────────────────────────
def story_daily():
    """Above the zone -> touch cluster -> deviation below (closes back above) -> cluster -> high-volume exit below -> stays below."""
    n, t0 = 110, ms(2026, 6, 1)
    d = {"open": [], "high": [], "low": [], "close": [], "volume": [], "ts": [t0 + i * DAY for i in range(n)]}

    def put(h, l, c, v=1000.0):
        d["open"].append(c); d["high"].append(h); d["low"].append(l); d["close"].append(c); d["volume"].append(v)
    for i in range(n):
        if i < 20: put(66500, 65000, 65800)
        elif i < 26: put(60800, 58200, 59800, 1500)
        elif i < 45: put(64000, 62000, 63000)
        elif i == 45: put(60996, 55130, 60216, 2500)
        elif i < 52: put(62000, 61000, 61500)
        elif i < 60: put(61000, 58000, 59500, 900)
        elif i == 60: put(59640, 50855, 52853, 5200)
        else: put(51500, 46000, 48000 + (i % 5) * 100)
    return d


ZONE = {"name": "OB", "low": 57_900.0, "high": 60_156.0, "note": ""}


class TestUserZones(unittest.TestCase):
    def setUp(self):
        self.d = story_daily(); self.now = self.d["ts"][-1] + DAY + 1000

    def test_order_block_story_is_described_from_the_candles(self):
        z = zn.analyse_zone(ZONE, self.d, self.d["close"][-1], self.now)
        self.assertTrue(z["ok"]); self.assertEqual(z["position"], "below"); self.assertIn("resistance", z["role"])
        self.assertEqual(z["exit"]["date"], "2026-07-31"); self.assertGreaterEqual(z["exit"]["vol_mult"], 5.0)
        self.assertEqual(len(z["deviations"]), 1)
        dev = z["deviations"][0]
        self.assertEqual((dev["type"], dev["date"]), ("below", "2026-07-16")); self.assertAlmostEqual(dev["pct_beyond"], 4.78, places=1)
        self.assertEqual(len(z["clusters"]), 3); self.assertIn("now resistance", z["ui_text"])
        self.assertEqual(z["mid"], (57_900.0 + 60_156.0) / 2)

    def test_price_inside_the_zone_has_no_exit(self):
        d = story_daily(); d["close"][-1] = 59_000.0
        z = zn.analyse_zone(ZONE, d, 59_000.0, self.now)
        self.assertEqual(z["position"], "inside"); self.assertIsNone(z["exit"]); self.assertIn("inside", z["role"])

    def test_the_forming_candle_is_never_treated_as_an_exit(self):
        d = {k: v[:29] for k, v in story_daily().items()}
        for k, v in (("high", 66500), ("low", 65000), ("close", 65800), ("open", 65800), ("volume", 1000.0)):
            d[k][:29] = [v] * 29
        d["ts"] = [ms(2026, 6, 1) + i * DAY for i in range(29)]
        for k, v in (("high", 53000), ("low", 51000), ("close", 52000), ("open", 52000), ("volume", 9000.0)):
            d[k].append(v)
        d["ts"].append(ms(2026, 6, 1) + 29 * DAY)
        z = zn.analyse_zone(ZONE, d, 52_000.0, d["ts"][-1] + 1000)     # last candle still forming
        self.assertEqual(z["position"], "below"); self.assertIsNone(z["exit"]); self.assertIn("no close below it yet", z["role"])

    def test_bad_zone_definitions_are_reported_not_dropped_silently(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "z.json")
            with open(p, "w") as f:
                json.dump({"zones": [{"name": "ok", "low": 1, "high": 2}, {"name": "inverted", "low": 5, "high": 3},
                                     {"name": "nokey", "low": 1}, {"low": "x", "high": 2}]}, f)
            zones, errs = zn.load_zones(p)
            self.assertEqual([z["name"] for z in zones], ["ok"]); self.assertEqual(len(errs), 3)
            self.assertEqual(zn.load_zones(os.path.join(tmp, "missing.json")), ([], []))
            with open(p, "w") as f:
                f.write("{not json")
            self.assertTrue(zn.load_zones(p)[1])

    def test_rows_and_report_lines(self):
        z = zn.analyse_zone(ZONE, self.d, self.d["close"][-1], self.now)
        uz = {"source": "x", "errors": [], "note": "manual", "zones": [z]}
        rows = zn.zone_rows(uz, lambda v: f"${v:,.0f}")
        self.assertTrue(rows[0][0].startswith("Zone (manual): OB")); self.assertIn("$57,900 - $60,156", rows[0][1]); self.assertIn("50% $59,028", rows[0][2])
        text = chr(10).join(zn.report_lines(uz))
        for needle in ("deviation below", "exit: first close below", "role reversal", "touch clusters"):
            self.assertIn(needle, text)
        sr = _sample_sr(); sr["analysis"]["user_zones"] = uz
        full = rp.build_sr_report(sr, NOW_FORMING)
        self.assertIn("7B. USER-DEFINED ZONES", full); self.assertIn("[OB]", full)
        self.assertIn("MISSING: user zones", rp.build_sr_report(_sample_sr(), NOW_FORMING))

    def test_missing_candles_give_an_error_row_not_numbers(self):
        z = zn.analyse_zone(ZONE, None, 50_000.0, self.now)
        self.assertFalse(z["ok"]); self.assertTrue(z["error"])
        self.assertIn("unavailable", zn.zone_rows({"zones": [z]}, str)[0][2])

    def test_input_not_mutated(self):
        before = copy.deepcopy(self.d)
        zn.analyse_zone(ZONE, self.d, self.d["close"][-1], self.now)
        self.assertEqual(self.d, before)


# ── existing calculations unchanged (golden) ──────────────────────────────────────────────────────
def _current_levels():
    import support_resistance as s
    d = synth(500, DAY, ms(2025, 6, 1)); h = synth(180, H4, ms(2026, 9, 1))

    def fake(interval, limit):
        a = d if interval == "1d" else h
        return a["high"][-limit:], a["low"][-limit:], a["close"][-limit:]

    with mock.patch.object(s, "_fetch_ohlc", fake):
        daily = s._daily_levels()
        h4 = s._levels_for_tf("4h", limit=90, left=3, right=3)
    return json.loads(json.dumps({"daily": daily, "h4": h4}))


@unittest.skipUnless(_have_repo(), "needs the repo's support_resistance")
class TestExistingCalculationsUnchanged(unittest.TestCase):
    def test_daily_and_4h_levels_match_golden(self):
        if not os.path.exists(GOLDEN):
            self.skipTest("no golden file: run  python tests/test_sr_recent_bestfit.py --record-golden  on the unmodified code first")
        with open(GOLDEN) as f:
            self.assertEqual(_current_levels(), json.load(f))

    def test_two_candle_confirmation_rule_is_still_two_candles(self):
        import support_resistance as s
        lows = [10, 9, 8, 7, 6, 7, 8, 9, 10]
        highs = [x + 1 for x in lows]
        _, sl = s._swings_hl(highs, lows, left=2, right=2)
        self.assertEqual(sl, [(4, 6)])
        _, sl2 = s._swings_hl(highs[:5], lows[:5], left=2, right=2)    # only ONE candle after the low: not confirmed
        self.assertEqual(sl2, [])

    def test_recent_low_does_not_leak_into_confirmed_nearest_support(self):
        import support_resistance as s
        d = scenario_daily()
        with mock.patch.object(s, "_fetch_ohlc", lambda i, l: (d["high"], d["low"], d["close"])):
            lv = s._daily_levels()
        self.assertNotEqual(lv["nearest_support"], 62_006)       # the unconfirmed low must not become "nearest support"


if __name__ == "__main__":
    if "--record-golden" in sys.argv:
        with open(GOLDEN, "w") as f:
            json.dump(_current_levels(), f, indent=1, sort_keys=True)
        print("wrote", GOLDEN)
    else:
        unittest.main()
