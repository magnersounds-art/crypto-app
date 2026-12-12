import json
import unittest
from datetime import datetime, timedelta, timezone

from news_scoring import score_stories, run_scoring, MAX_POINTS
from news_scoring.dates import parse_pub_dt
from news_scoring.events import analyze
from news_scoring.significance import score_significance
from news_scoring.market_impact import score_market_impact
from tests.helpers import NOW, mk, find, pts, etf_approval_articles

NEUTRAL = "Nimbus Exchange halts withdrawals"


class TestDateParsing(unittest.TestCase):
    def check(self, value, status):
        dt, st = parse_pub_dt(value, NOW)
        self.assertEqual(st, status, repr(value))
        self.assertEqual(dt is not None, status == "valid")

    def test_statuses(self):
        self.check(None, "missing")
        self.check("", "missing")
        self.check("   ", "missing")
        self.check("yesterday", "invalid")
        self.check(1700000000, "invalid")
        self.check(float("nan"), "invalid")
        self.check(True, "invalid")
        self.check(["2026-11-20"], "invalid")
        self.check(datetime(2026, 11, 20, 11, 0), "naive_timezone")
        self.check("2026-11-20T11:00:00", "naive_timezone")
        self.check(NOW + timedelta(minutes=6), "future")
        self.check(NOW + timedelta(minutes=5), "valid")             # within tolerance
        self.check("2026-11-20T11:00:00Z", "valid")
        self.check("2026-11-20T12:30:00+01:00", "valid")

    def test_converted_to_utc(self):
        dt, _ = parse_pub_dt("2026-11-20T12:30:00+01:00", NOW)
        self.assertEqual(dt, datetime(2026, 11, 20, 11, 30, tzinfo=timezone.utc))

    def test_now_must_be_timezone_aware(self):
        with self.assertRaises(ValueError):
            score_stories([mk(NEUTRAL)], now=datetime(2026, 11, 20, 12, 0))


class TestRecencyTable(unittest.TestCase):
    def test_boundaries(self):
        table = [(0, 10), (60, 10), (61, 9), (120, 9), (121, 8), (240, 8), (241, 7), (360, 7), (361, 6),
                 (540, 6), (541, 5), (720, 5), (721, 4), (960, 4), (961, 2), (1200, 2), (1201, 1), (1440, 1), (1441, 0)]
        for minutes, expected in table:
            with self.subTest(minutes=minutes):
                s = score_stories([mk(NEUTRAL, minutes_ago=minutes)], now=NOW, include_out_of_window=True)[0]
                self.assertEqual(pts(s, "recency"), expected)

    def test_earliest_time_is_used_so_late_copies_cannot_refresh_a_story(self):
        arts = [mk(NEUTRAL, "CoinDesk", 25 * 60), mk(NEUTRAL, "Decrypt", 10)]
        self.assertEqual(score_stories(arts, now=NOW), [])         # story is 25h old -> excluded
        s = score_stories(arts, now=NOW, include_out_of_window=True)[0]
        self.assertEqual(pts(s, "recency"), 0)

    def test_include_undated_switch(self):
        arts = [mk(NEUTRAL, pub_dt=None)]
        self.assertEqual(len(score_stories(arts, now=NOW)), 1)
        rep = run_scoring(arts, now=NOW, include_undated=False)
        self.assertEqual((len(rep.stories), rep.excluded_undated), (0, 1))

    def test_mixed_valid_and_invalid_dates_use_valid_ones(self):
        arts = [mk("Binance hacked for $300 million in hot wallet exploit", "CoinDesk", pub_dt="junk"),
                mk("Binance loses $300 million as hackers drain hot wallet", "The Block", 30)]
        s = score_stories(arts, now=NOW)[0]
        self.assertEqual(pts(s, "recency"), 10)
        self.assertTrue(any("undated" in u for u in s.uncertainty))


