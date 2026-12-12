"""
test_home_sections.py — the Home page, end to end (real 0_home.py, headless, network mocked).

Covers: the seven-category Market Overview (headings, written conclusions, key tiles, collapsed expanders,
TOTAL3 maths), Market Movers (exactly 5 + 5 + trending, market cap shown, no price / 1h), this-week economic
calendar (UK time, links, empty week, source failure), Early Attention (news + cached Trends), API-call
discipline, and graceful degradation when every source is down. Skipped if streamlit / bs4 are not installed.
"""
import html as htmllib
import math
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
pytest.importorskip("bs4")
from streamlit.testing.v1 import AppTest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "logic"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

BLS_HTML = """<table>
<tr><td>Friday, November 6, 2026</td><td>08:30 AM</td><td><strong>Employment Situation</strong> for October 2026</td></tr>
<tr><td>Friday, October 30, 2026</td><td>08:30 AM</td><td><strong>Employment Cost Index</strong> for Third Quarter 2026</td></tr>
</table>"""
BEA_JSON = {"Gross Domestic Product": {"release_dates": ["2026-10-29T12:30:00+00:00"]}}
WED_28_OCT = datetime(2026, 10, 28, 10, 0, tzinfo=timezone.utc)
MON_19_OCT = datetime(2026, 10, 19, 10, 0, tzinfo=timezone.utc)


class _Resp:
    def __init__(self, data=None, text=""):
        self._d, self.text = data, text

    def raise_for_status(self):
        pass

    def json(self):
        return self._d


def _coins():
    gains = [("solana", "Solana", "sol", 9.0), ("sui", "Sui", "sui", 7.5), ("aptos", "Aptos", "apt", 6.0),
             ("near", "NEAR Protocol", "near", 5.0), ("cosmos", "Cosmos Hub", "atom", 4.0),
             ("toncoin", "Toncoin", "ton", 3.0), ("avalanche-2", "Avalanche", "avax", 1.0)]
    losers = [("dogecoin", "Dogecoin", "doge", -8.0), ("pepe", "Pepe", "pepe", -7.0), ("bonk", "Bonk", "bonk", -6.0),
              ("floki", "FLOKI", "floki", -5.0), ("brett", "Brett", "brett", -4.0),
              ("shiba-inu", "Shiba Inu", "shib", -3.0), ("dogwifcoin", "dogwifhat", "wif", -2.0)]
    return [{"id": i, "name": n, "symbol": s, "price_change_percentage_24h": c, "current_price": 1, "total_volume": 1, "market_cap": 1e9 + abs(c)*1e8}
            for i, n, s, c in gains + losers]


import market_data as _md  # noqa: E402

_CLOSES = [88000 + 4000 * math.sin(i / 5) + i * 30 for i in range(90)]
MARKET = {
    "fear_greed": {"value": 60, "colour": "#39FF14", "label": "Greed", "previous": 58, "week_ago": 52},
    "global": {"btc_dominance": 55.0, "eth_dominance": 12.0, "stable_dominance": 7.0,
               "stable_parts": {"USDT": 5.0, "USDC": 2.0},
               "total_mcap": "$3.00T", "mcap_change_24h": 1.2, "total_volume": "$98.4B",
               "total_mcap_raw": 3.0e12, "total_volume_raw": 9.84e10,
               **_md.derive_caps(3.0e12, 55.0, 12.0, 7.0)},
    "btc": {"price": 90000, "change_24h": 2.5, "volume_24h": 5e10},
    "eth": {"price": 3456.0, "change_24h": -1.5, "volume_24h": 2e10},
    "btc_vol_30d": {"current": 5e10, "avg_30d": 4e10, "ratio": 1.25, "label": "Above average",
                    "avg_7d": 4.5e10, "ratio_7d": 1.11, "label_7d": "Near average"},
    "btc_closes": _CLOSES,
}

TRENDING = {"coins": [
    {"item": {"id": f"t{i}", "name": f"Trend{i}", "symbol": f"tr{i}", "score": i - 1,
              "data": {"price": "$0.4321", "market_cap": f"${(10 - i) * 1_234_567_890:,}",
                       "price_change_percentage_24h": {"usd": 5.5 - i, "btc": 1.0}}}}
    for i in range(1, 8)]}

