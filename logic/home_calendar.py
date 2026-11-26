"""
home_calendar.py — current-week economic + crypto events calendar for the Home page.

Sources (all free, no paid API; official sites first, aggregator optional and supplementary):
  US      BLS   release calendar (HTML)             CPI, PPI, Employment Situation (NFP + unemployment)   [existing]
          BEA   release_dates.json                  GDP, Personal Income & Outlays (PCE / consumer spending) [existing, extended]
          FED   FOMC calendar (HTML)                FOMC meetings / rate decisions
          FED   calendar JSON                       Chair / Powell speeches and testimony
          UST   FiscalData upcoming_auctions API    Treasury note / bond / TIPS auctions
          CENSUS economic-indicators calendar       retail sales, housing, trade
  UK      ONS   release calendar JSON               CPI, GDP, labour market, retail sales
          BoE   upcoming MPC dates (HTML)           MPC rate decisions
  EU      ECB   monetary-policy meeting calendar    rate decisions
  Crypto  official project event pages (JSON-LD), Ethereum Foundation blog feed (mainnet upgrade
          announcements), ethereum/pm GitHub (All Core Devs calls), Bitcoin Core GitHub milestones,
          and CoinMarketCal (OPTIONAL aggregator, only when COINMARKETCAL_API_KEY is set).

Nothing is hard-coded: every date comes from a source at runtime. A time is shown only when the source
provides one, or when the publisher's standing release time is applied (see STANDARD_TIMES, flagged
`time_note="standard"` and marked "std" in the UI). Everything else is shown as "time TBC".
Times are converted to Europe/London with zoneinfo, so GMT/BST and the US/UK DST mismatch weeks are right.

Two entry points: `build_week_calendar()` is the ORIGINAL US-only BLS (CPI, jobs) + BEA (GDP) calendar, preserved
unchanged (it keeps its original parsers, fetchers and output). `build_expanded_week_calendar()` is the additive
expanded calendar (adds PPI, PCE and every source below); the page uses it. Both share the week/DST helpers.

No Streamlit import here: the page wraps fetches in st.cache_data. A failed fetch raises, so the cache
never stores a failure; a small process-wide back-off stops a broken source being hammered on reruns.
"""

from __future__ import annotations

import html as _html
import json
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger(__name__)

UK = ZoneInfo("Europe/London")
ET = ZoneInfo("America/New_York")
CET = ZoneInfo("Europe/Berlin")

BLS_YEAR_URL = "https://www.bls.gov/schedule/{year}/home.htm"
BLS_CPI_URL = "https://www.bls.gov/schedule/news_release/cpi.htm"
BLS_PPI_URL = "https://www.bls.gov/schedule/news_release/ppi.htm"
BLS_EMPSIT_URL = "https://www.bls.gov/schedule/news_release/empsit.htm"
BEA_JSON_URL = "https://apps.bea.gov/API/signup/release_dates.json"
BEA_PAGE_URL = "https://www.bea.gov/news/schedule"
BEA_GDP_KEY = "Gross Domestic Product"
BEA_PCE_KEY = "Personal Income and Outlays"

FOMC_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
FED_CAL_JSON_URL = "https://www.federalreserve.gov/json/calendar.json"
FED_CAL_PAGE_URL = "https://www.federalreserve.gov/newsevents/calendar.htm"
TREASURY_AUCTIONS_API = ("https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/"
                         "upcoming_auctions")
TREASURY_AUCTIONS_PAGE = "https://www.treasurydirect.gov/auctions/upcoming/"
CENSUS_URL = "https://www.census.gov/economic-indicators/calendar-listview.html"
# The old /releasecalendar/data endpoint was retired by ONS (HTTP 404); its replacement is the ONS search API
# (see developer.ons.gov.uk/retirement/aggregatedsearch). Parameters: limit, offset, fromDate, toDate (YYYY-MM-DD).
ONS_JSON_URL = "https://api.beta.ons.gov.uk/v1/search/releases"
ONS_PAGE_URL = "https://www.ons.gov.uk/releasecalendar"
BOE_MPC_URL = "https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates"
ECB_MPC_URL = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
# Nasdaq IPO calendar (monthly JSON behind nasdaq.com/market-activity/ipos). Nasdaq states its expected IPO dates are
# estimates, not official: they are shown as UNCONFIRMED, and an expected PRICING date is never presented as the first trade.
IPO_API_URL = "https://api.nasdaq.com/api/ipo/calendar"
IPO_PAGE_URL = "https://www.nasdaq.com/market-activity/ipos"
IPO_MIN_USD = 100_000_000          # "significant" = at least ~$100M raised; smaller or unvalued deals are omitted
ETH_BLOG_FEED = "https://blog.ethereum.org/feed.xml"
# state=all: an agenda issue is closed after its call, and a call earlier this week must still be shown (as PAST)
ETH_PM_ISSUES = "https://api.github.com/repos/ethereum/pm/issues?state=all&per_page=60"
BTC_CORE_MILESTONES = "https://api.github.com/repos/bitcoin/bitcoin/milestones?state=open&per_page=10"
CMC_API = "https://developers.coinmarketcal.com/v1/events"

SOURCE_LINKS = {                      # BLS / BEA keys kept for backwards compatibility
    "BLS": "https://www.bls.gov/schedule/news_release/",
    "BEA": BEA_PAGE_URL,
    "FED": FOMC_URL,
    "UST": TREASURY_AUCTIONS_PAGE,
    "CENSUS": CENSUS_URL,
    "ONS": ONS_PAGE_URL,
    "BOE": BOE_MPC_URL,
    "ECB": ECB_MPC_URL,
}

TIMEOUT = 15
# Identify ourselves plainly. Override with HOME_CALENDAR_USER_AGENT if a source ever blocks the default.
USER_AGENT = os.getenv("HOME_CALENDAR_USER_AGENT",
                       "Mozilla/5.0 (compatible; CryptoAppHome/1.0; personal dashboard schedule lookup)")

HIGH, MEDIUM, LOW = "HIGH", "MEDIUM", "LOW"
IMPORTANCE_RANK = {HIGH: 0, MEDIUM: 1, LOW: 2}
CATEGORIES = ("US", "UK", "EU", "CRYPTO", "IPO")
IPO_CATEGORY_LABEL = "STOCK MARKET — IPOs & Major Listings"

# BLS names we want. Matching "<name> for <period>" exactly keeps "Employment Situation of Veterans",
# "Employment Cost Index", "Real Earnings", JOLTS etc. out.
_BLS_WANTED = {
    "Consumer Price Index": ("CPI", "US CPI inflation", BLS_CPI_URL),
    "Producer Price Index": ("PPI", "US PPI (producer prices)", BLS_PPI_URL),
    "Employment Situation": ("EMPLOYMENT", "US jobs report: NFP & unemployment", BLS_EMPSIT_URL),
}
_BLS_RELEASE_RE = re.compile(r"^(Consumer Price Index|Producer Price Index|Employment Situation) for (.+)$")

# BEA feed keys -> (kind, title). Matched case-insensitively against the feed's release names.
_BEA_WANTED = {
    BEA_GDP_KEY: ("GDP", "US GDP"),
    BEA_PCE_KEY: ("PCE", "US PCE inflation & consumer spending"),
}

# ORIGINAL BLS table (CPI + jobs report only), used ONLY by the preserved legacy parser further down.
_LEGACY_BLS_WANTED = {
    "Consumer Price Index": ("CPI", "US CPI inflation", BLS_CPI_URL),
    "Employment Situation": ("EMPLOYMENT", "US jobs report (Employment Situation)", BLS_EMPSIT_URL),
}
_LEGACY_BLS_RELEASE_RE = re.compile(r"^(Consumer Price Index|Employment Situation) for (.+)$")

# Publisher standing release times, used ONLY when a source gives a date but no time. Flagged in the
# event (time_note="standard") and shown as "std" in the UI. (hour, minute, tz)
STANDARD_TIMES = {
    "FOMC": (14, 0, ET),                 # FOMC statement, 2:00 pm ET on the second meeting day
    "UK_RATE": (12, 0, UK),              # Bank of England MPC announcement, 12:00 noon UK
    "EU_RATE": (14, 15, CET),            # ECB monetary-policy decision, 14:15 CET/CEST
    "TREASURY_AUCTION": (13, 0, ET),     # Treasury coupon auctions close 1:00 pm ET
}

# Back-off after a failed fetch (seconds), per source key. Process-wide; cleared on success.
FAIL_BACKOFF_S = 600
_fail_until: dict[str, float] = {}

MAX_FUTURE_DAYS = 800           # sanity bound for validation
KIND_DESCRIPTIONS = {
    "CPI": "Headline consumer inflation; a key driver of interest-rate expectations.",
    "PPI": "Producer-price inflation; an early read on pipeline price pressure.",
    "EMPLOYMENT": "Monthly jobs data: payrolls, unemployment rate and wages.",
    "GDP": "Official estimate of economic growth.",
    "PCE": "The Fed's preferred inflation gauge, plus household income and spending.",
    "RETAIL": "Retail sales: a read on consumer demand.",
    "HOUSING": "Housing-market activity data.",
    "TRADE": "Trade balance: imports and exports of goods and services.",
    "FOMC": "Federal Reserve interest-rate decision and policy statement.",
    "FED_SPEECH": "Federal Reserve Chair appearance; watch for policy signals.",
    "TREASURY_AUCTION": "Treasury auction; demand and yields can move rates markets.",
    "RATE_DECISION": "Central-bank interest-rate decision.",
}


class SourceUnavailable(Exception):
    """A schedule source could not be loaded (network, block, or unreadable page)."""


# ── fetching ──────────────────────────────────────────────────────────────────
def _guarded(key, fn):
    now = time.monotonic()
    if now < _fail_until.get(key, 0):
        raise SourceUnavailable(f"{key} schedule recently failed to load; retrying shortly")
    try:
        out = fn()
    except SourceUnavailable:
        _fail_until[key] = now + FAIL_BACKOFF_S
        raise
    except Exception as e:                       # network, HTTP status, parse…
        _fail_until[key] = now + FAIL_BACKOFF_S
        raise SourceUnavailable(f"{key} schedule could not be loaded ({type(e).__name__})") from e
    _fail_until.pop(key, None)
    return out


