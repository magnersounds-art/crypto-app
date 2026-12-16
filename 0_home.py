"""
pages/0_Home.py

Command centre home page.

COLUMNS:
  BTC  — institutional/macro scoring. Financial weather report.
  ALT  — sentiment/velocity scoring. Culture and casino floor.

BANNER: any story scoring >= 95 shown across top of screen.

BADGES per story:
  Score pill        coloured by score value
  Tier badge        Tier 1/2/3/4
  Sentiment         Bullish/Bearish/Neutral
  Story Velocity    clone count across feeds
  Hype Meter        sensationalism word count
  Read Time         estimated read + style
  Entities          key nouns detected
  Polymarket badge  matching prediction market with probability

POLYMARKET:
  Loads once, cached 30 min.
  Each story gets a [PM ?] badge if a market matches.
  Click expander to approve/reject/fix the match.
  Liquidity label + extreme price alerts shown.
"""

import os
import sys
import time
import threading
import json
import streamlit as st
import requests
import re
import csv
import feedparser
import pandas as pd
import logging
from pathlib import Path
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv

# ── Path Optimization & Injection ───────────────────────────────────────────
ROOT = Path(__file__).parent.resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
if str(ROOT / "logic") not in sys.path:
    sys.path.insert(0, str(ROOT / "logic"))

# ── Local Core Module Imports ────────────────────────────────────────────────

load_dotenv(ROOT / ".env")
logger   = logging.getLogger(__name__)
RSS_PATH             = ROOT / "rss_active.csv"
HOME_NEWS_SOURCES_PATH = ROOT / "home_news_sources.csv"
# CRYPTO_APP_LOG_DIR lets the test-suite redirect the history logs so tests never write to live data.
_LOG_DIR = Path(os.environ.get("CRYPTO_APP_LOG_DIR") or ROOT)
NEWS_STORIES_LOG_PATH  = _LOG_DIR / "news_stories_log.csv"
LEGACY_SCORE_LOG_PATH   = _LOG_DIR / "legacy_score_breakdown.csv"

from market_data import fetch_market_data
from scoring_engine import ScoringEngine
from home_news_sources import fetch_all_signals
from home_news_scoring import build_news_stories, render_news_stories, log_news_stories_snapshot
import home_calendar
from home_signals import top_movers, early_attention
import home_overview
import home_history
import alt_volume
from defi_data import fetch_defi_overview, fetch_chain_tvl_table, fmt_usd as defi_fmt_usd, fmt_pct as defi_fmt_pct
from period_metrics import fetch_btc_eth_periods, alt_basket_stats, fetch_stablecoin_volume, volume_groups_table
from rsi_data import fetch_rsi_table
from support_resistance import fetch_btc_support_resistance
from sentiment_sources import collect_all_indicators
from sentiment_score import build_sentiment_payload
import html as _html

# Google Trends: read-only access to results ALREADY stored by the Coin Scanner pages. Home never
# calls guard.request(), so it can never trigger a live Google Trends request.
try:
    import trends_core
    _trends_guard = trends_core.get_guard()
except Exception:                       # module/library missing: Early Attention just uses news
    _trends_guard = None

scoring_engine = ScoringEngine()

# ── Colours ───────────────────────────────────────────────────────────────────
C = {
    "bg":      "#000000",
    "card":    "#0a0a0a",
    "border":  "#222222",
    "white":   "#FFFFFF",
    "muted":   "#555555",
    "green":   "#39FF14",
    "cyan":    "#00FFFF",
    "gold":    "#FFD700",
    "red":     "#FF3131",
    "pink":    "#FF1493",
    "purple":  "#A855F7",
    "orange":  "#FF5F1F",
    "blue":    "#007FFF",
}

SECTOR_COLOURS = {
    "AI":"#00FFFF","RWA":"#00FF7F","Layer 1":"#FF5F1F","Gaming":"#FF00FF",
    "Payments & Interoperability":"#007FFF","Privacy":"#8F00FF","Memes":"#FF3131",
    "DePIN":"#CCFF00","DeFi":"#4D4DFF",
}
# Approved monitored universe for Major Coins Rising / Top Sector / Movers / Early Attention.
# 53 coins — no fillers added to reach a round number.
SECTORS = {
    "AI":        ["fetch-ai","render-token","bittensor","akash-network","grass"],
    "RWA":       ["ondo-finance","mantra","pendle","centrifuge","clearpool"],
    "Layer 1":   ["solana","avalanche-2","sui","aptos","near","cosmos","the-open-network"],
    "Gaming":    ["immutable-x","gala","axie-infinity","beam-2","pixels","gods-unchained"],
    "Payments & Interoperability": ["ripple","stellar","algorand","quant-network","hedera-hashgraph","iota"],
    "Privacy":   ["monero","zcash","secret","pirate-chain","dash"],
    "Memes":     ["dogecoin","shiba-inu","pepe","dogwifcoin","bonk","floki","based-brett"],
    "DePIN":     ["helium","iotex","hivemapper","dimo"],
    "DeFi":      ["uniswap","aave","curve-dao-token","jupiter-exchange-solana","hyperliquid","sky","lido-dao"],
}


# ── CSS ───────────────────────────────────────────────────────────────────────
st.markdown(f"""
<style>
.stApp,.main,section.main,.block-container{{
    background:{C['bg']}!important;color:{C['white']}!important;
    font-family:'Courier New',monospace!important;
}}
section[data-testid="stSidebar"]{{
    background:#050505!important;border-right:1px solid {C['border']}!important;
}}

/* Sidebar page navigation — bigger, brighter text + hover highlight */
section[data-testid="stSidebar"] [data-testid="stSidebarNavLink"],
section[data-testid="stSidebar"] div[data-testid="stSidebarNav"] a,
section[data-testid="stSidebar"] div[data-testid="stSidebarNav"] span,
section[data-testid="stSidebar"] nav a,
section[data-testid="stSidebar"] nav span,
section[data-testid="stSidebar"] ul li a{{
    font-size:17px!important;
    font-weight:600!important;
    color:#EDEDED!important;
    font-family:'Courier New',monospace!important;
    letter-spacing:.02em!important;
    transition:color .15s ease, background-color .15s ease!important;
}}
section[data-testid="stSidebar"] [data-testid="stSidebarNavLink"]{{
    padding:6px 10px!important;
    border-radius:4px!important;
}}
section[data-testid="stSidebar"] [data-testid="stSidebarNavLink"]:hover,
section[data-testid="stSidebar"] div[data-testid="stSidebarNav"] a:hover,
section[data-testid="stSidebar"] div[data-testid="stSidebarNav"] a:hover span,
section[data-testid="stSidebar"] nav a:hover,
section[data-testid="stSidebar"] nav a:hover span,
section[data-testid="stSidebar"] ul li a:hover{{
    color:{C['green']}!important;
    background-color:rgba(57,255,20,0.08)!important;
}}
/* Currently active page in the nav */
section[data-testid="stSidebar"] [data-testid="stSidebarNavLink"][aria-current="page"],
section[data-testid="stSidebar"] [data-testid="stSidebarNavLink"][aria-current="page"] span,
section[data-testid="stSidebar"] div[data-testid="stSidebarNav"] a[aria-current="page"],
section[data-testid="stSidebar"] div[data-testid="stSidebarNav"] a[aria-current="page"] span{{
    color:{C['cyan']}!important;
    font-weight:700!important;
}}
div[data-testid="stSpinner"]{{
    position:fixed!important;
    top:12px!important;
    right:20px!important;
    left:auto!important;
    z-index:999999!important;
    background:#080808!important;
    padding:8px 14px!important;
    border:1px solid #39FF14!important;
    border-radius:6px!important;
}}
#MainMenu,footer,header{{visibility:hidden;}}
div[data-testid="stDecoration"]{{display:none;}}
.block-container{{padding-top:1rem;}}
h1,h2,h3,h4{{
    font-family:'Courier New',monospace!important;
    color:{C['white']}!important;font-weight:700!important;
}}

/* BREAKING SIGNAL — stand-alone callout for News Stories scoring >80 */
.bs-card{{
    background:{C['card']};
    border:3px solid #FF3B30;
    border-radius:8px;
    padding:20px 24px;
    margin-bottom:16px;
    box-shadow:0 0 20px rgba(255,59,48,0.35);
    animation:bs-pulse 2s infinite;
}}
.bs-label{{
    color:#FF453A;font-weight:800;font-size:15px;
    letter-spacing:.10em;margin-bottom:4px;
}}
.bs-score{{color:#FFD60A;font-weight:800;font-size:16px;margin-bottom:12px;}}
.bs-headline{{font-size:28px;line-height:1.3;font-weight:700;margin-bottom:10px;}}
.bs-headline a{{color:#FFFFFF;text-decoration:none;}}
.bs-headline a:hover{{text-decoration:underline;}}
.bs-meta{{font-size:14px;color:{C['muted']};font-family:'Courier New',monospace;}}
@keyframes bs-pulse{{0%{{border-color:#FF3B30;}}50%{{border-color:#8f0d0a;}}100%{{border-color:#FF3B30;}}}}

/* Metric cards */
.mc{{
    background:{C['card']};border:1px solid {C['border']};
    border-radius:6px;padding:16px 16px;text-align:center;
    min-height:108px;box-sizing:border-box;
}}
.mc-lbl{{font-size:16px;color:{C['muted']};text-transform:uppercase;
          letter-spacing:.08em;margin-bottom:5px;}}
.mc-val{{font-size:20px;font-weight:700;line-height:1.1;}}
.mc-sub{{font-size:16px;color:{C['muted']};margin-top:3px;}}
/* Home redesign: category headings, written conclusions, tiles, price/volume key, movers */
.cat-hdr{{font-size:16px;font-weight:700;color:{C['white']};letter-spacing:.06em;margin:6px 0 2px;
          text-transform:uppercase;margin:20px 0 8px;}}
.cat-sum{{background:{C['card']};border:1px solid {C['border']};border-left:3px solid {C['muted']};
          border-radius:6px;padding:8px 12px;height:96px;box-sizing:border-box;display:flex;
          align-items:center;font-size:16px;line-height:1.35;color:#EDEDED;overflow:hidden;}}
.mt{{background:{C['card']};border:1px solid {C['border']};border-radius:6px;padding:6px 10px;
     text-align:center;height:132px;box-sizing:border-box;display:flex;flex-direction:column;
     justify-content:center;overflow:hidden;}}
.mt-lbl{{font-size:14px;text-transform:uppercase;letter-spacing:.06em;margin-bottom:5px;line-height:1.25;}}
.mt-val{{font-size:24px;font-weight:700;line-height:1.1;}}
.mt-sub{{font-size:14px;color:#A0A0A0;margin-top:2px;line-height:1.3;}}
.mt-sub-em{{font-size:18px;color:#FFFFFF;font-weight:700;margin-top:2px;line-height:1.2;}}
.mt-lines{{text-align:left;}}
.mt-row{{display:flex;justify-content:space-between;gap:6px;font-size:14px;line-height:1.55;color:#FFFFFF;}}
.mt-l{{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}}
.lg-grid{{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:10px;}}
.lg-cell{{border:1px solid {C['border']};border-radius:6px;padding:8px 12px;font-size:13px;line-height:1.4;}}
.mm{{border:1px solid;border-radius:6px;padding:12px 14px;height:200px;box-sizing:border-box;overflow:hidden;}}
.mm-ttl{{font-size:16px;text-transform:uppercase;letter-spacing:.08em;margin-bottom:6px;}}
.mm-row{{display:flex;justify-content:space-between;gap:8px;font-size:13px;line-height:1.7;}}
.mm-name{{color:#FFFFFF;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}}
/* do not shrink Market Overview fonts on narrower screens */
@media (max-width:640px){{
  .cat-sum,.mt,.mm{{height:auto;min-height:104px;}}
  .lg-grid{{grid-template-columns:1fr;}}
}}
.fg-bar{{background:#111;border-radius:99px;height:8px;overflow:hidden;margin:6px 0 3px;}}


/* Compact Market Overview rows (no tiles) */
.mo-row{{display:flex;align-items:flex-start;gap:10px;padding:6px 10px;margin:0 0 4px 0;
  background:{C['card']};border:1px solid {C['border']};border-radius:6px;}}
.mo-arrow{{font-size:18px;font-weight:700;line-height:1.3;min-width:1.2em;flex-shrink:0;}}
.mo-title{{font-size:13px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;
  color:#FFFFFF;margin-right:8px;white-space:nowrap;flex-shrink:0;padding-top:2px;}}
/* Instant client-side dropdowns (native <details>, no Streamlit rerun) */
.mo-details{{margin:0 0 4px 0;}}
.mo-details > summary{{list-style:none;cursor:pointer;outline:none;}}
.mo-details > summary::-webkit-details-marker{{display:none;}}
.mo-details > summary:focus-visible{{outline:2px solid #00FFFF;outline-offset:2px;border-radius:6px;}}
.mo-details > summary .mo-row::after{{content:"▸";color:#A0A0A0;margin-left:auto;padding-left:10px;flex-shrink:0;}}
.mo-details[open] > summary .mo-row::after{{content:"▾";}}
.cat-row-host .mo-row::after{{content:"▸";color:#A0A0A0;margin-left:auto;padding-left:10px;flex-shrink:0;}}
.mo-sum{{font-size:20px;line-height:1.35;color:#EDEDED;flex:1;min-width:0;}}
.mo-wrap{{margin-bottom:2px;}}


/* Market Overview open/close arrow — no checkbox chrome */
button[data-testid="baseButton-secondary"].mo-arrow-btn,
div[data-testid="stButton"] > button.mo-arrow-btn {{
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  color: #A0A0A0 !important;
  font-size: 14px !important;
  padding: 0 4px !important;
  min-height: 1.5rem !important;
  line-height: 1.2 !important;
}}
div[data-testid="stButton"]:has(button.mo-arrow-btn) {{
  display: flex;
  justify-content: flex-end;
  align-items: center;
}}


/* Market Overview ▶/▼ toggles — strip button chrome (no checkbox) */
div[data-testid="stButton"] button {{
  transition: none !important;
}}
/* Prefer transparent secondary controls used as arrows */
div[data-testid="stButton"] button[kind="secondary"] {{
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  color: #C0C0C0 !important;
  font-size: 14px !important;
  padding: 2px 6px !important;
  min-height: 1.6rem !important;
}}
div[data-testid="stButton"] button[kind="secondary"]:hover {{
  color: #FFFFFF !important;
  background: transparent !important;
  border: none !important;
}}

/* Section headers */
.shdr{{
    font-size:13px;font-weight:700;letter-spacing:.08em;
    text-transform:uppercase;border-bottom:2px solid;
    padding-bottom:6px;margin-bottom:12px;
}}

/* Story card */
.sc{{
    background:{C['card']};border:1px solid {C['border']};
    border-radius:6px;padding:12px 14px;margin-bottom:8px;
}}
.sc:hover{{border-color:#333;}}
.sc-title{{font-size:13px;line-height:1.4;margin-bottom:6px;}}
.sc-title a{{color:{C['white']};text-decoration:none;}}
.sc-title a:hover{{color:{C['green']};}}

/* Badge row */
.badges{{
    display:flex;flex-wrap:wrap;gap:5px;
    margin-bottom:5px;align-items:center;
}}
.badge{{
    padding:2px 7px;border-radius:3px;font-size:10px;
    font-weight:700;font-family:'Courier New',monospace;
    white-space:nowrap;
}}

/* PM badge variants */
.pm-unverified{{background:#111122;color:{C['blue']};border:1px solid {C['blue']}44;cursor:pointer;}}
.pm-approved  {{background:#052e16;color:{C['green']};border:1px solid {C['green']}44;}}
.pm-rejected  {{background:#1a0000;color:{C['muted']};border:1px solid #33000044;text-decoration:line-through;}}

/* Story meta */
.sc-meta{{display:flex;gap:10px;font-size:11px;color:{C['muted']};flex-wrap:wrap;}}

/* News Stories card — separate from .sc so its sizing never affects
   the legacy BTC/ALT columns above/below it */
.ns-card{{
    background:{C['card']};border:1px solid {C['border']};
    border-radius:6px;padding:14px 16px;margin-bottom:10px;
}}
.ns-card:hover{{border-color:#333;}}
.ns-title{{font-size:26px;line-height:1.4;margin-bottom:10px;font-weight:600;}}
.ns-title a{{color:{C['white']};text-decoration:none;}}
.ns-title a:hover{{color:{C['green']};}}
.ns-meta{{
    display:flex;gap:12px;font-size:20px;color:{C['muted']};
    flex-wrap:wrap;margin-top:2px;
}}
.ns-calc{{
    font-size:20px;color:{C['white']};margin-top:8px;padding-top:8px;
    border-top:1px dashed {C['border']};line-height:1.6;
    font-family:'Courier New',monospace;
}}

/* Buttons */
div.stButton>button{{
    background:transparent!important;color:{C['white']}!important;
    border:1px solid {C['border']}!important;
    font-family:'Courier New',monospace!important;font-size:10px!important;
    padding:2px 8px!important;
}}
div.stButton>button:hover{{border-color:{C['green']}!important;color:{C['green']}!important;}}

/* Expander */
.stExpander{{background:{C['bg']}!important;border:1px solid {C['border']}!important;}}
.stExpander summary{{
    font-family:'Courier New',monospace!important;
    color:{C['white']}!important;background:{C['bg']}!important;
    font-size:11px!important;
}}
/* DeFi Overview dropdown: the heading itself is the clickable control */
.st-key-defi_dd [data-testid="stExpander"] summary{{
    font-size:13px!important;font-weight:700!important;letter-spacing:.08em!important;
    text-transform:uppercase!important;color:{C['purple']}!important;
}}
.st-key-defi_dd [data-testid="stExpander"] summary p{{
    font-size:13px!important;font-weight:700!important;letter-spacing:.08em!important;
    text-transform:uppercase!important;color:{C['purple']}!important;margin:0!important;
}}
.st-key-defi_dd [data-testid="stExpander"]{{border-color:{C['purple']}!important;}}
</style>
""", unsafe_allow_html=True)


