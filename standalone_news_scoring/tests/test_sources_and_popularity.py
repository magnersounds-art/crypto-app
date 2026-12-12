import csv
import os
import tempfile
import unittest

from news_scoring import score_stories, SourceRegistry
from tests.helpers import NOW, mk, find, pts

HACK = "Binance hacked for $300 million in hot wallet exploit"


class TestRegistry(unittest.TestCase):
    def test_default_registry_tiers(self):
        r = SourceRegistry.default()
        self.assertEqual(r.warnings, [])
        cases = {"https://www.sec.gov/x": "P", "https://www.reuters.com/a": "1", "https://www.coindesk.com/a": "2",
                 "https://www.newsbtc.com/a": "3", "https://unknown.example/a": "unknown"}
        for url, tier in cases.items():
            self.assertEqual(r.resolve("", url).tier, tier, url)

    def test_subdomain_and_path_prefix_matching(self):
        r = SourceRegistry.default()
        self.assertEqual(r.resolve("", "https://home.treasury.gov/news").id, "us_treasury")
        self.assertEqual(r.resolve("", "https://ecb.europa.eu/press").id, "ecb")               # longest suffix wins
        self.assertEqual(r.resolve("", "https://www.binance.com/en/support/announcement/x").tier, "P")
        self.assertNotEqual(r.resolve("", "https://www.binance.com/en/blog/x").tier, "P")     # path prefix required

    def test_name_fallback_when_link_is_unusable(self):
        r = SourceRegistry.default()
        self.assertEqual(r.resolve("CoinDesk", "#").id, "coindesk")
        self.assertEqual(r.resolve("Mystery Wire", "#").tier, "unknown")
        self.assertIsNone(r.resolve("", "#").id)

    def test_registry_is_editable_and_changes_scores(self):
        rows = [{"publisher_id": "coindesk", "display_name": "CoinDesk", "tier": "3", "domains": "coindesk.com"}]
        s = score_stories([mk(HACK, "CoinDesk", 30)], now=NOW, registry=SourceRegistry.from_rows(rows))[0]
        self.assertEqual(pts(s, "source_credibility"), 7)
        base = score_stories([mk(HACK, "CoinDesk", 30)], now=NOW)[0]
        self.assertEqual(pts(base, "source_credibility"), 11)

    def test_registry_loads_from_user_csv_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "reg.csv")
            with open(path, "w", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["publisher_id", "display_name", "tier", "domains", "aliases", "group", "review_status", "notes"])
                w.writerow(["acme", "Acme Wire", "1", "acme.example", "Acme", "", "", ""])
            reg = SourceRegistry.from_csv(path)
        s = score_stories([mk(HACK, "Acme", 30, link="https://acme.example/a/b")], now=NOW, registry=reg)[0]
        self.assertEqual(pts(s, "source_credibility"), 13)
        self.assertEqual(s.classification, "BREAKING")        # Tier 1 alone satisfies the source gate

    def test_malformed_rows_skipped_with_warning(self):
        reg = SourceRegistry.from_rows([{"publisher_id": "", "display_name": "X", "tier": "2"},
                                        {"publisher_id": "y", "display_name": "Y", "tier": "9"},
                                        {"publisher_id": "ok", "display_name": "Ok", "tier": "2"},
                                        {"publisher_id": "ok", "display_name": "Ok again", "tier": "2"}])
        self.assertEqual(len(reg.warnings), 3)
        self.assertEqual(list(reg.publishers), ["ok"])

    def test_rss_feed_weights_are_ignored(self):
        low = score_stories([mk(HACK, "CoinDesk", 30, weight=1)], now=NOW)[0]
        high = score_stories([mk(HACK, "CoinDesk", 30, weight=5)], now=NOW)[0]
        self.assertEqual(low.score, high.score)
        self.assertEqual(low.to_dict()["components"], high.to_dict()["components"])

    def test_ownership_group_counts_as_one_publisher(self):
        rows = [{"publisher_id": "a", "display_name": "Outlet A", "tier": "2", "domains": "a.example", "group": "megacorp"},
                {"publisher_id": "b", "display_name": "Outlet B", "tier": "2", "domains": "b.example", "group": "megacorp"}]
        arts = [mk("Binance hacked for $300 million in hot wallet exploit", "Outlet A", 40, link="https://a.example/x"),
                mk("Binance loses $300 million as hackers drain hot wallet", "Outlet B", 35, link="https://b.example/y")]
        s = score_stories(arts, now=NOW, registry=SourceRegistry.from_rows(rows))[0]
        self.assertEqual(s.independent_publishers, 1)
        self.assertEqual(s.same_publisher_duplicates, 1)

    def test_unlisted_publisher_gets_unknown_tier_regardless_of_rankings(self):
        sig = {"Mystery Wire": {"headlines": [HACK], "score": 25.0, "signal_type": "Top Stories"}}
        s = score_stories([mk(HACK, "Mystery Wire", 30)], sig, now=NOW)[0]
        self.assertEqual(pts(s, "source_credibility"), 4)       # ranking appearance adds no credibility


