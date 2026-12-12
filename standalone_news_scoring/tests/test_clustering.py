import unittest

from news_scoring import score_stories, Settings, SourceRegistry
from news_scoring.articles import parse_article
from news_scoring.clustering import cluster_articles, relation
from news_scoring.urls import normalize_url, url_slug
from tests.helpers import NOW, mk, find

REG = SourceRegistry.default()


def clusters(*dicts):
    arts = [parse_article(d, i, NOW, REG) for i, d in enumerate(dicts)]
    return cluster_articles(arts, Settings())


def rel(a, b):
    A, B = parse_article(mk(a), 0, NOW, REG), parse_article(mk(b), 1, NOW, REG)
    return relation(A.features, B.features, Settings())


class TestUrlNormalisation(unittest.TestCase):
    def test_tracking_params_and_noise_removed(self):
        base = "https://coindesk.com/policy/story-one"
        for variant in ("https://www.coindesk.com/policy/story-one/?utm_source=x&utm_medium=y&fbclid=abc#top",
                        "http://COINDESK.com//policy//story-one?ref=twitter", "https://coindesk.com/policy/story-one/amp"):
            self.assertEqual(normalize_url(variant), normalize_url(base), variant)

    def test_meaningful_query_kept_and_sorted(self):
        self.assertEqual(normalize_url("https://a.com/p?b=2&a=1&utm_x=1"), "https://a.com/p?a=1&b=2")

    def test_unusable_urls(self):
        for bad in (None, "", "#", "ftp://x.com/a", "not a url", 5):
            self.assertIsNone(normalize_url(bad))

    def test_slug_needs_to_be_distinctive(self):
        self.assertIsNone(url_slug("https://a.com/news/12345"))
        self.assertEqual(url_slug("https://a.com/x/nimbus-exchange-files-for-bankruptcy.html"), "nimbus-exchange-files-for-bankruptcy")


class TestDuplicateDetection(unittest.TestCase):
    def test_identical_urls_with_tracking_cluster(self):
        c = clusters(mk("Alpha story one", link="https://a.com/news/x?utm_source=1"),
                     mk("Completely different words here", "Decrypt", link="https://www.a.com/news/x"))
        self.assertEqual(len(c), 1)

    def test_identical_and_near_identical_headlines(self):
        self.assertEqual(rel("SEC approves spot Bitcoin ETF", "SEC Approves Spot Bitcoin ETF!").verdict, "same")
        self.assertEqual(rel("SEC approves first spot Bitcoin ETF", "SEC approves spot Bitcoin ETFs").verdict, "same")

    def test_rewritten_copies_cluster(self):
        c = clusters(mk("SEC approves first spot Bitcoin ETF"),
                     mk("SEC gives green light to spot Bitcoin ETFs in landmark decision", "Cointelegraph"),
                     mk("Spot Bitcoin ETFs win SEC approval", "Decrypt"))
        self.assertEqual(len(c), 1)
        self.assertEqual(len(c[0].articles), 3)

    def test_compares_against_all_members_not_just_the_first(self):
        a = mk("Atlas Protocol halts network after consensus bug", "CoinDesk", 90)
        b = mk("Atlas network halted; consensus bug leaves validators offline", "Cointelegraph", 80)
        c3 = mk("Atlas validators offline, network halted, bug leaves chain stalled", "Decrypt", 70)
        self.assertEqual(rel(a["title"], c3["title"]).verdict, "different")    # not similar to the first...
        self.assertEqual(len(clusters(a, b, c3)), 1)                            # ...but joins via the second

    def test_article_cannot_join_a_cluster_it_contradicts_via_a_different_member(self):
        # C matches B (B states no amount) but contradicts A ($250M vs $25M): it must NOT join their cluster.
        a = mk("Hackers drain $250 million from Orbit Bridge vaults", "CoinDesk", 90)
        b = mk("Orbit Bridge vaults drained by hackers", "Cointelegraph", 80)
        c3 = mk("Hackers drain $25 million from Orbit Bridge vaults", "Decrypt", 70)
        self.assertEqual(rel(b["title"], c3["title"]).verdict, "same")
        self.assertEqual(rel(a["title"], c3["title"]).verdict, "conflict")
        cl = clusters(a, b, c3)
        self.assertEqual(sorted(len(x.articles) for x in cl), [1, 2])


    def test_cluster_identifies_earliest_original_and_keeps_publishers(self):
        arts = [mk("Spot Bitcoin ETFs win SEC approval", "Decrypt", 20),
                mk("SEC approves first spot Bitcoin ETF", "CoinDesk", 40),
                mk("SEC gives green light to spot Bitcoin ETFs in landmark decision", "Cointelegraph", 30)]
        s = find(score_stories(arts, now=NOW), "ETF")
        self.assertEqual(s.original_publisher, "CoinDesk")
        self.assertIn("coindesk.com", s.original_link)
        self.assertEqual({a["publisher"] for a in s.articles}, {"CoinDesk", "Cointelegraph", "Decrypt"})


class TestFalsePositives(unittest.TestCase):
    def test_same_coin_unrelated_stories_stay_separate(self):
        pairs = [
            ("Bitcoin price prediction: BTC could hit $150K by December", "Bitcoin miners sell record amount ahead of halving"),
            ("Ethereum developers schedule network upgrade for March", "Ethereum price falls as network fees surge"),
            ("Bitcoin ETF approved by regulator", "Ethereum ETF approved by regulator"),
            ("Binance lists Solana", "Binance lists Dogecoin"),
            ("SEC sues Coinbase", "SEC sues Binance"),
        ]
        for a, b in pairs:
            with self.subTest(a=a, b=b):
                self.assertNotEqual(rel(a, b).verdict, "same")

    def test_same_company_different_events_stay_separate(self):
        self.assertNotEqual(rel("Coinbase launches Solana staking", "Coinbase faces SEC lawsuit over staking").verdict, "same")

    def test_different_amounts_are_not_merged(self):
        self.assertNotEqual(rel("Hackers drain $250 million from Orbit Bridge",
                                "Hackers drain $25 million from Orbit Bridge").verdict, "same")
        self.assertEqual(rel("Hackers drain $250 million from Orbit Bridge",
                             "Hackers drain $250M from Orbit Bridge").verdict, "same")

    def test_opposite_developments_are_not_merged(self):
        self.assertNotEqual(rel("SEC approves Bitcoin ETF", "SEC rejects Bitcoin ETF").verdict, "same")
        self.assertNotEqual(rel("Binance halts withdrawals after hack", "Binance resumes withdrawals after hack").verdict, "same")

    def test_sharing_only_a_coin_name_is_not_enough(self):
        self.assertEqual(len(clusters(mk("Bitcoin hits new high"), mk("Bitcoin mining difficulty adjusts", "Decrypt"))), 2)

    def test_unrelated_stories_do_not_pool_confirmation(self):
        arts = [mk("Ethereum developers schedule network upgrade for March", "CoinDesk", 60),
                mk("Ethereum price falls as network fees surge", "Decrypt", 55)]
        for s in score_stories(arts, now=NOW):
            self.assertEqual(s.independent_publishers, 1)


if __name__ == "__main__":
    unittest.main()
