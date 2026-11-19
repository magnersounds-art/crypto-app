"""
test_home_titles.py — Market Overview tile colours on the Home page.

Runs the real 0_home.py headless (streamlit.testing.v1.AppTest) with all network
access replaced by fixtures, then checks the colour of each tile title:

  * directional tiles (Fear & Greed, BTC 24h Change, Total Market Cap, Total Mkt Cap 24h Change):
    title colour == the tile's own value colour (green when positive, red when negative)
  * share / volume statistics (BTC Dominance, Total Crypto Volume): always neutral white
  * mixed readings (BTC up while altcoins are down): neutral tile, individual figures coloured
  * missing data: neutral, never a misleading red/green

Skipped automatically if streamlit is not installed.
"""
import html as htmllib
import re
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "logic"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

GREEN, RED, WHITE = "#39FF14", "#FF3131", "#FFFFFF"
LBL = re.compile(r'class="mt-lbl"[^>]*?style="color:(#[0-9A-Fa-f]{6});"[^>]*>([^<]+)</div>')
VAL = re.compile(r'class="mt-val"[^>]*?style="color:(#[0-9A-Fa-f]{6});"')


class _Resp:
    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._d


def _market(fg, btc_chg, btc_price, dom, mcap, mcap_chg):
    return {
        "fear_greed": {"value": fg, "colour": "#888888", "label": "x" if fg is not None else "Unavailable"},
        "global": {"btc_dominance": dom, "total_mcap": mcap, "mcap_change_24h": mcap_chg, "total_volume": "$98.4B"},
        "btc": {"price": btc_price, "change_24h": btc_chg, "volume_24h": None},
    }


def _run(monkeypatch, market, sector_pct=None, with_news=False):
    import market_data
    import requests
    import feedparser
    import streamlit as st

    st.cache_data.clear()
    monkeypatch.setattr(market_data, "fetch_market_data", lambda: market)

    def fake_get(url, *a, **k):
        if "coins/markets" in url and sector_pct is not None:
            return _Resp([{"id": "solana", "price_change_percentage_24h": sector_pct}])
        raise requests.ConnectionError("blocked in test")

    monkeypatch.setattr(requests, "get", fake_get)

    def fake_parse(*a, **k):
        entries = []
        if with_news:
            for t in ("Bitcoin ETF inflows surge to record", "Ethereum staking demand rises"):
                entries.append(feedparser.FeedParserDict(
                    title=t, link="https://example.com/" + t[:5],
                    published_parsed=time.gmtime()))
        return feedparser.FeedParserDict(bozo=False, entries=entries)

    monkeypatch.setattr(feedparser, "parse", fake_parse)

    at = AppTest.from_file(str(ROOT / "0_home.py"), default_timeout=60)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    html = "\n".join(m.value for m in at.markdown)
    titles, blocks = {}, {}
    for card in html.split('<div class="mt"')[1:]:
        lbl, val = LBL.search(card), VAL.search(card)
        if lbl:
            name = htmllib.unescape(lbl.group(2)).strip()
            # a label can appear twice (key tile + expander); keep the FIRST, record every colour in "_all"
            titles.setdefault(name, (lbl.group(1).upper(), val.group(1).upper() if val else None))
            blocks.setdefault(name, card)
            titles.setdefault("_all:" + name, []).append(lbl.group(1).upper())
    return titles, blocks


def test_bullish_titles_green(monkeypatch):
    t, _ = _run(monkeypatch, _market(70, 2.5, 90000, 55.0, "$3.00T", 1.2), sector_pct=3.0, with_news=True)
    assert t["Fear & Greed"][0] == GREEN
    assert t["BTC 24h Change"][0] == GREEN
    assert t["Total Market Cap"][0] == GREEN
    assert t["Total Mkt Cap 24h Change"][0] == GREEN
    # share / volume statistics are always neutral (white)
    assert t["BTC Dominance"][0] == WHITE
    assert t["Total Crypto Volume"][0] == WHITE


def test_bearish_titles_red(monkeypatch):
    t, _ = _run(monkeypatch, _market(20, -3.1, 80000, 45.0, "$2.50T", -2.0), sector_pct=-4.0)
    assert t["Fear & Greed"][0] == RED
    assert t["BTC 24h Change"][0] == RED
    assert t["Total Market Cap"][0] == RED
    assert t["Total Mkt Cap 24h Change"][0] == RED
    assert t["BTC Dominance"][0] == WHITE   # share statistic — neutral
    assert t["Total Crypto Volume"][0] == WHITE
    # Market Capitalisation repeats "Total Market Cap" as a plain statistic: neutral white, not directional
    assert set(t["_all:Total Market Cap"]) == {RED, WHITE} and t["_all:Total Market Cap"][-1] == WHITE


def test_title_matches_value_colour_on_directional_tiles(monkeypatch):
    t, _ = _run(monkeypatch, _market(70, -1.0, 90000, 55.0, "$3.00T", 0.5), sector_pct=2.0, with_news=True)
    for name in ("Fear & Greed", "BTC 24h Change", "Total Mkt Cap 24h Change"):
        title_c, value_c = t[name]
        assert title_c == value_c, name
    assert t["BTC 24h Change"][0] == RED and t["Total Mkt Cap 24h Change"][0] == GREEN   # mixed market: each its own colour
    assert t["BTC Dominance"][0] == WHITE


def test_mixed_btc_vs_altcoin_is_neutral_with_coloured_figures(monkeypatch):
    t, blocks = _run(monkeypatch, _market(55, 2.5, 90000, 55.0, "$3.00T", 1.2), sector_pct=-3.0)
    assert t["BTC vs Altcoin"][0] == WHITE                      # BTC up, alts down -> neutral tile
    blk = blocks["BTC vs Altcoin"]
    assert GREEN.lower() in blk.lower() and RED.lower() in blk.lower()   # BTC +2.5% green, Alts -3.0% red


def test_missing_data_is_neutral_not_red_or_green(monkeypatch):
    t, _ = _run(monkeypatch, _market(None, None, None, None, None, None), sector_pct=None)
    for name in ("Fear & Greed", "BTC 24h Change", "BTC Dominance", "Total Market Cap", "Total Mkt Cap 24h Change"):
        assert t[name][0] == WHITE, name