# ── Data loaders ──────────────────────────────────────────────────────────────
@st.cache_data(ttl=300)
def load_market_data():
    return fetch_market_data()


@st.cache_data(ttl=1800)
def load_polymarkets():
    # Polymarket temporarily disabled.
    return []

@st.cache_data(ttl=300)
def load_sector_coins():
    """Raw CoinGecko /coins/markets rows for every coin in SECTORS — ONE call, shared by the sector
    leader, Market Movers and Early Attention (no extra API traffic). None on failure.
    Retries once after a short pause on transient rate-limit / network errors."""
    all_ids = list(dict.fromkeys([c for ids in SECTORS.values() for c in ids]))
    last_err = None
    for attempt in range(2):
        try:
            r = requests.get(
                "https://api.coingecko.com/api/v3/coins/markets",
                params={"vs_currency": "usd", "ids": ",".join(all_ids), "per_page": 250, "sparkline": "false", "price_change_percentage": "24h,7d,30d"},
                timeout=15,
            )
            status = getattr(r, "status_code", 200)
            if status == 429:
                last_err = "rate limited"
                if attempt == 0:
                    import time as _t
                    _t.sleep(2.5)
                    continue
            r.raise_for_status()
            data = r.json()
            if isinstance(data, list):
                return data
            last_err = "unexpected response shape"
        except Exception as e:
            last_err = str(e)
            if attempt == 0:
                import time as _t
                _t.sleep(1.5)
                continue
    logger.warning("load_sector_coins failed after retries: %s", last_err)
    return None




@st.cache_data(ttl=300)
def load_period_metrics():
    """BTC/ETH 24h/7d/30d + volume ratios. Separate from market_data.py."""
    try:
        return fetch_btc_eth_periods()
    except Exception as e:
        logger.warning("period metrics failed: %s", e)
        return {"btc": {}, "eth": {}}

@st.cache_data(ttl=300)
def load_stablecoin_volume():
    """Stablecoin volume basket (Binance). Cached: it used to be re-fetched on every page rerun."""
    try:
        return fetch_stablecoin_volume()
    except Exception as e:
        logger.warning("stablecoin volume failed: %s", e)
        return {"vol_24h": None, "vol_avg_30d": None, "vol_ratio_30d": None, "vol_pct_vs_avg": None,
                "basket": [], "note": "Stablecoin volume unavailable."}

@st.cache_data(ttl=300)
def load_sentiment(btc_mcap=None, stable_mcap=None):
    """Multi-source market sentiment (free sources only). 5 min cache. Failures → partial payload."""
    try:
        inds = collect_all_indicators(btc_mcap, stable_mcap)
        return build_sentiment_payload(inds)
    except Exception as e:
        logger.warning("sentiment load failed: %s", e)
        return {"overall": "INSUFFICIENT DATA", "summary": "Sentiment feeds failed to load.",
                "table": {"headers": ["Indicator", "Current Reading", "Direction", "Interpretation"],
                          "rows": [], "note": str(e)}, "indicators": []}

@st.cache_data(ttl=600)
def load_btc_sr():
    """BTC support/resistance from Binance BTCUSDT 4h + 1d candles. 10 min cache."""
    try:
        return fetch_btc_support_resistance(days=90)
    except Exception as e:
        logger.warning("BTC S/R failed: %s", e)
        return {"ok": False, "summary": "BTC support/resistance unavailable."}

@st.cache_data(ttl=3600)
def load_rsi_table(coin_ids):
    """Binance daily RSI(14) + RSI SMA(14) for monitored basket. 1h cache. Non-blocking."""
    try:
        return fetch_rsi_table(list(coin_ids))
    except Exception as e:
        logger.warning("RSI table failed: %s", e)
        return []

@st.cache_data(ttl=300)
def load_defi_overview():
    """DeFiLlama metrics for the Home DeFi section. 5 min cache. Confirmed endpoints only."""
    return fetch_defi_overview()

@st.cache_data(ttl=900)
def load_defi_chain_table():
    """Ranked chain TVL table with real 7d / 30d comparisons (DeFiLlama). 15 min cache."""
    return fetch_chain_tvl_table()

@st.cache_data(ttl=300)
def load_trending_coins():
    """CoinGecko /search/trending — ONE light call. Market cap and 24h change come from each item's own
    data block, so no extra request is needed. None on failure."""
    try:
        r = requests.get("https://api.coingecko.com/api/v3/search/trending", timeout=10)
        if getattr(r, "status_code", 200) == 429:
            import time as _t
            _t.sleep(2)
            r = requests.get("https://api.coingecko.com/api/v3/search/trending", timeout=10)
        r.raise_for_status()
        return home_overview.trending_rows(r.json().get("coins") or [], n=7)
    except Exception as e:
        logger.warning("trending fetch failed: %s", e)
        return None


@st.cache_data(ttl=300)
def load_sector_leader():
    coins = load_sector_coins()
    if coins is None:
        return None, None
    coin_map = {c["id"]: c for c in coins}
    avgs = {}
    for name, ids in SECTORS.items():
        chgs = [coin_map[i]["price_change_percentage_24h"] or 0
                for i in ids if i in coin_map]
        if chgs: avgs[name] = round(sum(chgs)/len(chgs), 2)
    if not avgs: return None, None
    best = max(avgs, key=avgs.get)
    return (best, avgs[best]), (min(avgs, key=avgs.get), avgs[min(avgs, key=avgs.get)])


# Official schedules (BLS + BEA cached 6 h; every other source cached 3 h, one cache entry per source so one
# slow/failed source never invalidates the rest). The "this week" window + past flag are recomputed on every
# render, so the calendar rolls over with the week and finished events are dimmed as PAST. A failed fetch
# raises, so failures are never cached.
@st.cache_data(ttl=21600, show_spinner=False)
def _cal_bls(year):
    return home_calendar.fetch_bls_events_expanded(year)


@st.cache_data(ttl=21600, show_spinner=False)
def _cal_bea():
    return home_calendar.fetch_bea_events_expanded()


@st.cache_data(ttl=10800, show_spinner=False)
def _cal_source(key):
    return home_calendar.fetch_source(key)


# Keywords that must appear in a title for it to be considered crypto-relevant.
# Checked case-insensitively. Add to this list as needed.
CRYPTO_KEYWORDS = {
    "bitcoin","btc","ethereum","eth","crypto","blockchain","defi","nft","altcoin",
    "stablecoin","usdt","usdc","solana","sol","xrp","ripple","cardano","ada",
    "binance","coinbase","kraken","uniswap","aave","polygon","matic","avax",
    "avalanche","chainlink","link","polkadot","dot","cosmos","atom","toncoin",
    "ton","sui","aptos","near","arbitrum","optimism","base","layer 2","l2",
    "layer 1","l1","degen","meme coin","memecoin","shiba","doge","dogecoin",
    "pepe","bonk","floki","wif","bittensor","tao","render","rndr","fetch","fet",
    "ocean","akash","ondo","mantra","pendle","hyperliquid","jupiter","lido",
    "staking","mining","halving","satoshi","wallet","exchange","cex","dex",
    "token","tokenized","tokenisation","tokenization","web3","dao","protocol",
    "on-chain","onchain","depin","rwa","real world asset","polymarket","prediction market",
    "etf","spot etf","sec","cftc","gensler","treasury","fed rate","interest rate",
    "institutional","blackrock","fidelity","microstrategy","strategy","grayscale",
    "whale","hodl","hodler","stablecoin","cbdc","central bank digital",
    "hack","exploit","rug pull","rugpull","liquidation","liquidated","funding rate",
    "open interest","long squeeze","short squeeze","market cap","dominance",
}

def _is_crypto_relevant(title: str) -> bool:
    """Return True if the title contains at least one crypto keyword."""
    t = title.lower()
    return any(kw in t for kw in CRYPTO_KEYWORDS)