class TestNovelty(unittest.TestCase):
    def test_limitation_flagged_without_history(self):
        s = score_stories([mk(NEUTRAL)], now=NOW)[0]
        self.assertEqual(pts(s, "novelty"), 8)
        self.assertTrue(any("LIMITATION" in e for e in s.components["novelty"].evidence))
        self.assertTrue(any("No history supplied" in u for u in s.uncertainty))

    def test_empty_history_is_treated_as_not_supplied(self):
        self.assertEqual(pts(score_stories([mk(NEUTRAL)], now=NOW, history=[])[0], "novelty"), 8)

    def test_verified_new_story_can_reach_10(self):
        hist = [mk("Orbit Bridge hacked for $250 million", "CoinDesk", 30 * 60)]
        s = score_stories([mk(NEUTRAL)], now=NOW, history=hist)[0]
        self.assertEqual(pts(s, "novelty"), 10)
        self.assertFalse(any("No history supplied" in u for u in s.uncertainty))

    def test_follow_up_scores_above_repeat(self):
        hist = [mk(NEUTRAL, "CoinDesk", 30 * 60)]
        follow = score_stories([mk("Nimbus Exchange files for bankruptcy after halting withdrawals", "CoinDesk", 60)], now=NOW, history=hist)[0]
        repeat = score_stories([mk(NEUTRAL, "Decrypt", 60)], now=NOW, history=hist)[0]
        self.assertGreater(pts(follow, "novelty"), pts(repeat, "novelty"))

    def test_new_amount_counts_as_new_fact(self):
        hist = [mk("Orbit Bridge hacked for $50 million", "CoinDesk", 30 * 60)]
        s = score_stories([mk("Orbit Bridge hack loss rises, hackers took $50 million and more", "CoinDesk", 60)], now=NOW, history=hist)[0]
        self.assertIn(s.components["novelty"].details["status"], ("repeat_no_new_facts", "follow_up_new_facts"))

    def test_recycled_wording_with_history_match_scores_lowest(self):
        hist = [mk(NEUTRAL, "CoinDesk", 30 * 60)]
        s = score_stories([mk("Recap: Nimbus Exchange halts withdrawals", "Decrypt", 60)], now=NOW, history=hist)[0]
        self.assertEqual(pts(s, "novelty"), 1)

    def test_history_items_that_are_the_same_article_are_ignored(self):
        art = mk(NEUTRAL, "CoinDesk", 60)
        s = score_stories([art], now=NOW, history=[dict(art)])[0]
        self.assertEqual(s.components["novelty"].details["status"], "new_verified")

    def test_age_caps(self):
        old = mk("Orbit Bridge hacked for $250 million", "CoinDesk", 30 * 60)
        very_old = mk("Orbit Bridge hacked for $250 million", "CoinDesk", 60 * 60)
        self.assertLessEqual(pts(score_stories([old], now=NOW, include_out_of_window=True)[0], "novelty"), 5)
        self.assertLessEqual(pts(score_stories([very_old], now=NOW, include_out_of_window=True)[0], "novelty"), 2)


