"""The 20 scenarios required by the project brief (section 9)."""
import unittest
from datetime import timedelta

from news_scoring import score_stories, run_scoring
from tests.helpers import NOW, mk, find, pts, etf_approval_articles, binance_hack_articles


class TestMajorEvents(unittest.TestCase):
    def test_01_major_bitcoin_etf_approval(self):
        st = find(score_stories(etf_approval_articles(), now=NOW), "ETF")
        self.assertEqual(st.classification, "BREAKING")
        self.assertGreaterEqual(pts(st, "significance"), 25)
        self.assertGreaterEqual(pts(st, "market_impact"), 15)
        self.assertEqual(st.independent_publishers, 3)
        self.assertEqual(st.event_class, "etf_decision")

    def test_02_major_regulatory_decision(self):
        arts = [mk("Senate passes landmark crypto market structure bill", "CoinDesk", 50),
                mk("US Senate passes crypto market structure bill in historic vote", "Cointelegraph", 40)]
        st = score_stories(arts, now=NOW)
        self.assertEqual(len(st), 1)
        s = st[0]
        self.assertEqual(s.event_class, "regulatory_final")
        self.assertGreaterEqual(pts(s, "significance"), 20)
        self.assertGreaterEqual(pts(s, "market_impact"), 15)
        self.assertEqual(s.classification, "BREAKING")

    def test_03_major_exchange_insolvency(self):
        arts = [mk("Major exchange Nimbus files for bankruptcy and halts withdrawals", "CoinDesk", 60),
                mk("Nimbus Exchange collapses into bankruptcy as customer withdrawals freeze", "Cointelegraph", 45)]
        s = find(score_stories(arts, now=NOW), "Nimbus")
        self.assertEqual(s.event_class, "exchange_failure")
        self.assertGreaterEqual(pts(s, "significance"), 20)
        self.assertGreaterEqual(pts(s, "market_impact"), 15)
        self.assertEqual(s.classification, "BREAKING")

    def test_04_major_security_exploit_market_wide_and_single_project(self):
        # Exploit of a major exchange: market-wide enough to be BREAKING with 2 publishers.
        s = find(score_stories(binance_hack_articles(2), now=NOW), "Binance")
        self.assertEqual(s.event_class, "security_exploit")
        self.assertGreaterEqual(pts(s, "significance"), 20)
        self.assertEqual(s.classification, "BREAKING")
        # Same-size exploit of one small bridge: significant, but NOT market-wide.
        arts = [mk("Hackers drain $250 million from Orbit Bridge", "CoinDesk", 50),
                mk("Orbit Bridge hack: $250 million drained by attackers", "Cointelegraph", 40)]
        o = find(score_stories(arts, now=NOW), "Orbit")
        self.assertGreaterEqual(pts(o, "significance"), 20)
        self.assertLess(pts(o, "market_impact"), 15)
        self.assertEqual(o.classification, "HIGH_IMPORTANCE")

    def test_05_significant_protocol_upgrade(self):
        arts = [mk("Ethereum network upgrade goes live on mainnet", "CoinDesk", 90),
                mk("Ethereum activates major network upgrade", "Decrypt", 80)]
        s = find(score_stories(arts, now=NOW), "Ethereum")
        self.assertEqual(s.event_class, "protocol_upgrade")
        self.assertGreaterEqual(pts(s, "significance"), 15)
        self.assertEqual(s.classification, "HIGH_IMPORTANCE")


class TestRoutine(unittest.TestCase):
    def test_06_ordinary_bitcoin_price_prediction(self):
        s = score_stories([mk("Bitcoin price prediction: BTC could hit $150K by December")], now=NOW)[0]
        self.assertTrue(s.routine)
        self.assertLessEqual(pts(s, "significance"), 5)
        self.assertEqual(s.classification, "ROUTINE")

    def test_07_routine_market_recap(self):
        s = score_stories([mk("Crypto market recap: Bitcoin and Ether hold steady")], now=NOW)[0]
        self.assertTrue(s.routine)
        self.assertLessEqual(pts(s, "significance"), 5)
        self.assertLessEqual(pts(s, "market_impact"), 5)
        self.assertEqual(s.classification, "ROUTINE")