def _dedupe(articles: list) -> list:
    """Remove near-duplicate titles (same base text, different wire prefixes)."""
    import re
    seen = {}
    result = []
    # Strip common wire prefixes like "(URGENT)", "(2nd LD)", "(LEAD)" before comparing
    prefix_re = re.compile(r"^\([^)]{1,20}\)\s*", re.IGNORECASE)
    for a in articles:
        key = prefix_re.sub("", a["title"]).strip().lower()[:120]
        if key not in seen:
            seen[key] = True
            result.append(a)
    return result


@st.cache_data(ttl=600)
def load_articles():
    """Fetch RSS, score with both BTC and ALT weights, add velocity + PM matches."""
    if not RSS_PATH.exists():
        st.warning(
            f"⚠️ RSS feed list not found at: `{RSS_PATH}`. "
            f"Create `rss_active.csv` with columns: name, rss_url, weight"
        )
        return [], [], []

    df = pd.read_csv(RSS_PATH, on_bad_lines="skip", engine="python")
    df.columns = [c.strip().lower() for c in df.columns]
    df["weight"] = pd.to_numeric(df.get("weight", 3), errors="coerce").fillna(3)

    if "rss_url" not in df.columns:
        st.error("⚠️ `rss_active.csv` is missing a `rss_url` column.")
        return [], [], []

    def _read_feed(row):
        """Parse ONE feed. Pure function so feeds can be fetched in parallel (order is preserved below)."""
        raw = []
        feed_errors = []
        try:
            feed = feedparser.parse(row["rss_url"])
            if feed.bozo and not feed.entries:
                feed_errors.append(
                    f"{row.get('name', row['rss_url'])}: "
                    f"{getattr(feed, 'bozo_exception', 'parse error')}"
                )
                return raw, feed_errors
            for entry in feed.entries[:15]:
                title = entry.get("title", "").strip()
                if not title:
                    continue
                # ── Hard filter: skip anything not crypto-related ──────────
                if not _is_crypto_relevant(title):
                    continue
                pub_dt, pub_str = None, ""
                if hasattr(entry, "published_parsed") and entry.published_parsed:
                    try:
                        pub_dt  = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc)
                        pub_str = pub_dt.strftime("%d %b %H:%M")
                    except Exception:
                        pass
                raw.append({
                    "title":   title,
                    "link":    entry.get("link", "#"),
                    "source":  row["name"],
                    "weight":  row["weight"],
                    "pub_dt":  pub_dt,
                    "pub_str": pub_str,
                })
        except Exception as e:
            feed_errors.append(f"{row.get('name', row.get('rss_url', '?'))}: {e}")
        return raw, feed_errors

    from concurrent.futures import ThreadPoolExecutor
    raw = []
    feed_errors = []
    _rows = [r for _, r in df.iterrows()]
    with ThreadPoolExecutor(max_workers=8) as _ex:
        for _items, _errs in _ex.map(_read_feed, _rows):      # map keeps the original feed order
            raw.extend(_items)
            feed_errors.extend(_errs)

    if feed_errors:
        with st.expander(f"⚠️ {len(feed_errors)} feed(s) failed to load"):
            for err in feed_errors:
                st.markdown(f"- `{err}`")

    # Deduplicate wire clones before scoring
    raw = _dedupe(raw)

    if not raw:
        st.error("No crypto articles retrieved. Check your RSS feeds or keyword list.")
        return [], [], []

    # Velocity (clone counts) is computed once across the full deduped set,
    # then BTC and ALT columns are scored separately since they use
    # different topic/weighting modes.
    raw = scoring_engine.add_velocity_scores(raw)
    btc_scored = scoring_engine.calculate_scores([a.copy() for a in raw], mode="btc")
    alt_scored = scoring_engine.calculate_scores([a.copy() for a in raw], mode="alt")

    # Filter BTC column: only Bitcoin/institutional/macro-adjacent topics
    btc_topics = {"Regulation", "Institutional", "Bitcoin", "ETF", "Macro",
                  "Security", "Market Stress", "Stablecoin", "Whale Activity"}
    btc_top    = [a for a in btc_scored if a.get("topic") in btc_topics][:10]
    if not btc_top:
        btc_top = btc_scored[:10]

    # Filter ALT column: altcoin/degen-adjacent topics only, never pure
    # Bitcoin/Regulation/Macro (those stay BTC-only)
    alt_excl   = {"Bitcoin", "Regulation", "Macro"}
    alt_only   = {"DeFi", "Layer 1", "Memes", "AI", "RWA/Tokenisation",
                  "Stablecoin", "Whale Activity", "Market Stress",
                  "Security", "ETF", "Institutional"}
    alt_top    = [a for a in alt_scored
                  if a.get("topic") not in alt_excl
                  and a.get("topic") in alt_only][:10]
    if not alt_top:
        # Broad fallback: anything that passed the crypto keyword filter and isn't pure macro
        alt_top = [a for a in alt_scored if a.get("topic") not in alt_excl][:10]

    # `btc_scored` is the full deduped/scored pool (not truncated to Top 10,
    # not topic-filtered) — returned as-is for the Home News Stories
    # attention filter, which does its own separate clustering/scoring on
    # top of it in home_news_scoring.py. This does NOT change what BTC/ALT
    # columns show above.
    return btc_top, alt_top, btc_scored


def get_banners(btc, alt):
    banners = [a for a in btc + alt if a.get("banner")]
    banners.sort(key=lambda x: x.get("score", 0), reverse=True)
    return banners


def highlight_headline(headline: str, green_words, red_words) -> str:
    """Wraps bullish words in green and bearish/critical words in red
    within a headline, reusing scoring_engine's existing word lists
    rather than inventing a new sentiment vocabulary. Used only by the
    Breaking Signal callout."""
    green_set = {w.lower() for w in green_words}
    red_set = {w.lower() for w in red_words}

    def _wrap(match):
        word = match.group(0)
        lw = word.lower()
        if lw in red_set:
            return f'<span style="color:#FF453A;">{word}</span>'
        if lw in green_set:
            return f'<span style="color:#30D158;">{word}</span>'
        return word

    return re.sub(r"[A-Za-z']+", _wrap, headline)


LEGACY_LOG_COLUMNS = [
    "logged_at_utc", "column", "source", "link", "title", "mode", "base",
    "feed_weight", "feed_weight_pts", "topic", "topic_pts",
    "threat_words_hit", "threat_pts", "institutional_words_hit",
    "institutional_pts", "clone_count", "velocity_pts", "hype_count",
    "hype_penalty", "raw_total", "final_score",
]


def log_legacy_score_breakdown(btc_list, alt_list, engine, log_path: Path, min_interval_minutes: int = 5):
    """Exports the exact point-by-point breakdown behind every article
    currently in the BTC/ALT pools (the same 20 articles the News
    Sentiment average is computed from) to a CSV. Throttled per session
    so normal page reruns don't spam it."""
    now = datetime.now(timezone.utc)
    last = st.session_state.get("_legacy_score_log_last_ts")
    if last and (now - last) < timedelta(minutes=min_interval_minutes):
        return
    st.session_state["_legacy_score_log_last_ts"] = now

    rows = []
    for a in btc_list:
        row = engine.explain_score(a, mode="btc")
        row.update({
            "logged_at_utc": now.strftime("%Y-%m-%d %H:%M:%S UTC"),
            "column": "BTC", "source": a.get("source"), "link": a.get("link"),
        })
        rows.append(row)
    for a in alt_list:
        row = engine.explain_score(a, mode="alt")
        row.update({
            "logged_at_utc": now.strftime("%Y-%m-%d %H:%M:%S UTC"),
            "column": "ALT", "source": a.get("source"), "link": a.get("link"),
        })
        rows.append(row)

    if not rows:
        return

    is_new = not log_path.exists()
    with open(log_path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=LEGACY_LOG_COLUMNS)
        if is_new:
            writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in LEGACY_LOG_COLUMNS})


# ── Badge renderers ───────────────────────────────────────────────────────────
def score_colour(s):
    if s >= 90: return C["pink"]
    if s >= 75: return C["green"]
    if s >= 60: return C["gold"]
    if s >= 45: return C["orange"]
    return C["muted"]

def sentiment_colour(s):
    if s == "Bullish": return C["green"]
    if s == "Bearish": return C["red"]
    return C["muted"]

def velocity_colour(level):
    return {"Extreme":C["pink"],"High":C["red"],"Medium":C["gold"],"Low":C["muted"]}.get(level,C["muted"])

def hype_colour(level):
    return {"High Risk":C["red"],"Medium Risk":C["gold"],"Low Risk":C["orange"],"Clean":C["muted"]}.get(level,C["muted"])

def render_badge(text, colour, bg_alpha="22"):
    return f'<span class="badge" style="background:{colour}{bg_alpha};color:{colour};border:1px solid {colour}44;">{text}</span>'

def render_pm_badge(pm, article_idx):
    """Render Polymarket badge. State stored in session_state."""
    if pm is None:
        return ""
    key    = f"pm_state_{article_idx}"
    state  = st.session_state.get(key, "unverified")
    prob   = pm.get("probability")
    p_str  = f"{prob:.0f}%" if prob is not None else "?"

    if state == "approved":
        return f'<span class="badge pm-approved">PM ✓ {p_str}</span>'
    if state == "rejected":
        return ""
    return f'<span class="badge pm-unverified">PM ? {p_str}</span>'


def render_story(article: dict, col_colour: str, story_idx: int, pm_markets: list):
    """Render a full story card with all badges and Polymarket integration."""
    score   = article.get("score", 0)
    sc      = score_colour(score)
    title   = article.get("title","")
    link    = article.get("link","#")
    source  = article.get("source","")
    pub_str = article.get("pub_str","")
    sent    = article.get("sentiment","Neutral")
    tier    = article.get("score_tier","")
    topic   = article.get("topic","")
    hype_n  = article.get("hype_count",0)
    hype_l  = article.get("hype_level","Clean")
    vel_n   = article.get("clone_count",0)
    vel_l   = article.get("velocity_level","Low")
    read    = article.get("readability",{})
    ents    = article.get("entities",[])
    pm      = article.get("polymarket")
    alert   = article.get("alert",False)
    banner  = article.get("banner",False)

    alert_html  = render_badge("⚡ ALERT",  C["pink"])  if alert  else ""
    banner_html = render_badge("🚨 BANNER", C["pink"])  if banner else ""
    pm_html     = render_pm_badge(pm, story_idx)

    # Score badge
    score_badge = f'<span class="badge" style="background:{sc}22;color:{sc};border:1px solid {sc}44;font-size:12px;padding:2px 10px;">{score:.0f}</span>'

    # Tier
    tier_col = {
        "Tier 1": C["green"],
        "Tier 2": C["cyan"],
        "Tier 3": C["gold"],
        "Tier 4": C["muted"],
    }.get(tier, C["muted"])
    tier_badge = render_badge(tier, tier_col)

    # Sentiment
    sent_badge = render_badge(sent, sentiment_colour(sent))

    # Topic
    topic_badge = render_badge(topic, col_colour) if topic else ""

    # Velocity
    vel_label  = f"🔄 Velocity: {vel_l} ({vel_n} clones)" if vel_n > 0 else f"🔄 Velocity: {vel_l}"
    vel_badge  = render_badge(vel_label, velocity_colour(vel_l))

    # Hype
    if hype_n > 0:
        hype_badge = render_badge(f"⚡ Hype: {hype_n} [{hype_l}]", hype_colour(hype_l))
    else:
        hype_badge = render_badge("✓ Clean", C["muted"])

    # Read time
    read_badge = render_badge(
        f"📖 {read.get('read_min','?')} min · {read.get('style','?')}",
        C["muted"],
    ) if read else ""

    # Entities
    ent_badges = " ".join(render_badge(e.title(), C["blue"]) for e in ents[:3]) if ents else ""

    st.markdown(f"""
<div class="sc">
  <div class="sc-title">
    <a href="{link}" target="_blank">{title}</a>
  </div>
  <div class="badges">
    {score_badge}
    {tier_badge}
    {sent_badge}
    {topic_badge}
    {alert_html}
    {banner_html}
    {pm_html}
  </div>
  <div class="badges">
    {vel_badge}
    {hype_badge}
    {read_badge}
    {ent_badges}
  </div>
  <div class="sc-meta">
    <span style="color:#888;">{source}</span>
    <span>{pub_str}</span>
  </div>
</div>
""", unsafe_allow_html=True)

    # ── Polymarket detail expander ─────────────────────────────────────────
    if pm is not None:
        pm_key   = f"pm_state_{story_idx}"
        pm_state = st.session_state.get(pm_key, "unverified")
        fix_key  = f"pm_fix_{story_idx}"

        if pm_state != "rejected":
            prob     = pm.get("probability")
            vol      = pm.get("volume", 0)
            liq      = pm.get("liquidity_label", {})
            pa       = pm.get("price_alert")
            question = pm.get("question","")
            end_date = pm.get("end_date","")[:10]
            pm_url   = pm.get("url","#")
            match_sc = pm.get("match_score", 0)

            with st.expander(f"📊 Polymarket match — {question[:55]}…"):
                # Market info
                st.markdown(f"""
<div style="background:#050510;border:1px solid {C['blue']}44;border-radius:6px;padding:12px 14px;font-family:'Courier New',monospace;">
  <div style="color:{C['blue']};font-size:11px;letter-spacing:.08em;margin-bottom:8px;">PREDICTION MARKET MATCH</div>

  <div style="font-size:13px;color:{C['white']};margin-bottom:10px;">
    <a href="{pm_url}" target="_blank" style="color:{C['white']};text-decoration:none;">
      {question}
    </a>
  </div>

  <div style="display:flex;gap:16px;flex-wrap:wrap;margin-bottom:10px;">
    <div>
      <div style="font-size:10px;color:{C['muted']};">PROBABILITY</div>
      <div style="font-size:20px;font-weight:700;color:{C['blue']};">{prob:.0f}%</div>
    </div>
    <div>
      <div style="font-size:10px;color:{C['muted']};">TOTAL POOL</div>
      <div style="font-size:20px;font-weight:700;color:{liq.get('colour',C['muted'])};">{fmt_volume(vol)}</div>
    </div>
    <div>
      <div style="font-size:10px;color:{C['muted']};">EXPIRES</div>
      <div style="font-size:14px;color:{C['white']};">{end_date or '—'}</div>
    </div>
    <div>
      <div style="font-size:10px;color:{C['muted']};">MATCH CONFIDENCE</div>
      <div style="font-size:14px;color:{C['gold']};">{match_sc*100:.0f}%</div>
    </div>
  </div>
""", unsafe_allow_html=True)

                # Liquidity badge
                liq_label = liq.get("label","—")
                liq_col   = liq.get("colour", C["muted"])
                liq_trust = liq.get("trustworthy", False)
                trust_str = "✓ Trustworthy signal" if liq_trust else "⚠ Untrustworthy — too thin"
                st.markdown(
                    f'<div style="margin-bottom:8px;">'
                    f'<span class="badge" style="background:{liq_col}22;color:{liq_col};border:1px solid {liq_col}44;">'
                    f'💧 {liq_label}</span>'
                    f'&nbsp;<span style="font-size:11px;color:{liq_col};">{trust_str}</span></div>',
                    unsafe_allow_html=True,
                )

                # Price alert
                if pa:
                    st.markdown(
                        f'<div class="badge" style="background:{pa["colour"]}22;color:{pa["colour"]};'
                        f'border:1px solid {pa["colour"]}44;display:inline-block;margin-bottom:8px;">'
                        f'{pa["icon"]} {pa["label"]}</div>',
                        unsafe_allow_html=True,
                    )

                st.markdown('</div>', unsafe_allow_html=True)

                # Approve / Reject / Fix buttons
                bc1, bc2, bc3 = st.columns(3)
                with bc1:
                    if st.button("✓ Approve", key=f"approve_{story_idx}"):
                        st.session_state[pm_key] = "approved"
                        st.rerun()
                with bc2:
                    if st.button("✕ Reject",  key=f"reject_{story_idx}"):
                        st.session_state[pm_key] = "rejected"
                        st.rerun()
                with bc3:
                    if st.button("🔍 Fix",    key=f"fix_{story_idx}"):
                        st.session_state[fix_key] = not st.session_state.get(fix_key, False)
                        st.rerun()

                # Fix input
                if st.session_state.get(fix_key):
                    new_kw = st.text_input(
                        "Re-search keyword:",
                        key=f"fixinput_{story_idx}",
                        placeholder="e.g. Powell rate cut",
                    )
                    if new_kw and st.button("Search", key=f"fixsearch_{story_idx}"):
                        new_match = match_article_to_market(new_kw, pm_markets)
                        if new_match:
                            article["polymarket"] = new_match
                            st.success(f"New match: {new_match['question'][:60]}")
                        else:
                            st.warning("No match found for that keyword.")


