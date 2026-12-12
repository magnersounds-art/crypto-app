"""Deterministic text utilities: normalisation, stemming, tokens, USD amounts."""
from __future__ import annotations

import html
import re
import unicodedata
from typing import Dict, FrozenSet, List, Tuple

from .lexicon import ENTITY_TABLE


def normalise_title(title) -> str:
    t = html.unescape(str(title if title is not None else ""))
    t = unicodedata.normalize("NFKC", t)
    for a, b in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'),
                 ("\u2013", "-"), ("\u2014", "-")):
        t = t.replace(a, b)
    return re.sub(r"\s+", " ", t).strip()


# --------------------------------------------------------------------------
# USD amounts
# --------------------------------------------------------------------------
_UNIT = {"trillion": 1e12, "tn": 1e12, "t": 1e12, "billion": 1e9, "bn": 1e9, "b": 1e9,
         "million": 1e6, "mn": 1e6, "m": 1e6, "thousand": 1e3, "k": 1e3}
_AMOUNT_RE = re.compile(
    r"\$\s?(?P<n1>\d[\d,]*(?:\.\d+)?)(?:\s?(?P<u1>trillion|billion|million|thousand|tn|bn|mn|t|b|m|k)\b)?"
    r"|(?P<n2>\d[\d,]*(?:\.\d+)?)\s?(?P<u2>trillion|billion|million|thousand)\s+(?:dollars?|usd)\b"
    r"|(?P<n3>\d[\d,]*(?:\.\d+)?)\s?(?:usd|dollars?)\b",
    re.I)


def parse_amounts_usd(text) -> List[float]:
    """Dollar amounts found in ``text`` (USD only; other currencies and
    token-denominated amounts such as '10,000 BTC' are deliberately ignored)."""
    out = []
    for m in _AMOUNT_RE.finditer(str(text or "")):
        num = m.group("n1") or m.group("n2") or m.group("n3")
        unit = (m.group("u1") or m.group("u2") or "").lower()
        try:
            val = float(num.replace(",", ""))
        except (ValueError, AttributeError):
            continue
        out.append(val * _UNIT.get(unit, 1.0))
    return sorted(out)


def strip_amounts(text: str) -> str:
    return _AMOUNT_RE.sub(" ", text)


# --------------------------------------------------------------------------
# Stemming / tokens
# --------------------------------------------------------------------------
def stem(word: str) -> str:
    w = word.lower()
    if w.endswith("ies") and len(w) > 4:
        w = w[:-3] + "y"
    elif w.endswith("ing") and len(w) > 5:
        w = w[:-3]
    elif w.endswith("ed") and len(w) > 4:
        w = w[:-2]
    elif w.endswith("es") and len(w) > 4:
        w = w[:-2]
    elif w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        w = w[:-1]
    if w.endswith("e") and len(w) > 3:
        w = w[:-1]
    return w


STOPWORDS = frozenset("""
a an the and or but if of in on at to for from by with without about as into over under after before amid
among between during since until up down out off than then so such is are was were be been being has have
had do does did will would can could may might should shall must not no nor it its their his her this that
these those there here who whom whose which what when where why how also just more most some any all both
each other another says say said according report reports reported latest today now per via vs
""".split())

GENERIC = frozenset("""
crypto cryptocurrency cryptocurrencies market markets price prices news update updates week day year analyst
analysts expert experts major top big key largest biggest first record historic landmark digital asset assets
token tokens coin coins new
""".split())

PHRASES = (("green light", "greenlight"), ("green-light", "greenlight"), ("go-ahead", "greenlight"))