class TestPopularity(unittest.TestCase):
    def sig(self, *sites, score=25.0, headline=HACK):
        return {s: {"headlines": [headline, "Unrelated headline about something else entirely"],
                    "score": score, "signal_type": "Top Stories"} for s in sites}

    def test_popularity_sums_distinct_publishers(self):
        s = score_stories([mk(HACK, "CoinDesk", 30)], self.sig("Yahoo Finance", "The Block"), now=NOW)[0]
        self.assertEqual(s.popularity["score"], 50)
        self.assertEqual(s.popularity["level"], "trending")
        self.assertEqual(len(s.popularity["publishers"]), 2)

    def test_ranking_only_publishers_never_confirm(self):
        arts = [mk(HACK, "CoinDesk", 30)]
        s = score_stories(arts, self.sig("Yahoo Finance", "The Block", "U.Today"), now=NOW)[0]
        self.assertEqual(s.independent_publishers, 1)
        self.assertEqual(pts(s, "independent_confirmation"), 2)
        self.assertNotEqual(s.classification, "BREAKING")       # rankings cannot satisfy the source gate

    def test_popularity_does_not_change_any_importance_component(self):
        arts = [mk(HACK, "CoinDesk", 30)]
        base = score_stories(arts, now=NOW)[0]
        pop = score_stories(arts, self.sig("Yahoo Finance", "The Block", "U.Today", "Decrypt"), now=NOW)[0]
        self.assertEqual(pop.score, base.score)
        self.assertEqual({k: v.points for k, v in pop.components.items()},
                         {k: v.points for k, v in base.components.items()})

    def test_ordinary_story_cannot_become_breaking_via_rankings(self):
        arts = [mk("Coinbase adds support for a new token", "CoinDesk", 30)]
        s = score_stories(arts, self.sig("Yahoo Finance", "The Block", "U.Today", "Decrypt", headline="Coinbase adds support for a new token"), now=NOW)[0]
        self.assertEqual(s.popularity["score"], 100)
        self.assertEqual(s.classification, "TRENDING")

    def test_same_publisher_listed_twice_counts_once(self):
        sigs = {"CoinDesk": {"headlines": [HACK], "score": 25, "signal_type": "Top Stories"},
                "coindesk": {"headlines": [HACK], "score": 20, "signal_type": "Most Read"}}
        s = score_stories([mk(HACK, "Decrypt", 30)], sigs, now=NOW)[0]
        self.assertEqual(s.popularity["score"], 25)

    def test_unmatched_and_malformed_signals_are_safe(self):
        sigs = {"A": "nonsense", "B": {"headlines": "not a list"}, "C": {"headlines": [None, 5, ""], "score": 25},
                "D": {"headlines": [HACK], "score": float("nan"), "signal_type": "x"},
                "E": {"headlines": [HACK], "score": -50}, "F": {"headlines": ["Totally different story about ducks"], "score": 25}}
        s = score_stories([mk(HACK, "CoinDesk", 30)], sigs, now=NOW)[0]
        by_site = {p["site"]: p["points"] for p in s.popularity["publishers"]}
        self.assertEqual(by_site, {"D": 25.0, "E": 0.0})        # NaN -> default, negative -> 0
        self.assertEqual(s.popularity["score"], 25)

    def test_popularity_capped_at_100(self):
        s = score_stories([mk(HACK, "CoinDesk", 30)],
                          self.sig("Yahoo Finance", "The Block", "U.Today", "Decrypt", "Reuters", score=60), now=NOW)[0]
        self.assertEqual(s.popularity["score"], 100)

    def test_unrelated_ranking_headline_does_not_match(self):
        sig = {"Yahoo Finance": {"headlines": ["Bitcoin price prediction: BTC could hit $150K"], "score": 25}}
        s = score_stories([mk(HACK, "CoinDesk", 30)], sig, now=NOW)[0]
        self.assertEqual(s.popularity["score"], 0)


if __name__ == "__main__":
    unittest.main()