# ────────────────────────────────────────────────────────────────────────────
# PAGE
# ────────────────────────────────────────────────────────────────────────────
hc, rc = st.columns([7,1])
with hc:
    st.markdown(
        f'<h1 style="font-size:24px;margin-bottom:2px;">₿ CRYPTO FUNDAMENTAL</h1>',
        unsafe_allow_html=True,
    )
with rc:
    if st.button("↻"):
        st.cache_data.clear()
        st.rerun()


# ── Load data ─────────────────────────────────────────────────────────────────
# Independent network loaders run IN PARALLEL (each is already cached, so repeat visits are instant).
# Market Breadth RSI and Market Sentiment are NOT loaded here: they are fetched only when their category
# is opened (see the lazy category section below), then cached.
from concurrent.futures import ThreadPoolExecutor
from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx


def _run_parallel(jobs: dict, max_workers: int = 8) -> dict:
    """jobs: {name: (callable, args_tuple)} -> {name: result}. Exceptions from a job are re-raised on read,
    exactly as the old sequential calls would have raised them. Streamlit's run context is passed to the
    worker threads so @st.cache_data works inside them."""
    ctx = get_script_run_ctx()

    def _call(fn, args):
        if ctx is not None:
            add_script_run_ctx(threading.current_thread(), ctx)
        return fn(*args)

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {k: ex.submit(_call, fn, args) for k, (fn, args) in jobs.items()}
        return {k: f for k, f in futs.items()}


with st.spinner("Loading…"):
    _all_ids = list(dict.fromkeys([c for ids in SECTORS.values() for c in ids]))
    _futs = _run_parallel({
        "market_data":  (load_market_data, ()),
        "sector_coins": (load_sector_coins, ()),
        "periods":      (load_period_metrics, ()),
        "stables":      (load_stablecoin_volume, ()),
        "trending":     (load_trending_coins, ()),
        "articles":     (load_articles, ()),
        "signals":      (fetch_all_signals, (HOME_NEWS_SOURCES_PATH,)),
        # warm the caches of sections rendered further down so they do not load one-by-one later
        "btc_sr":       (load_btc_sr, ()),
        "defi":         (load_defi_overview, ()),
        "defi_chains":  (load_defi_chain_table, ()),
    })
    market_data          = _futs["market_data"].result()
    pm_markets           = load_polymarkets()
    sector_coins         = _futs["sector_coins"].result()
    _periods_be          = _futs["periods"].result()
    _alts_stats          = alt_basket_stats(sector_coins)
    _periods             = {"btc": _periods_be.get("btc") or {}, "eth": _periods_be.get("eth") or {}, "alts": _alts_stats, "global": _periods_be.get("global") or {}}
    _stables_vol         = _futs["stables"].result()
    _vol_table           = volume_groups_table(_periods, _alts_stats, _stables_vol)
    _trending_raw        = _futs["trending"].result()
    btc_stories, alt_stories, all_scored = _futs["articles"].result()
    log_legacy_score_breakdown(btc_stories, alt_stories, scoring_engine, LEGACY_SCORE_LOG_PATH)

    # Home News Stories attention filter — separate CSV, separate scorer.
    # home_news_sources.csv (NOT rss_active.csv) drives the external
    # Top/Featured/Most Read signal checks.
    external_signals = _futs["signals"].result()
    news_stories = build_news_stories(all_scored, external_signals, top_n=10)
    log_news_stories_snapshot(news_stories, NEWS_STORIES_LOG_PATH)

# Add PM matches
# Polymarket matching temporarily disabled.

fg   = market_data["fear_greed"]
glbl = market_data["global"]
btc  = market_data["btc"]

# ── BREAKING SIGNAL — use the new scorer's formal classification ────────────
_breaking = sorted(
    [s for s in news_stories if s.get("classification") == "BREAKING"],
    key=lambda s: s["attention_score"],
    reverse=True,
)
if _breaking:
    top = _breaking[0]
    highlighted = highlight_headline(
        top["headline"],
        green_words=scoring_engine.BULLISH_WORDS,
        red_words=scoring_engine.BEARISH_WORDS + scoring_engine.SYSTEMIC_THREAT_WORDS,
    )
    st.markdown(f"""
<div class="bs-card">
  <div class="bs-label">🚨 BREAKING SIGNAL</div>
  <div class="bs-score">SCORE {top['attention_score']}/100</div>
  <div class="bs-headline"><a href="{top['link']}" target="_blank">{highlighted}</a></div>
  <div class="bs-meta">{top['calc_line']}</div>
</div>
""", unsafe_allow_html=True)
    news_stories = [s for s in news_stories if s is not top]
else:
    st.markdown(f"""
<div style="background:{C['card']};border:1px dashed {C['border']};border-radius:6px;
    padding:16px 20px;margin-bottom:16px;text-align:center;color:{C['muted']};font-size:16px;">
  No story currently meets the BREAKING classification criteria.
</div>
""", unsafe_allow_html=True)

# ── Market Overview — seven compact category rows (no tiles) ─────────────────
st.markdown(
    f'<div class="shdr" style="border-color:{C["muted"]};color:{C["white"]};font-size:18px;">Market Overview</div>',
    unsafe_allow_html=True,
)

TITLE_NEUTRAL = C["white"]
SUBTLE = "#A0A0A0"
_esc = _html.escape

_TONE_COL = {"pos": C["green"], "neg": C["red"], "neutral": C["white"], "muted": SUBTLE}


def _tile_html(t):
    """Supporting metric tile used only inside Full analysis dropdowns."""
    col = _TONE_COL.get(t.get("tone"), C["white"])
    tint = f"background:{col}1A;border-color:{col};" if t.get("tone") in ("pos", "neg") else ""
    body = ""
    if t.get("lines"):
        body = '<div class="mt-lines">' + "".join(
            f'<div class="mt-row"><span class="mt-l">{_esc(r["left"])}</span>'
            f'<span style="color:{_TONE_COL.get(r.get("tone"), C["white"])};font-weight:700;">{_esc(r["right"])}</span></div>'
            for r in t["lines"]) + "</div>"
    elif t.get("value") not in (None, ""):
        body = f'<div class="mt-val" style="color:{col};">{_esc(str(t["value"]))}</div>'
    sub = t.get("sub")
    if sub and t.get("sub_emphasis"):
        sub_h = f'<div class="mt-sub-em">{_esc(str(sub))}</div>'
    else:
        sub_h = (f'<div class="mt-sub">{_esc(str(sub))}</div>' if sub else "")
    return (f'<div class="mt" style="{tint}">'
            f'<div class="mt-lbl" style="color:{col};">{_esc(t["label"])}</div>'
            f'{body}{sub_h}</div>')


def _legend_html(legend):
    cells = ""
    for key, text_ in legend["items"]:
        on = key == legend.get("active")
        col = {"buy": C["green"], "sell": C["red"]}.get(key, C["white"]) if on else SUBTLE
        edge = f"border-color:{col};" if on else ""
        cells += f'<div class="lg-cell" style="color:{col};{edge}">{_esc(text_)}</div>'
    return f'<div class="lg-grid">{cells}</div>'


_trending = None if _trending_raw is None else home_overview.fill_trending_mcaps(_trending_raw, sector_coins)
_sr_data = load_btc_sr()
_bc_kwargs = dict(
    market_data=market_data, sector_coins=sector_coins, trending=_trending, periods=_periods,
    sr_data=_sr_data, volume_table=_vol_table, history=home_history.history_for_home(),
    history_status=home_history.history_status(),
)
# First paint: no RSI table and no multi-indicator sentiment (both are fetched lazily when opened).
_snap_today = {}
_categories = home_overview.build_categories(**_bc_kwargs, rsi_rows=None, sentiment_payload=None,
                                              snapshot_out=_snap_today)
# Store today's real values so 7d / 30d comparisons accumulate (past days are never rewritten).
try:
    home_history.record_snapshot(_snap_today)
    alt_volume.record_snapshot(sector_coins)
except Exception as _e:
    logger.warning("history snapshot failed: %s", _e)

_overall = home_overview.overall_market_summary(market_data, sector_coins, periods=_periods)
st.markdown(
    f'<div style="background:{C["card"]};border:1px solid {C["border"]};border-left:3px solid {C["cyan"]};'
    f'border-radius:6px;padding:8px 12px;margin-bottom:6px;font-size:20px;line-height:1.4;color:{C["white"]};">'
    f'<span style="color:{C["cyan"]};font-weight:700;letter-spacing:.06em;text-transform:uppercase;font-size:13px;">'
    f'Market conditions</span>&nbsp;&nbsp;{_esc(_overall)}</div>',
    unsafe_allow_html=True,
)