def _get(url, http_get=None, *, params=None, headers=None):
    """GET with our UA + timeout. `http_get` is resolved at call time so tests can mock it."""
    getter = http_get or requests.get
    h = {"User-Agent": USER_AGENT}
    h.update(headers or {})
    kw = {"headers": h, "timeout": TIMEOUT}
    if params:
        kw["params"] = params
    r = getter(url, **kw)
    r.raise_for_status()
    return r


def _json_body(r):
    """Parse a JSON response, tolerating a UTF-8 byte-order mark (the Fed's calendar.json starts with one, which
    makes response.json() / json.loads() raise 'Unexpected UTF-8 BOM')."""
    raw = getattr(r, "content", None)
    if isinstance(raw, (bytes, bytearray)) and raw:
        return json.loads(bytes(raw).decode("utf-8-sig"))
    text = getattr(r, "text", None)
    if isinstance(text, str) and text:
        return json.loads(text.lstrip("\ufeff"))
    return r.json()


# ── event model ───────────────────────────────────────────────────────────────
def _event(kind, title, detail, start_utc, source, url, **extra):
    """Build an event dict. The first six arguments are the original signature (BLS/BEA still use it).

    Timed events carry `start_utc` (aware, UTC). Date-only events carry `event_date` (+ optional
    `end_date`) and start_utc=None. `confirmed` is False for provisional / estimated dates."""
    ev = {"kind": kind, "title": title, "detail": detail, "start_utc": start_utc, "source": source,
          "url": url, "category": "US", "importance": None, "markets": None, "confirmed": True,
          "event_date": None, "end_date": None, "location": "", "description": "",
          "time_note": "", "source_type": "official", "symbols": []}
    ev.update(extra)
    if not ev["description"]:
        ev["description"] = KIND_DESCRIPTIONS.get(kind, "")
    if ev["importance"] is None:
        ev["importance"] = rate_importance(ev)
    if ev["markets"] is None:
        ev["markets"] = affected_markets(ev)
    return ev


def _local_to_utc(d: date, hour: int, minute: int, tz) -> datetime:
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=tz).astimezone(timezone.utc)


def _standard_time_event(std_key, kind, title, d, source, url, **extra):
    h, m, tz = STANDARD_TIMES[std_key]
    return _event(kind, title, extra.pop("detail", ""), _local_to_utc(d, h, m, tz), source, url,
                  time_note="standard", **extra)


def _dated_event(kind, title, d, source, url, **extra):
    """Date-only event (time not provided by the source)."""
    return _event(kind, title, extra.pop("detail", ""), None, source, url, event_date=d, **extra)


# ── importance + affected markets ─────────────────────────────────────────────
_MAJOR_SYMBOLS = {"BTC", "ETH", "SOL", "XRP", "BNB", "ADA", "AVAX", "DOT", "LINK"}
_MAJOR_CONF_RE = re.compile(
    r"breakpoint|devcon|ethcc|ethdenver|eth ?global|bitcoin (?:20\d\d|conference)|consensus|token2049|"
    r"permissionless|korea blockchain week|bitcoin 20\d\d", re.I)
_UPGRADE_RE = re.compile(r"hard ?fork|mainnet|network upgrade|protocol upgrade|upgrade|halving|activation", re.I)
_TESTNET_RE = re.compile(r"testnet|devnet|sepolia|holesky|hoodi|goerli", re.I)
_COMMUNITY_RE = re.compile(r"meetup|hackathon|workshop|webinar|\bama\b|community|office hours|dev call|"
                           r"all core devs|call #", re.I)
_CONF_RE = re.compile(r"conference|summit|breakpoint|devcon|ethcc|expo|congress|blockchain week|"
                      r"\bcon\b|forum|festival", re.I)
_ANNOUNCE_RE = re.compile(r"launch|listing|release|announce|airdrop|token|unlock|partnership|integration|"
                          r"migration|snapshot", re.I)

_PROJECT_SYMBOLS = [
    (re.compile(r"\bsolana\b|\bsol\b", re.I), "SOL"), (re.compile(r"\bethereum\b|\bether\b|\beth\b", re.I), "ETH"),
    (re.compile(r"\bbitcoin\b|\bbtc\b", re.I), "BTC"), (re.compile(r"\bxrp\b|\bripple\b", re.I), "XRP"),
    (re.compile(r"\bcardano\b|\bada\b", re.I), "ADA"), (re.compile(r"\bavalanche\b|\bavax\b", re.I), "AVAX"),
    (re.compile(r"\bpolkadot\b", re.I), "DOT"), (re.compile(r"\bchainlink\b", re.I), "LINK"),
    (re.compile(r"\bbnb\b|\bbinance\b", re.I), "BNB"),
]


def symbols_in(text: str) -> list[str]:
    out = []
    for rx, sym in _PROJECT_SYMBOLS:
        if rx.search(text or "") and sym not in out:
            out.append(sym)
    return out


def classify_crypto_kind(title: str) -> str:
    """Keyword classification of a crypto event title -> UPGRADE / TESTNET / CONFERENCE / COMMUNITY /
    ANNOUNCEMENT / EVENT."""
    t = title or ""
    if _TESTNET_RE.search(t):
        return "TESTNET"
    if _MAJOR_CONF_RE.search(t):
        return "CONFERENCE"
    if re.search(r"meetup|hackathon|workshop|webinar", t, re.I):
        return "COMMUNITY"
    if _CONF_RE.search(t):
        return "CONFERENCE"
    if _UPGRADE_RE.search(t):
        return "UPGRADE"
    if _COMMUNITY_RE.search(t):
        return "COMMUNITY"
    if _ANNOUNCE_RE.search(t):
        return "ANNOUNCEMENT"
    return "EVENT"


def rate_importance(ev) -> str:
    """HIGH: central-bank decisions, CPI, NFP, major upgrades / conferences.
    MEDIUM: GDP, PCE, PPI, retail, Chair speeches, major announcements, 10Y/30Y auctions.
    LOW: smaller conferences, minor announcements, community events, housing/trade, other auctions."""
    kind, cat = ev.get("kind", ""), ev.get("category", "US")
    title = ev.get("title", "")
    if cat == "IPO":                                          # by size of the raise
        v = ev.get("value_usd") or 0
        return HIGH if v >= 1_000_000_000 else MEDIUM if v >= 500_000_000 else LOW
    if cat != "CRYPTO":
        if kind in ("FOMC", "RATE_DECISION", "CPI"):
            return HIGH
        if kind == "EMPLOYMENT":
            return HIGH if cat == "US" else MEDIUM          # NFP is HIGH; UK labour market is MEDIUM
        if kind in ("GDP", "PCE", "PPI", "RETAIL", "FED_SPEECH", "CENTRAL_BANK_SPEECH"):
            return MEDIUM
        if kind == "TREASURY_AUCTION":
            return MEDIUM if re.search(r"\b(10|30)-?\s?year", title, re.I) else LOW
        return LOW
    syms = set(ev.get("symbols") or []) | set(symbols_in(title))
    major = bool(syms & _MAJOR_SYMBOLS)
    if kind == "UPGRADE":
        return HIGH if (major and ev.get("confirmed", True)) else MEDIUM
    if kind == "RELEASE":                                    # e.g. Bitcoin Core release target
        return MEDIUM if major else LOW
    if kind == "CONFERENCE":
        return HIGH if _MAJOR_CONF_RE.search(title) else LOW
    if kind == "ANNOUNCEMENT":
        return MEDIUM if major else LOW
    return LOW                                               # testnets, dev calls, community, other


def affected_markets(ev) -> list[str]:
    cat, kind = ev.get("category", "US"), ev.get("kind", "")
    if cat == "CRYPTO":
        syms = list(ev.get("symbols") or []) or symbols_in(ev.get("title", ""))
        return syms[:4]
    if cat == "US":
        if kind == "TREASURY_AUCTION":
            return ["US yields", "USD"]
        if kind in ("HOUSING", "TRADE"):
            return ["USD", "US equities"]
        return ["USD", "US yields", "US equities", "BTC", "ETH"]
    if cat == "UK":
        return ["GBP", "Gilts", "FTSE"]
    if cat == "EU":
        return ["EUR", "Bunds", "DAX"]
    return []


# ── validation + dedupe ───────────────────────────────────────────────────────
def validate_event(ev, now: datetime | None = None) -> str | None:
    """Return None if the event is acceptable, else a short reason it was rejected."""
    now = now or datetime.now(timezone.utc)
    if not (ev.get("title") or "").strip():
        return "missing title"
    url = ev.get("url") or ""
    if not re.match(r"^https?://[^\s]+$", url):
        return "missing or invalid source link"
    if not ev.get("source"):
        return "missing source"
    if ev.get("category") not in CATEGORIES:
        return "unknown category"
    if ev.get("importance") not in IMPORTANCE_RANK:
        return "invalid importance"
    st, d, end = ev.get("start_utc"), ev.get("event_date"), ev.get("end_date")
    if (st is None) == (d is None):
        return "needs exactly one of start_utc / event_date"
    if st is not None:
        if not isinstance(st, datetime) or st.tzinfo is None or st.utcoffset() is None:
            return "timestamp is not timezone-aware"
        d = st.astimezone(UK).date()
    elif not isinstance(d, date) or isinstance(d, datetime):
        return "event_date must be a date"
    if not (2000 <= d.year <= 2100):
        return "date out of range"
    if d > now.astimezone(UK).date() + timedelta(days=MAX_FUTURE_DAYS):
        return "date implausibly far in the future"
    if end is not None and (not isinstance(end, date) or end < d):
        return "end date before start date"
    return None


_STOP = {"the", "a", "an", "of", "and", "in", "at", "for", "to", "on", "official", "annual", "event", "mainnet",
         "upgrade", "hard", "fork", "network", "conference", "summit", "2024", "2025", "2026", "2027", "2028"}


def _tokens(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    return {w for w in words if w not in _STOP and not re.fullmatch(r"20\d\d", w)}


def _norm_title(title: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (title or "").lower()))


def _start_date(ev) -> date:
    return ev["uk_date"] if ev.get("uk_date") else ev["event_date"]