class TestBoundsAndEvidence(unittest.TestCase):
    HEADLINES = [
        "SEC approves first spot Bitcoin ETF", "SEC rejects Ethereum ETF application", "Federal Reserve cuts interest rates by 50 basis points",
        "Senate passes landmark crypto market structure bill", "Major exchange Nimbus files for bankruptcy and halts withdrawals",
        "Hackers drain $250 million from Orbit Bridge", "Binance hacked for $300 million", "Tether USDT loses peg as redemptions are halted",
        "Solana network halts after consensus bug", "Ethereum network upgrade goes live on mainnet", "BlackRock buys $2 billion of Bitcoin",
        "Bitcoin ETFs see $1 billion outflows", "Crypto liquidations top $2 billion as Bitcoin falls", "Coinbase adds support for a new token",
        "Bitcoin price prediction: BTC could hit $150K", "Crypto market recap: Bitcoin holds steady", "Bitcoin slips below $60,000",
        "SEC sues Coinbase", "Why is Bitcoin up today?", "Something happened somewhere", "A", "   weird   !!! $$$ 999999999999 trillion",
        "SEC approves first record largest historic landmark spot Bitcoin ETF worth $50 billion",
        "Binance reportedly may hack? sources say it could possibly be hacked, if true",
        "ETH", "Hard fork scheduled for Cardano", "Circle freezes redemptions on USDC after reserve shortfall",
    ]

    def stories(self):
        arts = [mk(t, src, m) for t, src, m in zip(self.HEADLINES, ["Reuters", "CoinDesk", "SEC", "Decrypt"] * 10, range(5, 400, 7))]
        arts.append(mk("SEC approves first spot Bitcoin ETF", "SEC", 6, link="https://www.sec.gov/press/1"))
        return score_stories(arts, now=NOW)

    def test_scores_and_components_always_in_range(self):
        stories = self.stories()
        self.assertGreater(len(stories), 15)
        for s in stories:
            self.assertGreaterEqual(s.score, 0)
            self.assertLessEqual(s.score, 100)
            for name, comp in s.components.items():
                self.assertGreaterEqual(comp.points, 0, name)
                self.assertLessEqual(comp.points, MAX_POINTS[name], name)
                self.assertIsInstance(comp.points, int)
            self.assertEqual(s.score, sum(c.points for c in s.components.values()))

    def test_every_component_has_supporting_evidence(self):
        for s in self.stories():
            for name, comp in s.components.items():
                self.assertTrue(comp.evidence and all(isinstance(e, str) and e for e in comp.evidence), (s.headline, name))
            self.assertTrue(s.explanation.strip())

    def test_maximum_maxima_total_100(self):
        self.assertEqual(sum(MAX_POINTS.values()), 100)
        self.assertEqual(MAX_POINTS, {"significance": 30, "market_impact": 25, "source_credibility": 15,
                                      "independent_confirmation": 10, "novelty": 10, "recency": 10})

    def test_component_caps_applied_to_extreme_headlines(self):
        a = analyze("SEC approves first record largest historic landmark spot Bitcoin ETF worth $50 billion")
        sig = score_significance(a)
        self.assertEqual(sig.points, 30)
        self.assertTrue(any("Clamped" in e for e in sig.evidence))
        a2 = analyze("Federal Reserve cuts rates; Bitcoin and Ethereum ETF liquidations top $5 billion")
        self.assertLessEqual(score_market_impact(a2).points, 25)

    def test_best_possible_story_stays_within_100(self):
        arts = [mk("SEC approves first spot Bitcoin ETF", "SEC", 3, link="https://www.sec.gov/press/1"),
                mk("SEC approves first spot Bitcoin ETF worth $50 billion", "Reuters", 2),
                mk("SEC gives green light to spot Bitcoin ETFs in landmark decision", "Cointelegraph", 2),
                mk("Spot Bitcoin ETFs win SEC approval", "Decrypt", 1)]
        hist = [mk("Orbit Bridge hacked", "CoinDesk", 50 * 60)]
        s = score_stories(arts, now=NOW, history=hist)[0]
        self.assertLessEqual(s.score, 100)
        self.assertGreaterEqual(s.score, 90)
        self.assertEqual(s.classification, "BREAKING")

    def test_routine_caps_per_brief(self):
        for t in ("Bitcoin price prediction: BTC could hit $150K", "Crypto market recap: Bitcoin holds steady",
                  "Bitcoin slips below $60,000", "Why is Bitcoin up today?"):
            with self.subTest(t):
                s = score_stories([mk(t)], now=NOW)[0]
                self.assertTrue(s.routine)
                self.assertLessEqual(pts(s, "significance"), 5)

    def test_speculation_lowers_scores(self):
        firm = score_stories([mk("SEC approves spot Bitcoin ETF")], now=NOW)[0]
        rumour = score_stories([mk("SEC may approve spot Bitcoin ETF, sources say")], now=NOW)[0]
        self.assertLess(pts(rumour, "significance"), pts(firm, "significance"))

    def test_noun_mentions_of_approval_are_not_decisions(self):
        hopes = analyze("Bitcoin ETF approval hopes fade as SEC stays silent")
        self.assertNotIn(hopes.primary.id, ("etf_decision", "regulatory_final"))
        self.assertLess(score_significance(hopes).points, 15)
        odds = analyze("Analysts raise odds of ETF approval after SEC meeting")
        self.assertNotEqual(odds.primary.id, "etf_decision")
        for real in ("SEC approves first spot Bitcoin ETF", "Spot Bitcoin ETFs win SEC approval",
                     "Bitcoin ETFs get SEC approval in historic ruling", "SEC gives green light to spot Bitcoin ETFs",
                     "Hong Kong approves first spot Solana ETF"):
            self.assertEqual(analyze(real).primary.id, "etf_decision", real)

    def test_scheduled_or_future_events_score_below_events_that_happened(self):
        done = analyze("Ethereum network upgrade goes live on mainnet")
        planned = analyze("Ethereum developers schedule network upgrade for March")
        self.assertTrue(planned.cues["speculative"])
        self.assertLess(score_significance(planned).points, score_significance(done).points)
        self.assertLess(score_significance(planned).points, 15)        # a schedule announcement is not HIGH_IMPORTANCE
        self.assertTrue(analyze("SEC will approve spot Bitcoin ETF next month").cues["speculative"])

    def test_executive_order_is_a_government_action(self):
        a = analyze("Trump signs executive order creating strategic Bitcoin reserve")
        self.assertEqual(a.primary.id, "regulatory_final")
        self.assertGreaterEqual(score_significance(a).points, 20)

    def test_month_may_is_not_speculation(self):
        self.assertFalse(analyze("SEC approves spot Bitcoin ETF in May").cues["speculative"])
        self.assertTrue(analyze("SEC May approve spot Bitcoin ETF").cues["speculative"])