# ── Category rows: native <details>/<summary> ────────────────────────────────
# Opening/closing happens entirely in the browser, so there is no Streamlit rerun, no data reload and
# no "Loading…" wait. All detail tables are rendered up front (they are small) and just shown/hidden.
def _cat_table_html(_cat):
    _table = _cat.get("table")
    _rsi = _cat.get("rsi_table")
    if not _table and not _rsi:
        _rows = []
        for t in list(_cat.get("key") or []) + list(_cat.get("all") or []):
            if t.get("lines"):
                for ln in t["lines"]:
                    _rows.append([t.get("label", ""), ln.get("left", ""), ln.get("right", "")])
            else:
                _rows.append([t.get("label", ""), t.get("value", "—"), t.get("sub") or ""])
        if _rows:
            _table = {"headers": ["Metric", "Value", "Detail"], "rows": _rows, "note": ""}
    out = ""
    if _table:
        _hdr = "".join(
            f'<th style="text-align:left;padding:6px 10px;color:{SUBTLE};font-size:14px;border-bottom:1px solid {C["border"]};">{_esc(h)}</th>'
            for h in _table["headers"]
        )
        _body = ""
        for row in _table["rows"]:
            _body += "<tr>" + "".join(
                f'<td style="padding:6px 10px;font-size:15px;color:{C["white"]};border-bottom:1px solid {C["border"]}22;">{_esc(str(cell))}</td>'
                for cell in row
            ) + "</tr>"
        out += (
            f'<table style="width:100%;border-collapse:collapse;margin:4px 0 10px;">'
            f'<thead><tr>{_hdr}</tr></thead><tbody>{_body}</tbody></table>'
            + (f'<div style="color:{SUBTLE};font-size:13px;margin-bottom:8px;">{_esc(_table.get("note") or "")}</div>'
               if _table.get("note") else "")
        )
    if _rsi:
        _rh = "".join(
            f'<th style="text-align:left;padding:6px 10px;color:{SUBTLE};font-size:14px;border-bottom:1px solid {C["border"]};">{h}</th>'
            for h in ["Coin", "RSI (14)", "RSI SMA (14)", "Interpretation"]
        )
        _rb = ""
        for r in _rsi:
            rsi_s = f'{r["rsi"]:.1f}' if r.get("rsi") is not None else "—"
            sma_s = f'{r["rsi_sma"]:.1f}' if r.get("rsi_sma") is not None else "—"
            _rb += (
                f'<tr><td style="padding:5px 10px;font-size:15px;color:{C["white"]};">{_esc(str(r.get("symbol") or r.get("id")))}</td>'
                f'<td style="padding:5px 10px;font-size:15px;color:{C["white"]};">{rsi_s}</td>'
                f'<td style="padding:5px 10px;font-size:15px;color:{C["white"]};">{sma_s}</td>'
                f'<td style="padding:5px 10px;font-size:15px;color:{SUBTLE};">{_esc(r.get("interpretation") or "")}</td></tr>'
            )
        _rsi_note = _cat.get("rsi_note") or ""
        out += (
            '' 
            + f'<table style="width:100%;border-collapse:collapse;"><thead><tr>{_rh}</tr></thead><tbody>{_rb}</tbody></table>'
        )
    # Support & Resistance transparency: a closed-by-default dropdown directly under the S/R figures.
    # Pure display — the HTML is built (and escaped) in sr_analysis.analysis_to_html; levels above are untouched.
    _tx = _cat.get("transparency_html")
    if _tx:
        out += (
            f'<details class="sr-why" style="margin:12px 10px 6px;border:1px solid {C["border"]};border-radius:8px;">'
            f'<summary style="cursor:pointer;padding:8px 12px;font-size:13px;font-weight:700;letter-spacing:.06em;'
            f'color:{C["cyan"]};outline:none;">HOW ARE THESE LEVELS CALCULATED?</summary>'
            f'<div style="padding:2px 14px 12px;">{_tx}</div></details>'
        )
    if not out:
        out = f'<div style="color:{SUBTLE};font-size:13px;padding:4px 10px;">No additional detail for this category.</div>'
    return out


# ── Market Sentiment: compact heading + four organised sections (display only — same data & scoring) ──
_SS_NAME = "font-size:15px;font-weight:700;color:#FFFFFF;"
_SS_VAL = f"font-size:15px;color:{C['cyan']};font-weight:700;margin-left:10px;"
_SS_PREV = f"font-size:13px;color:{SUBTLE};margin-left:10px;"
_SS_EXP = "font-size:14px;color:#EDEDED;line-height:1.4;margin:2px 0 0 0;"
_SS_HEAD = (f"font-size:13px;font-weight:700;letter-spacing:.08em;color:{C['cyan']};"
            f"border-bottom:1px solid {C['border']};padding:4px 0;margin:12px 0 6px 0;")
_SS_ROW = f"padding:6px 10px;margin:0 0 4px 0;background:{C['card']};border:1px solid {C['border']};border-radius:6px;"


def _ss_ind(payload, iid):
    for i in (payload or {}).get("indicators") or []:
        if i.get("id") == iid:
            return i
    return None


def _ss_f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _ss_row(name, reading, prev, sentence, extra=""):
    prev_html = f'<span style="{_SS_PREV}">{_esc(prev)}</span>' if prev else ""
    extra_html = f'<div style="font-size:13px;color:{SUBTLE};margin-top:2px;">{extra}</div>' if extra else ""
    return (f'<div style="{_SS_ROW}"><div><span style="{_SS_NAME}">{_esc(name)}</span>'
            f'<span style="{_SS_VAL}">{_esc(reading)}</span>{prev_html}</div>{extra_html}'
            f'<div style="{_SS_EXP}">{_esc(sentence)}</div></div>')


def _ss_unavailable(name, ind):
    why = (ind or {}).get("interpretation") or "No live data."
    return _ss_row(name, "Unavailable", None, why)


def _ss_fear_greed(p):
    i = _ss_ind(p, "fear_greed")
    if not i or not i.get("available"):
        return _ss_unavailable("Fear & Greed", i)
    v = _ss_f(i.get("value"))
    d = i.get("detail") or {}
    zone = ("extreme fear" if v < 25 else "fear" if v < 47 else "neutral" if v < 55
            else "greed" if v < 75 else "extreme greed")
    prev = " · ".join(x for x in (f"yesterday {d['previous']}" if d.get("previous") is not None else "",
                                   f"7d ago {d['week_ago']}" if d.get("week_ago") is not None else "") if x)
    return _ss_row("Fear & Greed", f"{v:.0f} ({zone})", prev,
                   f"A 0–100 mood gauge: low means fear, high means greed. {v:.0f} is in the {zone} zone.")


def _ss_trends(p):
    i = _ss_ind(p, "google_trends")
    if not i or not i.get("available"):
        return _ss_unavailable("Google Trends (BTC)", i)
    v = _ss_f(i.get("value"))
    disp = str(i.get("display") or "")
    reading, _, rest = disp.partition(" (")
    prev = ("(" + rest) if rest else ""
    lvl = "low" if v is not None and v < 30 else "moderate" if v is not None and v < 60 else "high"
    return _ss_row("Google Trends (BTC)", reading or "—", prev,
                   f"Relative search interest in Bitcoin (100 = the 3-month peak). Retail interest looks {lvl}.")


def _ss_funding(p):
    i = _ss_ind(p, "funding")
    if not i or not i.get("available"):
        return _ss_unavailable("Funding rate (BTC)", i)
    avg = _ss_f(i.get("value")) or 0.0
    pct = avg * 100
    d = i.get("detail") or {}
    ex = " · ".join(f"{k} {v:+.4f}%" for k, v in d.items() if isinstance(v, (int, float)))
    hist = d.get("okx_history_pct") or []
    prev = f"OKX last {len(hist)} settlings avg {sum(hist) / len(hist):+.4f}%" if hist else ""
    a = abs(pct)
    size = "close to flat" if a < 0.005 else "modest" if a < 0.03 else "elevated" if a < 0.1 else "extreme"
    if pct > 0.005:
        sent = (f"Positive funding means long positions pay short positions. The rate is {size}"
                + ("." if a >= 0.1 else ", not an extreme reading."))
    elif pct < -0.005:
        sent = (f"Negative funding means short positions pay long positions. The rate is {size}"
                + ("." if a >= 0.1 else ", not an extreme reading."))
    else:
        sent = "Funding is close to zero, so neither longs nor shorts are paying much to hold positions."
    return _ss_row("Funding rate", f"{pct:+.4f}% average", prev, sent,
                   extra=_esc(ex) if ex else "")


def _ss_oi(p):
    i = _ss_ind(p, "open_interest")
    if not i or not i.get("available"):
        return _ss_unavailable("Open Interest (OI)", i)
    chg = (i.get("detail") or {}).get("chg_pct")
    prev = f"24h change {chg:+.1f}%" if isinstance(chg, (int, float)) else ""
    src = i.get("source") or "the exchange"
    return _ss_row("Open Interest (OI)", str(i.get("display") or "—").split(" · ")[0], prev,
                   f"The total USD value of outstanding BTC perpetual contracts ({src}). "
                   "Rising OI means more exposure is building; falling OI means exposure is reducing.")


def _ss_ls(p):
    i = _ss_ind(p, "long_short")
    if not i or not i.get("available"):
        return _ss_unavailable("Long/Short ratio", i)
    v = _ss_f(i.get("value"))
    prev_v = _ss_f((i.get("detail") or {}).get("prev"))
    skew = ("heavily skewed towards longs" if v >= 2 else "skewed towards longs" if v >= 1.2
            else "heavily skewed towards shorts" if v <= 0.5 else "skewed towards shorts" if v <= 0.85
            else "roughly balanced")
    return _ss_row("Long/Short ratio", f"{v:.2f}", f"previous {prev_v:.2f}" if prev_v else "",
                   f"There are about {v:.2f} long accounts for every short account, so positioning is {skew}.")


def _ss_dvol(p):
    i = _ss_ind(p, "dvol")
    if not i or not i.get("available"):
        return _ss_unavailable("DVOL (BTC)", i)
    v = _ss_f(i.get("value"))
    prev = _ss_f((i.get("detail") or {}).get("previous"))
    return _ss_row("DVOL", f"{v:.1f}", f"previous {prev:.1f}" if prev else "",
                   "Options-implied expected volatility (higher means bigger price swings are priced in). "
                   "It is not the direction BTC is expected to move.")


def _ss_pc(p, iid, name, kind):
    i = _ss_ind(p, iid)
    if not i or not i.get("available"):
        return _ss_unavailable(name, i)
    v = _ss_f(i.get("value"))
    d = i.get("detail") or {}
    pk, ck = ("put_oi", "call_oi") if kind == "oi" else ("put_vol", "call_vol")
    cnt = ""
    if _ss_f(d.get(pk)) is not None and _ss_f(d.get(ck)) is not None:
        cnt = f"puts {_ss_f(d[pk]):,.0f} · calls {_ss_f(d[ck]):,.0f}"
    if kind == "oi":
        sent = ("There are more call contracts than put contracts currently open." if v < 0.98 else
                "There are more put contracts than call contracts currently open." if v > 1.02 else
                "Put and call contracts open are about equal.")
    else:
        sent = ("More call contracts than put contracts were traded during the measured period." if v < 0.98 else
                "More put contracts than call contracts were traded during the measured period. "
                "This does not prove traders are bearish." if v > 1.02 else
                "Put and call contracts traded were about equal.")
        if v < 0.98:
            sent += " This does not prove traders are bullish."
    return _ss_row(name, f"{v:.2f}", None, sent, extra=_esc(cnt) if cnt else "")


def _ss_options_ref():
    li = lambda t: f'<li style="margin:2px 0;">{t}</li>'
    items = "".join([
        li("<b>Buying a PUT:</b> generally benefits when BTC falls."),
        li("<b>Buying a CALL:</b> generally benefits when BTC rises."),
        li("<b>Selling a PUT:</b> collects a premium but may require buying BTC at the strike price."),
        li("<b>Selling a CALL:</b> collects a premium but may require selling BTC at the strike price."),
        li("<b>Open Interest:</b> contracts still open."),
        li("<b>Volume:</b> contracts traded during the measured period."),
    ])
    ratios = ("<b>Put/call ratios:</b> below 1 = more calls than puts · 1 = equal numbers · above 1 = more puts than calls. "
              "The ratios do not show whether traders bought or sold the contracts, so they cannot "
              "independently confirm bullish or bearish sentiment.")
    return (f'<div style="{_SS_ROW}"><div style="{_SS_NAME}">Options Quick Reference</div>'
            f'<ul style="{_SS_EXP}padding-left:18px;margin:4px 0;">{items}</ul>'
            f'<div style="{_SS_EXP}">{ratios}</div></div>')


def _ss_ssr(p):
    i = _ss_ind(p, "ssr")
    if not i or not i.get("available"):
        return _ss_unavailable("Stablecoin Supply Ratio", i)
    return _ss_row("Stablecoin Supply Ratio", f"{_ss_f(i.get('value')):.1f}", None,
                   "This compares Bitcoin's market capitalisation with major stablecoin market capitalisation. "
                   "It is a liquidity context indicator, not proof that stablecoins are ready to enter the market.")