CATEGORY_TITLES = ["Market Direction", "Trading Activity & Volume", "Market Breadth", "Market Capitalisation",
                   "Market Dominance", "Support & Resistance", "Market Sentiment"]
LAST = {}


def _run(monkeypatch, *, now=WED_28_OCT, market=MARKET, coins="default", bls_ok=True, bea_ok=True,
         with_news=True, guard=None, trending=None, entry="0_home.py"):
    import market_data, requests, feedparser
    import home_calendar as hc
    import streamlit as st

    st.cache_data.clear()
    hc._fail_until.clear()
    calls = {"markets": 0, "bls": 0, "bea": 0, "trending": 0, "other": 0}

    monkeypatch.setattr(market_data, "fetch_market_data", lambda: market)

    def fake_get(url, *a, **k):
        if "coins/markets" in url:
            calls["markets"] += 1
            if coins is None:
                raise requests.ConnectionError("down")
            return _Resp(_coins() if coins == "default" else coins)
        if "search/trending" in url:
            calls["trending"] += 1
            if trending is None:
                raise requests.ConnectionError("down")
            return _Resp(trending)
        if "bls.gov" in url:
            calls["bls"] += 1
            if not bls_ok:
                raise requests.ConnectionError("down")
            return _Resp(text=BLS_HTML)
        if "apps.bea.gov" in url:
            calls["bea"] += 1
            if not bea_ok:
                raise requests.ConnectionError("down")
            return _Resp(data=BEA_JSON)
        calls["other"] += 1
        raise requests.ConnectionError("blocked in test")

    monkeypatch.setattr(requests, "get", fake_get)

    feeds = iter(["Solana ETF approval lifts crypto market sentiment",
                  "Solana network activity hits record as crypto rallies",
                  "Bitcoin steadies while traders eye macro data",
                  "Ethereum staking flows climb as crypto adoption grows"] * 4)

    def fake_parse(*a, **k):
        entries = []
        if with_news:
            entries = [feedparser.FeedParserDict(title=next(feeds), link="https://news.example/" + str(time.time_ns()),
                                                 published_parsed=time.gmtime())]
        return feedparser.FeedParserDict(bozo=False, entries=entries)

    monkeypatch.setattr(feedparser, "parse", fake_parse)

    orig = hc.build_expanded_week_calendar
    monkeypatch.setattr(hc, "build_expanded_week_calendar", lambda n=None, **kw: orig(now, **kw))
    # The expanded calendar's extra sources (FOMC, ONS, crypto pages, ...) are not what these Home tests exercise:
    # treat them as loaded-with-nothing so a week can be genuinely "complete" and no test touches the network.
    monkeypatch.setattr(hc, "fetch_source", lambda key: [])

    if guard is not None:
        import trends_core
        monkeypatch.setattr(trends_core, "get_guard", lambda: guard)

    at = AppTest.from_file(str(ROOT / entry), default_timeout=90)
    for _t in ("Market Breadth", "Market Sentiment"):   # lazy categories: render as after a click
        at.session_state[f"lz_loaded_{_t}"] = True
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    html = "\n".join(m.value for m in at.markdown)
    LAST["at"] = at
    return html, calls


def _heads(html):
    found = [htmllib.unescape(h) for h in re.findall(r'class="mo-title">([^<]+)<', html)]
    return [h for h in found if h in CATEGORY_TITLES]


def _text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def _overview(html):
    return html.split('>Market Overview</div>')[1].split('>Market Movers</div>')[0]


def _movers(html):
    return html.split("Market Movers")[1].split("Monitored Coin Breakdown")[0].split("This Week")[0]


# ── seven-category Market Overview ────────────────────────────────────────────
def test_seven_categories_render_in_order_with_exact_headings(monkeypatch):
    html, _ = _run(monkeypatch, trending=TRENDING)
    heads = _heads(html)
    assert heads == CATEGORY_TITLES


