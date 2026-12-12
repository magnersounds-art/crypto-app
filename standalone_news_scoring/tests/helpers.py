"""Shared fixtures.  All data is fictional or generic; no network is used."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

# Fixed clock: tests never depend on the real current time.
NOW = datetime(2026, 11, 20, 12, 0, 0, tzinfo=timezone.utc)

DOMAINS = {
    "CoinDesk": "www.coindesk.com", "Cointelegraph": "cointelegraph.com", "Decrypt": "decrypt.co",
    "The Block": "www.theblock.co", "Bitcoin Magazine": "bitcoinmagazine.com", "CryptoSlate": "cryptoslate.com",
    "NewsBTC": "www.newsbtc.com", "CryptoPotato": "cryptopotato.com", "Reuters": "www.reuters.com",
    "Bloomberg": "www.bloomberg.com", "SEC": "www.sec.gov", "Yahoo Finance": "finance.yahoo.com",
    "U.Today": "u.today", "Mystery Wire": "mystery-wire.example",
}
MISSING = object()


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:70]


def mk(title, source="CoinDesk", minutes_ago=30, link=None, pub_dt=MISSING, **extra):
    """Build an article dict like the existing pipeline's (title/link/source/pub_dt/...)."""
    if link is None:
        dom = DOMAINS.get(source, slugify(source) + ".example")
        link = "https://%s/news/%s-%s" % (dom, slugify(title), slugify(source)[:6])
    if pub_dt is MISSING:
        pub_dt = NOW - timedelta(minutes=minutes_ago)
    d = {"title": title, "link": link, "source": source, "pub_dt": pub_dt}
    d.update(extra)
    return d


def find(stories, text):
    """The single story whose headline or any member article contains ``text``."""
    hits = [s for s in stories if text.lower() in s.headline.lower()
            or any(text.lower() in a["title"].lower() for a in s.articles)]
    assert len(hits) == 1, "expected exactly one story containing %r, found %d: %s" % (
        text, len(hits), [s.headline for s in stories])
    return hits[0]


def pts(story, component):
    return story.components[component].points


# Reusable fictional/generic story sets ---------------------------------------
def etf_approval_articles():
    return [
        mk("SEC approves first spot Bitcoin ETF", "CoinDesk", 30),
        mk("SEC gives green light to spot Bitcoin ETFs in landmark decision", "Cointelegraph", 25),
        mk("Spot Bitcoin ETFs win SEC approval", "Decrypt", 20),
    ]


def binance_hack_articles(count=2):
    arts = [mk("Binance hacked for $300 million in hot wallet exploit", "CoinDesk", 40),
            mk("Binance loses $300 million as hackers drain hot wallet", "The Block", 35)]
    return arts[:count]
