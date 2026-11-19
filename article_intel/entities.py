"""
Coin / ticker / company / person extraction with explicit ambiguity guards.

Rules (so common words never become tokens):
  * Names: unambiguous names match case-insensitively (e.g. Solana).
    Ambiguous names (Avalanche, Cosmos, Stellar, ...) need exact capitalisation AND a
    crypto cue right after them (blockchain, token, "(AVAX)", ...).
  * Cashtags ($SOL) are strong evidence. Unknown cashtags are stored as
    'unverified_token' with low confidence (useful for emerging-token detection).
  * Bare uppercase tickers (BTC) count only if the symbol is unambiguous, the text
    has crypto context and the segment is not an ALL-CAPS headline.
  * Ambiguous symbols (LINK, NEAR, ONE, ADA, DOGE, ETC, OP, ...) never match bare.
Every Mention records HOW it matched (match_basis) so results can be audited.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional

# symbol, name, extra names, extra symbols, symbol_ambiguous, name_ambiguous
_COIN_ROWS = [
    ("BTC", "Bitcoin", (), (), False, False),
    ("ETH", "Ethereum", (), (), False, False),
    ("SOL", "Solana", (), (), False, False),
    ("XRP", "XRP Ledger", (), (), False, False),
    ("BNB", "BNB Chain", ("Binance Coin",), (), False, False),
    ("DOGE", "Dogecoin", (), (), True, False),
    ("ADA", "Cardano", (), (), True, False),
    ("AVAX", "Avalanche", (), (), False, True),
    ("TRX", "Tron", ("TRON",), (), False, True),
    ("DOT", "Polkadot", (), (), True, False),
    ("LINK", "Chainlink", (), (), True, False),
    ("POL", "Polygon", (), ("MATIC",), True, True),
    ("LTC", "Litecoin", (), (), False, False),
    ("BCH", "Bitcoin Cash", (), (), False, False),
    ("XLM", "Stellar", ("Stellar Lumens",), (), False, True),
    ("XMR", "Monero", (), (), False, False),
    ("ZEC", "Zcash", (), (), False, False),
    ("ETC", "Ethereum Classic", (), (), True, False),
    ("ATOM", "Cosmos", ("Cosmos Hub",), (), True, True),
    ("NEAR", "NEAR Protocol", (), (), True, False),
    ("UNI", "Uniswap", (), (), True, False),
    ("AAVE", "Aave", (), (), False, False),
    ("MKR", "MakerDAO", (), (), False, False),
    ("ARB", "Arbitrum", (), (), True, False),
    ("OP", "Optimism", (), (), True, True),
    ("SUI", "Sui", (), (), False, True),
    ("APT", "Aptos", (), (), True, False),
    ("TON", "Toncoin", ("The Open Network",), (), True, False),
    ("SHIB", "Shiba Inu", (), (), False, False),
    ("PEPE", "Pepe", (), (), False, True),
    ("BONK", "Bonk", (), (), False, True),
    ("WIF", "dogwifhat", (), (), True, False),
    ("TIA", "Celestia", (), (), False, False),
    ("INJ", "Injective", (), (), False, False),
    ("SEI", "Sei", (), (), True, True),
    ("HBAR", "Hedera", (), (), False, False),
    ("ALGO", "Algorand", (), (), False, False),
    ("FIL", "Filecoin", (), (), False, False),
    ("ICP", "Internet Computer", (), (), False, False),
    ("VET", "VeChain", (), (), False, False),
    ("CRO", "Cronos", (), (), True, False),
    ("HYPE", "Hyperliquid", (), (), True, False),
    ("ONDO", "Ondo", (), (), False, False),
    ("PENDLE", "Pendle", (), (), False, False),
    ("TAO", "Bittensor", (), (), True, False),
    ("FET", "Fetch.ai", (), (), False, False),
    ("RENDER", "Render Network", ("Render",), (), True, True),
    ("JUP", "Jupiter", (), (), True, True),
    ("LDO", "Lido", (), (), False, False),
    ("KAS", "Kaspa", (), (), False, False),
    ("WLD", "Worldcoin", (), (), False, False),
    ("USDT", "Tether", (), (), False, True),
    ("USDC", "USD Coin", (), (), False, False),
    ("STX", "Stacks", (), (), False, True),
    ("DASH", "Dash", (), (), True, True),
]

# key, display, type, aliases, case_sensitive
_ORG_ROWS = [
    ("binance", "Binance", "company", ("Binance",), False),
    ("coinbase", "Coinbase", "company", ("Coinbase",), False),
    ("kraken", "Kraken", "company", ("Kraken",), False),
    ("bybit", "Bybit", "company", ("Bybit",), False),
    ("okx", "OKX", "company", ("OKX",), True),
    ("bitget", "Bitget", "company", ("Bitget",), False),
    ("kucoin", "KuCoin", "company", ("KuCoin",), False),
    ("robinhood", "Robinhood", "company", ("Robinhood",), False),
    ("ripple", "Ripple", "company", ("Ripple Labs", "Ripple"), True),
    ("blackrock", "BlackRock", "company", ("BlackRock",), False),
    ("grayscale", "Grayscale", "company", ("Grayscale",), False),
    ("fidelity", "Fidelity", "company", ("Fidelity",), True),
    ("microstrategy", "MicroStrategy", "company", ("MicroStrategy",), False),
    ("galaxy-digital", "Galaxy Digital", "company", ("Galaxy Digital",), False),
    ("coinshares", "CoinShares", "company", ("CoinShares",), False),
    ("vaneck", "VanEck", "company", ("VanEck",), False),
    ("consensys", "Consensys", "company", ("Consensys", "ConsenSys"), False),
    ("chainalysis", "Chainalysis", "company", ("Chainalysis",), False),
    ("crypto-com", "Crypto.com", "company", ("Crypto.com",), False),
    ("ethereum-foundation", "Ethereum Foundation", "org", ("Ethereum Foundation",), False),
    ("opensea", "OpenSea", "project", ("OpenSea",), False),
    ("metamask", "MetaMask", "project", ("MetaMask",), False),
    ("polymarket", "Polymarket", "project", ("Polymarket",), False),
    ("pump-fun", "Pump.fun", "project", ("Pump.fun",), False),
    ("lightning-network", "Lightning Network", "project", ("Lightning Network",), False),
    ("sec", "SEC", "regulator", ("SEC", "Securities and Exchange Commission"), True),
    ("cftc", "CFTC", "regulator", ("CFTC",), True),
    ("doj", "DOJ", "regulator", ("DOJ", "Department of Justice"), True),
    ("irs", "IRS", "regulator", ("IRS",), True),
    ("fca", "FCA", "regulator", ("FCA",), True),
    ("fatf", "FATF", "regulator", ("FATF",), True),
    ("federal-reserve", "Federal Reserve", "regulator", ("Federal Reserve",), False),
]

_PEOPLE = [
    "Vitalik Buterin", "Michael Saylor", "Changpeng Zhao", "Brian Armstrong", "Gary Gensler",
    "Elon Musk", "Satoshi Nakamoto", "Brad Garlinghouse", "Justin Sun", "Anatoly Yakovenko",
    "Hayden Adams", "Sam Bankman-Fried", "Paul Atkins", "Hester Peirce", "Jerome Powell",
    "Larry Fink", "Cathie Wood", "Charles Hoskinson", "Do Kwon", "Arthur Hayes",
    "Raoul Pal", "Tom Lee", "Donald Trump", "Scott Bessent",
]

CRYPTO_CUE_RE = re.compile(
    r"\b(crypto\w*|bitcoin|ethereum|blockchain|token\w*|altcoin\w*|defi|stablecoin\w*|memecoin\w*|"
    r"on-?chain|wallet|solana|web3|mining|airdrop|exchange-traded|etf)\b", re.I)
NAME_CUE_RE = re.compile(
    r"^\s*(?:(?:blockchain|network|token|coin|protocol|chain|ecosystem|foundation|labs|crypto|price|dao|"
    r"mainnet|validators?|stablecoin)\b|(?-i:\(\s*\$?[A-Z]{2,6}\s*\)))", re.I)
CASHTAG_RE = re.compile(r"(?<![\w$])\$([A-Za-z][A-Za-z0-9]{1,9})\b")
NOT_TOKENS = {"USD", "EUR", "GBP", "JPY", "CAD", "AUD", "CHF", "CNY", "US", "UK", "EU", "BN", "MM",
              "MN", "TN", "USDS", "NZD", "HKD", "SGD", "INR", "KRW"}
_BARE_NEGATIVE_AFTER = {"ETH": re.compile(r"\s+Zurich")}

BASIS_RANK = {"name_paren_ticker": 0, "cashtag": 1, "name": 2, "known_person": 2,
              "name_with_cue": 3, "ticker_uppercase": 4, "attribution_pattern": 5}
BASIS_CONF = {"name_paren_ticker": "high", "cashtag": "high", "name": "high", "known_person": "high",
              "name_with_cue": "medium", "ticker_uppercase": "medium", "attribution_pattern": "medium"}


@dataclass
class Mention:
    entity_type: str
    key: str
    name: str
    symbol: Optional[str]
    surface: str
    match_basis: str
    confidence: str
    count: int
    snippet: str


@dataclass(frozen=True)
class _Coin:
    symbol: str
    name: str
    names: tuple
    symbols: tuple
    sym_amb: bool
    name_amb: bool


COINS = [_Coin(s, n, (n,) + extra, (s,) + xs, sa, na) for s, n, extra, xs, sa, na in _COIN_ROWS]
COIN_BY_SYMBOL: Dict[str, _Coin] = {sym: c for c in COINS for sym in c.symbols}


def _wre(s: str, flags: int = 0):
    return re.compile(r"(?<![\w$])" + re.escape(s) + r"(?![\w])", flags)


def _name_patterns():
    pats = []
    for c in COINS:
        for nm in c.names:
            if nm.upper() == c.symbol:
                continue                      # name == symbol handled as ticker
            pats.append((len(nm), nm, c, _wre(nm, 0 if c.name_amb else re.I)))
    return [p[1:] for p in sorted(pats, key=lambda p: -p[0])]


_NAME_PATTERNS = _name_patterns()
_ORG_PATTERNS = sorted(
    [(len(a), key, disp, typ, _wre(a, 0 if cs else re.I))
     for key, disp, typ, aliases, cs in _ORG_ROWS for a in aliases], key=lambda p: -p[0])
_PEOPLE_PATTERNS = [(p, _wre(p, re.I)) for p in _PEOPLE]
_BARE_PATTERNS = [(c, sym, _wre(sym, 0)) for c in COINS if not c.sym_amb for sym in c.symbols]

_PERSON_STOP = {
    "the", "a", "an", "this", "that", "these", "those", "according", "meanwhile", "however", "also",
    "later", "today", "yesterday", "then", "still", "instead", "analysts", "bitcoin", "ethereum",
    "solana", "crypto", "market", "price", "block", "exchange", "capital", "network", "foundation",
    "labs", "group", "finance", "research", "bank", "commission", "reserve", "department", "securities",
    "digital", "news", "report", "data", "ceo", "founder", "co-founder", "cto", "cfo", "chairman",
    "director", "president", "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday", "us", "uk", "new", "former",
}
_NAME = r"[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2}"
_PERSON_RES = [
    re.compile(r"\b(?:CEO|CTO|CFO|[Ff]ounder|[Cc]o-founder|[Cc]hairman|[Aa]nalyst|[Dd]irector|"
               r"[Pp]resident|[Ss]trategist|[Tt]rader|[Dd]eveloper)\s+(" + _NAME + r")\b"),
    re.compile(r"\b(" + _NAME + r"),?\s+(?:said|says|told|wrote|added|noted|argued|tweeted|posted|"
               r"announced|stated|warned|explained)\b"),
]


def _snippet(seg: str, s: int, e: int) -> str:
    return re.sub(r"\s+", " ", seg[max(0, s - 60): e + 60]).strip()


def _mostly_upper(seg: str) -> bool:
    letters = [ch for ch in seg if ch.isalpha()]
    return len(letters) >= 12 and sum(ch.isupper() for ch in letters) / len(letters) > 0.8


class _Acc:
    def __init__(self):
        self.items: Dict[str, dict] = {}

    def add(self, etype, key, name, symbol, basis, surface, seg, span, confidence=None):
        it = self.items.get(key)
        conf = confidence or BASIS_CONF[basis]
        if it is None:
            self.items[key] = dict(entity_type=etype, key=key, name=name, symbol=symbol, basis=basis,
                                   confidence=conf, surface=surface, count=1,
                                   snippet=_snippet(seg, *span))
        else:
            it["count"] += 1
            if BASIS_RANK[basis] < BASIS_RANK[it["basis"]]:
                it.update(basis=basis, confidence=conf, surface=surface, snippet=_snippet(seg, *span))


def _scan(seg: str, acc: _Acc, bare_ok: bool) -> None:
    taken: List[tuple] = []

    def free(s, e):
        return all(e <= a or s >= b for a, b in taken)

    for m in CASHTAG_RE.finditer(seg):
        sym = m.group(1)
        coin = COIN_BY_SYMBOL.get(sym.upper())
        if coin:
            acc.add("coin", f"coin:{coin.symbol}", coin.name, coin.symbol, "cashtag", m.group(0), seg, m.span())
        elif sym == sym.upper() and sym not in NOT_TOKENS:
            acc.add("unverified_token", f"token:{sym}", sym, sym, "cashtag", m.group(0), seg, m.span(),
                    confidence="low")
        taken.append(m.span())

    for nm, coin, pat in _NAME_PATTERNS:
        for m in pat.finditer(seg):
            if not free(*m.span()):
                continue
            after = seg[m.end(): m.end() + 40]
            paren = re.match(r"\s*\(\s*\$?(" + "|".join(coin.symbols) + r")\s*\)", after)
            span = m.span()
            if paren:
                basis = "name_paren_ticker"
                span = (m.start(), m.end() + paren.end())
            elif coin.name_amb:
                if not NAME_CUE_RE.match(after):
                    continue
                basis = "name_with_cue"
            else:
                basis = "name"
            taken.append(span)
            acc.add("coin", f"coin:{coin.symbol}", coin.name, coin.symbol, basis, m.group(0), seg, span)

    if bare_ok:
        for coin, sym, pat in _BARE_PATTERNS:
            neg = _BARE_NEGATIVE_AFTER.get(sym)
            for m in pat.finditer(seg):
                if not free(*m.span()):
                    continue
                if neg and neg.match(seg[m.end(): m.end() + 20]):
                    continue
                taken.append(m.span())
                acc.add("coin", f"coin:{coin.symbol}", coin.name, coin.symbol, "ticker_uppercase",
                        m.group(0), seg, m.span())

    for _l, key, disp, typ, pat in _ORG_PATTERNS:
        for m in pat.finditer(seg):
            if free(*m.span()):
                taken.append(m.span())
                acc.add(typ, f"{typ}:{key}", disp, None, "name", m.group(0), seg, m.span())

    known_keys = set()
    for p, pat in _PEOPLE_PATTERNS:
        for m in pat.finditer(seg):
            key = "person:" + re.sub(r"[^a-z]+", "-", p.lower()).strip("-")
            known_keys.add(key)
            taken.append(m.span())
            acc.add("person", key, p, None, "known_person", m.group(0), seg, m.span())

    coin_words = {w.lower() for c in COINS for nm in c.names for w in nm.split()}
    for rx in _PERSON_RES:
        for m in rx.finditer(seg):
            toks = m.group(1).split()
            while toks and toks[0].lower() in _PERSON_STOP:
                toks.pop(0)
            if len(toks) < 2 or any(t.lower() in _PERSON_STOP or t.lower() in coin_words for t in toks):
                continue
            nm = " ".join(toks)
            key = "person:" + re.sub(r"[^a-z]+", "-", nm.lower()).strip("-")
            if key in known_keys:
                continue
            acc.add("person", key, nm, None, "attribution_pattern", nm, seg, m.span(1))


def extract_entities(title: str, text: str) -> List[Mention]:
    """Extract entity mentions from a title and body text."""
    title, text = title or "", text or ""
    ctx = bool(CRYPTO_CUE_RE.search(title + "\n" + text))
    acc = _Acc()
    for seg in (title, text):
        if seg:
            _scan(seg, acc, bare_ok=ctx and not _mostly_upper(seg))
    out = [Mention(i["entity_type"], i["key"], i["name"], i["symbol"], i["surface"], i["basis"],
                   i["confidence"], i["count"], i["snippet"]) for i in acc.items.values()]
    return sorted(out, key=lambda m: (m.entity_type, -m.count, m.key))