def test_app_py_entry_point_routes_home_to_the_new_layout(monkeypatch):
    """The path the browser takes: app.py -> st.navigation -> HOME page. Guards against a layout that exists
    in the file but is not what the application actually shows."""
    html, _ = _run(monkeypatch, trending=TRENDING, entry="app.py")
    heads = _heads(html)
    assert heads == CATEGORY_TITLES
    assert html.count('class="mm"') == 3
    assert "% Major Coins Rising" not in html and "ETH / Stable Dom" not in html     # old 12-tile labels


def test_old_twelve_tile_layout_is_gone(monkeypatch):
    html, _ = _run(monkeypatch, trending=TRENDING)
    ov = _text(htmllib.unescape(_overview(html)))
    for gone in ("News Sentiment", "BTC Price", "ETH Price", "Top Sector", "ETH / Stable Dom", "% Major Coins Rising",
                 "New High", "New Low", "Altcoin Market Cap", "Trending Attention Change"):
        assert gone not in ov, gone
    assert not re.search(r"\b1h\b", ov, re.I)


def test_every_category_has_two_sentences_and_one_or_two_key_tiles(monkeypatch):
    html, _ = _run(monkeypatch, trending=TRENDING)
    ov = _overview(html)
    sums = re.findall(r'class="cat-sum"[^>]*><div>(.*?)</div></div>', ov, re.S)
    assert len(sums) == 7
    for s in sums:
        assert len(re.findall(r"[.!?](?:\s|$)", htmllib.unescape(s))) >= 2, s
    # 7 categories x (2 key tiles + 3-4 expander tiles) = 14 + 27
    assert ov.count('<div class="mt"') == 14 + 27


def test_expanders_are_closed_by_default(monkeypatch):
    html, _ = _run(monkeypatch, trending=TRENDING)
    ov = _overview(html)
    blocks = re.findall(r'<details class="mo-details[^"]*"([^>]*)>', ov)
    assert len(blocks) >= 5, blocks                      # eager categories; lazy ones are preset as loaded
    for attrs in blocks:
        assert " open" not in attrs, attrs                # every dropdown starts closed


def test_expander_metrics_match_the_specification(monkeypatch):
    html, _ = _run(monkeypatch, trending=TRENDING)
    t = _text(htmllib.unescape(_overview(html)))
    for label in (
        "BTC 24h Change", "Total Market Cap", "Total Mkt Cap 24h Change",
        "BTC 24h Volume", "BTC Vol vs 7d Avg", "BTC Vol vs 30d Avg", "Total Crypto Volume",
        "Coins Rising", "Coins Falling", "% Coins Rising", "BTC vs Altcoin",
        "BTC Market Cap", "ETH Market Cap", "TOTAL3 Market Cap",
        "BTC Dominance", "ETH Dominance", "Stablecoin Dominance", "TOTAL3 Dominance",
        "Nearest Support", "Major Support", "Nearest Resistance", "Price Structure",
        "Fear & Greed", "7-Day Sentiment Change", "CoinGecko Trending", "Trending Coin Mkt Data",
    ):
        assert label in t, label


def test_market_cap_and_dominance_values_and_total3_definition(monkeypatch):
    html, _ = _run(monkeypatch, trending=TRENDING)
    t = _text(_overview(html))
    # total 3.00T, BTC 55% = 1.65T, ETH 12% = 360B, TOTAL3 = 3.00T - 1.65T - 0.36T = 990B (stablecoins NOT removed)
    for v in ("$3.00T", "$1.65T", "$360.0B", "$990.0B", "33.0%", "55.0%", "12.0%", "7.0%"):
        assert v in t, v
    # market caps live in Market Capitalisation, never in Dominance
    dom = htmllib.unescape(_overview(html)).split("Market Dominance")[1].split("Support")[0]
    assert "Market Cap" not in _text(dom.split("full analysis")[1] if "full analysis" in dom else dom).replace("total market cap", "")