class TestOutputContract(unittest.TestCase):
    REQUIRED = ["score", "attention_score", "significance", "market_impact", "source_credibility",
                "independent_confirmation", "novelty", "recency", "classification", "explanation", "components",
                "independent_publishers", "original_publisher", "original_link", "duplicate_article_count",
                "popularity", "entities", "topic", "headline", "uncertainty", "limitations", "articles"]

    def test_required_fields_present_and_json_serialisable(self):
        d = score_stories(etf_approval_articles(), now=NOW)[0].to_dict()
        for key in self.REQUIRED:
            self.assertIn(key, d)
        json.dumps(d)
        for comp in d["components"].values():
            self.assertTrue(comp["evidence"])

    def test_attention_score_alias_is_the_importance_score(self):
        s = score_stories(etf_approval_articles(), now=NOW)[0]
        self.assertEqual(s.attention_score, s.score)
        self.assertEqual(s.to_dict()["attention_score"], s.to_dict()["score"])

    def test_entities_and_topic_use_own_detection(self):
        s = score_stories([mk("SEC approves first spot Bitcoin ETF", entities=["Fake"], topic="Whale Activity")], now=NOW)[0]
        self.assertEqual(s.entities, ["bitcoin", "sec"])
        self.assertEqual(s.topic, "ETF & Institutional")
        self.assertEqual(s.supplied_topic, "Whale Activity")
        self.assertEqual(s.supplied_entities, ["fake"])

    def test_deterministic_and_order_independent(self):
        arts = etf_approval_articles() + [mk("Bitcoin price prediction: BTC could hit $150K", "NewsBTC", 40),
                                         mk("Binance hacked for $300 million in hot wallet exploit", "CoinDesk", 70)]
        first = [s.to_dict() for s in score_stories(arts, now=NOW)]
        again = [s.to_dict() for s in score_stories(arts, now=NOW)]
        shuffled = [s.to_dict() for s in score_stories(list(reversed(arts)), now=NOW)]
        self.assertEqual(first, again)
        key = lambda l: sorted((d["headline"], d["score"], d["classification"]) for d in l)
        self.assertEqual(key(first), key(shuffled))

    def test_input_not_mutated(self):
        arts = etf_approval_articles()
        import copy
        before = copy.deepcopy(arts)
        score_stories(arts, now=NOW)
        self.assertEqual(arts, before)

    def test_bad_inputs_are_skipped_not_fatal(self):
        rep = run_scoring([None, 5, {"title": ""}, {"link": "x"}, {"title": 7}, mk(NEUTRAL)], now=NOW)
        self.assertEqual(len(rep.stories), 1)
        self.assertEqual(len(rep.skipped_inputs), 5)
        self.assertEqual(run_scoring([], now=NOW).stories, [])

    def test_missing_optional_fields(self):
        s = score_stories([{"title": NEUTRAL, "pub_dt": NOW - timedelta(minutes=5)}], now=NOW)[0]
        self.assertEqual(s.independent_publishers, 0)
        self.assertEqual(pts(s, "independent_confirmation"), 0)
        self.assertEqual(pts(s, "source_credibility"), 0)
        self.assertIsNone(s.original_link)


if __name__ == "__main__":
    unittest.main()