_TITLE_KEYED_KINDS = {"TREASURY_AUCTION", "FED_SPEECH", "HOUSING", "DEV_CALL", "TRADE", "IPO"}


def _is_duplicate(a, b) -> bool:
    if a["category"] != b["category"]:
        return False
    da, db = _start_date(a), _start_date(b)
    if a["category"] != "CRYPTO":
        if a["kind"] != b["kind"] or da != db:
            return False
        return a["kind"] not in _TITLE_KEYED_KINDS or _norm_title(a["title"]) == _norm_title(b["title"])
    if abs((da - db).days) > 1:
        return False
    ta, tb = _tokens(a["title"]), _tokens(b["title"])
    if not ta or not tb:
        return _norm_title(a["title"]) == _norm_title(b["title"])
    if ta <= tb or tb <= ta:
        return len(ta & tb) >= 1 and (a["kind"] == b["kind"] or len(ta & tb) >= 2 or ta == tb)
    return len(ta & tb) / len(ta | tb) >= 0.6


def _preference(ev):
    return ((2 if ev.get("source_type") == "official" else 1), (1 if ev.get("start_utc") else 0),
            (1 if ev.get("confirmed") else 0), len(ev.get("description") or ""))


def dedupe_events(events):
    """Collapse duplicates reported by several sources. Prefers official > aggregator, then timed, then
    confirmed; unions affected markets and records the other sources in `also_listed_by`."""
    kept: list[dict] = []
    for ev in sorted(events, key=_preference, reverse=True):
        for k in kept:
            if _is_duplicate(k, ev):
                for m in ev.get("markets") or []:
                    if m not in k["markets"]:
                        k["markets"].append(m)
                if ev["source"] != k["source"] and ev["source"] not in k.setdefault("also_listed_by", []):
                    k["also_listed_by"].append(ev["source"])
                break
        else:
            kept.append({**ev, "markets": list(ev.get("markets") or [])})
    return kept


# ── shared parsing helpers ────────────────────────────────────────────────────
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MONTH_RX = r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|" \
            r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"


def _month(s: str) -> int | None:
    return _MONTHS.get((s or "").strip()[:3].lower())


def _parse_date_text(s: str) -> date | None:
    s = re.sub(r"\s+", " ", (s or "")).strip().rstrip(".")
    for fmt in ("%A, %B %d, %Y", "%A %B %d, %Y", "%B %d, %Y", "%b %d, %Y", "%b. %d, %Y", "%Y-%m-%d",
                "%d %B %Y", "%d %b %Y", "%A %d %B %Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _parse_clock(s: str):
    """'8:30 AM', '10 a.m.' -> (hour, minute) or None."""
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s?m\b\.?", s or "", re.I)
    if not m:
        return None
    h, mi = int(m.group(1)) % 12, int(m.group(2) or 0)
    return (h + (12 if m.group(3).lower() == "p" else 0), mi)


def _parse_iso(s):
    """ISO date/datetime -> ("dt", utc_datetime) | ("date", date) | None.
    A time WITHOUT a UTC offset is treated as date-only: we never guess a time zone."""
    if not s:
        return None
    s = str(s).strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        d = _parse_date_text(s[:10]) if len(s) >= 10 else None
        return ("date", d) if d else None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) or dt.tzinfo is None:
        return ("date", dt.date())
    return ("dt", dt.astimezone(timezone.utc))


# ── BLS / BEA (existing sources; BLS gains PPI, BEA gains PCE) ────────────────
def fetch_bls_events_expanded(year: int, http_get=None):
    """CPI + PPI + Employment Situation events for one calendar year from the BLS schedule page."""
    def run():
        r = _get(BLS_YEAR_URL.format(year=year), http_get)
        events = parse_bls_schedule_expanded(r.text)
        if not events:
            raise SourceUnavailable("BLS page contained no CPI / PPI / Employment Situation rows")
        return events
    return _guarded(f"BLSX{year}", run)


def fetch_bea_events_expanded(http_get=None):
    """GDP + PCE release events from BEA's official machine-readable release-dates feed."""
    def run():
        r = _get(BEA_JSON_URL, http_get)
        events = parse_bea_json_expanded(r.json())
        if not events:
            raise SourceUnavailable("BEA feed contained no GDP / PCE dates")
        return events
    return _guarded("BEAX", run)