def test_price_volume_conclusion_is_written_out(monkeypatch):
    html, _ = _run(monkeypatch, trending=TRENDING)
    t = _text(_overview(html))
    assert "stronger buying participation" in t                 # BTC +2.5% on volume 1.11x its 7-day average
    for line in ("Price rising + volume rising = stronger buying participation.",
                 "Price falling + volume rising = stronger selling pressure.",
                 "Price rising + volume falling = weaker rally.",
                 "Price falling + volume falling = selling pressure easing."):
        assert line in t, line


def test_breadth_and_sentiment_conclusions(monkeypatch):
    html, _ = _run(monkeypatch, trending=TRENDING)
    t = htmllib.unescape(_text(_overview(html)))
    assert "7 of 14 monitored coins are rising (50%)" in t and "7 are falling" in t
    assert "BTC is outperforming the average altcoin" in t
    assert "Fear & Greed Index reads 60 (Greed), +8 points from a week ago (52)" in t
    assert "Trend1, Trend2 and Trend3" in t


# ── movers ────────────────────────────────────────────────────────────────────
def test_movers_show_exactly_top5_each(monkeypatch):
    html, calls = _run(monkeypatch)
    mv = _movers(html)
    gain = mv.split("Top 5 Gainers")[1].split("Top 5 Losers")[0]
    lose = mv.split("Top 5 Losers")[1].split("Trending Coins")[0]
    g, l = _text(gain), _text(lose)
    for name, pct in (("Solana", "+9.00%"), ("Sui", "+7.50%"), ("Aptos", "+6.00%"), ("NEAR Protocol", "+5.00%"), ("Cosmos Hub", "+4.00%")):
        assert name in g and pct in g
    assert "Toncoin" not in g and "Avalanche" not in g                  # 6th/7th gainers excluded
    for name, pct in (("Dogecoin", "-8.00%"), ("Pepe", "-7.00%"), ("Bonk", "-6.00%"), ("FLOKI", "-5.00%"), ("Brett", "-4.00%")):
        assert name in l and pct in l
    assert "SOL" in g and "DOGE" in l                                    # tickers shown
    assert "$1.9B" in g and "$1.8B" in l                                 # market cap shown for each coin
    assert calls["markets"] == 1                                         # ONE CoinGecko markets call feeds everything


def test_three_equal_movers_sections_titles_and_content(monkeypatch):
    html, calls = _run(monkeypatch, trending=TRENDING)
    mv = _movers(html)
    assert mv.count('class="mm"') == 3                                   # same card class -> identical size via CSS
    titles = re.findall(r'class="mm-ttl"[^>]*>([^<]+)<', mv)
    assert titles == ["Top 5 Gainers", "Top 5 Losers", "Trending Coins"]
    tr = _text(mv.split("Trending Coins")[1])
    assert tr.count("Trend") == 5                                        # five trending coins
    assert "Trend1" in tr and "$11.1B" in tr and "+4.50%" in tr          # market cap + 24h change
    assert "Trend6" not in tr
    assert "0.4321" not in _text(mv)                                     # trending coin price never shown
    assert not re.search(r"\b1h\b", _text(mv), re.I) and "Trending Attention Change" not in _text(html)
    assert calls["trending"] == 1 and calls["markets"] == 1              # no duplicate API requests


def test_trending_unavailable_is_explained(monkeypatch):
    html, calls = _run(monkeypatch)
    assert "Trending unavailable" in _text(html)
    assert "CoinGecko trending coins are unavailable" in _text(_overview(html))


# ── calendar ──────────────────────────────────────────────────────────────────
def test_calendar_current_week_gdp_in_uk_time_with_links(monkeypatch):
    html, calls = _run(monkeypatch)
    cal = html.split("This Week")[1].split("Early Attention")[0]
    t = _text(cal)
    assert "26 Oct – 1 Nov" in t
    assert "Thursday 29 Oct" in t and "12:30 GMT" in t and "(08:30 EDT)" in t and "US GDP" in t
    assert "Employment" not in t.split("Official sources")[0]            # jobs report is next week, ECI excluded
    assert "https://www.bea.gov/news/schedule" in cal and "Official sources" not in cal   # the GDP event's own source link; footer list removed
    assert calls["bls"] == 1 and calls["bea"] == 1                       # one call per source (single year)


