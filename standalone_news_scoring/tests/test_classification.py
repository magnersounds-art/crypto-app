"""Scenario 20: every BREAKING gate, tested independently, plus boundaries."""
import unittest

from news_scoring import classify, score_stories, Settings
from news_scoring import classification as cmod
from tests.helpers import NOW, mk, find, pts, binance_hack_articles

PASSING = dict(significance=28, market_impact=20, novelty=8, is_routine=False,
               independent_publishers=2, top_tier_source=False, popularity_score=0.0)


def c(**over):
    kw = dict(PASSING)
    kw.update(over)
    return classify(**kw)


class TestBreakingGates(unittest.TestCase):
    def test_all_gates_pass_gives_breaking(self):
        r = c()
        self.assertEqual(r.label, "BREAKING")
        self.assertTrue(all(g["passed"] for g in r.breaking_gates.values()))

    def test_significance_gate_fails_alone(self):
        r = c(significance=19)
        self.assertNotEqual(r.label, "BREAKING")
        self.assertEqual([k for k, g in r.breaking_gates.items() if not g["passed"]], ["significance"])

    def test_market_impact_gate_fails_alone(self):
        r = c(market_impact=14)
        self.assertNotEqual(r.label, "BREAKING")
        self.assertEqual([k for k, g in r.breaking_gates.items() if not g["passed"]], ["market_impact"])

    def test_novelty_gate_fails_alone(self):
        r = c(novelty=5)
        self.assertNotEqual(r.label, "BREAKING")
        self.assertEqual([k for k, g in r.breaking_gates.items() if not g["passed"]], ["novelty"])

    def test_not_routine_gate_fails_alone(self):
        r = c(is_routine=True)
        self.assertNotEqual(r.label, "BREAKING")
        self.assertEqual([k for k, g in r.breaking_gates.items() if not g["passed"]], ["not_routine"])
        self.assertNotEqual(r.label, "HIGH_IMPORTANCE")       # routine can never be HIGH either

    def test_source_gate_fails_alone(self):
        r = c(independent_publishers=1, top_tier_source=False)
        self.assertNotEqual(r.label, "BREAKING")
        self.assertEqual([k for k, g in r.breaking_gates.items() if not g["passed"]], ["source_support"])

    def test_source_gate_passes_via_two_publishers_or_top_tier(self):
        self.assertEqual(c(independent_publishers=2, top_tier_source=False).label, "BREAKING")
        self.assertEqual(c(independent_publishers=1, top_tier_source=True).label, "BREAKING")

    def test_boundaries_are_inclusive(self):
        self.assertEqual(c(significance=20, market_impact=15, novelty=6).label, "BREAKING")
        self.assertNotEqual(c(significance=20, market_impact=15, novelty=5).label, "BREAKING")
        self.assertNotEqual(c(significance=20, market_impact=14, novelty=6).label, "BREAKING")
        self.assertNotEqual(c(significance=19, market_impact=15, novelty=6).label, "BREAKING")

    def test_high_score_alone_is_never_breaking(self):
        # The classifier does not even receive the total score.
        import inspect
        self.assertNotIn("score", inspect.signature(classify).parameters)
        self.assertNotEqual(c(significance=19, market_impact=25, novelty=10).label, "BREAKING")


class TestHighAndTrending(unittest.TestCase):
    def test_high_importance_threshold(self):
        base = dict(PASSING, market_impact=0, independent_publishers=1)
        self.assertEqual(classify(**dict(base, significance=15)).label, "HIGH_IMPORTANCE")
        self.assertEqual(classify(**dict(base, significance=14)).label, "GENERAL")
        self.assertEqual(classify(**dict(base, significance=30, is_routine=True)).label, "ROUTINE")

    def test_trending_threshold_boundary(self):
        base = dict(PASSING, significance=3, market_impact=0, independent_publishers=1)
        self.assertEqual(classify(**dict(base, popularity_score=50)).label, "TRENDING")
        self.assertEqual(classify(**dict(base, popularity_score=49.99)).label, "GENERAL")
        self.assertEqual(classify(**dict(base, popularity_score=100, is_routine=True)).label, "TRENDING")

    def test_popularity_cannot_create_breaking_or_high(self):
        base = dict(PASSING, significance=5, market_impact=5, independent_publishers=1)
        self.assertEqual(classify(**dict(base, popularity_score=100)).label, "TRENDING")
        self.assertNotIn(classify(**dict(base, popularity_score=100)).label, ("BREAKING", "HIGH_IMPORTANCE"))

    def test_priority_order(self):
        self.assertEqual(c(popularity_score=100).label, "BREAKING")
        self.assertEqual(c(independent_publishers=1, popularity_score=100).label, "HIGH_IMPORTANCE")


class TestGatesEndToEnd(unittest.TestCase):
    def test_source_gate_end_to_end(self):
        s = score_stories(binance_hack_articles(1), now=NOW)[0]
        self.assertFalse(s.classification_detail["breaking_gates"]["source_support"]["passed"])
        self.assertEqual(s.classification, "HIGH_IMPORTANCE")

    def test_significance_gate_end_to_end(self):
        s = score_stories([mk("Ethereum network upgrade goes live on mainnet", "CoinDesk", 30),
                           mk("Ethereum activates network upgrade", "Decrypt", 25)], now=NOW)[0]
        self.assertFalse(s.classification_detail["breaking_gates"]["significance"]["passed"])

    def test_market_gate_end_to_end(self):
        s = score_stories([mk("Hackers drain $250 million from Orbit Bridge", "CoinDesk", 30),
                           mk("Orbit Bridge hack: $250 million drained by attackers", "Decrypt", 25)], now=NOW)[0]
        self.assertFalse(s.classification_detail["breaking_gates"]["market_impact"]["passed"])

    def test_novelty_gate_end_to_end(self):
        hist = [mk("Binance hacked for $300 million in hot wallet exploit", "Reuters", 30 * 60)]
        arts = binance_hack_articles(2)
        s = score_stories(arts, now=NOW, history=hist)[0]
        self.assertLess(pts(s, "novelty"), 6)
        self.assertFalse(s.classification_detail["breaking_gates"]["novelty"]["passed"])
        self.assertNotEqual(s.classification, "BREAKING")

    def test_tier1_source_alone_satisfies_gate(self):
        s = score_stories([mk("Binance hacked for $300 million in hot wallet exploit", "Reuters", 30)], now=NOW)[0]
        self.assertEqual(s.classification, "BREAKING")
        self.assertEqual(pts(s, "source_credibility"), 13)

    def test_crypto_publishers_alone_need_two(self):
        one = score_stories([mk("Binance hacked for $300 million in hot wallet exploit", "CoinDesk", 30)], now=NOW)[0]
        two = score_stories(binance_hack_articles(2), now=NOW)[0]
        self.assertNotEqual(one.classification, "BREAKING")
        self.assertEqual(two.classification, "BREAKING")

    def test_routine_story_end_to_end_never_breaking_or_high(self):
        s = score_stories([mk("Bitcoin price prediction: BTC could hit $150K", "Reuters", 5),
                           mk("Bitcoin price prediction: BTC could reach $150K soon", "Bloomberg", 4)], now=NOW)[0]
        self.assertNotIn(s.classification, ("BREAKING", "HIGH_IMPORTANCE"))


if __name__ == "__main__":
    unittest.main()