def _sentiment_summary(payload):
    """One short sentence: overall reading + why. Wording only — built from the same indicator values."""
    overall = (payload or {}).get("overall") or "INSUFFICIENT DATA"
    if overall == "INSUFFICIENT DATA":
        return "Overall INSUFFICIENT DATA — too few live sentiment feeds are available to call a direction."
    parts = []
    fg = _ss_ind(payload, "fear_greed")
    if fg and fg.get("available") and _ss_f(fg.get("value")) is not None:
        v = _ss_f(fg["value"])
        z = ("in extreme fear" if v < 25 else "in the fear zone" if v < 47 else "neutral" if v < 55
             else "in the greed zone" if v < 75 else "in extreme greed")
        parts.append(f"Fear & Greed is {z}")
    fu = _ss_ind(payload, "funding")
    if fu and fu.get("available") and _ss_f(fu.get("value")) is not None:
        pct = _ss_f(fu["value"]) * 100
        parts.append("funding is " + ("positive" if pct >= 0.03 else "slightly positive" if pct > 0.005
                                       else "negative" if pct <= -0.03 else "slightly negative" if pct < -0.005
                                       else "flat"))
    ls = _ss_ind(payload, "long_short")
    if ls and ls.get("available") and _ss_f(ls.get("value")) is not None:
        v = _ss_f(ls["value"])
        parts.append("futures accounts are " + ("heavily skewed long" if v >= 2 else "skewed long" if v >= 1.2
                                                 else "heavily skewed short" if v <= 0.5 else "skewed short" if v <= 0.85
                                                 else "balanced"))
    pv = _ss_ind(payload, "pc_vol")
    if pv and pv.get("available") and _ss_f(pv.get("value")) is not None:
        v = _ss_f(pv["value"])
        parts.append("recent options activity shows " + ("more put than call volume" if v > 1.02
                                                          else "more call than put volume" if v < 0.98
                                                          else "equal put and call volume"))
    if not parts:
        return f"Overall {overall} — limited live data."
    body = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + ", and " + parts[-1]
    scores = [_ss_f(i.get("score")) for i in (payload.get("indicators") or []) if i.get("available")]
    scores = [x for x in scores if x is not None]
    tail = (" These signals conflict, so there is no clear directional consensus."
            if scores and max(scores) - min(scores) >= 1.0 else "")
    return f"Overall {overall} — {body}.{tail}"


def _sentiment_body_html(payload):
    def sec(title, rows):
        return f'<div style="{_SS_HEAD}">{title}</div>' + "".join(rows)
    return (
        sec("MARKET EMOTION", [_ss_fear_greed(payload), _ss_trends(payload)]) +
        sec("FUTURES &amp; LEVERAGE", [_ss_funding(payload), _ss_oi(payload), _ss_ls(payload)]) +
        sec("OPTIONS", [_ss_dvol(payload), _ss_pc(payload, "pc_oi", "Put/Call Open Interest Ratio", "oi"),
                        _ss_pc(payload, "pc_vol", "Put/Call Volume Ratio", "vol"), _ss_options_ref()]) +
        sec("VOLATILITY &amp; LIQUIDITY", [_ss_ssr(payload)])
    )


def _cat_details_html(_cat, open_=False):
    """One category as a native <details> block (opens/closes in the browser, no rerun)."""
    _sum = (_cat.get("sentences") or ["—"])[0]
    _payload = _cat.get("_payload")
    if _cat.get("title") == "Market Sentiment" and _payload:
        _sum = _sentiment_summary(_payload)
        _body = _sentiment_body_html(_payload)
    else:
        _body = _cat_table_html(_cat)
    return (
        f'<details class="mo-details"{" open" if open_ else ""}><summary>'
        f'<div class="mo-row" style="margin:0;">'
        f'<span class="mo-title">{_esc(_cat["title"])}</span>'
        f'<span class="mo-sum">{_esc(_sum)}</span></div></summary>'
        f'{_body}</details>'
    ).replace("\n", " ")


# ── Lazy categories: data is fetched only when the category is first opened, then cached ──────────────
# Market Breadth -> RSI table (Binance, ~40 coins).  Market Sentiment -> full multi-indicator sentiment.
# Until opened, the heading shows the same text as before (Breadth never needed RSI for its sentence;
# Sentiment falls back to Fear & Greed).  The first click runs ONLY this fragment (not the whole page);
# once loaded, the category becomes a native <details> so later open/close clicks are instant.
_LAZY_TITLES = ("Market Breadth", "Market Sentiment")


_SSR_INPUTS = ((_periods.get("btc") or {}).get("mcap"), (_periods.get("global") or {}).get("stable_mcap"))
_LAZY_LOADERS = {
    "Market Breadth":   (load_rsi_table, (tuple(_all_ids),)),
    "Market Sentiment": (load_sentiment, _SSR_INPUTS),
}


@st.cache_resource
def _prefetch_registry():
    return {"pool": ThreadPoolExecutor(max_workers=2), "bg_pool": ThreadPoolExecutor(max_workers=2), "jobs": {}}


def _start_history_backfills():
    """Real 7d/30d history + per-coin altcoin volume history are filled in the BACKGROUND (paced for the free
    CoinGecko limits; both stop at the first rate-limit and resume later). They never block the page."""
    reg = _prefetch_registry()
    now = time.time()
    for name, ok, fn, args in (
        ("hist_bf", home_history.needs_backfill(), home_history.backfill, ()),
        ("alt_bf", bool(alt_volume.coins_needing_history(sector_coins)), alt_volume.backfill, (sector_coins,)),
    ):
        job = reg["jobs"].get(name)
        if not ok or (job and (not job["fut"].done() or now - job["t"] < 600)):
            continue
        reg["jobs"][name] = {"fut": reg["bg_pool"].submit(fn, *args), "t": now}


def _start_prefetch():
    """Warm the caches for the two lazy categories in the BACKGROUND right after first paint, so by the time a
    category is clicked its data is already cached (no wait). Does not block the page. Re-submits only when
    the previous run is finished and older than 2 minutes (cached calls are instant anyway)."""
    reg = _prefetch_registry()
    ctx = get_script_run_ctx()
    now = time.time()
    for title, (fn, args) in _LAZY_LOADERS.items():
        job = reg["jobs"].get(title)
        if job and (not job["fut"].done() or now - job["t"] < 120):
            continue

        def _call(fn=fn, args=args):
            if ctx is not None:
                add_script_run_ctx(threading.current_thread(), ctx)
            return fn(*args)

        reg["jobs"][title] = {"fut": reg["pool"].submit(_call), "t": now}


def _prefetch_wait(title, timeout=60):
    """If a background fetch for this category is in flight, wait for it instead of fetching twice."""
    job = _prefetch_registry()["jobs"].get(title)
    if job and not job["fut"].done():
        try:
            job["fut"].result(timeout=timeout)
        except Exception:
            pass


def _prefetch_ready(title):
    job = _prefetch_registry()["jobs"].get(title)
    return bool(job and job["fut"].done() and job["fut"].exception() is None)


def _enriched_category(title):
    """Fetch (cached) the lazy data for `title` and rebuild that one category with it."""
    _prefetch_wait(title)
    kw = dict(_bc_kwargs)
    if title == "Market Breadth":
        kw["rsi_rows"] = load_rsi_table(tuple(_all_ids))
        kw["sentiment_payload"] = None
    else:
        kw["rsi_rows"] = None
        kw["sentiment_payload"] = load_sentiment(*_SSR_INPUTS)
    for c in home_overview.build_categories(**kw):
        if c["title"] == title:
            if title == "Market Sentiment":
                c = dict(c, _payload=kw["sentiment_payload"])    # drives the redesigned sentiment layout
            return c
    return None


_CAT_ROW_CSS = """
.cat-row-host{cursor:pointer;outline:none;}
.cat-row-host:focus-visible{outline:2px solid #00FFFF;outline-offset:2px;border-radius:6px;}
"""
_CAT_ROW_HTML = """<div class="cat-row-host" role="button" tabindex="0" aria-expanded="false"><div class="mo-row" style="margin:0;"><span class="mo-title"></span><span class="mo-sum"></span></div></div>"""
_CAT_ROW_JS = """
const controllers = new WeakMap();      // one controller per mount element: no duplicate listeners after reruns
const sessionToken = Math.random().toString(36).slice(2);
let sent = 0;

export default function (component) {
  const { parentElement, data, setTriggerValue } = component;
  const previous = controllers.get(parentElement);
  if (previous) previous.dispose();

  const host = parentElement.querySelector('.cat-row-host');
  if (!host) return;
  const d = data || {};
  const row = host.querySelector('.mo-row');
  const titleEl = host.querySelector('.mo-title');
  const sumEl = host.querySelector('.mo-sum');
  const title = d.title || '';
  const summary = d.summary || '';
  if (titleEl.textContent !== title) titleEl.textContent = title;
  if (sumEl.textContent !== summary) sumEl.textContent = summary;

  let arrowEl = row.querySelector('.mo-arrow');   // Market Direction's up/down data arrow (not a toggle)
  if (d.arrow) {
    if (!arrowEl) { arrowEl = document.createElement('span'); arrowEl.className = 'mo-arrow'; row.insertBefore(arrowEl, row.firstChild); }
    if (arrowEl.textContent !== d.arrow) arrowEl.textContent = d.arrow;
    arrowEl.style.color = d.arrow_color || '';
  } else if (arrowEl) { arrowEl.remove(); }

  host.setAttribute('aria-expanded', d.open ? 'true' : 'false');

  const send = (via) => {
    sent += 1;
    setTriggerValue('toggle', { id: sessionToken + '-' + sent, n: sent, via: via });
  };
  const onClick = () => send('mouse');
  const onKeyDown = (e) => {
    if (e.key === 'Enter' || e.key === ' ' || e.code === 'Space') {
      e.preventDefault();               // stops Space from scrolling the page
      if (!e.repeat) send(e.key === 'Enter' ? 'Enter' : 'Space');
    }
  };
  host.addEventListener('click', onClick);
  host.addEventListener('keydown', onKeyDown);

  const dispose = () => {
    host.removeEventListener('click', onClick);
    host.removeEventListener('keydown', onKeyDown);
    controllers.delete(parentElement);
  };
  controllers.set(parentElement, { dispose });
  return dispose;
}
"""


def _cat_row_noop():
    pass


def _cat_row_value(res, name):
    """Read a named value from the component result (attribute or mapping access)."""
    if res is None:
        return None
    v = getattr(res, name, None)
    if v is None:
        try:
            v = res.get(name)
        except Exception:
            v = None
    return v


try:
    _cat_row = st.components.v2.component(
        "home_category_row", html=_CAT_ROW_HTML, css=_CAT_ROW_CSS, js=_CAT_ROW_JS, isolate_styles=False)
except Exception as _e:               # safety net only: falls back to the previous ▶/▼ header
    logger.warning("category row component unavailable, using legacy header: %s", _e)
    _cat_row = None


def _cat_row_render(key, data):
    try:
        return _cat_row(key=key, data=data, on_toggle_change=_cat_row_noop)
    except TypeError:
        return _cat_row(key=key, data=data)



@st.fragment
def _lazy_category(title):
    base = next((c for c in _categories if c["title"] == title), None)
    if base is None:
        return
    loaded_k, once_k = f"lz_loaded_{title}", f"lz_open_once_{title}"
    shown_k = f"lz_hdr_shown_{title}"
    # Data already warmed in the background and the clickable header was never shown -> go straight to the
    # instant native dropdown. (If the header WAS shown, the click handler below owns the transition so the
    # click opens the category.)
    if not st.session_state.get(loaded_k) and not st.session_state.get(shown_k) and _prefetch_ready(title):
        st.session_state[loaded_k] = True
    if st.session_state.get(loaded_k):
        cat = _enriched_category(title) or base            # cached call: instant
        st.markdown(_cat_details_html(cat, open_=bool(st.session_state.pop(once_k, False))),
                    unsafe_allow_html=True)
        return

    # Not loaded yet: show the clickable heading; the first click loads the data.
    st.session_state[shown_k] = True
    _sum = (base.get("sentences") or ["—"])[0]
    clicked = False
    row_ok = False
    if _cat_row is not None:
        try:
            res = _cat_row_render(f"mo_row_{title}", {"title": title, "summary": _sum, "arrow": "",
                                                       "arrow_color": "", "open": False})
            row_ok = True
            tg = _cat_row_value(res, "toggle")
            lk = f"mo_last_{title}"
            if isinstance(tg, dict) and tg.get("id") and tg["id"] != st.session_state.get(lk):
                st.session_state[lk] = tg["id"]            # de-dupe: one browser event = one toggle
                clicked = True
        except Exception as _e:
            logger.warning("category row render failed, using legacy header: %s", _e)
    if not row_ok:
        st.markdown(f'<div class="mo-row" style="margin:0;"><span class="mo-title">{_esc(title)}</span>'
                    f'<span class="mo-sum">{_esc(_sum)}</span></div>', unsafe_allow_html=True)
        clicked = st.button("▶", key=f"mo_btn_{title}", help="Open and load detail")
    if clicked:
        with st.spinner(f"Loading {title}…"):
            _enriched_category(title)                      # fetch + cache now
        st.session_state[loaded_k] = True
        st.session_state[once_k] = True
        try:
            st.rerun(scope="fragment")                     # normal case: only this category re-renders
        except Exception:                                  # not inside a fragment rerun: fall back to a full rerun
            st.rerun()


_start_prefetch()
_start_history_backfills()

_sr_fragment = getattr(st, "fragment", None) or (lambda f: f)