def test_calendar_empty_week_says_so_clearly(monkeypatch):
    html, _ = _run(monkeypatch, now=MON_19_OCT)
    t = _text(html.split("This Week")[1].split("Early Attention")[0])
    assert "No tracked economic or crypto events are scheduled this week." in t


def test_calendar_jobs_report_week(monkeypatch):
    html, _ = _run(monkeypatch, now=datetime(2026, 11, 3, 10, 0, tzinfo=timezone.utc))
    t = _text(html.split("This Week")[1].split("Early Attention")[0])
    assert "Friday 6 Nov" in t and "13:30 GMT" in t and "jobs report" in t and "for October 2026" in t


def test_one_calendar_source_down_is_flagged_not_hidden(monkeypatch):
    html, _ = _run(monkeypatch, bls_ok=False)
    t = _text(html.split("This Week")[1].split("Early Attention")[0])
    assert "US GDP" in t and "Unavailable right now: BLS" in t
    assert "No US CPI" not in t                                          # must not claim "nothing scheduled"


# ── early attention ───────────────────────────────────────────────────────────
def test_early_attention_from_news(monkeypatch):
    html, _ = _run(monkeypatch)
    t = _text(html.split("Early Attention")[1].split("News Stories")[0])
    assert "Solana" in t and "headlines" in t and "outlets" in t


class _Guard:
    def __init__(self):
        self.requests = 0

    def lookup(self, kw, gprop="", **k):
        if kw.lower() == "dogecoin":
            return {"result": {"status": "ok", "sections": {"interest": {
                "state": "ok", "avg7": 70, "avg_period": 40, "n7": 7, "n_period": 30, "last_value": 70}}},
                "age_s": 7200, "stale": False}
        return None

    def request(self, *a, **k):
        self.requests += 1
        raise AssertionError("live Trends request from Home")


def test_early_attention_includes_cached_trends_and_never_requests(monkeypatch):
    g = _Guard()
    html, _ = _run(monkeypatch, guard=g)
    t = _text(html.split("Early Attention")[1].split("News Stories")[0])
    assert "Dogecoin" in t and "Trends 7d avg 70 vs 30d 40" in t and "+75%" in t and "cached 2h ago" in t
    assert g.requests == 0


class _EmptyGuard:
    requests = 0

    def lookup(self, kw, gprop="", **k):
        return None


def test_early_attention_explains_when_nothing_qualifies(monkeypatch):
    html, _ = _run(monkeypatch, with_news=False, guard=_EmptyGuard())
    t = _text(html.split("Early Attention")[1].split("News Stories")[0])
    assert "No sector coin shows rising attention right now." in t
    assert "No Google Trends data is cached yet" in t


# ── everything down ───────────────────────────────────────────────────────────
def test_all_sources_down_page_still_renders_gracefully(monkeypatch):
    empty = {"fear_greed": {"value": None, "colour": "#888", "label": "Unavailable"},
             "global": {"btc_dominance": None, "total_mcap": None, "mcap_change_24h": None, "total_volume": None},
             "btc": {"price": None, "change_24h": None, "volume_24h": None},
             "eth": {"price": None, "change_24h": None, "volume_24h": None}}
    html, _ = _run(monkeypatch, market=empty, coins=None, bls_ok=False, bea_ok=False, with_news=False)
    t = htmllib.unescape(_text(html))
    assert "Market movers unavailable" in t
    assert "Could not confirm this week's schedule" in t
    assert "Early Attention needs the coin list" in t
    for title in CATEGORY_TITLES:                                        # every category still renders, explained
        assert title in t, title
    assert "unavailable" in _text(_overview(html))
    assert "Market Overview" in t and "News Stories" in t                # rest of the page intact


def test_legacy_market_dict_without_new_keys_does_not_crash(monkeypatch):
    legacy = {k: v for k, v in MARKET.items() if k in ("fear_greed", "btc")}
    legacy["global"] = {"btc_dominance": 55.0, "total_mcap": "$3.00T", "mcap_change_24h": 1.2, "total_volume": "$98.4B"}
    html, _ = _run(monkeypatch, market=legacy)
    heads = _heads(html)
    assert heads == CATEGORY_TITLES
