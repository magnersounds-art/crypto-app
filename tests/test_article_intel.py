"""Tests for article_intel. All HTTP is mocked; no live publisher is contacted.

Run:  python -m unittest test_article_intel -v
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from article_intel import integration, worker
from article_intel.collect import main as cli_main, seed_from_rss
from article_intel.collector import MAX_PER_RUN, run_once
from article_intel.entities import extract_entities
from article_intel.extractor import MAX_TEXT_CHARS, extract_article
from article_intel.fetcher import Fetcher
from article_intel.signals import classify_link, detect_signals
from article_intel.store import MAX_ATTEMPTS, ArticleStore, backoff_seconds
from article_intel.urlnorm import normalize_url

T0 = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


def article_html(n=20, extra="", head=""):
    paras = "".join(f"<p>Paragraph {i}: Bitcoin and Solana traders watched the market closely today.</p>"
                    for i in range(n))
    return (f"<html><head><title>Big News</title>{head}</head><body><nav><a href='/x'>menu</a></nav>"
            f"<article><h1>Big News</h1>{paras}{extra}</article><footer>Subscribe to our newsletter</footer>"
            f"</body></html>")


class FakeResp:
    def __init__(self, status=200, body="", headers=None, raise_on_read=None):
        self.status_code = status
        self._body = body.encode() if isinstance(body, str) else body
        self.headers = {"Content-Type": "text/html; charset=utf-8", **(headers or {})}
        self._raise = raise_on_read

    def iter_content(self, chunk_size=1):
        if self._raise:
            raise self._raise
        for i in range(0, len(self._body), chunk_size):
            yield self._body[i:i + chunk_size]

    def close(self):
        pass


class FakeSession:
    """routes: url -> FakeResp | Exception | list of those (consumed in order)."""
    def __init__(self, routes=None):
        self.routes, self.calls = dict(routes or {}), []

    def get(self, url, **kw):
        self.calls.append(url)
        r = self.routes.get(url)
        if isinstance(r, list):
            r = r.pop(0) if len(r) > 1 else r[0]
        if r is None:
            r = FakeResp(404, "") if url.endswith("robots.txt") else FakeResp(404, "nf")
        if isinstance(r, Exception):
            raise r
        return r

    def article_calls(self):
        return [u for u in self.calls if not u.endswith("robots.txt")]


def make_fetcher(routes=None, **kw):
    sleeps = []
    f = Fetcher(FakeSession(routes), min_delay=kw.pop("min_delay", 0), sleep=sleeps.append, **kw)
    f.sleeps = sleeps
    return f


class TmpDbCase(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._d.name, "ai.db")
        self.store = ArticleStore(self.db)

    def tearDown(self):
        self._d.cleanup()

    def queue(self, url="https://news.example.com/a1", **kw):
        item = {"url": url, "title": "Bitcoin rallies", "publisher": "Example", "published_at": T0, **kw}
        self.store.enqueue([item], now=T0)
        return self.store.get_by_url(url)


class UrlNormalisationTests(unittest.TestCase):
    def test_equivalent_urls_collapse(self):
        base = normalize_url("https://example.com/news/a")
        for u in ("http://www.Example.com/news/a/", "https://example.com:443/news/a?utm_source=x&fbclid=1",
                  "https://example.com//news//a#comments", "HTTPS://EXAMPLE.COM/news/a/?ref=rss"):
            self.assertEqual(normalize_url(u), base, u)

    def test_meaningful_query_kept_and_sorted(self):
        self.assertEqual(normalize_url("https://e.com/p?b=2&a=1&utm_medium=z"), "https://e.com/p?a=1&b=2")
        self.assertNotEqual(normalize_url("https://e.com/p?id=1"), normalize_url("https://e.com/p?id=2"))

    def test_invalid_urls(self):
        for u in (None, "", "#", "ftp://e.com/x", "javascript:alert(1)", "not a url", "https://", 5):
            self.assertIsNone(normalize_url(u), u)

    def test_non_default_port_kept(self):
        self.assertEqual(normalize_url("http://e.com:8080/x"), "https://e.com:8080/x")


class ExtractionTests(unittest.TestCase):
    def test_full_article(self):
        ex = extract_article(article_html(), base_url="https://news.example.com/a")
        self.assertEqual(ex.quality, "full")
        self.assertIn("Paragraph 3", ex.text)
        self.assertNotIn("menu", ex.text)
        self.assertNotIn("newsletter", ex.text)
        self.assertEqual(ex.title, "Big News")

    def test_json_ld_body_and_date(self):
        body = "Solana news. " * 60
        html = ('<html><head><script type="application/ld+json">{"@type":"NewsArticle",'
                f'"articleBody":"{body}","datePublished":"2026-10-28T10:00:00+01:00"}}</script></head>'
                "<body><p>x</p></body></html>")
        ex = extract_article(html)
        self.assertEqual(ex.method, "json-ld")
        self.assertEqual(ex.published_at, "2026-10-28T09:00:00Z")

    def test_paywall_is_partial(self):
        html = article_html(20, extra="<p>Subscribe to continue reading this exclusive analysis now.</p>")
        ex = extract_article(html)
        self.assertEqual(ex.quality, "partial")
        self.assertTrue(ex.paywall_detected)

    def test_short_text_is_partial(self):
        self.assertEqual(extract_article(article_html(3)).quality, "partial")

    def test_empty_and_malformed_fall_back_to_summary(self):
        self.assertEqual(extract_article("").quality, "empty")
        self.assertEqual(extract_article("<html><body><div").quality, "empty")
        ex = extract_article("<html><body><script>app()</script></body></html>", rss_summary="<p>Short RSS blurb here</p>")
        self.assertEqual(ex.quality, "rss_summary_only")
        self.assertIn("blurb", ex.text)

    def test_text_capped_at_20000_chars(self):
        ex = extract_article(article_html(600))
        self.assertLessEqual(len(ex.text), MAX_TEXT_CHARS)
        self.assertTrue(ex.truncated)

    def test_links_and_sponsored_markup(self):
        html = article_html(20, extra='<p><a href="/internal">in</a> <a href="https://x.io/?ref=abc" '
                                      'rel="sponsored">Join</a></p>', head='<meta name="sponsored" content="sponsored">')
        ex = extract_article(html, base_url="https://news.example.com/a")
        self.assertTrue(any("x.io" in l["href"] and "sponsored" in l["rel"] for l in ex.links))
        self.assertTrue(any(m["kind"] == "meta_sponsored" for m in ex.markers))


class EntityTests(unittest.TestCase):
    def keys(self, title, text=""):
        return {m.key: m for m in extract_entities(title, text)}

    def test_core_tickers_and_names(self):
        k = self.keys("BTC, ETH and SOL rally", "Crypto markets rose as Solana (SOL) led gains.")
        for key in ("coin:BTC", "coin:ETH", "coin:SOL"):
            self.assertIn(key, k)
        self.assertEqual(k["coin:SOL"].match_basis, "name_paren_ticker")

    def test_common_words_not_tokens(self):
        k = self.keys("ADA compliance", "The DOGE team cut costs near the border; the LINK between crypto and banks; "
                      "ETH Zurich studied it. Please ONE of you act. Use gas wisely, etc.")
        for bad in ("coin:ADA", "coin:DOGE", "coin:LINK", "coin:ETH", "coin:NEAR", "coin:ETC", "coin:GAS"):
            self.assertNotIn(bad, k, bad)

    def test_ambiguous_names_need_cue(self):
        self.assertNotIn("coin:AVAX", self.keys("An Avalanche of complaints hit the stellar team"))
        self.assertIn("coin:AVAX", self.keys("x", "The Avalanche blockchain grew; crypto"))
        self.assertIn("coin:AVAX", self.keys("x", "Avalanche (AVAX) rose"))
        self.assertNotIn("coin:XLM", self.keys("x", "a stellar performance"))

    def test_cashtags(self):
        k = self.keys("x", "Traders pile into $SOL and $WENMOON2; it cost $100 and $5M. $usd stays out.")
        self.assertEqual(k["coin:SOL"].match_basis, "cashtag")
        self.assertEqual(k["token:WENMOON2"].entity_type, "unverified_token")
        self.assertEqual(k["token:WENMOON2"].confidence, "low")
        self.assertFalse([x for x in k if x.startswith("token:USD")])

    def test_allcaps_headline_does_not_create_bare_tickers(self):
        self.assertNotIn("coin:SOL", self.keys("MARKETS SURGE TODAY AS SOL AND ETH CLIMB HIGHER", "crypto"))

    def test_bare_ticker_needs_crypto_context(self):
        self.assertNotIn("coin:SOL", self.keys("Weather", "The SOL was bright over the valley"))

    def test_longest_name_wins(self):
        k = self.keys("x", "Bitcoin Cash surged")
        self.assertIn("coin:BCH", k)
        self.assertNotIn("coin:BTC", k)

    def test_orgs_and_people(self):
        k = self.keys("x", "Coinbase CEO Brian Armstrong said the SEC acted on bitcoin. Meanwhile John Smith said no. "
                      "Vitalik Buterin spoke.")
        for key in ("company:coinbase", "regulator:sec", "person:brian-armstrong", "person:vitalik-buterin",
                    "person:john-smith"):
            self.assertIn(key, k)
        self.assertEqual(k["person:john-smith"].match_basis, "attribution_pattern")
        self.assertNotIn("person:the-block", self.keys("x", "The Block said markets crypto moved"))


class SignalTests(unittest.TestCase):
    def test_stated_vs_inferred_basis(self):
        sig = detect_signals("t", "Sponsored content: join the presale now for 100x gains. Backed by whales.")
        by = {(s["signal_type"], s["basis"]) for s in sig}
        self.assertIn(("sponsored_disclosure", "stated_text"), by)
        self.assertIn(("hype_language", "inferred"), by)
        self.assertIn(("endorsement_or_backing_claim", "inferred"), by)
        self.assertTrue(all(s["confidence"] == "low" for s in sig if s["basis"] == "inferred"))

    def test_plain_news_has_no_signals(self):
        self.assertEqual(detect_signals("Bitcoin rises 2%", "The price rose two percent on Tuesday."), [])

    def test_link_classification(self):
        self.assertIsNone(classify_link("https://news.example.com/x", publisher_domain="example.com") if False else
                          classify_link("https://www.example.com/x", publisher_domain="example.com"))
        self.assertEqual(classify_link("https://exch.com/?ref=ABC123")["link_type"], "referral")
        self.assertNotIn("ABC123", classify_link("https://exch.com/?ref=ABC123")["evidence"])
        self.assertEqual(classify_link("https://bit.ly/3x")["link_type"], "shortened")
        self.assertEqual(classify_link("https://moonpad.xyz/x", "Join presale")["basis"], "inferred")
        self.assertEqual(classify_link("https://a.com/p", rel=["sponsored"])["link_type"], "sponsored_link")
        self.assertEqual(classify_link("https://youtu.be/abc")["link_type"], "youtube")


class FetcherTests(unittest.TestCase):
    URL = "https://news.example.com/a1"
    ROBOTS = "https://news.example.com/robots.txt"

    def test_success(self):
        f = make_fetcher({self.URL: FakeResp(200, article_html())})
        r = f.fetch(self.URL)
        self.assertTrue(r.ok)
        self.assertIn("Paragraph", r.html)

    def test_robots_disallow_blocks_without_fetching_article(self):
        f = make_fetcher({self.ROBOTS: FakeResp(200, "User-agent: *\nDisallow: /"), self.URL: FakeResp(200, "x")})
        r = f.fetch(self.URL)
        self.assertEqual((r.outcome, r.retryable), ("robots_disallowed", False))
        self.assertEqual(f.session.article_calls(), [])

    def test_robots_5xx_is_unavailable_and_retryable(self):
        f = make_fetcher({self.ROBOTS: FakeResp(503, "")})
        r = f.fetch(self.URL)
        self.assertEqual((r.outcome, r.retryable), ("robots_unavailable", True))
        self.assertEqual(f.session.article_calls(), [])

    def test_robots_cached_per_host(self):
        f = make_fetcher({self.URL: FakeResp(200, "<p>x</p>")})
        f.fetch(self.URL)
        f.fetch(self.URL + "2")
        self.assertEqual(f.session.calls.count(self.ROBOTS), 1)

    def test_status_classification(self):
        cases = {403: ("blocked", False), 401: ("blocked", False), 404: ("not_found", False),
                 410: ("not_found", False), 429: ("rate_limited", True), 500: ("server_error", True),
                 400: ("client_error", False)}
        for code, (outcome, retry) in cases.items():
            r = make_fetcher({self.URL: FakeResp(code, "", {"Retry-After": "120"})}).fetch(self.URL)
            self.assertEqual((r.outcome, r.retryable), (outcome, retry), code)
        self.assertEqual(make_fetcher({self.URL: FakeResp(429, "", {"Retry-After": "120"})}).fetch(self.URL).retry_after, 120)

    def test_timeout_and_network_errors_retryable(self):
        r = make_fetcher({self.URL: requests.exceptions.ConnectTimeout("slow")}).fetch(self.URL)
        self.assertEqual((r.outcome, r.retryable), ("timeout", True))
        r = make_fetcher({self.URL: requests.exceptions.ConnectionError("down")}).fetch(self.URL)
        self.assertEqual((r.outcome, r.retryable), ("network_error", True))
        r = make_fetcher({self.URL: FakeResp(200, "x", raise_on_read=requests.exceptions.ReadTimeout("t"))}).fetch(self.URL)
        self.assertEqual((r.outcome, r.retryable), ("timeout", True))

    def test_non_html_and_empty_bodies(self):
        r = make_fetcher({self.URL: FakeResp(200, "%PDF", {"Content-Type": "application/pdf"})}).fetch(self.URL)
        self.assertEqual((r.outcome, r.retryable), ("bad_content", False))
        r = make_fetcher({self.URL: FakeResp(200, "   ")}).fetch(self.URL)
        self.assertEqual(r.outcome, "bad_content")

    def test_size_cap(self):
        r = make_fetcher({self.URL: FakeResp(200, "a" * 500_000)}, max_bytes=100_000).fetch(self.URL)
        self.assertTrue(r.ok and r.truncated)
        self.assertLessEqual(len(r.html), 100_000)

    def test_redirect_is_followed_and_robots_checked_on_target(self):
        target = "https://other.example.org/real"
        f = make_fetcher({self.URL: FakeResp(301, "", {"Location": target}), target: FakeResp(200, "<p>ok</p>")})
        self.assertTrue(f.fetch(self.URL).ok)
        f = make_fetcher({self.URL: FakeResp(301, "", {"Location": target}),
                          "https://other.example.org/robots.txt": FakeResp(200, "User-agent: *\nDisallow: /")})
        self.assertEqual(f.fetch(self.URL).outcome, "robots_disallowed")
        loop = make_fetcher({self.URL: FakeResp(302, "", {"Location": self.URL})})
        self.assertEqual(loop.fetch(self.URL).outcome, "too_many_redirects")

    def test_per_host_pacing(self):
        now = [100.0]
        f = Fetcher(FakeSession({}), min_delay=3.0, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
        f.fetch(self.URL)
        t = now[0]
        f.fetch(self.URL + "2")
        self.assertGreaterEqual(now[0] - t, 3.0)

    def test_invalid_url(self):
        self.assertEqual(make_fetcher().fetch("ftp://x/y").outcome, "invalid_url")


class StoreTests(TmpDbCase):
    def test_duplicate_urls_not_requeued(self):
        urls = ["https://news.example.com/a1", "http://www.news.example.com/a1/?utm_source=tw", "https://news.example.com/a1#x"]
        n = self.store.enqueue([{"url": u, "title": "t"} for u in urls], now=T0)
        self.assertEqual(n, 1)
        self.assertEqual(self.store.enqueue([{"url": urls[0], "title": "t"}], now=T0), 0)
        self.assertEqual(self.store.counts(), {"pending": 1})

    def test_persistence_across_reopen(self):
        row = self.queue()
        run_once(self.store, make_fetcher({row["url"]: FakeResp(200, article_html())}), now=T0)
        reopened = ArticleStore(self.db)
        a = reopened.get_by_url(row["url"])
        self.assertEqual(a["status"], "collected")
        self.assertIn("Paragraph 1", a["text"])
        self.assertIn("coin:BTC", {m["key"] for m in reopened.mentions_for(a["id"])})

    def test_persistence_across_real_process_restart(self):
        row = self.queue()
        run_once(self.store, make_fetcher({row["url"]: FakeResp(200, article_html())}), now=T0)
        code = ("import sys; from article_intel.store import ArticleStore; s=ArticleStore(sys.argv[1]); "
                "print(s.counts().get('collected'), len(s.get_by_url(sys.argv[2])['text'])>200)")
        out = subprocess.run([sys.executable, "-c", code, self.db, row["url"]], capture_output=True, text=True,
                             cwd=ROOT, timeout=60)
        self.assertEqual(out.stdout.strip(), "1 True", out.stderr)

    def test_existing_data_not_reset_on_init(self):
        self.queue()
        ArticleStore(self.db)
        self.assertEqual(self.store.counts(), {"pending": 1})

    def test_backoff_grows_and_honours_retry_after(self):
        self.assertLess(backoff_seconds(1), backoff_seconds(2))
        self.assertEqual(backoff_seconds(1, retry_after=7200), 7200)
        self.assertLessEqual(backoff_seconds(9, retry_after=10 ** 9), 24 * 3600)

    def test_claim_is_exclusive(self):
        for i in range(3):
            self.queue(f"https://news.example.com/a{i}")
        a = self.store.claim_batch(2, T0)
        b = self.store.claim_batch(5, T0)
        self.assertEqual((len(a), len(b)), (2, 1))
        self.assertFalse({r["id"] for r in a} & {r["id"] for r in b})
        # stale lease becomes claimable again
        self.assertEqual(len(self.store.claim_batch(5, T0 + timedelta(hours=1))), 3)

    def test_run_lock(self):
        self.assertTrue(self.store.acquire_run_lock("A", 900, T0))
        self.assertFalse(self.store.acquire_run_lock("B", 900, T0))
        self.assertTrue(self.store.acquire_run_lock("B", 900, T0 + timedelta(hours=1)))
        self.store.release_run_lock("B")
        self.assertTrue(self.store.acquire_run_lock("C", 900, T0))


class CollectorTests(TmpDbCase):
    def test_success_stores_everything_and_is_not_refetched(self):
        extra = ('<p>Visit <a href="https://exch.com/?ref=ZZ9">Exchange</a>. Sponsored content: join the presale, 100x. '
                 'Follow $WENMOON.</p>')
        row = self.queue()
        f = make_fetcher({row["url"]: FakeResp(200, article_html(extra=extra))})
        s = run_once(self.store, f, now=T0)
        self.assertEqual((s["claimed"], s["collected"]), (1, 1))
        a = self.store.get_by_url(row["url"])
        self.assertEqual((a["status"], a["content_quality"]), ("collected", "full"))
        self.assertEqual(a["attempts"], 1)
        keys = {m["key"] for m in self.store.mentions_for(a["id"])}
        self.assertTrue({"coin:BTC", "coin:SOL", "token:WENMOON"} <= keys)
        self.assertEqual(self.store.links_for(a["id"])[0]["link_type"], "referral")
        types = {(x["signal_type"], x["basis"]) for x in self.store.signals_for(a["id"])}
        self.assertIn(("sponsored_disclosure", "stated_text"), types)
        run_once(self.store, f, now=T0 + timedelta(days=2))
        self.assertEqual(len(f.session.article_calls()), 1)

    def test_retry_then_success(self):
        row = self.queue()
        f = make_fetcher({row["url"]: [requests.exceptions.ConnectTimeout("t"), FakeResp(200, article_html())]})
        run_once(self.store, f, now=T0)
        a = self.store.get_by_url(row["url"])
        self.assertEqual(a["status"], "retry")
        self.assertIn("timeout", a["last_error"])
        s = run_once(self.store, f, now=T0 + timedelta(minutes=5))          # backoff not elapsed
        self.assertEqual(s["claimed"], 0)
        s = run_once(self.store, f, now=T0 + timedelta(minutes=20))
        self.assertEqual(s["collected"], 1)
        self.assertEqual(self.store.get_by_url(row["url"])["attempts"], 2)

    def test_retries_exhausted_becomes_failed_with_summary_fallback(self):
        row = self.queue(summary="<p>Solana (SOL) jumps as traders pile in</p>")
        f = make_fetcher({row["url"]: FakeResp(500, "err")})
        t = T0
        for _ in range(MAX_ATTEMPTS + 2):
            run_once(self.store, f, now=t)
            t += timedelta(days=2)
        a = self.store.get_by_url(row["url"])
        self.assertEqual((a["status"], a["attempts"]), ("failed", MAX_ATTEMPTS))
        self.assertEqual(a["content_quality"], "rss_summary_only")
        self.assertIn("coin:SOL", {m["key"] for m in self.store.mentions_for(a["id"])})
        self.assertEqual(len(f.session.article_calls()), MAX_ATTEMPTS)

    def test_permanent_failure_is_not_retried(self):
        for code in (403, 404):
            with self.subTest(code=code):
                row = self.queue(f"https://news.example.com/p{code}")
                f = make_fetcher({row["url"]: FakeResp(code, "no")})
                run_once(self.store, f, now=T0)
                run_once(self.store, f, now=T0 + timedelta(days=30))
                a = self.store.get_by_url(row["url"])
                self.assertEqual((a["status"], a["attempts"], a["http_status"]), ("failed", 1, code))
                self.assertEqual(a["content_quality"], "title_only")
                self.assertEqual(len(f.session.article_calls()), 1)

    def test_robots_disallowed_is_skipped_and_never_fetched(self):
        row = self.queue()
        f = make_fetcher({"https://news.example.com/robots.txt": FakeResp(200, "User-agent: *\nDisallow: /")})
        run_once(self.store, f, now=T0)
        run_once(self.store, f, now=T0 + timedelta(days=9))
        self.assertEqual(self.store.get_by_url(row["url"])["status"], "skipped")
        self.assertEqual(f.session.article_calls(), [])

    def test_missing_content_page_uses_summary(self):
        row = self.queue(summary="<p>Ethereum ETF inflows continue</p>")
        run_once(self.store, make_fetcher({row["url"]: FakeResp(200, "<html><body><div id='app'></div></body></html>")}), now=T0)
        a = self.store.get_by_url(row["url"])
        self.assertEqual((a["status"], a["content_quality"]), ("collected", "rss_summary_only"))

    def test_per_run_cap_is_10(self):
        for i in range(25):
            self.queue(f"https://news.example.com/n{i}")
        f = make_fetcher({})
        s = run_once(self.store, f, limit=50, now=T0)
        self.assertEqual(s["claimed"], MAX_PER_RUN)
        self.assertEqual(self.store.counts().get("pending"), 15)

    def test_syndicated_duplicate_text_linked(self):
        a = self.queue("https://one.example.com/a")
        b = self.queue("https://two.example.org/b")
        same = FakeResp(200, article_html())
        f = make_fetcher({a["url"]: FakeResp(200, article_html()), b["url"]: same})
        run_once(self.store, f, now=T0)
        rows = [self.store.get_by_url(a["url"]), self.store.get_by_url(b["url"])]
        self.assertEqual(sum(1 for r in rows if r["duplicate_of"]), 1)

    def test_locked_run_does_nothing(self):
        self.queue()
        self.store.acquire_run_lock("other", 900, T0)
        s = run_once(self.store, make_fetcher({}), now=T0)
        self.assertTrue(s["locked"])
        self.assertEqual(self.store.counts(), {"pending": 1})


class WorkerAndIntegrationTests(TmpDbCase):
    def tearDown(self):
        worker.stop_background_worker()
        os.environ.pop("ARTICLE_INTEL_WORKER", None)
        integration._last_sig = None
        super().tearDown()

    def test_only_one_worker_despite_repeated_calls(self):
        calls = []
        ts = [worker.start_background_worker(self.db, interval=0.05, initial_delay=0, run_func=lambda: calls.append(1))
              for _ in range(20)]
        self.assertEqual(len({id(t) for t in ts}), 1)
        self.assertEqual(sum(1 for t in threading.enumerate() if t.name == worker.THREAD_NAME), 1)
        time.sleep(0.3)
        self.assertGreaterEqual(len(calls), 1)

    def test_concurrent_starts_make_one_thread(self):
        out = []
        ths = [threading.Thread(target=lambda: out.append(worker.start_background_worker(
            self.db, interval=5, initial_delay=5, run_func=lambda: None))) for _ in range(10)]
        [t.start() for t in ths]
        [t.join() for t in ths]
        self.assertEqual(len({id(t) for t in out}), 1)

    def test_worker_survives_run_errors_and_stops(self):
        def boom():
            raise RuntimeError("x")
        import logging
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        t = worker.start_background_worker(self.db, interval=0.02, initial_delay=0, run_func=boom)
        time.sleep(0.15)
        self.assertTrue(t.is_alive())
        worker.stop_background_worker()
        self.assertFalse(t.is_alive())

    def test_env_disables_worker(self):
        os.environ["ARTICLE_INTEL_WORKER"] = "0"
        self.assertIsNone(worker.start_background_worker(self.db, run_func=lambda: None))

    def test_streamlit_reruns_do_not_requeue(self):
        arts = [{"title": "Bitcoin up", "link": "https://news.example.com/a1?utm_source=x", "source": "Ex",
                 "pub_dt": T0, "category": "General", "summary": "s"},
                {"title": "dup", "link": "https://news.example.com/a1/", "source": "Ex", "pub_dt": T0},
                {"title": "no link", "link": "#", "pub_dt": T0}]
        state = {}
        self.assertEqual(integration.queue_articles_once(arts, state, store=self.store), 1)
        calls = []
        orig = self.store.enqueue
        self.store.enqueue = lambda items, now=None: calls.append(1) or orig(items, now)
        for _ in range(5):                                                   # simulated reruns
            self.assertEqual(integration.queue_articles_once(arts, state, store=self.store), 0)
        self.assertEqual(calls, [])
        arts.append({"title": "new", "link": "https://news.example.com/a2", "pub_dt": T0})
        self.assertEqual(integration.queue_articles_once(arts, state, store=self.store), 1)


class CliTests(TmpDbCase):
    def test_seed_from_rss_uses_window_and_normalises(self):
        csv_path = os.path.join(self._d.name, "rss.csv")
        Path(csv_path).write_text("name,rss_url,category,weight\nEx,https://ex.com/feed,General,5\n")
        now = datetime.now(timezone.utc)
        fresh, old = now - timedelta(hours=2), now - timedelta(hours=50)
        mk = lambda link, dt: {"link": link, "title": "T", "summary": "S", "published_parsed": dt.timetuple()}
        feed = {"entries": [mk("https://ex.com/a?utm_source=z", fresh), mk("https://ex.com/a/", fresh),
                            mk("https://ex.com/old", old), {"link": "https://ex.com/nodate", "title": "x"}]}
        n = seed_from_rss(self.store, csv_path, parse=lambda url: feed)
        self.assertEqual(n, 1)

    def test_main_runs_and_caps_limit(self):
        for i in range(15):
            self.queue(f"https://news.example.com/c{i}")
        rc = cli_main(["--db", self.db, "--limit", "99"], fetcher=make_fetcher({}))
        self.assertEqual(rc, 0)
        self.assertEqual(self.store.counts().get("pending"), 5)


class IsolationTests(unittest.TestCase):
    def test_default_db_is_separate_file(self):
        from article_intel.store import DEFAULT_DB_PATH
        self.assertEqual(DEFAULT_DB_PATH.name, "article_intel.db")
        self.assertNotEqual(DEFAULT_DB_PATH.name, "shill_tracker.db")


if __name__ == "__main__":
    unittest.main()