@_sr_fragment
def _render_sr_copy_button():
    """Copy S/R Analysis: toggles a code block holding the diagnostic report (st.code has its own copy icon).
    Uses the same 10-minute cached load_btc_sr() as the S/R section, so the report matches what is on screen."""
    if st.button("Copy S/R Analysis", key="sr_copy_btn"):
        st.session_state["sr_report_open"] = not st.session_state.get("sr_report_open", False)
    if st.session_state.get("sr_report_open"):
        try:
            from sr_report import build_sr_report
            st.code(build_sr_report(load_btc_sr()), language="text")
        except Exception as e:
            st.error(f"S/R report could not be built: {e}")


for _cat in _categories:
    if _cat["title"] in _LAZY_TITLES:
        _lazy_category(_cat["title"])
    else:
        st.markdown(_cat_details_html(_cat), unsafe_allow_html=True)
        if _cat["title"] == "Support & Resistance":
            _render_sr_copy_button()

st.markdown("<br>", unsafe_allow_html=True)

st.markdown("<br>", unsafe_allow_html=True)


# ── Five Questions Every Trader Should Ask ────────────────────────────────
_q_by_title = {c.get("title"): c for c in _categories}

def _trader_read(*titles):
    parts = []
    for title in titles:
        category = _q_by_title.get(title, {})
        sentences = category.get("sentences") or []
        parts.extend(str(s).strip() for s in sentences if s and str(s).strip())
    return " ".join(dict.fromkeys(parts)) or "Relevant live data is currently unavailable."

_trader_questions = [
    (
        "1. MARKET DIRECTION",
        "Who is in control: buyers or sellers?",
        "Compare BTC and ETH across 24h, 7d and 30d. Check whether their direction agrees. "
        "A short-term recovery against a negative longer-term trend is not yet confirmation of a reversal.",
        _trader_read("Market Direction"),
    ),
    (
        "2. MARKET PARTICIPATION",
        "Is the wider market supporting the move?",
        "Check whether trading volume is above or below its 30-day average and whether most monitored coins are rising. "
        "A move supported by strong volume and broad participation is generally more convincing than one driven by a few coins.",
        _trader_read("Trading Activity & Volume", "Market Breadth"),
    ),
    (
        "3. TRADER POSITIONING",
        "Are traders becoming excessively bullish or bearish?",
        "Consider funding rates, open interest, long/short positioning, options activity and market emotion together. "
        "Crowded positioning can increase the risk of a liquidation-driven move in the opposite direction.",
        _trader_read("Market Sentiment"),
    ),
    (
        "4. RISK",
        "Where could the market move against traders?",
        "Identify nearby support and resistance, recent swing levels and areas where price may encounter liquidity. "
        "Consider where the trade idea is invalidated before deciding how much to risk.",
        _trader_read("Support & Resistance"),
    ),
    (
        "5. OPPORTUNITY",
        "What needs to happen before a trade becomes attractive?",
        "Look for agreement between direction, volume, breadth and positioning. "
        "Wait for a clear setup, defined invalidation level and worthwhile risk-to-reward ratio rather than chasing price.",
        _trader_read(
            "Market Direction", "Trading Activity & Volume",
            "Market Breadth", "Market Sentiment", "Support & Resistance"
        ),
    ),
]

_q_items = ""
for _heading, _question, _explanation, _current in _trader_questions:
    _q_items += (
        '<div style="padding:12px 4px;border-bottom:1px solid #303030;">'
        f'<div style="font-weight:bold;color:#00e5ff;margin-bottom:5px;">{_esc(_heading)}</div>'
        f'<div style="font-weight:bold;margin-bottom:7px;">{_esc(_question)}</div>'
        f'<div style="margin-bottom:9px;">{_esc(_explanation)}</div>'
        '<div style="font-size:0.88em;color:#aaa;">CURRENT MARKET READ</div>'
        f'<div>{_esc(_current)}</div>'
        '</div>'
    )

st.markdown(
    '<details class="mo-details trader-questions">'
    '<summary><div class="mo-row" style="margin:0;">'
    '<span class="mo-title">Five Questions Every Trader Should Ask</span>'
    '<span class="mo-sum">Direction · Participation · Positioning · Risk · Opportunity</span>'
    '</div></summary>'
    f'<div style="padding:8px 12px;">{_q_items}</div>'
    '</details>',
    unsafe_allow_html=True,
)

# ── DeFi Overview (DeFiLlama) — the heading is the dropdown; everything lives inside it ──────────────
_defi = load_defi_overview()

def _defi_tone(chg):
    if chg is None:
        return "neutral"
    if chg > 0:
        return "pos"
    if chg < 0:
        return "neg"
    return "neutral"

def _defi_tile(label, value, sub="", tone="neutral"):
    """Reuse the same .mt tile chrome as Market Overview categories."""
    col = {"pos": C["green"], "neg": C["red"]}.get(tone, C["white"])
    tint = f"background:{col}1A;border-color:{col};" if tone in ("pos", "neg") else ""
    sub_html = f'<div class="mt-sub">{_esc(sub)}</div>' if sub else ""
    return (f'<div class="mt" style="{tint}">'
            f'<div class="mt-lbl" style="color:{col};">{_esc(label)}</div>'
            f'<div class="mt-val" style="color:{col};">{_esc(str(value))}</div>'
            f'{sub_html}</div>')

def _defi_chain_tile(name, entry):
    """Chain performance: TVL + 24h change, DEX 24h on the sub-line."""
    if not entry:
        return _defi_tile(name, "—", "unavailable", "neutral")
    tvl = entry.get("tvl")
    chg = entry.get("tvl_change_1d")
    tone = _defi_tone(chg)
    col = {"pos": C["green"], "neg": C["red"]}.get(tone, C["white"])
    tint = f"background:{col}1A;border-color:{col};" if tone in ("pos", "neg") else ""
    val = defi_fmt_usd(tvl)
    sub_parts = []
    if chg is not None:
        sub_parts.append(f"TVL {defi_fmt_pct(chg)} 24h")
    dex = entry.get("dex_24h")
    if dex is not None:
        sub_parts.append(f"DEX {defi_fmt_usd(dex)}")
    sub = " · ".join(sub_parts) if sub_parts else "DeFiLlama"
    return (f'<div class="mt" style="{tint}">'
            f'<div class="mt-lbl" style="color:{col};">{_esc(name)}</div>'
            f'<div class="mt-val" style="color:{col};">{_esc(val)}</div>'
            f'<div class="mt-sub">{_esc(sub)}</div></div>')


def _defi_signed_usd(n):
    if n is None:
        return "—"
    return ("+" if n > 0 else "−" if n < 0 else "") + defi_fmt_usd(abs(n))


def _defi_col(x):
    return C["green"] if (x or 0) > 0 else C["red"] if (x or 0) < 0 else C["white"]


def _defi_chg_cell(usd, pct_, which):
    """One right-aligned cell; `which` is 'usd' or 'pct'. Real value or an em dash."""
    v = usd if which == "usd" else pct_
    if v is None:
        return f'<td style="padding:5px 8px;text-align:right;color:{SUBTLE};">—</td>'
    txt = _defi_signed_usd(v) if which == "usd" else defi_fmt_pct(v)
    return f'<td style="padding:5px 8px;text-align:right;color:{_defi_col(v)};font-weight:700;">{_esc(txt)}</td>'


_DEFI_TAG = {"sustained": ("SUSTAINED", "#00FF88"), "emerging": ("EMERGING", "#00FFFF")}


def _defi_table_html(rows, rank_by):
    if rank_by == "7d growth %":
        key = "chg_7d_pct"
    elif rank_by == "30d growth %":
        key = "chg_30d_pct"
    else:
        key = None
    if key:
        rows = sorted(rows, key=lambda r: (r.get(key) is None, -(r.get(key) or 0)))
    th = lambda t, al="right": (f'<th style="text-align:{al};padding:6px 8px;color:{SUBTLE};font-size:13px;'
                                f'border-bottom:1px solid {C["border"]};white-space:nowrap;">{t}</th>')
    head = (th("Chain", "left") + th("Current TVL") + th("7d TVL") + th("7d Change ($)") + th("7d Change (%)")
            + th("30d TVL") + th("30d Change ($)") + th("30d Change (%)"))
    body = ""
    for i, r in enumerate(rows, 1):
        badges = "".join(
            f' <span style="font-size:10px;font-weight:700;color:{c};border:1px solid {c};border-radius:3px;'
            f'padding:0 4px;">{t}</span>' for k, (t, c) in _DEFI_TAG.items() if k in (r.get("tags") or []))
        td = lambda v: (f'<td style="padding:5px 8px;text-align:right;color:{C["white"]};">{_esc(defi_fmt_usd(v))}</td>'
                        if v is not None else f'<td style="padding:5px 8px;text-align:right;color:{SUBTLE};">—</td>')
        body += (
            f'<tr style="border-bottom:1px solid {C["border"]}22;">'
            f'<td style="padding:5px 8px;color:{C["white"]};white-space:nowrap;">'
            f'<span style="color:{SUBTLE};">{i}.</span> <b>{_esc(r["chain"])}</b>{badges}</td>'
            + td(r["tvl"]) + td(r.get("tvl_7d")) + _defi_chg_cell(r.get("chg_7d_usd"), r.get("chg_7d_pct"), "usd")
            + _defi_chg_cell(r.get("chg_7d_usd"), r.get("chg_7d_pct"), "pct")
            + td(r.get("tvl_30d")) + _defi_chg_cell(r.get("chg_30d_usd"), r.get("chg_30d_pct"), "usd")
            + _defi_chg_cell(r.get("chg_30d_usd"), r.get("chg_30d_pct"), "pct") + '</tr>')
    return (f'<div style="overflow-x:auto;"><table style="width:100%;border-collapse:collapse;font-size:14px;">'
            f'<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>').replace("\n", " ")


def _defi_traction_html(groups):
    def line(label, rows, fields, n=5):
        if not rows:
            items = f'<span style="color:{SUBTLE};">none</span>'
        else:
            def one(r):
                bits = []
                for f, tag in fields:
                    v = r.get(f)
                    if v is not None:
                        bits.append(f'<span style="color:{_defi_col(v)};">{defi_fmt_pct(v)} {tag}</span>')
                return f'<b style="color:{C["white"]};">{_esc(r["chain"])}</b> ' + " · ".join(bits)
            items = "  |  ".join(one(r) for r in rows[:n])
            if len(rows) > n:
                items += f' <span style="color:{SUBTLE};">(+{len(rows) - n} more)</span>'
        return (f'<div style="font-size:14px;line-height:1.5;margin:2px 0;"><span style="color:{SUBTLE};">'
                f'{label} ({len(rows)}):</span> {items}</div>')
    g = groups or {}
    f7, f30 = ("chg_7d_pct", "7d"), ("chg_30d_pct", "30d")
    return (
        f'<div style="background:{C["card"]};border:1px solid {C["border"]};border-radius:6px;padding:8px 12px;margin:8px 0;">'
        + line("Sustained growth — 7d ≥ +1% and 30d ≥ +5%", g.get("sustained"), [f7, f30])
        + line("Emerging — under $1B TVL, 30d ≥ +20%, 7d ≥ +3%", g.get("emerging"), [f7, f30])
        + line("Gaining over 7d", g.get("gain_7d"), [f7])
        + line("Losing over 7d", g.get("lose_7d"), [f7])
        + line("Gaining over 30d", g.get("gain_30d"), [f30])
        + line("Losing over 30d", g.get("lose_30d"), [f30])
        + '</div>').replace("\n", " ")