class TestConfirmation(unittest.TestCase):
    def test_08_syndicated_copies_count_once(self):
        slug = "nimbus-exchange-files-for-bankruptcy-and-halts-withdrawals"
        arts = [
            mk("Nimbus Exchange files for bankruptcy and halts withdrawals", "CoinDesk", 60,
               link="https://www.coindesk.com/business/2026/11/20/" + slug),
            mk("Nimbus Exchange files for bankruptcy and halts withdrawals", "Cointelegraph", 50,
               link="https://cointelegraph.com/news/" + slug),
            mk("Nimbus Exchange files for bankruptcy and halts withdrawals (via CoinDesk)", "Decrypt", 45),
            mk("Nimbus Exchange files for bankruptcy and halts withdrawals", "NewsBTC", 40, syndicated_from="CoinDesk"),
        ]
        s = find(score_stories(arts, now=NOW), "Nimbus")
        self.assertEqual(s.article_count, 4)
        self.assertEqual(s.independent_publishers, 1)
        self.assertEqual(s.syndicated_count, 3)
        self.assertEqual(s.duplicate_article_count, 3)
        self.assertEqual(pts(s, "independent_confirmation"), 2)
        self.assertEqual(s.original_publisher, "CoinDesk")
        self.assertNotEqual(s.classification, "BREAKING")     # one crypto publisher is not enough
        reasons = {a["publisher"]: a["reasons"] for a in s.articles}
        self.assertTrue(any("slug" in r for r in reasons["Cointelegraph"]))
        self.assertTrue(any("attributes" in r for r in reasons["Decrypt"]))
        self.assertTrue(any("syndicated from" in r for r in reasons["NewsBTC"]))

    def test_09_same_publisher_in_rss_and_rankings_not_double_counted(self):
        arts = [mk("Binance hacked for $300 million in hot wallet exploit", "CoinDesk", 40)]
        sig = {"CoinDesk": {"headlines": ["Binance hacked for $300 million in hot wallet exploit"],
                            "score": 25.0, "signal_type": "Top Stories"}}
        base = score_stories(arts, now=NOW)[0]
        withr = score_stories(arts, sig, now=NOW)[0]
        self.assertEqual(withr.independent_publishers, 1)
        self.assertEqual(pts(withr, "independent_confirmation"), pts(base, "independent_confirmation"))
        self.assertEqual(withr.score, base.score)
        self.assertEqual(len(withr.popularity["publishers"]), 1)
        self.assertTrue(withr.popularity["publishers"][0]["also_in_rss"])
        self.assertEqual(withr.popularity["score"], 25)

    def test_10_several_genuinely_independent_publishers(self):
        arts = etf_approval_articles() + [mk("Bitcoin ETFs get SEC approval in historic ruling", "The Block", 15)]
        s = find(score_stories(arts, now=NOW), "ETF")
        self.assertEqual(s.independent_publishers, 4)
        self.assertEqual(pts(s, "independent_confirmation"), 10)
        self.assertEqual(s.confirmation_confidence, "high")
        self.assertEqual(s.duplicate_article_count, 0)

    def test_11_official_primary_source_announcement(self):
        arts = [mk("SEC Approves Spot Bitcoin ETFs", "SEC", 20, link="https://www.sec.gov/news/press-release/2026-123")]
        s = score_stories(arts, now=NOW)[0]
        self.assertEqual(s.primary_source, "U.S. Securities and Exchange Commission")
        self.assertEqual(pts(s, "source_credibility"), 15)
        self.assertEqual(pts(s, "independent_confirmation"), 8)
        self.assertEqual(s.classification, "BREAKING")        # primary source alone satisfies the source gate
        with_press = score_stories(arts + [mk("SEC approves spot Bitcoin ETFs, regulator says", "CoinDesk", 10)], now=NOW)[0]
        self.assertEqual(pts(with_press, "independent_confirmation"), 10)

    def test_19_important_story_with_limited_coverage(self):
        s = score_stories(binance_hack_articles(1), now=NOW)[0]
        self.assertGreaterEqual(pts(s, "significance"), 20)
        self.assertGreaterEqual(pts(s, "market_impact"), 15)
        self.assertEqual(s.independent_publishers, 1)
        self.assertEqual(s.classification, "HIGH_IMPORTANCE")
        gate = s.classification_detail["breaking_gates"]["source_support"]
        self.assertFalse(gate["passed"])
        self.assertTrue(any("not independently confirmed" in u for u in s.uncertainty))


class TestNovelty(unittest.TestCase):
    def test_12_follow_up_with_new_information(self):
        hist = [mk("Nimbus Exchange halts withdrawals", "CoinDesk", 30 * 60)]
        new = [mk("Nimbus Exchange files for bankruptcy after halting withdrawals", "CoinDesk", 60)]
        s = score_stories(new, now=NOW, history=hist)[0]
        self.assertEqual(s.components["novelty"].details["status"], "follow_up_new_facts")
        self.assertEqual(pts(s, "novelty"), 7)

    def test_13_recycled_story_with_no_new_information(self):
        hist = [mk("Nimbus Exchange halts withdrawals", "CoinDesk", 30 * 60)]
        new = [mk("Nimbus Exchange halts withdrawals", "Decrypt", 120)]
        s = score_stories(new, now=NOW, history=hist)[0]
        self.assertEqual(s.components["novelty"].details["status"], "repeat_no_new_facts")
        self.assertEqual(pts(s, "novelty"), 2)
        recycled = score_stories([mk("Recap: Nimbus Exchange halted withdrawals last week", "Decrypt", 120)], now=NOW)[0]
        self.assertLessEqual(pts(recycled, "novelty"), 3)