def parse_bls_schedule_expanded(html: str):
    """Rows of the BLS year page: Date | Time (Eastern) | Release. Holidays have no time and are skipped."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for tr in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
        if len(cells) < 3:
            continue
        date_s, time_s, rel_s = cells[0], cells[1], " ".join(cells[2:])
        m = _BLS_RELEASE_RE.match(re.sub(r"\s+", " ", rel_s).strip())
        if not m or not time_s:
            continue
        try:
            d = datetime.strptime(re.sub(r"\s+", " ", date_s).strip(), "%A, %B %d, %Y")
            t = datetime.strptime(time_s.strip().upper(), "%I:%M %p")
        except ValueError:
            continue
        local = datetime(d.year, d.month, d.day, t.hour, t.minute, tzinfo=ET)   # BLS: "All times on calendar are Eastern Time"
        kind, title, url = _BLS_WANTED[m.group(1)]
        key = (kind, local)
        if key in seen:
            continue
        seen.add(key)
        out.append(_event(kind, title, f"for {m.group(2).strip()}", local.astimezone(timezone.utc), "BLS", url))
    return sorted(out, key=lambda e: e["start_utc"])


def parse_bea_json_expanded(data):
    """BEA feed: {"Gross Domestic Product": {"release_dates": ["2026-10-29T12:30:00+00:00", ...]}, ...}"""
    if not isinstance(data, dict):
        return []
    out, seen = [], set()
    for name, (kind, title) in _BEA_WANTED.items():
        block = data.get(name)
        if block is None:                                    # tolerate case / spacing drift in feed names
            block = next((v for k, v in data.items() if str(k).strip().lower() == name.lower()), None)
        for iso in (block or {}).get("release_dates") or []:
            try:
                dt = datetime.fromisoformat(str(iso))
            except ValueError:
                continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            dt = dt.astimezone(timezone.utc)
            if (kind, dt) in seen:
                continue
            seen.add((kind, dt))
            out.append(_event(kind, title, "", dt, "BEA", BEA_PAGE_URL))
    return sorted(out, key=lambda e: e["start_utc"])


# ── ORIGINAL BLS / BEA (preserved unchanged for build_week_calendar) ──────────────────────────────────────────
# Do not extend these: new releases belong in the *_expanded functions above.
def _legacy_event(kind, title, detail, start_utc, source, url):
    """Original six-key event dict, used ONLY by the preserved legacy BLS/BEA parsers above."""
    return {"kind": kind, "title": title, "detail": detail, "start_utc": start_utc,
            "source": source, "url": url}


def fetch_bls_events(year: int, http_get=None):
    """CPI + Employment Situation events for one calendar year from the BLS schedule page."""
    getter = http_get or requests.get          # resolved at call time so it can be mocked

    def run():
        r = getter(BLS_YEAR_URL.format(year=year), headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
        r.raise_for_status()
        events = parse_bls_schedule(r.text)
        if not events:
            raise SourceUnavailable("BLS page contained no CPI / Employment Situation rows")
        return events
    return _guarded(f"BLS{year}", run)


def fetch_bea_events(http_get=None):
    """GDP release events from BEA's official machine-readable release-dates feed."""
    getter = http_get or requests.get

    def run():
        r = getter(BEA_JSON_URL, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
        r.raise_for_status()
        events = parse_bea_json(r.json())
        if not events:
            raise SourceUnavailable("BEA feed contained no GDP dates")
        return events
    return _guarded("BEA", run)


def parse_bls_schedule(html: str):
    """Rows of the BLS year page: Date | Time (Eastern) | Release. Holidays have no time and are skipped."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for tr in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
        if len(cells) < 3:
            continue
        date_s, time_s, rel_s = cells[0], cells[1], " ".join(cells[2:])
        m = _LEGACY_BLS_RELEASE_RE.match(re.sub(r"\s+", " ", rel_s).strip())
        if not m or not time_s:
            continue
        try:
            d = datetime.strptime(re.sub(r"\s+", " ", date_s).strip(), "%A, %B %d, %Y")
            t = datetime.strptime(time_s.strip().upper(), "%I:%M %p")
        except ValueError:
            continue
        local = datetime(d.year, d.month, d.day, t.hour, t.minute, tzinfo=ET)   # BLS: "All times on calendar are Eastern Time"
        kind, title, url = _LEGACY_BLS_WANTED[m.group(1)]
        key = (kind, local)
        if key in seen:
            continue
        seen.add(key)
        out.append(_legacy_event(kind, title, f"for {m.group(2).strip()}", local.astimezone(timezone.utc), "BLS", url))
    return sorted(out, key=lambda e: e["start_utc"])


def parse_bea_json(data):
    """BEA feed: {"Gross Domestic Product": {"release_dates": ["2026-10-29T12:30:00+00:00", ...]}, ...}"""
    block = data.get(BEA_GDP_KEY) if isinstance(data, dict) else None
    dates = (block or {}).get("release_dates") or []
    out, seen = [], set()
    for iso in dates:
        try:
            dt = datetime.fromisoformat(str(iso))
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt = dt.astimezone(timezone.utc)
        if dt in seen:
            continue
        seen.add(dt)
        out.append(_legacy_event("GDP", "US GDP", "", dt, "BEA", BEA_PAGE_URL))
    return sorted(out, key=lambda e: e["start_utc"])


# ── Federal Reserve: FOMC meetings ────────────────────────────────────────────
def parse_fomc_calendar(html: str):
    """federalreserve.gov FOMC calendar. Rows look like
    <div class="fomc-meeting"><div class="fomc-meeting__month">January</div><div class="fomc-meeting__date">27-28*</div>
    under a heading "<year> FOMC Meetings". The decision / statement is on the LAST day of the range.
    '*' marks meetings with a Summary of Economic Projections."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for row in soup.find_all("div", class_="fomc-meeting"):
        month_el = row.find(class_=re.compile(r"fomc-meeting__month"))
        date_el = row.find(class_=re.compile(r"fomc-meeting__date"))
        if not month_el or not date_el:
            continue
        if re.search(r"unscheduled|notation|conference call", row.get_text(" ", strip=True), re.I):
            continue
        head = row.find_previous(lambda t: t.name in ("h1", "h2", "h3", "h4", "h5", "h6", "a", "strong")
                                 and re.search(r"\b(20\d\d)\s+FOMC", t.get_text(" ", strip=True)))
        if not head:
            continue
        year = int(re.search(r"\b(20\d\d)\s+FOMC", head.get_text(" ", strip=True)).group(1))
        text = date_el.get_text(" ", strip=True)
        dm = re.match(r"(\d{1,2})\s*(?:[-–]\s*(\d{1,2}))?", text)
        parts = [p for p in re.split(r"[/]", month_el.get_text(" ", strip=True)) if p.strip()]
        if not dm or not parts or _month(parts[-1]) is None:
            continue
        day = int(dm.group(2) or dm.group(1))
        try:
            d = date(year, _month(parts[-1]), day)
        except ValueError:
            continue
        if d in seen:
            continue
        seen.add(d)
        out.append(_standard_time_event(
            "FOMC", "FOMC", "FOMC interest-rate decision", d, "FED", FOMC_URL,
            detail="with Summary of Economic Projections" if "*" in text else "statement, then Chair's press conference",
            category="US"))
    return sorted(out, key=lambda e: e["start_utc"])


def fetch_fomc_events(http_get=None):
    def run():
        events = parse_fomc_calendar(_get(FOMC_URL, http_get).text)
        if not events:
            raise SourceUnavailable("FOMC calendar page contained no meeting rows")
        return events
    return _guarded("FOMC", run)


# ── Federal Reserve: Chair / Powell speeches ──────────────────────────────────
_FED_SPEAKER_RE = re.compile(r"\b(Powell|Chair(?:man|woman)?)\b", re.I)


def parse_fed_calendar_json(data):
    """Fed calendar JSON {"events": [{"title","days","month":"YYYY-MM","time","location","link"}]}.
    Keeps events by the Chair (the match is on 'Chair' as well as 'Powell' so it survives a change of Chair).
    FOMC / press-conference rows are skipped: FOMC decisions come from the FOMC calendar source."""
    if not isinstance(data, dict) or not isinstance(data.get("events"), list):
        raise SourceUnavailable("Fed calendar feed has an unexpected format")
    out, seen = [], set()
    for it in data["events"]:
        if not isinstance(it, dict):
            continue
        title = str(it.get("title") or "").strip()
        if not title or not _FED_SPEAKER_RE.search(title) or re.search(r"FOMC|press conference|minutes", title, re.I):
            continue
        mm = re.match(r"(\d{4})-(\d{2})", str(it.get("month") or ""))
        days = re.findall(r"\d{1,2}", str(it.get("days") or ""))
        if not mm or not days:
            continue
        try:
            d = date(int(mm.group(1)), int(mm.group(2)), int(days[0]))
        except ValueError:
            continue
        link = str(it.get("link") or "")
        url = ("https://www.federalreserve.gov" + link) if link.startswith("/") else (link or FED_CAL_PAGE_URL)
        clock = _parse_clock(str(it.get("time") or ""))
        if (title, d) in seen:
            continue
        seen.add((title, d))
        kw = dict(location=str(it.get("location") or "").strip(), category="US")
        out.append(_event("FED_SPEECH", title, "", _local_to_utc(d, *clock, ET), "FED", url, **kw) if clock
                   else _dated_event("FED_SPEECH", title, d, "FED", url, **kw))
    return out


def fetch_fed_speech_events(http_get=None):
    return _guarded("FEDCAL", lambda: parse_fed_calendar_json(_json_body(_get(FED_CAL_JSON_URL, http_get))))


# ── US Treasury auctions (FiscalData "upcoming auctions") ─────────────────────
def parse_treasury_auctions(data):
    """FiscalData rows: security_type, security_term, auction_date, offering_amt, reopening. Bills are skipped
    (weekly noise); notes, bonds and TIPS are kept. Time = standard 1:00 pm ET coupon-auction close."""
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise SourceUnavailable("Treasury auctions feed has an unexpected format")
    out, seen = [], set()
    for r in rows:
        stype, term = str(r.get("security_type") or ""), str(r.get("security_term") or "").strip()
        if not re.search(r"note|bond|tips", stype, re.I):
            continue
        d = _parse_date_text(str(r.get("auction_date") or ""))
        if not d or (term, stype, d) in seen:
            continue
        seen.add((term, stype, d))
        detail = ""
        try:
            detail = f"offering ${float(r.get('offering_amt')) / 1e9:.0f}B"
        except (TypeError, ValueError):
            pass
        if str(r.get("reopening") or "").lower() in ("yes", "true", "y"):
            detail += (", " if detail else "") + "reopening"
        out.append(_standard_time_event("TREASURY_AUCTION", "TREASURY_AUCTION",
                                        f"US Treasury {term} {stype} auction", d, "UST",
                                        TREASURY_AUCTIONS_PAGE, detail=detail, category="US"))
    return sorted(out, key=lambda e: e["start_utc"])


def fetch_treasury_events(http_get=None):
    def run():
        now = datetime.now(timezone.utc)
        today = now.date()
        monday = week_bounds(now)[0]       # reach back to Monday: auctions earlier this week are kept (shown as PAST)
        params = {"filter": f"auction_date:gte:{monday},auction_date:lte:{today + timedelta(days=40)}",
                  "sort": "auction_date", "page[size]": "200", "format": "json"}
        events = parse_treasury_auctions(_get(TREASURY_AUCTIONS_API, http_get, params=params).json())
        return events          # an empty window is legitimate, so no SourceUnavailable here
    return _guarded("UST", run)


# ── US Census Bureau economic-indicator calendar ──────────────────────────────
_CENSUS_WANTED = [
    (re.compile(r"advance monthly sales for retail|retail (?:and food services )?sales", re.I), "RETAIL", "US retail sales"),
    (re.compile(r"new residential construction", re.I), "HOUSING", "US housing starts & permits"),
    (re.compile(r"new residential sales", re.I), "HOUSING", "US new home sales"),
    (re.compile(r"international trade in goods and services|trade in goods and services", re.I), "TRADE", "US trade balance"),
]


def parse_census_calendar(html: str):
    """Rows with a date cell, an optional time cell (ET) and a release-name cell."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for tr in soup.find_all("tr"):
        cells = [re.sub(r"\s+", " ", c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
        if len(cells) < 2:
            continue
        d = next((x for x in map(_parse_date_text, cells) if x), None)
        kind_title = next(((k, t) for c in cells for rx, k, t in _CENSUS_WANTED if rx.search(c)), None)
        if not d or not kind_title:
            continue
        clock = next((x for x in map(_parse_clock, cells) if x), None)
        kind, title = kind_title
        if (kind, title, d) in seen:
            continue
        seen.add((kind, title, d))
        out.append(_event(kind, title, "", _local_to_utc(d, *clock, ET), "CENSUS", CENSUS_URL, category="US") if clock
                   else _dated_event(kind, title, d, "CENSUS", CENSUS_URL, category="US"))
    return out


def fetch_census_events(http_get=None):
    def run():
        events = parse_census_calendar(_get(CENSUS_URL, http_get).text)
        if not events:
            raise SourceUnavailable("Census calendar page contained no recognised release rows")
        return events
    return _guarded("CENSUS", run)


# ── UK: ONS release calendar ──────────────────────────────────────────────────
_ONS_WANTED = [
    (re.compile(r"^consumer price inflation", re.I), "CPI", "UK CPI inflation"),
    (re.compile(r"^GDP\b", re.I), "GDP", None),                       # keep ONS's own GDP title
    (re.compile(r"^labour market overview", re.I), "EMPLOYMENT", "UK labour market (employment & unemployment)"),
    (re.compile(r"^retail sales", re.I), "RETAIL", "UK retail sales"),
]


def parse_ons_json(data):
    """ONS release calendar JSON. Current API (api.beta.ons.gov.uk/v1/search/releases): releases[] with title, uri,
    release_date (ISO, UTC) and description {cancelled, finalised}. The retired layout (result.results[].description
    {title, releaseDate}) is still read. Non-finalised releases are shown as UNCONFIRMED date-only."""
    res = None
    if isinstance(data, dict):
        if isinstance(data.get("releases"), list):
            res = data["releases"]
        else:
            res = (data.get("result") or {}).get("results") if isinstance(data.get("result"), dict) else data.get("results")
    if not isinstance(res, list):
        raise SourceUnavailable("ONS release calendar has an unexpected format")
    out, seen = [], set()
    for it in res:
        desc = it.get("description") if isinstance(it.get("description"), dict) else {}
        title = str(it.get("title") or desc.get("title") or "").strip()
        if desc.get("cancelled") or it.get("cancelled"):
            continue
        hit = next(((k, t) for rx, k, t in _ONS_WANTED if rx.search(title)), None)
        parsed = _parse_iso(it.get("release_date") or desc.get("releaseDate"))
        if not hit or not parsed:
            continue
        kind, nice = hit
        uri = str(it.get("uri") or "")
        url = ("https://www.ons.gov.uk" + uri) if uri.startswith("/") else ONS_PAGE_URL
        finalised = desc.get("finalised", True) is not False
        label = nice or title
        detail = title if nice else ""
        key = (kind, parsed[1])
        if key in seen:
            continue
        seen.add(key)
        if parsed[0] == "dt" and finalised:
            out.append(_event(kind, label, detail, parsed[1], "ONS", url, category="UK"))
        else:
            d = parsed[1].astimezone(UK).date() if parsed[0] == "dt" else parsed[1]
            out.append(_dated_event(kind, label, d, "ONS", url, detail=detail, category="UK", confirmed=finalised))
    return out


def fetch_ons_events(http_get=None):
    def run():
        # From Monday of the current UK week (so releases already out this week stay, as PAST) for three weeks.
        monday = week_bounds(datetime.now(timezone.utc))[0]
        params = {"fromDate": str(monday), "toDate": str(monday + timedelta(days=20)), "limit": "100"}
        return parse_ons_json(_get(ONS_JSON_URL, http_get, params=params, headers={"Accept": "application/json"}).json())
    return _guarded("ONS", run)


# ── UK: Bank of England MPC dates ─────────────────────────────────────────────
_BOE_DATE_RE = re.compile(r"\b(?:Mon|Tues?|Wednes|Thurs?|Fri)day\s+(\d{1,2})\s+" + _MONTH_RX + r"(?:\s+(20\d\d))?\b", re.I)


def parse_boe_mpc_dates(html: str):
    """BoE 'upcoming MPC dates' page. A year heading sets the year; a heading/line containing 'provisional'
    marks that year's dates UNCONFIRMED (date-only). Confirmed dates use the BoE's standing 12:00 UK announcement."""
    from bs4 import BeautifulSoup
    text = BeautifulSoup(html, "html.parser").get_text("\n")
    year, provisional, out, seen = None, False, [], set()
    for line in (re.sub(r"[ \t\xa0]+", " ", l).strip() for l in text.splitlines()):
        if not line:
            continue
        dm = _BOE_DATE_RE.search(line)
        if not dm:
            ym = re.fullmatch(r"\D{0,60}\b(20\d\d)\b\D{0,60}", line)
            if ym:
                year, provisional = int(ym.group(1)), "provisional" in line.lower()
            continue
        y = int(dm.group(3)) if dm.group(3) else year
        mo = _month(dm.group(2))
        if not y or not mo:
            continue
        try:
            d = date(y, mo, int(dm.group(1)))
        except ValueError:
            continue
        if d in seen:
            continue
        seen.add(d)
        prov = provisional or "provisional" in line.lower()
        kw = dict(detail="MPC rate decision, minutes & Monetary Policy Summary", category="UK", confirmed=not prov)
        out.append(_dated_event("RATE_DECISION", "Bank of England rate decision", d, "BOE", BOE_MPC_URL, **kw) if prov
                   else _standard_time_event("UK_RATE", "RATE_DECISION", "Bank of England rate decision", d,
                                             "BOE", BOE_MPC_URL, **kw))
    return sorted(out, key=lambda e: e["start_utc"].astimezone(UK).date() if e["start_utc"] else e["event_date"])


def fetch_boe_events(http_get=None):
    def run():
        events = parse_boe_mpc_dates(_get(BOE_MPC_URL, http_get).text)
        if not events:
            raise SourceUnavailable("Bank of England page contained no MPC dates")
        return events
    return _guarded("BOE", run)


# ── Euro area: ECB monetary-policy meetings ───────────────────────────────────
_ECB_DATE_RE = re.compile(r"(\d{1,2})(?:\s*[/\-–]\s*(\d{1,2}))?\s+" + _MONTH_RX + r"\s+(20\d\d)", re.I)


# The current ECB page lists "dd/mm/yyyy" followed by a description such as
# "Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2), followed by press conference".
_ECB_NUM_DATE_RE = re.compile(r"(?<!\d)(\d{2})/(\d{2})/(20\d\d)(?!\d)")


def parse_ecb_calendar(html: str):
    """ECB Governing Council calendar: entries naming a 'monetary policy meeting' with a date or a
    'd1/d2 Month YYYY' range; the decision is on the last day. Standing 14:15 CET/CEST applied (flagged)."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for el in soup.find_all(["dd", "li", "tr", "p"]):
        txt = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
        if not re.search(r"monetary policy meeting", txt, re.I) or re.search(r"non-monetary", txt, re.I):
            continue
        m = _ECB_DATE_RE.search(txt)
        if not m and el.name == "dd":
            prev = el.find_previous_sibling("dt")
            m = _ECB_DATE_RE.search(prev.get_text(" ", strip=True)) if prev else None
        if not m or re.search(r"first day|1st day", txt, re.I) and not m.group(2):
            continue
        mo = _month(m.group(3))
        try:
            d = date(int(m.group(4)), mo, int(m.group(2) or m.group(1)))
        except (ValueError, TypeError):
            continue
        if d in seen:
            continue
        seen.add(d)
        out.append(_standard_time_event("EU_RATE", "RATE_DECISION", "ECB interest-rate decision", d, "ECB", ECB_MPC_URL,
                                        detail="monetary policy decision, then press conference", category="EU"))
    # Numeric-date layout, read as text so it does not depend on the markup. The decision is on the "(Day 2) ... followed
    # by press conference" day; "(Day 1)" is skipped. A monetary meeting with no day marker is kept unless the next
    # day is a Day 2 (then it is the first day).
    text = soup.get_text("\n")
    hits = list(_ECB_NUM_DATE_RE.finditer(text))
    cand: dict[date, str] = {}
    for i, m in enumerate(hits):
        desc = re.sub(r"\s+", " ", text[m.end(): hits[i + 1].start() if i + 1 < len(hits) else m.end() + 300])[:300]
        if not re.search(r"monetary policy meeting", desc, re.I) or re.search(r"non-monetary", desc, re.I):
            continue
        try:
            d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            continue
        cand[d] = ("day1" if re.search(r"\(Day 1\)|first day|1st day", desc, re.I) else
                   "day2" if re.search(r"\(Day 2\)|followed by press conference|second day|2nd day", desc, re.I) else "single")
    for d, kind in sorted(cand.items()):
        if kind == "day1" or d in seen or (kind == "single" and cand.get(d + timedelta(days=1)) == "day2"):
            continue
        seen.add(d)
        out.append(_standard_time_event("EU_RATE", "RATE_DECISION", "ECB interest-rate decision", d, "ECB", ECB_MPC_URL,
                                        detail="monetary policy decision, then press conference", category="EU"))
    return sorted(out, key=lambda e: e["start_utc"])


def fetch_ecb_events(http_get=None):
    def run():
        events = parse_ecb_calendar(_get(ECB_MPC_URL, http_get).text)
        if not events:
            raise SourceUnavailable("ECB calendar page contained no monetary policy meeting dates")
        return events
    return _guarded("ECB", run)


# ── Crypto: official project pages, Ethereum feeds, Bitcoin Core, optional aggregator ──
def _strip_tags(s: str, limit: int = 200) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = re.sub(r"\s+", " ", _html.unescape(s)).strip()
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


def _jsonld_nodes(node):
    if isinstance(node, list):
        for n in node:
            yield from _jsonld_nodes(n)
    elif isinstance(node, dict):
        t = node.get("@type")
        types = t if isinstance(t, list) else [t]
        if any(isinstance(x, str) and x.endswith("Event") for x in types):
            yield node
        for key in ("@graph", "event", "subEvent"):
            if key in node:
                yield from _jsonld_nodes(node[key])


def _place_text(loc) -> str:
    if isinstance(loc, list):
        loc = loc[0] if loc else None
    if not isinstance(loc, dict):
        return str(loc).strip() if isinstance(loc, str) else ""
    if "VirtualLocation" in str(loc.get("@type")):
        return "Online"
    addr = loc.get("address")
    bits = [loc.get("name")]
    if isinstance(addr, dict):
        bits += [addr.get("addressLocality"), addr.get("addressCountry") if isinstance(addr.get("addressCountry"), str) else None]
    elif isinstance(addr, str):
        bits.append(addr)
    return ", ".join(str(b).strip() for b in bits if b)


def parse_jsonld_events(html: str, cfg: dict):
    """schema.org Event markup (<script type="application/ld+json">) on an official project event page.
    A start time without a UTC offset is kept as date-only; cancelled events are dropped; postponed ones
    are shown as unconfirmed. `cfg`: {"project", "symbols", "url", "source"}."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for sc in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(sc.string or sc.get_text() or "")
        except ValueError:
            continue
        for n in _jsonld_nodes(data):
            status = str(n.get("eventStatus") or "")
            name = str(n.get("name") or "").strip()
            start = _parse_iso(n.get("startDate"))
            if not name or not start or "Cancel" in status:
                continue
            end = _parse_iso(n.get("endDate"))
            url = str(n.get("url") or "")
            url = url if url.startswith("http") else cfg["url"]
            kind = classify_crypto_kind(name)
            kw = dict(category="CRYPTO", symbols=list(cfg.get("symbols") or []), location=_place_text(n.get("location")),
                      description=_strip_tags(str(n.get("description") or "")), confirmed="Postpon" not in status)
            start_d = start[1].astimezone(UK).date() if start[0] == "dt" else start[1]
            end_d = (end[1].astimezone(UK).date() if end and end[0] == "dt" else (end[1] if end else None))
            if end_d is not None and end_d <= start_d:
                end_d = None
            if (name, start_d) in seen:
                continue
            seen.add((name, start_d))
            src = cfg.get("source", cfg["project"])
            out.append(_event(kind, name, "", start[1], src, url, end_date=end_d, **kw) if start[0] == "dt"
                       else _dated_event(kind, name, start_d, src, url, end_date=end_d, **kw))
    return out


# Official project event pages scanned for schema.org Event data. Add a project = add a dict here; no code.
CRYPTO_EVENT_PAGES = [
    {"project": "Solana", "source": "Solana", "symbols": ["SOL"], "url": "https://solana.com/breakpoint"},
    {"project": "Ethereum", "source": "ethereum.org", "symbols": ["ETH"], "url": "https://ethereum.org/en/community/events/"},
    {"project": "Ethereum", "source": "ETHDenver", "symbols": ["ETH"], "url": "https://www.ethdenver.com/"},
    {"project": "Ethereum", "source": "EthCC", "symbols": ["ETH"], "url": "https://ethcc.io/"},
    {"project": "Ethereum", "source": "Devcon", "symbols": ["ETH"], "url": "https://devcon.org/"},
    {"project": "Bitcoin", "source": "Bitcoin Conference", "symbols": ["BTC"], "url": "https://b.tc/conference"},
    {"project": "Crypto", "source": "TOKEN2049", "symbols": [], "url": "https://www.token2049.com/"},
]


def fetch_crypto_event_pages(http_get=None, pages=None):
    """Scan each official page (concurrently). Pages without readable Event markup are skipped and logged;
    the source only reports 'unavailable' if EVERY page failed."""
    pages = CRYPTO_EVENT_PAGES if pages is None else pages

    def one(cfg):
        try:
            return parse_jsonld_events(_get(cfg["url"], http_get).text, cfg), None
        except Exception as e:
            return [], f"{cfg['source']}: {type(e).__name__}"

    def run():
        with ThreadPoolExecutor(max_workers=4) as ex:
            results = list(ex.map(one, pages))
        events = [e for evs, _ in results for e in evs]
        errs = [m for _, m in results if m]
        for m in errs:
            logger.info("crypto event page skipped: %s", m)
        if errs and len(errs) == len(results):
            raise SourceUnavailable("none of the official crypto event pages could be read")
        return events
    return _guarded("CRYPTO_PAGES", run)


_ETH_UTC_DATE_RE = re.compile(_MONTH_RX + r"\.?\s+(\d{1,2}),?\s+(20\d\d)(?:,?\s+at)?\s+(\d{1,2}):(\d{2})(?::\d{2})?\s*(?:UTC|GMT)", re.I)


def parse_eth_blog_feed(xml_text: str):
    """Ethereum Foundation blog (Atom/RSS). Only posts titled as an upgrade/mainnet ANNOUNCEMENT that state an
    explicit 'Month D, YYYY … UTC' activation time are used; for mainnet posts the date must be in a sentence
    that mentions mainnet (testnet dates in the same post are not mistaken for it)."""
    import feedparser
    feed = feedparser.parse(xml_text)
    out, seen = [], set()
    for e in feed.entries:
        title = str(e.get("title") or "").strip()
        if not (re.search(r"announcement", title, re.I)
                and (re.search(r"mainnet|upgrade|fork", title, re.I) or _TESTNET_RE.search(title))):
            continue
        body = _strip_tags((e.get("content") or [{}])[0].get("value") or e.get("summary") or "", limit=10**6)
        testnet = bool(_TESTNET_RE.search(title))
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", body)
        pool = [s for s in sentences if testnet or re.search(r"mainnet", s, re.I)] or []
        m = next((x for x in (_ETH_UTC_DATE_RE.search(s) for s in pool) if x), None)
        link = str(e.get("link") or "")
        if not m or not link.startswith("http"):
            continue
        mo = _month(m.group(1))
        try:
            dt = datetime(int(m.group(3)), mo, int(m.group(2)), int(m.group(4)), int(m.group(5)), tzinfo=timezone.utc)
        except ValueError:
            continue
        if (title, dt) in seen:
            continue
        seen.add((title, dt))
        kind = "TESTNET" if testnet else "UPGRADE"
        out.append(_event(kind, re.sub(r"\s*announcement\s*", " ", title, flags=re.I).strip() or title, "", dt,
                          "Ethereum Foundation", link, category="CRYPTO", symbols=["ETH"],
                          description="Activation time as stated in the Ethereum Foundation announcement."))
    return out


def fetch_eth_blog_events(http_get=None):
    return _guarded("ETH_BLOG", lambda: parse_eth_blog_feed(_get(ETH_BLOG_FEED, http_get).text))


_ACD_RE = re.compile(r"all core devs|\bacd[cde]?\b", re.I)


def parse_eth_pm_issues(data):
    """ethereum/pm GitHub issues that schedule All Core Devs calls. Date from the title or body; time only
    when a 'HH:MM … UTC' is given, else date-only."""
    if not isinstance(data, list):
        raise SourceUnavailable("GitHub issues feed has an unexpected format")
    out, seen = [], set()
    for it in data:
        title = str(it.get("title") or "")
        if "pull_request" in it or not _ACD_RE.search(title):
            continue
        blob = f"{title}\n{it.get('body') or ''}"
        d = None
        m = re.search(r"(\d{1,2})\s+" + _MONTH_RX + r"\.?,?\s+(20\d\d)", blob, re.I)
        m2 = re.search(_MONTH_RX + r"\.?\s+(\d{1,2}),?\s+(20\d\d)", blob, re.I)
        try:
            if m and (not m2 or m.start() <= m2.start()):
                d = date(int(m.group(3)), _month(m.group(2)), int(m.group(1)))
            elif m2:
                d = date(int(m2.group(3)), _month(m2.group(1)), int(m2.group(2)))
        except (ValueError, TypeError):
            d = None
        url = str(it.get("html_url") or "")
        if not d or not url.startswith("http") or url in seen:
            continue
        seen.add(url)
        tm = re.search(r"(\d{1,2}):(\d{2})(?:\s*[-–]\s*\d{1,2}:\d{2})?\s*UTC", blob)
        name = re.sub(r"\s+", " ", title).strip()
        kw = dict(category="CRYPTO", symbols=["ETH"], description="Core-developer call that coordinates Ethereum protocol upgrades.")
        out.append(_event("DEV_CALL", name, "", _local_to_utc(d, int(tm.group(1)), int(tm.group(2)), timezone.utc),
                          "Ethereum Foundation", url, **kw) if tm else
                   _dated_event("DEV_CALL", name, d, "Ethereum Foundation", url, **kw))
    return out


def fetch_eth_pm_events(http_get=None):
    return _guarded("ETH_PM", lambda: parse_eth_pm_issues(
        _get(ETH_PM_ISSUES, http_get, headers={"Accept": "application/vnd.github+json"}).json()))


def parse_github_milestones(data, project: str, label: str, symbol: str):
    """Open GitHub milestones with a due date -> release TARGETS (date-only, always UNCONFIRMED)."""
    if not isinstance(data, list):
        raise SourceUnavailable("GitHub milestones feed has an unexpected format")
    out = []
    for m in data:
        p = _parse_iso(m.get("due_on"))
        url = str(m.get("html_url") or "")
        title = str(m.get("title") or "").strip()
        if not p or not url.startswith("http") or not title or title.lower() == "future":
            continue
        d = p[1].astimezone(timezone.utc).date() if p[0] == "dt" else p[1]
        out.append(_dated_event("RELEASE", f"{project} {title} release target", d, label, url, category="CRYPTO",
                                symbols=[symbol], confirmed=False,
                                description="Target date from the project's GitHub milestone; release dates can move."))
    return out


def fetch_bitcoin_core_events(http_get=None):
    return _guarded("BTC_CORE", lambda: parse_github_milestones(
        _get(BTC_CORE_MILESTONES, http_get, headers={"Accept": "application/vnd.github+json"}).json(),
        "Bitcoin Core", "Bitcoin Core", "BTC"))


def parse_coinmarketcal(data):
    """CoinMarketCal (aggregator, supplementary). Needs the event's own `source` URL as the official link —
    events without one are dropped by validation. `can_occur_before` => date is an estimate => unconfirmed."""
    body = data.get("body") if isinstance(data, dict) else None
    if not isinstance(body, list):
        raise SourceUnavailable("CoinMarketCal returned an unexpected format")
    out = []
    for it in body:
        title = it.get("title")
        title = (title.get("en") if isinstance(title, dict) else title) or ""
        p = _parse_iso(it.get("date_event"))
        if not title or not p:
            continue
        d = p[1].astimezone(timezone.utc).date() if p[0] == "dt" else p[1]
        syms = [str(c.get("symbol")).upper() for c in (it.get("coins") or []) if isinstance(c, dict) and c.get("symbol")]
        out.append(_event(classify_crypto_kind(str(title)), str(title).strip(), "", None, "CoinMarketCal",
                          str(it.get("source") or ""), event_date=d, category="CRYPTO", symbols=syms[:4],
                          confirmed=not it.get("can_occur_before"), source_type="aggregator",
                          description=_strip_tags(str(it.get("description", {}).get("en") if isinstance(it.get("description"), dict) else it.get("description") or ""))))
    return out


def _cmc_enabled() -> bool:
    return bool(os.getenv("COINMARKETCAL_API_KEY"))


def fetch_coinmarketcal_events(http_get=None):
    def run():
        now = datetime.now(timezone.utc)
        today = now.date()
        params = {"max": "75", "dateRangeStart": str(week_bounds(now)[0]),      # Monday: earlier events of the week stay
                  "dateRangeEnd": str(today + timedelta(days=14)),
                  "sortBy": "hot_events"}
        r = _get(CMC_API, http_get, params=params,
                 headers={"x-api-key": os.getenv("COINMARKETCAL_API_KEY", ""), "Accept": "application/json"})
        return parse_coinmarketcal(r.json())
    return _guarded("CMC", run)


# ── Stock market: IPOs & major listings (Nasdaq IPO calendar) ────────────────
def _us_date(s) -> date | None:
    s = str(s or "").strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:10] if fmt == "%Y-%m-%d" else s, fmt).date()
        except ValueError:
            continue
    return None


def _usd(s) -> float | None:
    """'$1,500,000,000' -> 1.5e9 ; '$20.00-$24.00' -> 24.0 (top of the range); '' -> None."""
    nums = re.findall(r"\d[\d,]*\.?\d*", str(s or ""))
    vals = [float(n.replace(",", "")) for n in nums if n.replace(",", "").replace(".", "")]
    return max(vals) if vals else None


def _ipo_event(row, status):
    name = str(row.get("companyName") or "").strip()
    d = _us_date(row.get("expectedPriceDate") if status == "upcoming" else row.get("pricedDate"))
    value = _usd(row.get("dollarValueOfSharesOffered"))
    if value is None:                                           # fall back to price x shares, else the deal is unvalued
        price, shares = _usd(row.get("proposedSharePrice")), _usd(row.get("sharesOffered"))
        value = price * shares if price and shares else None
    if not name or d is None or value is None or value < IPO_MIN_USD:
        return None                                             # no company / no date / not significant: omit, never guess
    bits = [str(row.get("proposedTickerSymbol") or "").strip(), str(row.get("proposedExchange") or "").strip(),
            f"≈${value / 1e6:,.0f}M raise"]
    if status == "upcoming":
        title, confirmed = f"{name} IPO — expected pricing", False
        desc = ("Expected pricing date, estimated from the company's filings (not official). US IPOs usually start "
                "trading the morning after pricing; the first trade date is not confirmed by the source.")
    else:
        title, confirmed = f"{name} IPO priced", True
        desc = "The offer priced on this date; shares normally begin trading on the next trading day."
    return _dated_event("IPO", title, d, "Nasdaq IPO calendar", IPO_PAGE_URL, detail=" · ".join(b for b in bits if b),
                        category="IPO", confirmed=confirmed, description=desc, source_type="aggregator", value_usd=value)


def parse_ipo_calendar(data):
    """Nasdaq monthly IPO calendar: data.upcoming.upcomingTable.rows (expectedPriceDate) and data.priced.rows
    (pricedDate). Filed / withdrawn deals have no listing date and are ignored."""
    d = data.get("data") if isinstance(data, dict) else None
    if not isinstance(d, dict) or not ("upcoming" in d or "priced" in d):
        raise SourceUnavailable("IPO calendar feed has an unexpected format")
    up = d.get("upcoming") if isinstance(d.get("upcoming"), dict) else {}
    pr = d.get("priced") if isinstance(d.get("priced"), dict) else {}
    upcoming = (up.get("upcomingTable") or up).get("rows") if isinstance(up.get("upcomingTable") or up, dict) else None
    out = []
    for rows, status in ((upcoming, "upcoming"), (pr.get("rows"), "priced")):
        for row in rows if isinstance(rows, list) else []:
            ev = _ipo_event(row, status) if isinstance(row, dict) else None
            if ev:
                out.append(ev)
    return out


def fetch_ipo_events(http_get=None):
    def run():
        monday = week_bounds(datetime.now(timezone.utc))[0]
        last = monday + timedelta(days=20)
        months = [(monday.year, monday.month)] + ([(last.year, last.month)] if (last.year, last.month) != (monday.year, monday.month) else [])
        events, failures, loaded = [], [], 0
        for y, m in months:                                      # one month failing must not hide the other
            try:
                r = _get(IPO_API_URL, http_get, params={"date": f"{y:04d}-{m:02d}"},
                         headers={"Accept": "application/json, text/plain, */*", "Origin": "https://www.nasdaq.com",
                                  "Referer": IPO_PAGE_URL})
                events += parse_ipo_calendar(r.json())
                loaded += 1
            except Exception as exc:                             # noqa: BLE001
                failures.append(exc)
        if not loaded:
            raise SourceUnavailable(f"Nasdaq IPO calendar could not be loaded ({type(failures[0]).__name__})")
        return events
    return _guarded("IPO", run)


def _ipo_enabled() -> bool:
    return os.getenv("CALENDAR_IPO", "1").strip() != "0"         # CALENDAR_IPO=0 switches the IPO source off


# ── source registry ───────────────────────────────────────────────────────────
@dataclass
class SourceSpec:
    key: str
    label: str
    category: str
    fetch: Callable
    link: str
    enabled: Callable[[], bool] = field(default=lambda: True)
    aggregator: bool = False


EXTRA_SOURCES = [
    SourceSpec("FOMC", "Federal Reserve (FOMC)", "US", fetch_fomc_events, FOMC_URL),
    SourceSpec("FEDCAL", "Federal Reserve (Chair speeches)", "US", fetch_fed_speech_events, FED_CAL_PAGE_URL),
    SourceSpec("UST", "US Treasury (auctions)", "US", fetch_treasury_events, TREASURY_AUCTIONS_PAGE),
    SourceSpec("CENSUS", "US Census Bureau", "US", fetch_census_events, CENSUS_URL),
    SourceSpec("ONS", "ONS", "UK", fetch_ons_events, ONS_PAGE_URL),
    SourceSpec("BOE", "Bank of England", "UK", fetch_boe_events, BOE_MPC_URL),
    SourceSpec("ECB", "ECB", "EU", fetch_ecb_events, ECB_MPC_URL),
    SourceSpec("CRYPTO_PAGES", "Official crypto event pages", "CRYPTO", fetch_crypto_event_pages, "https://solana.com/breakpoint"),
    SourceSpec("ETH_BLOG", "Ethereum Foundation blog", "CRYPTO", fetch_eth_blog_events, "https://blog.ethereum.org/"),
    SourceSpec("ETH_PM", "Ethereum core-dev calls", "CRYPTO", fetch_eth_pm_events, "https://github.com/ethereum/pm/issues"),
    SourceSpec("BTC_CORE", "Bitcoin Core", "CRYPTO", fetch_bitcoin_core_events, "https://github.com/bitcoin/bitcoin/milestones"),
    SourceSpec("CMC", "CoinMarketCal (aggregator)", "CRYPTO", fetch_coinmarketcal_events, "https://coinmarketcal.com/",
               enabled=_cmc_enabled, aggregator=True),
    SourceSpec("IPO", "Nasdaq IPO calendar", "IPO", fetch_ipo_events, IPO_PAGE_URL, enabled=_ipo_enabled, aggregator=True),
]
SOURCES_BY_KEY = {s.key: s for s in EXTRA_SOURCES}


def enabled_sources():
    return [s for s in EXTRA_SOURCES if s.enabled()]


def fetch_source(key: str):
    """Entry point for the page's st.cache_data wrapper (one cached call per source key)."""
    return SOURCES_BY_KEY[key].fetch()


# ── week logic ────────────────────────────────────────────────────────────────
def week_bounds(now: datetime):
    """Monday..Sunday (UK local dates) of the week containing `now`."""
    d = now.astimezone(UK).date()
    start = d - timedelta(days=d.weekday())
    return start, start + timedelta(days=6)


def _fmt_range(d: date, end: date | None) -> str:
    if not end or end == d:
        return f"{d.day} {d.strftime('%b')}"
    if end.month == d.month:
        return f"{d.day}–{end.day} {d.strftime('%b')}"
    return f"{d.day} {d.strftime('%b')} – {end.day} {end.strftime('%b')}"


def to_display_expanded(event, now: datetime):
    """Add UK/ET display fields to an event dict (copy). Timed events show UK time (+ US Eastern for US
    releases); date-only events show no clock time."""
    now_uk_date = now.astimezone(UK).date()
    st = event.get("start_utc")
    if st is not None:
        uk, et = st.astimezone(UK), st.astimezone(ET)
        uk_date, end = uk.date(), event.get("end_date")
        # A multi-day event is "running" until its last day is over, so it is not past after its start time and
        # is placed like a date-only one: under today while running, on its own day (>= Monday) once finished.
        running = bool(end) and end >= now_uk_date
        shown = uk_date
        if running and uk_date < now_uk_date:
            shown = now_uk_date
        elif end and not running and uk_date < week_bounds(now)[0]:
            shown = week_bounds(now)[0]
        out = {**event, "uk_date": shown, "weekday": shown.strftime("%A"),
               "date_label": _fmt_range(uk_date, end), "uk_time": uk.strftime("%H:%M"),
               "uk_tz": uk.strftime("%Z"),                              # GMT or BST
               "et_time": et.strftime("%H:%M") if event.get("category") == "US" else "",
               "et_tz": et.strftime("%Z") if event.get("category") == "US" else "",
               "past": st <= now.astimezone(timezone.utc) and not running}
    else:
        d, end = event["event_date"], event.get("end_date")
        past = (end or d) < now_uk_date
        # Past events stay on their own day (clamped to Monday if they began earlier); upcoming / ongoing
        # multi-day events sit under today.
        shown = max(d, week_bounds(now)[0]) if past else max(d, now_uk_date)
        out = {**event, "uk_date": shown, "weekday": shown.strftime("%A"), "date_label": _fmt_range(d, end),
               "uk_time": "", "uk_tz": "", "et_time": "", "et_tz": "",
               "past": past}
    out["time_label"] = (f"{out['uk_time']} {out['uk_tz']}" if st is not None
                         else ("All day" if event.get("end_date") else "Time TBC"))
    return out


def _in_window(ev, now: datetime, start: date, end: date) -> bool:
    """True when the event falls (at least partly) inside the Monday–Sunday UK week. Past events of the week are
    KEPT (they are flagged `past` by to_display_expanded); only events outside the week are excluded."""
    if ev.get("start_utc") is not None:
        first = ev["start_utc"].astimezone(UK).date()
        return (ev.get("end_date") or first) >= start and first <= end
    d = ev["event_date"]
    last = ev.get("end_date") or d
    return last >= start and d <= end


def _sort_key(ev):
    return (ev["uk_date"], 0 if ev.get("start_utc") else 1, ev.get("start_utc") or datetime.max.replace(tzinfo=timezone.utc),
            IMPORTANCE_RANK[ev["importance"]], ev["title"])


def build_expanded_week_calendar(now: datetime | None = None, bls_fetch=fetch_bls_events_expanded,
                                 bea_fetch=fetch_bea_events_expanded,
                                 extra_fetchers: dict[str, Callable] | None = None):
    """Expanded calendar for the current Monday–Sunday (UK) week: invalid events dropped, duplicates merged,
    sorted chronologically. Past events of the week are KEPT and flagged `past`; the following Monday is excluded.

    `bls_fetch` / `bea_fetch` return the expanded BLS (CPI, PPI, jobs) and BEA (GDP, PCE) events.
    `extra_fetchers` maps a SOURCES_BY_KEY key -> zero-arg callable returning events (the page passes cached
    wrappers). Sources are fetched concurrently and a failing source never breaks the others.
    The original US-only calendar is `build_week_calendar()`, which is unchanged.

    Returns {"week_start","week_end","events":[display dicts],"errors":{label: msg},"complete":bool,
             "dropped_invalid":[(title, reason)],"sources_ok":[labels]}.  `complete` is True only if EVERY
    requested source loaded, so the page can say "nothing scheduled" only when that is actually known."""
    now = now or datetime.now(timezone.utc)
    start, end = week_bounds(now)
    events, errors, ok = [], {}, []

    try:
        for y in sorted({start.year, end.year}):
            events += bls_fetch(y)
        ok.append("BLS")
    except Exception as e:
        errors["BLS"] = str(e) or "BLS schedule unavailable"
    try:
        events += bea_fetch()
        ok.append("BEA")
    except Exception as e:
        errors["BEA"] = str(e) or "BEA schedule unavailable"

    extra = extra_fetchers or {}
    if extra:
        def run(item):
            key, fn = item
            try:
                return key, fn(), None
            except Exception as e:
                return key, [], (str(e) or f"{key} unavailable")
        with ThreadPoolExecutor(max_workers=min(8, len(extra))) as ex:
            for key, evs, err in ex.map(run, extra.items()):
                label = SOURCES_BY_KEY[key].label if key in SOURCES_BY_KEY else key
                if err:
                    errors[label] = err
                else:
                    events += evs
                    ok.append(label)

    valid, dropped = [], []
    for e in events:
        why = validate_event(e, now)
        (dropped.append((e.get("title", "?"), why)) if why else valid.append(e))
    week = [to_display_expanded(e, now) for e in valid if _in_window(e, now, start, end)]
    week = dedupe_events(week)
    week.sort(key=_sort_key)
    return {"week_start": start, "week_end": end, "events": week, "errors": errors,
            "complete": not errors, "dropped_invalid": dropped, "sources_ok": ok}


# ── ORIGINAL week logic (preserved unchanged; the page now uses build_expanded_week_calendar) ─────────────────
def to_display(event, now: datetime):
    """Add UK/ET display fields to an event dict (copy)."""
    uk = event["start_utc"].astimezone(UK)
    et = event["start_utc"].astimezone(ET)
    return {
        **event,
        "uk_date": uk.date(),
        "weekday": uk.strftime("%A"),
        "date_label": f"{uk.day} {uk.strftime('%b')}",
        "uk_time": uk.strftime("%H:%M"),
        "uk_tz": uk.strftime("%Z"),              # GMT or BST
        "et_time": et.strftime("%H:%M"),
        "et_tz": et.strftime("%Z"),              # EST or EDT
        "past": event["start_utc"] <= now.astimezone(timezone.utc),
    }


def build_week_calendar(now: datetime | None = None, bls_fetch=fetch_bls_events, bea_fetch=fetch_bea_events):
    """Events for the current Monday–Sunday (UK) week.

    Returns {"week_start", "week_end", "events": [display dicts], "errors": {"BLS": msg, "BEA": msg},
             "complete": bool}.  `complete` is True only if BOTH sources loaded, so the page can say
    "nothing scheduled" only when that is actually known."""
    now = now or datetime.now(timezone.utc)
    start, end = week_bounds(now)
    events, errors = [], {}

    try:
        for y in sorted({start.year, end.year}):
            events += bls_fetch(y)
    except Exception as e:
        errors["BLS"] = str(e) or "BLS schedule unavailable"
    try:
        events += bea_fetch()
    except Exception as e:
        errors["BEA"] = str(e) or "BEA schedule unavailable"

    week = [to_display(e, now) for e in events if start <= e["start_utc"].astimezone(UK).date() <= end]
    week.sort(key=lambda e: e["start_utc"])
    return {"week_start": start, "week_end": end, "events": week, "errors": errors, "complete": not errors}


def adapt_legacy_week_calendar(week_cal):
    """Return a COPY of a legacy build_week_calendar() result that render_week_html() can display.

    The legacy events only carry the original fields; the renderer also needs importance, category, status and
    description. They are filled in the same way as for the expanded calendar (`_event`), every legacy value is
    kept as is, events that are already complete pass through, and the input is never modified."""
    events = []
    for e in week_cal.get("events", []):
        if "importance" in e:
            events.append(dict(e))
            continue
        rich = {**_event(e["kind"], e["title"], e.get("detail", ""), e["start_utc"], e["source"], e["url"]), **e}
        rich["time_label"] = f"{e['uk_time']} {e['uk_tz']}".strip()
        events.append(rich)
    return {**week_cal, "events": events}


# ── rendering (pure HTML string; the page passes its palette so styling stays consistent) ──
_IMP_COLOURS = {HIGH: "red", MEDIUM: "gold", LOW: None}
_CAT_COLOURS = {"US": "cyan", "UK": "purple", "EU": "blue", "CRYPTO": "green", "IPO": "pink"}
_CAT_LABELS = {"IPO": IPO_CATEGORY_LABEL}


def _colour(C, name, fallback="#9AA0A6"):
    return C.get(name, fallback) if name else fallback


def _safe_url(u: str) -> str:
    return _html.escape(u, quote=True) if re.match(r"^https?://", u or "") else "#"


def _event_html(ev, C, subtle):
    esc = _html.escape
    imp_c = _colour(C, _IMP_COLOURS[ev["importance"]])
    cat_c = _colour(C, _CAT_COLOURS.get(ev["category"]))
    compact = ev["importance"] == LOW
    past = bool(ev.get("past"))
    past_tag = (f'<span style="font-size:13px;font-weight:700;color:{subtle};border:1px solid {subtle}66;'
                f'border-radius:3px;padding:0 6px;">PAST</span>' if past else "")
    badge = (f'<span style="font-size:13px;font-weight:700;letter-spacing:.06em;color:{imp_c};border:1px solid {imp_c};'
             f'border-radius:3px;padding:1px 7px;">{ev["importance"]}</span>')
    chip = (f'<span style="font-size:13px;font-weight:700;color:{cat_c};border:1px solid {cat_c}66;border-radius:3px;'
            f'padding:1px 7px;">{esc(_CAT_LABELS.get(ev["category"], ev["category"]))}</span>')
    status = ('<span style="font-size:13px;font-weight:700;color:%s;">✔ CONFIRMED</span>' % C["green"]
              if ev["confirmed"] else
              '<span style="font-size:13px;font-weight:700;color:%s;border:1px dashed %s;border-radius:3px;padding:0 6px;">'
              '◌ UNCONFIRMED DATE</span>' % (C["orange"], C["orange"]))
    when = esc(ev["time_label"])
    if ev.get("end_date"):
        when += f' · {esc(ev["date_label"])}'
    et = f' <span style="font-size:16px;color:{C["white"]};">({esc(ev["et_time"])} {esc(ev["et_tz"])})</span>' if ev["et_time"] else ""
    std = f' <span title="Publisher\'s standard release time" style="font-size:13px;color:{subtle};">std</span>' if ev.get("time_note") == "standard" else ""
    src = ev["source"] + (" (aggregator)" if ev.get("source_type") == "aggregator" else "")
    link = (f'<a href="{_safe_url(ev["url"])}" target="_blank" rel="noopener" style="color:{C["cyan"]};font-size:{15 if compact else 16}px;'
            f'font-weight:700;text-decoration:underline;white-space:nowrap;">Source: {esc(src)} ↗</a>')
    detail = f' <span style="font-size:{16 if compact else 17}px;color:{subtle};font-weight:400;">{esc(ev["detail"])}</span>' if ev["detail"] else ""
    title = f'<span style="font-size:{17 if compact else 20}px;font-weight:700;color:{C["white"]};">{esc(ev["title"])}</span>{detail}'
    time_s = f'<span style="font-size:{16 if compact else 18}px;font-weight:700;color:{C["white"]};">{when}</span>{et}{std}'
    loc = f'<span style="font-size:16px;color:{subtle};">📍 {esc(ev["location"])}</span>' if ev.get("location") else ""
    if compact:
        return (f'<div style="border-left:3px solid {imp_c};padding:6px 12px;margin:5px 0;display:flex;flex-wrap:wrap;'
                f'gap:4px 12px;align-items:center;">{badge}{chip}{title}{time_s}{past_tag}{loc}'
                f'{status if not ev["confirmed"] else ""}{link}</div>')
    desc = (f'<div style="font-size:16px;line-height:1.5;color:#D0D0D0;margin-top:5px;">{esc(ev["description"])}</div>'
            if ev.get("description") else "")
    mk = (f'<span style="font-size:16px;color:{C["gold"]};">Could affect: <b>{" · ".join(esc(m) for m in ev["markets"])}</b></span>'
          if ev.get("markets") else "")
    also = (f'<span style="font-size:14px;color:{subtle};">also listed by {esc(", ".join(ev["also_listed_by"]))}</span>'
            if ev.get("also_listed_by") else "")
    return (f'<div style="border-left:4px solid {imp_c};background:#0d0d0d;border-radius:0 4px 4px 0;padding:10px 14px;margin:8px 0;">'
            f'<div style="display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center;">{badge}{chip}{title}</div>'
            f'<div style="display:flex;flex-wrap:wrap;gap:4px 16px;align-items:baseline;margin-top:6px;">{time_s}{past_tag}{loc}{status}</div>'
            f'{desc}'
            f'<div style="display:flex;flex-wrap:wrap;gap:4px 18px;align-items:baseline;margin-top:6px;">{mk}{link}{also}</div></div>')


def render_week_html(week_cal, C, subtle, now: datetime | None = None, specs=None) -> str:
    """HTML for the calendar card body: events grouped by day and an unavailable-source notice. (`specs` is accepted for
    backwards compatibility; the Official-sources footer and legend were removed. Each event keeps its own source link.)"""
    esc = _html.escape
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(UK).date()
    specs = enabled_sources() if specs is None else specs
    body, current = "", None
    for ev in week_cal["events"]:
        if ev["uk_date"] != current:
            current = ev["uk_date"]
            tag = (f' <span style="font-size:13px;color:#000;background:{C["cyan"]};border-radius:3px;padding:1px 7px;'
                   f'vertical-align:middle;">TODAY</span>' if current == today else "")
            body += (f'<div style="font-size:20px;font-weight:700;color:{C["white"]};margin:14px 0 2px;">'
                     f'{esc(current.strftime("%A"))} {current.day} {esc(current.strftime("%b"))}{tag}</div>')
        body += _event_html(ev, C, subtle)
    if not body:
        body = (f'<div style="color:{subtle};font-size:17px;padding:10px 0;">No tracked economic or crypto events are scheduled this week.</div>'
                if week_cal["complete"] else
                f'<div style="color:{C["orange"]};font-size:17px;padding:10px 0;">Could not confirm this week\'s schedule.</div>')
    warn = ""
    if week_cal["errors"]:
        warn = (f'<div style="color:{C["orange"]};font-size:15px;padding-top:8px;">⚠ Unavailable right now: '
                f'{esc(", ".join(week_cal["errors"]))} — events from these sources may be missing above.</div>')
    return (f'<div class="mc" style="text-align:left;font-size:17px;">'
            f'<div style="max-height:760px;overflow-y:auto;padding-right:6px;">{body}</div>{warn}</div>')