@st.fragment
def _defi_dropdown_body():
    """Everything inside the DeFi dropdown. A fragment, so changing the ranking re-runs only this block."""
    if not _defi.get("ok"):
        err = _defi.get("error") or "DeFiLlama did not respond"
        st.markdown(
            f'<div class="mt" style="text-align:left;"><div class="mt-sub">'
            f'DeFi metrics unavailable — {_esc(err)}. Will retry on next refresh.</div></div>',
            unsafe_allow_html=True)
    else:
        # Total TVL · 24h · 7d · DEX vol · Ethereum · Solana — unchanged metrics
        d1, d2, d3, d4, d5, d6 = st.columns(6)
        with d1:
            st.markdown(_defi_tile("Total DeFi TVL", defi_fmt_usd(_defi.get("tvl")),
                                   "all chains · DeFiLlama", "neutral"), unsafe_allow_html=True)
        with d2:
            c1 = _defi.get("tvl_change_1d")
            st.markdown(_defi_tile("TVL 24h Change", defi_fmt_pct(c1), "vs prior day", _defi_tone(c1)),
                        unsafe_allow_html=True)
        with d3:
            c7 = _defi.get("tvl_change_7d")
            st.markdown(_defi_tile("TVL 7d Change", defi_fmt_pct(c7), "vs 7 days ago", _defi_tone(c7)),
                        unsafe_allow_html=True)
        with d4:
            dc = _defi.get("dex_change_1d")
            st.markdown(_defi_tile("DEX Volume 24h", defi_fmt_usd(_defi.get("dex_24h")),
                                   f"{defi_fmt_pct(dc)} vs prior day" if dc is not None else "all chains",
                                   _defi_tone(dc)), unsafe_allow_html=True)
        with d5:
            st.markdown(_defi_chain_tile("Ethereum", _defi.get("chains", {}).get("Ethereum")), unsafe_allow_html=True)
        with d6:
            st.markdown(_defi_chain_tile("Solana", _defi.get("chains", {}).get("Solana")), unsafe_allow_html=True)

    # ── Chain comparison ──
    ct = load_defi_chain_table()
    st.markdown(f'<div class="shdr" style="border-color:{C["purple"]};color:{C["purple"]};margin-top:14px;">'
                f'Chain TVL — 7d &amp; 30d traction</div>', unsafe_allow_html=True)
    if not ct.get("ok"):
        st.markdown(f'<div style="color:{SUBTLE};font-size:14px;">Chain history unavailable — '
                    f'{_esc(ct.get("error") or "DeFiLlama did not respond")}. Will retry on next refresh.</div>',
                    unsafe_allow_html=True)
        return
    st.markdown(_defi_traction_html(ct.get("groups")), unsafe_allow_html=True)
    rank_by = st.radio("Rank by", ["Current TVL", "7d growth %", "30d growth %"], horizontal=True,
                       key="defi_rank_by", label_visibility="collapsed")
    st.markdown(_defi_table_html(ct["rows"], rank_by), unsafe_allow_html=True)
    notes = ("TVL is measured in US dollars, so a rising token price can lift it without any new deposits. "
             "Read growth as a possible ecosystem traction signal, not proof that new capital is arriving. "
             "Each chain's current, 7d and 30d figures come from the same DeFiLlama series; a dash means DeFiLlama "
             "has no data point for that date. Chain TVLs overlap, so they should not be added together.")
    if ct.get("missing_core"):
        notes += f" Not returned by DeFiLlama: {', '.join(ct['missing_core'])}."
    st.markdown(f'<div style="color:{SUBTLE};font-size:13px;line-height:1.4;margin-top:6px;">{_esc(notes)}</div>',
                unsafe_allow_html=True)


with st.container(key="defi_dd"):
    with st.expander("DeFi Overview (DeFiLlama)", expanded=False):
        _defi_dropdown_body()

st.markdown("<br>", unsafe_allow_html=True)

# ── Market Movers: Gainers · Losers · Trending (three equal sections) ─────────
st.markdown(
    f'<div class="shdr" style="border-color:{C["muted"]};color:{C["white"]};">Market Movers</div>',
    unsafe_allow_html=True,
)


def _movers_card(title, rows, colour, empty_msg):
    """Name + 24h change + market cap per coin. No coin price and no 1-hour change are shown."""
    if rows:
        items = "".join(
            f'<div class="mm-row">'
            f'<span class="mm-name"><span style="color:{SUBTLE};">{i}.</span> {_esc(r["name"])} '
            f'<span style="color:{SUBTLE};">{_esc(r["symbol"])}</span></span>'
            f'<span style="white-space:nowrap;">'
            + (f'<span style="color:{C["green"] if r["change"] > 0 else C["red"] if r["change"] < 0 else SUBTLE};'
               f'font-weight:700;">{r["change"]:+.2f}%</span> ' if r.get("change") is not None else "")
            + f'<span style="color:{SUBTLE};font-size:12px;">{_esc(r.get("mcap") or "—")}</span>'
            f'</span></div>'
            for i, r in enumerate(rows, 1))
    else:
        items = f'<div style="color:{SUBTLE};font-size:14px;">{_esc(empty_msg)}</div>'
    return (f'<div class="mm" style="background:{colour}1A;border-color:{colour};">'
            f'<div class="mm-ttl" style="color:{colour};">{_esc(title)}</div>{items}</div>')


if sector_coins is not None:
    _gainers, _losers = top_movers(sector_coins, n=5)
    _g_empty, _l_empty = "No gainers in this dataset right now.", "No losers in this dataset right now."
else:
    _gainers, _losers = [], []
    _g_empty = _l_empty = "Market movers unavailable — CoinGecko did not respond."

_t_empty = "Trending unavailable — CoinGecko did not respond." if _trending is None else "No trending coins right now."
_trending_rows = [
    {"name": t["name"], "symbol": t["symbol"], "change": t.get("change"), "mcap": home_overview.fmt_usd(t.get("mcap"))}
    for t in (_trending or [])[:5]
]

m_g, m_l, m_t = st.columns(3)
with m_g:
    st.markdown(_movers_card("Top 5 Gainers", _gainers, C["green"], _g_empty), unsafe_allow_html=True)
with m_l:
    st.markdown(_movers_card("Top 5 Losers", _losers, C["red"], _l_empty), unsafe_allow_html=True)
with m_t:
    st.markdown(_movers_card("Trending Coins", _trending_rows, C["purple"], _t_empty), unsafe_allow_html=True)



# ── Monitored Coin Breakdown (verifiable Major Coins Rising inputs) ───────────
with st.expander("Monitored Coin Breakdown · sector basket", expanded=False):
    if sector_coins is None:
        st.markdown(f'<div style="color:{SUBTLE};font-size:14px;">Coin list unavailable — CoinGecko did not respond.</div>',
                    unsafe_allow_html=True)
    else:
        from datetime import datetime, timezone as _tz
        _ts = datetime.now(_tz.utc).strftime("%Y-%m-%d %H:%M UTC")
        coin_by_id = {c.get("id"): c for c in sector_coins if c.get("id")}
        missing_note = []
        rows_html = ""
        for sector_name, ids in SECTORS.items():
            rows_html += (f'<div style="color:{C["cyan"]};font-weight:700;font-size:14px;margin:10px 0 4px;">'
                          f'{_esc(sector_name)}</div>')
            for cid in ids:
                c = coin_by_id.get(cid)
                if not c:
                    missing_note.append(cid)
                    rows_html += (f'<div style="display:flex;justify-content:space-between;font-size:14px;'
                                  f'padding:2px 0;color:{SUBTLE};">'
                                  f'<span>{_esc(cid)}</span><span>no data</span></div>')
                    continue
                ch = c.get("price_change_percentage_24h")
                sym = str(c.get("symbol") or "").upper()
                name = c.get("name") or cid
                if isinstance(ch, (int, float)):
                    ch_col = C["green"] if ch > 0 else (C["red"] if ch < 0 else SUBTLE)
                    ch_s = f"{ch:+.2f}%"
                else:
                    ch_col, ch_s = SUBTLE, "—"
                    missing_note.append(cid)
                rows_html += (
                    f'<div style="display:flex;justify-content:space-between;gap:8px;font-size:14px;padding:2px 0;">'
                    f'<span style="color:{C["white"]};">{_esc(name)} '
                    f'<span style="color:{SUBTLE};">{_esc(sym)}</span></span>'
                    f'<span style="color:{ch_col};font-weight:700;">{ch_s}</span></div>')
        treat = ("Coins with missing 24h change are excluded from both the rising count and the total. "
                 f"Snapshot time: {_ts}.")
        st.markdown(
            f'<div class="mc" style="text-align:left;font-size:14px;">{rows_html}'
            f'<div style="color:{SUBTLE};font-size:12px;margin-top:10px;border-top:1px solid {C["border"]};'
            f'padding-top:8px;">{_esc(treat)}</div></div>',
            unsafe_allow_html=True,
        )


st.markdown("<br>", unsafe_allow_html=True)

st.markdown("<br>", unsafe_allow_html=True)

# ── This week: economic + crypto events calendar (official sources, UK local time) ──
# Rendered as a fragment that re-runs every 10 min, so past events drop off and cached source data is
# re-checked without a full page rerun. Network fetches are throttled by the per-source caches above.
def _cal_source_fetcher(key, ctx):
    def run():
        if ctx is not None:                       # sources are fetched on worker threads; give them the script ctx
            add_script_run_ctx(threading.current_thread(), ctx)
        return _cal_source(key)
    return run


def _render_week_calendar():
    _ctx = get_script_run_ctx()
    week_cal = home_calendar.build_expanded_week_calendar(
        bls_fetch=_cal_bls, bea_fetch=_cal_bea,
        extra_fetchers={s.key: _cal_source_fetcher(s.key, _ctx) for s in home_calendar.enabled_sources()})
    _ws, _we = week_cal["week_start"], week_cal["week_end"]
    st.markdown(
        f'<div class="shdr" style="border-color:{C["cyan"]};color:{C["cyan"]};font-size:22px;">📅 This Week · Economic &amp; Crypto Calendar'
        f'&nbsp;<span style="font-size:16px;color:{SUBTLE};font-weight:400;">'
        f'({_ws.day} {_ws.strftime("%b")} – {_we.day} {_we.strftime("%b")} · UK local time)</span></div>',
        unsafe_allow_html=True,
    )
    st.markdown(home_calendar.render_week_html(week_cal, C, SUBTLE), unsafe_allow_html=True)


(st.fragment(run_every=600)(_render_week_calendar) if hasattr(st, "fragment") else _render_week_calendar)()
st.markdown("<br>", unsafe_allow_html=True)

# ── Early Attention: rising news coverage + already-cached Google Trends ──────
st.markdown(
    f'<div class="shdr" style="border-color:{C["purple"]};color:{C["purple"]};">👀 Early Attention'
    f'&nbsp;<span style="font-size:13px;color:{SUBTLE};">(sector coins · news coverage + cached Google Trends)</span></div>',
    unsafe_allow_html=True,
)


def _ago(sec):
    m = int(sec // 60)
    return f"{m}m ago" if m < 60 else (f"{m // 60}h ago" if m < 1440 else f"{m // 1440}d ago")


if sector_coins is None:
    st.markdown(f'<div class="mc" style="text-align:left;color:{SUBTLE};font-size:17px;">Early Attention needs the coin list, '
                f'and CoinGecko did not respond. It will retry on the next refresh.</div>', unsafe_allow_html=True)
else:
    ea = early_attention(sector_coins, all_scored, _trends_guard)
    if ea["rows"]:
        _ea_html = ""
        for r in ea["rows"]:
            badges = ""
            n_, t_ = r["news"], r["trends"]
            if n_:
                mult = f" · ×{n_['ratio']} the earlier rate" if n_["ratio"] else " · no coverage earlier in the window"
                badges += (f'<span style="color:{C["orange"]};">📰 {n_["recent"]} headlines / {n_["recent_h"]}h vs '
                           f'{n_["baseline"]} in the prior {n_["base_h"]}h · {n_["sources"]} outlets{mult}</span>')
            if t_:
                badges += (f'<span style="color:{C["cyan"]};">📈 Trends 7d avg {t_["avg7"]:.0f} vs 30d {t_["avg30"]:.0f} '
                           f'(+{t_["change_pct"]}%) · cached {_ago(t_["age_s"])}</span>')
            _ea_html += (f'<div style="padding:7px 0;border-bottom:1px solid {C["border"]};">'
                         f'<div style="color:{C["white"]};font-weight:700;font-size:17px;">{_esc(r["name"])} '
                         f'<span style="color:{SUBTLE};font-weight:400;">{_esc(r["symbol"])}</span></div>'
                         f'<div style="display:flex;flex-wrap:wrap;gap:2px 16px;font-size:17px;">{badges}</div></div>')
        st.markdown(f'<div class="mc" style="text-align:left;">{_ea_html}</div>', unsafe_allow_html=True)
    else:
        _tr_note = (f"{ea['trends_checked']} coin(s) have cached Google Trends data, none rising." if ea["trends_checked"]
                    else "No Google Trends data is cached yet (load a coin's Trends on the Coin Scanner page to include it).")
        st.markdown(f'<div class="mc" style="text-align:left;color:{SUBTLE};font-size:17px;">'
                    f'No sector coin shows rising attention right now.<br>'
                    f'<span style="font-size:15px;">News: headline coverage in the last 6h vs the prior 18h. {_esc(_tr_note)}</span></div>',
                    unsafe_allow_html=True)

st.markdown("<br>", unsafe_allow_html=True)

# ── Home News Stories — attention filter (separate from BTC/ALT scoring) ──────
st.markdown(
    f'<div class="shdr" style="border-color:{C["orange"]};color:{C["orange"]};">'
    f'📰 News Stories&nbsp;<span style="font-size:13px;color:{C["muted"]};">'
    f'(importance score · last 24h · top {len(news_stories) if news_stories else 10})</span></div>',
    unsafe_allow_html=True,
)
render_news_stories(news_stories, C, st, score_colour)
st.markdown("<br>", unsafe_allow_html=True)

# ── Footer ────────────────────────────────────────────────────────────────────
st.markdown(f'<hr style="border-color:{C["border"]};margin:20px 0 10px;">', unsafe_allow_html=True)
st.markdown(
    f'<div style="font-size:11px;color:{C["muted"]};display:flex;gap:20px;flex-wrap:wrap;">'
    f'<span>PM markets loaded: <span style="color:{C["white"]};">{len(pm_markets)}</span></span>'
    f'<span>PM cache: 30 min</span>'
    f'<span>News cache: 10 min</span>'
    f'<span>Market cache: 5 min</span>'
    f'<span>Calendar cache: 3–6 h</span>'
    f'</div>',
    unsafe_allow_html=True,
)