# action groups: used both to unify synonyms and to detect conflicting developments
ACTION_GROUPS: Dict[str, List[str]] = {
    "approve": ["approve", "approves", "approved", "approval", "approving", "greenlight", "greenlights",
                "greenlit", "authorize", "authorizes", "authorised", "authorized", "authorises"],
    "reject": ["reject", "rejects", "rejected", "rejection", "deny", "denies", "denied", "denial",
               "block", "blocks", "blocked", "veto", "vetoes", "vetoed"],
    "delay": ["delay", "delays", "delayed", "postpone", "postpones", "postponed"],
    "sue": ["sue", "sues", "sued", "lawsuit", "charge", "charges", "charged", "indict", "indicts",
            "indicted", "complaint"],
    "settle": ["settle", "settles", "settled", "settlement"],
    "exploit": ["hack", "hacks", "hacked", "hacker", "hackers", "exploit", "exploits", "exploited",
                "breach", "breached", "drain", "drains", "drained", "steal", "steals", "stole",
                "stolen", "theft", "heist", "attack", "attacked", "attacker", "attackers", "compromised"],
    "recover": ["recover", "recovers", "recovered", "recovery", "refund", "refunds", "refunded",
                "reimburse", "reimburses", "reimbursed"],
    "insolvent": ["bankrupt", "bankruptcy", "insolvent", "insolvency", "collapse", "collapses", "collapsed"],
    "halt": ["halt", "halts", "halted", "suspend", "suspends", "suspended", "pause", "pauses",
             "paused", "freeze", "freezes", "frozen"],
    "resume": ["resume", "resumes", "resumed", "restore", "restores", "restored", "reopen",
               "reopens", "reopened"],
    "buy": ["buy", "buys", "bought", "purchase", "purchases", "purchased", "acquire", "acquires",
            "acquired", "accumulate", "accumulates"],
    "sell": ["sell", "sells", "sold", "dump", "dumps", "dumped", "offload", "offloads", "divest", "divests"],
    "launch": ["launch", "launches", "launched", "debut", "debuts", "debuted", "unveil", "unveils", "unveiled"],
    "pass": ["pass", "passes", "passed", "sign", "signs", "signed", "enact", "enacts", "enacted"],
    "propose": ["propose", "proposes", "proposed", "proposal", "draft", "drafts", "drafted"],
    "cut": ["cut", "cuts", "slash", "slashes"],
    "hike": ["hike", "hikes", "raise", "raises", "raised"],
}
OPPOSING = [
    ("approve", "reject"), ("approve", "delay"), ("reject", "delay"), ("halt", "resume"),
    ("exploit", "recover"), ("sue", "settle"), ("buy", "sell"), ("cut", "hike"),
    ("pass", "reject"), ("insolvent", "recover"), ("insolvent", "resume"),
]

CANON: Dict[str, str] = {}
for _g, _words in ACTION_GROUPS.items():
    for _w in _words:
        CANON[stem(_w)] = _g
for _cid, _kind, _ci, _cs in ENTITY_TABLE:
    if _kind in ("asset", "stablecoin"):
        for _a in _ci:
            if " " not in _a:
                CANON[stem(_a)] = _cid
ASSET_TOKENS = frozenset(cid for cid, kind, _ci, _cs in ENTITY_TABLE if kind in ("asset", "stablecoin"))
ACTION_TOKENS = frozenset(ACTION_GROUPS)


def tokens(title: str) -> List[str]:
    """Ordered canonical content tokens of a headline (amounts removed)."""
    t = normalise_title(title).lower()
    for a, b in PHRASES:
        t = t.replace(a, b)
    t = strip_amounts(t)
    t = re.sub(r"'s\b", "", t)
    out = []
    for w in re.findall(r"[a-z0-9]+", t):
        if len(w) < 2 or w in STOPWORDS:
            continue
        s = stem(w)
        s = CANON.get(s, s)
        if s in STOPWORDS or s in GENERIC or w in GENERIC:
            continue
        out.append(s)
    return out


def title_key(title: str) -> str:
    """Whitespace/punctuation/case-insensitive identity key for a headline."""
    return " ".join(re.findall(r"[a-z0-9]+", normalise_title(title).lower()))
