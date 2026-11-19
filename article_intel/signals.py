"""
Link classification and promotional-signal detection.

`basis` keeps facts and inferences apart:
  observed_markup  machine-observable page structure (rel="sponsored", sponsor schema, URL params)
  stated_text      the page text itself contains disclosure wording (context not verified)
  inferred         language heuristics only (hype wording, endorsement/backing claims)
None of these prove paid promotion or manipulation.
"""
from __future__ import annotations

import re
from typing import List, Optional
from urllib.parse import parse_qsl, urlsplit

from .entities import COINS
from .urlnorm import domain_of

MAX_SIGNALS = 50
MAX_LINKS_STORED = 100

REF_PARAMS = {"ref", "referral", "referrer", "refcode", "ref_code", "referral_code", "refid", "ref_id",
              "invite", "invite_code", "affiliate", "aff", "aff_id", "affid", "partner", "promo", "promocode"}
AFFILIATE_DOMAINS = {"awin1.com", "shareasale.com", "impact.com", "go.skimresources.com", "linksynergy.com",
                     "click.linksynergy.com", "anrdoezrs.net", "jdoqocy.com", "kqzyfj.com", "tkqlhce.com",
                     "dpbolvw.net", "partnerize.com", "prf.hn", "pntra.com", "pxf.io", "sjv.io", "tp.media"}
SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "ow.ly", "is.gd", "buff.ly", "cutt.ly", "rb.gy",
              "shorturl.at", "lnkd.in", "goo.gl", "tiny.cc", "rebrand.ly", "linktr.ee"}
SOCIAL = {"t.me", "telegram.me", "discord.gg", "discord.com", "x.com", "twitter.com", "reddit.com",
          "instagram.com", "facebook.com", "tiktok.com", "linkedin.com"}
YOUTUBE = {"youtube.com", "youtu.be"}
EXCHANGES_WALLETS = {"binance.com", "coinbase.com", "kraken.com", "bybit.com", "okx.com", "bitget.com",
                     "kucoin.com", "gate.io", "mexc.com", "htx.com", "crypto.com", "uniswap.org",
                     "metamask.io", "phantom.app", "ledger.com", "trezor.io"}
_SHARE_RE = re.compile(r"(sharer|intent/tweet|/share\b|share\?|share=)", re.I)
_TOKEN_WORDS_RE = re.compile(r"\b(presale|pre-sale|airdrop|claim|ico|ido|mint|tokenomics|whitepaper|"
                             r"buy now|join (the )?presale)\b", re.I)
_REF_PATH_RE = re.compile(r"/(ref|referral|referrals|invite)/", re.I)

_COIN_WORDS = {nm.lower() for c in COINS if not c.name_amb for nm in c.names if " " not in nm}
_COIN_WORDS |= {c.symbol.lower() for c in COINS if not c.sym_amb and len(c.symbol) >= 3}


def _matches(host: str, domains) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def classify_link(url: str, anchor: str = "", rel=(), publisher_domain: str = "") -> Optional[dict]:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https"):
        return None
    host = domain_of(url)
    if not host or (publisher_domain and _matches(host, [publisher_domain])):
        return None
    if _SHARE_RE.search(url):
        return None

    def out(ltype, basis, evidence):
        return {"url": url[:500], "domain": host, "link_type": ltype, "anchor": (anchor or "")[:120],
                "basis": basis, "evidence": evidence}

    if "sponsored" in [r.lower() for r in rel]:
        return out("sponsored_link", "observed_markup", 'rel="sponsored"')
    keys = {k.lower() for k, _ in parse_qsl(parts.query, keep_blank_values=True)}
    hit = sorted(keys & REF_PARAMS)
    if hit:
        return out("referral", "observed_markup", "query param: " + ",".join(hit))   # value not stored
    if _REF_PATH_RE.search(parts.path):
        return out("referral", "observed_markup", "referral-style path")
    if _matches(host, AFFILIATE_DOMAINS):
        return out("affiliate_network", "observed_markup", f"affiliate network domain {host}")
    if _matches(host, SHORTENERS):
        return out("shortened", "observed_markup", "URL shortener; destination unknown")
    if _matches(host, YOUTUBE):
        return out("youtube", "observed_markup", "YouTube link")
    if _matches(host, SOCIAL):
        return out("social", "observed_markup", "social/messaging link")
    if _matches(host, EXCHANGES_WALLETS):
        return out("exchange_or_wallet", "observed_markup", "known exchange/wallet domain")
    m = _TOKEN_WORDS_RE.search((anchor or "") + " " + url)
    if m:
        return out("token_site", "inferred", f"promo wording '{m.group(0).lower()}'")
    label = host.split(".")[-2] if host.count(".") >= 1 else host
    if label in _COIN_WORDS:
        return out("token_site", "inferred", f"domain label matches coin '{label}'")
    return out("external", "observed_markup", "external link")