class TestTimeWindow(unittest.TestCase):
    def test_14_old_story_inside_and_outside_24h_window(self):
        inside = mk("Nimbus Exchange halts withdrawals", "CoinDesk", 23 * 60)
        outside = mk("Orbit Bridge hacked for $250 million", "CoinDesk", 25 * 60)
        default = score_stories([inside, outside], now=NOW)
        self.assertEqual([s.headline for s in default], ["Nimbus Exchange halts withdrawals"])
        self.assertTrue(default[0].in_window)
        self.assertEqual(pts(default[0], "recency"), 1)
        rep = run_scoring([inside, outside], now=NOW)
        self.assertEqual(rep.excluded_out_of_window, 1)
        both = score_stories([inside, outside], now=NOW, include_out_of_window=True)
        o = find(both, "Orbit")
        self.assertFalse(o.in_window)
        self.assertEqual(pts(o, "recency"), 0)
        self.assertLessEqual(pts(o, "novelty"), 5)
        self.assertNotEqual(o.classification, "BREAKING")

    def test_15_missing_publication_dates(self):
        arts = [mk("Binance hacked for $300 million in hot wallet exploit", "CoinDesk", pub_dt=None),
                mk("Binance loses $300 million as hackers drain hot wallet", "The Block", pub_dt=None)]
        s = score_stories(arts, now=NOW)[0]
        self.assertEqual(s.window_status, "unknown_date")
        self.assertEqual(pts(s, "recency"), 0)
        self.assertLessEqual(pts(s, "novelty"), 5)
        self.assertNotEqual(s.classification, "BREAKING")
        self.assertIsNone(s.original_publisher)
        self.assertTrue(any("publication time" in u for u in s.uncertainty))

    def test_16_invalid_publication_dates(self):
        from datetime import datetime
        bad = {"garbage string": "not-a-date", "number": 12345, "naive datetime": datetime(2026, 11, 20, 11, 0),
               "future": NOW + timedelta(hours=3), "bool": True}
        for label, value in bad.items():
            with self.subTest(label):
                s = score_stories([mk("Nimbus Exchange halts withdrawals", "CoinDesk", pub_dt=value)], now=NOW)[0]
                self.assertEqual(pts(s, "recency"), 0)
                self.assertEqual(s.window_status, "unknown_date")
                self.assertLessEqual(pts(s, "novelty"), 5)
        ok = score_stories([mk("Nimbus Exchange halts withdrawals", "CoinDesk",
                               pub_dt="2026-11-20T11:30:00Z")], now=NOW)[0]
        self.assertEqual(pts(ok, "recency"), 10)


class TestSeparationOfConcerns(unittest.TestCase):
    def test_17_unrelated_stories_same_cryptocurrency(self):
        arts = [mk("Ethereum developers schedule network upgrade for March", "CoinDesk", 60),
                mk("Ethereum price falls as network fees surge", "Decrypt", 55),
                mk("Bitcoin ETF approved by regulator", "CoinDesk", 50),
                mk("Ethereum ETF approved by regulator", "Decrypt", 45)]
        self.assertEqual(len(score_stories(arts, now=NOW)), 4)

    def test_18_popular_but_unimportant_story(self):
        title = "Bitcoin price prediction: BTC could hit $150K by December"
        arts = [mk(title, "NewsBTC", 40)]
        sigs = {s: {"headlines": [title], "score": 25.0, "signal_type": "Most Read - 24h"}
                for s in ("CoinDesk", "Cointelegraph", "Decrypt", "CryptoSlate")}
        base = score_stories(arts, now=NOW)[0]
        pop = score_stories(arts, sigs, now=NOW)[0]
        self.assertEqual(pop.popularity["score"], 100)
        self.assertEqual(pop.classification, "TRENDING")      # attention only
        self.assertTrue(pop.routine)
        self.assertLessEqual(pts(pop, "significance"), 5)
        self.assertEqual(pop.score, base.score)                # popularity never moves importance
        for name, comp in pop.components.items():
            self.assertEqual(comp.points, base.components[name].points, name)


if __name__ == "__main__":
    unittest.main()