_STATED = [
    ("sponsored_disclosure", re.compile(
        r"\b(sponsored (?:content|post|article|by)|paid (?:post|content|promotion|partnership|advertisement|placement)|"
        r"partner content|branded content|advertorial|promoted content)\b", re.I)),
    ("affiliate_disclosure", re.compile(
        r"(affiliate links?|we may (?:earn|receive) (?:a )?commission|affiliate disclosure|earn a commission)", re.I)),
    ("paid_press_release", re.compile(
        r"(this is a (?:paid|sponsored) (?:press release|post)|the following (?:is|content is) (?:a )?(?:paid|sponsored)|"
        r"paid press release)", re.I)),
    ("disclosure_statement", re.compile(
        r"(?:disclosure|disclaimer)\s*:[^.]{0,200}?(?:paid|compensated|sponsored|holds?|owns?|position in|invested)", re.I)),
]
_INFERRED = [
    ("hype_language", re.compile(
        r"(\b\d{2,4}x\b|next (?:bitcoin|ethereum|solana|big thing)|guaranteed (?:returns?|profits?|gains?)|"
        r"can'?t lose|risk[- ]free|last chance|don'?t miss|once[- ]in[- ]a[- ]lifetime|to the moon|moonshot|"
        r"explosive (?:growth|gains)|before it'?s too late|get in early|early investors|limited[- ]time|"
        r"pre-?sale|buy now|act now|massive (?:gains|upside)|life[- ]changing|generational wealth|hidden gem|"
        r"will (?:explode|skyrocket|soar|moon))", re.I)),
    ("price_prediction", re.compile(
        r"\b(?:could|may|will|set to|poised to) (?:reach|hit|surge to|soar to|rally to)\s+\$\s?\d", re.I)),
    ("endorsement_or_backing_claim", re.compile(
        r"\b(endorsed by|endorses|backed by|recommended by|partnership with|partners with|teams up with|"
        r"promoted by|influencer)\b", re.I)),
]


def _snip(text: str, s: int, e: int) -> str:
    return re.sub(r"\s+", " ", text[max(0, s - 80): e + 80]).strip()


def detect_signals(title: str, text: str, markers=()) -> List[dict]:
    """Return promotional signals. Each: signal_type, basis, pattern, snippet, confidence."""
    out: List[dict] = []
    for mk in markers or ():
        out.append({"signal_type": f"markup_{mk.get('kind', 'sponsored')}", "basis": "observed_markup",
                    "pattern": mk.get("kind", ""), "snippet": str(mk.get("evidence", ""))[:200],
                    "confidence": "high"})
    body = f"{title or ''}\n{text or ''}"
    for stype, rx in _STATED:
        for m in list(rx.finditer(body))[:3]:
            out.append({"signal_type": stype, "basis": "stated_text", "pattern": m.group(0)[:80].lower(),
                        "snippet": _snip(body, m.start(), m.end()), "confidence": "medium"})
    for stype, rx in _INFERRED:
        for m in list(rx.finditer(body))[:10]:
            out.append({"signal_type": stype, "basis": "inferred", "pattern": m.group(0)[:80].lower(),
                        "snippet": _snip(body, m.start(), m.end()), "confidence": "low"})
    return out[:MAX_SIGNALS]
