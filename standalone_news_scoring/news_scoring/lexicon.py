"""Editable entity and keyword tables.  Data only - no scoring logic.

These are *configuration*, not facts about any particular news item.  Edit
freely; every consumer reads these tables at import time.
"""
from __future__ import annotations

import re

# (canonical id, kind, case-insensitive aliases, case-sensitive aliases)
# kinds: asset, stablecoin, exchange, institution, regulator, central_bank, government
ENTITY_TABLE = [
    # --- assets -----------------------------------------------------------
    ("bitcoin", "asset", ["bitcoin", "btc"], []),
    ("ethereum", "asset", ["ethereum", "ether", "eth"], []),
    ("solana", "asset", ["solana"], ["SOL"]),
    ("xrp", "asset", ["xrp", "ripple"], []),
    ("bnb", "asset", ["bnb"], []),
    ("cardano", "asset", ["cardano"], ["ADA"]),
    ("dogecoin", "asset", ["dogecoin", "doge"], []),
    ("tron", "asset", ["tron"], ["TRX"]),
    ("avalanche", "asset", ["avalanche"], ["AVAX"]),
    ("chainlink", "asset", ["chainlink"], []),
    ("polkadot", "asset", ["polkadot"], []),
    # --- stablecoins ------------------------------------------------------
    ("tether", "stablecoin", ["tether", "usdt"], []),
    ("usdc", "stablecoin", ["usdc"], []),
    ("circle", "stablecoin", [], ["Circle"]),
    # --- regulators -------------------------------------------------------
    ("sec", "regulator", ["securities and exchange commission"], ["SEC"]),
    ("cftc", "regulator", ["cftc"], []),
    ("doj", "regulator", ["justice department", "department of justice"], ["DOJ"]),
    ("ofac", "regulator", ["ofac"], []),
    ("fca", "regulator", ["fca"], []),
    ("esma", "regulator", ["esma"], []),
    ("irs", "regulator", [], ["IRS"]),
    # --- central banks / supranational ------------------------------------
    ("federal_reserve", "central_bank", ["federal reserve", "fomc"], ["Fed", "FED"]),
    ("ecb", "central_bank", ["ecb", "european central bank"], []),
    ("bank_of_england", "central_bank", ["bank of england"], []),
    ("bank_of_japan", "central_bank", ["bank of japan"], []),
    ("imf", "central_bank", ["imf"], []),
    # --- governments / legislatures ---------------------------------------
    ("us_treasury", "government", ["us treasury", "u.s. treasury", "treasury department", "treasury secretary"], ["Treasury"]),
    ("congress", "government", ["congress", "senate", "house of representatives"], []),
    ("white_house", "government", ["white house"], []),
    ("european_union", "government", ["european commission", "european parliament"], []),
    # --- institutions -----------------------------------------------------
    ("blackrock", "institution", ["blackrock"], []),
    ("fidelity", "institution", ["fidelity"], []),
    ("grayscale", "institution", ["grayscale"], []),
    ("vaneck", "institution", ["vaneck"], []),
    ("ark_invest", "institution", ["ark invest"], []),
    ("bitwise", "institution", ["bitwise"], []),
    ("franklin_templeton", "institution", ["franklin templeton"], []),
    ("invesco", "institution", ["invesco"], []),
    ("jpmorgan", "institution", ["jpmorgan", "jp morgan"], []),
    ("goldman_sachs", "institution", ["goldman sachs"], []),
    ("morgan_stanley", "institution", ["morgan stanley"], []),
    ("citi", "institution", ["citigroup"], ["Citi"]),
    ("microstrategy", "institution", ["microstrategy"], []),
    ("visa", "institution", ["mastercard", "paypal"], ["Visa"]),
    ("cme", "institution", ["cme group"], ["CME"]),
    # --- exchanges --------------------------------------------------------
    ("binance", "exchange", ["binance"], []),
    ("coinbase", "exchange", ["coinbase"], []),
    ("kraken", "exchange", ["kraken"], []),
    ("okx", "exchange", ["okx"], []),
    ("bybit", "exchange", ["bybit"], []),
    ("bitfinex", "exchange", ["bitfinex"], []),
    ("ftx", "exchange", ["ftx"], []),
    ("kucoin", "exchange", ["kucoin"], []),
    ("bitstamp", "exchange", ["bitstamp"], []),
    ("gemini", "exchange", [], ["Gemini"]),
    ("robinhood", "exchange", [], ["Robinhood"]),
]

TOP_ASSETS = frozenset({"bitcoin", "ethereum"})
MAJOR_STABLECOINS = frozenset({"tether", "usdc", "circle"})
ACTOR_KINDS = frozenset({"institution", "exchange", "regulator", "central_bank", "government"})
GOV_KINDS = frozenset({"regulator", "central_bank", "government"})
ORG_KINDS = frozenset({"institution", "exchange"})
ASSET_KINDS = frozenset({"asset", "stablecoin"})


def _compile(ci, cs):
    pats = []
    if ci:
        body = "|".join(re.escape(a) for a in sorted(ci, key=len, reverse=True))
        pats.append(re.compile(r"(?<![A-Za-z0-9])(?:%s)(?![A-Za-z0-9])" % body, re.I))
    if cs:
        body = "|".join(re.escape(a) for a in sorted(cs, key=len, reverse=True))
        pats.append(re.compile(r"(?<![A-Za-z0-9])(?:%s)(?![A-Za-z0-9])" % body))
    return pats


ENTITY_PATTERNS = [(cid, kind, _compile(ci, cs)) for cid, kind, ci, cs in ENTITY_TABLE]

# --- generic word lists used by event detection ----------------------------
def _rx(pattern):
    return re.compile(pattern, re.I)


GOV_WORDS_RE = _rx(
    r"\b(courts?|judges?|supreme court|regulators?|lawmakers?|legislators?|government|"
    r"parliament|ministry|central bank|president|attorney general|commission|"
    r"prosecutors?|agency|authorit(?:y|ies)|executive orders?)\b")

CRYPTO_WORDS_RE = _rx(
    r"\b(crypto\w*|token\w*|coins?|blockchain|defi|nfts?|web3|dao|stablecoins?|altcoins?|"
    r"wallets?|exchanges?|mining|miners?|staking|etfs?|digital assets?|onchain|on-chain|"
    r"layer[- ]?[12]|bridge|protocol)\b")

MAJOR_CUE_RE = _rx(
    r"\b(major|largest|biggest|leading|top[- ]?\d+|world'?s? (?:largest|biggest)|global|systemic\w*|executive orders?)\b")
FIRST_CUE_RE = _rx(
    r"\b(first|historic|landmark|record|largest|biggest|unprecedented|all[- ]time|milestone)\b")
SPECULATIVE_RE = _rx(
    r"\b(could|might|expected to|set to|poised to|plans? to|planning to|considers?|considering|"
    r"mulls?|weighs?|eyes|eyeing|reportedly|rumou?rs?|rumou?red|speculat\w+|likely|nears?|"
    r"in talks|sources say|insiders?|would|if|will|hopes?|odds|expect\w*|anticipat\w+|await\w*|pending|bets?|chances|fade[sd]?|schedul\w+|upcoming|planned|ahead of|next (?:week|month|year))\b")
MAY_RE = re.compile(r"\bmay\b", re.I)
MAY_PREV_NOT_SPEC = frozenset({"in", "by", "on", "of", "since", "until", "during", "last", "next",
                                "this", "early", "late", "mid", "from", "to", "through", "end"})
RECYCLED_RE = _rx(
    r"\b(recap|rehash\w*|as previously reported|previously reported|reiterates?|once again|"
    r"yet again|reminder|looking back|last (?:week|month|year)'?s?|resurfaces?|old news|throwback)\b")

# --- routine patterns ------------------------------------------------------
STRONG_ROUTINE = [
    _rx(r"\bprice (?:prediction|forecast|analysis|outlook|target|watch|update|today)s?\b"),
    _rx(r"\b(?:bitcoin|btc|ethereum|eth|crypto|xrp|solana|sol|doge|dogecoin)\b.{0,40}\b(?:prediction|forecast|outlook)\b"),
    _rx(r"\b(?:could|may|might|can|will|set to|poised to|on track to|eyes?|targets?|heads? (?:to|for))\s+"
        r"(?:hit|reach|surge|soar|rally|rise|climb|crash|plunge|fall|drop|test|break|top|touch)\b.{0,25}(?:\$|\d)"),
    _rx(r"\bto (?:hit|reach|touch|test) \$\s?\d"),
    _rx(r"\b(?:market|daily|weekly|monthly|morning|evening)\s+(?:recap|update|wrap|summary|snapshot|briefing|outlook|report|roundup)\b"),
    _rx(r"\b(?:recap|roundup|round-up)\b"),
    _rx(r"\bwhat to (?:expect|watch)\b"),
    _rx(r"\bweek ahead\b"),
    _rx(r"\bthis week in\b"),
    _rx(r"\b(?:top|biggest) (?:gainers|losers|movers)\b"),
    _rx(r"\bprices? (?:today|now)\b"),
    _rx(r"\btechnical analysis\b"),
    _rx(r"\bwhy is (?:bitcoin|crypto|ethereum|\w+) (?:up|down)\b"),
    _rx(r"\bis (?:it|now) (?:a good )?time to (?:buy|sell)\b"),
    _rx(r"\b(?:explained|explainer|beginner'?s guide|how to|what is)\b"),
    _rx(r"\b(?:opinion|op-ed)\b"),
]
WEAK_ROUTINE_VERB = _rx(
    r"\b(slips?|dips?|edges?|inches|holds? (?:above|below|steady|support)|consolidat\w+|bounces?|"
    r"climbs?|rises?|rallies|rally|falls?|drops?|slides?|sinks?|tumbles?|jumps?|gains?|surges?|"
    r"plunges?|soars?|retreats?|rebounds?|trades?|hovers?)\b")
WEAK_ROUTINE_CONTEXT = _rx(r"(\$\s?\d|\bprice\b|%|\babove\b|\bbelow\b)")

# --- event-class patterns --------------------------------------------------
ETF_RE = _rx(r"\betfs?\b")
APPROVAL_GAINED = (r"(?:win|wins|won|get|gets|got|receives?|received|secures?|secured|gains?|gained|earns?|earned|"
                   r"granted|obtains?|obtained)\s+(?:\w+\s+){0,2}approval")
ETF_DECISION_RE = _rx(
    r"\b(approv(?:e[sd]?|ing)|reject(?:s|ed)|den(?:y|ies|ied)|green[- ]?light\w*|greenlit|authori[sz]\w*|"
    + APPROVAL_GAINED + r"|cleared|clears)\b")
ACTION_FINAL_RE = _rx(
    r"\b(approv(?:e[sd]?|ing)|" + APPROVAL_GAINED + r"|reject(?:s|ed)|den(?:y|ies|ied)|signs?|signed|pass(?:es|ed)?|enact\w*|bans?|banned|"
    r"ruling|ruled|green[- ]?light\w*|greenlit|clears?|cleared|authori[sz]\w*|blocks?|blocked|"
    r"veto\w*|legali[sz]\w*|outlaws?|adopts?|adopted|finali[sz]\w*|upholds?|strikes? down|dismiss\w*)\b")
CB_DECISION_RE = _rx(
    r"\b(rate (?:cut|hike|decision|rise|hold)s?|cuts? (?:interest )?rates?|raises? (?:interest )?rates?|"
    r"hikes? rates?|holds? (?:interest )?rates?|keeps? rates?|(?:interest )?rate decision|"
    r"fomc (?:decision|meeting|minutes)|quantitative (?:easing|tightening))\b")
FAIL_RE = _rx(
    r"\b(insolven\w*|bankrupt\w*|collaps\w*|files? for (?:chapter \d+|bankruptcy)|"
    r"(?:halts?|suspends?|pauses?|freezes?|stops?) (?:all )?(?:customer )?(?:withdrawals?|trading|deposits?)|"
    r"withdrawals? (?:halted|suspended|paused|frozen|stopped)|trading (?:halted|suspended)|"
    r"shuts? down|winds? down|liquidation proceedings)\b")
PLATFORM_RE = _rx(r"\b(exchange|platform|lender|custodian|broker|trading venue|crypto firm|market maker)\b")
NET_CTX_RE = _rx(r"\b(network|chain|mainnet|blockchain|validators?|sequencer|rollup|layer[- ]?[12]|l[12]|consensus|nodes?)\b")
NET_FAIL_RE = _rx(
    r"\b(halts?|halted|outage|stalls?|stalled|offline|goes? down|went down|downtime|crash(?:es|ed)?|"
    r"failure|fails?|failed|bug|reorg|congested)\b")
STABLE_CTX_RE = _rx(r"\b(stablecoins?|usdt|usdc|tether|dai|usde|pyusd|fdusd)\b")
STABLE_EVENT_RE = _rx(
    r"\b(de-?pegs?|de-?pegged|loses? (?:its )?peg|lost (?:its )?peg|breaks? (?:its )?peg|"
    r"reserve (?:shortfall|gap|shortage|deficit)|(?:halts?|suspends?|pauses?|freezes?) (?:all )?"
    r"(?:redemptions?|minting|withdrawals?)|insolven\w*|collaps\w*)\b")
STABLE_LIQUIDITY_RE = _rx(r"\b(?:mints?|minted|burns?|burned)\b.{0,40}\b(?:usdt|usdc|stablecoin)\b|\bstablecoin (?:supply|inflows?|issuance)\b")
SECURITY_RE = _rx(
    r"\b(hack(?:s|ed|ers?)?|exploit(?:s|ed)?|breach(?:es|ed)?|drain(?:s|ed)?|stolen|steal(?:s)?|stole|"
    r"theft|heist|rug[- ]?pull(?:s|ed)?|compromis\w+|phishing|vulnerab\w+|51% attack|attack(?:s|ed|ers?)?)\b")
UPGRADE_RES = [
    _rx(r"\b(?:hard|soft)[- ]?forks?\b"),
    _rx(r"\bhalving (?:completes?|occurs|happens|takes effect|activates)\b|\bcompletes? (?:the )?halving\b"),
    _rx(r"\b(?:network|protocol) upgrade\b"),
    _rx(r"\bupgrad\w*\b.{0,40}\b(?:network|protocol|chain|mainnet|blockchain|validators?|client|layer|consensus)\b"
        r"|\b(?:network|protocol|chain|mainnet|blockchain|validators?|client|layer|consensus)\b.{0,40}\bupgrad\w*\b"),
    _rx(r"\bmainnet\b.{0,30}\b(?:launch\w*|live|activat\w*|deploy\w*)\b|\b(?:launch\w*|deploy\w*|activat\w*)\b.{0,20}\bmainnet\b"),
]
INSTITUTION_VERB_RE = _rx(
    r"\b(acquir\w+|buys?|bought|purchas\w+|adds?|added|accumulat\w+|allocat\w+|invests?|invested|"
    r"launch(?:es|ed)? (?:a |an |the )?(?:\w+ )?(?:fund|etf|custody|trading|desk|product|service|platform)|"
    r"adopts?|adopted|sells?|sold|dumps?|offloads?|divests?|files? (?:for|to))\b")
INSTITUTION_CTX_RE = _rx(
    r"\b(banks?|asset manager|pension|sovereign|treasury|public company|publicly traded|nasdaq-listed|"
    r"hedge fund|funds?|institution\w*|companies|company|firm)\b")
PROCEEDING_RE = _rx(
    r"\b(sues?|sued|lawsuit|suit|charges?|charged|indict\w*|investigat\w*|subpoena\w*|probe[sd]?|"
    r"fines?|fined|penalt\w+|settles?|settlement|proposes?|proposed|proposal|drafts?|drafted|"
    r"unveils? (?:bill|rules?|framework)|introduces? (?:bill|legislation)|files? (?:suit|motion|complaint)|"
    r"warns?|delays?|postpones?|extends? (?:review|deadline)|hearings?|testif\w+|sanction\w*|seiz\w+|arrest\w*)\b")
MARKET_STRUCTURE_RE = _rx(
    r"\b(delist\w*|merger|merges?|index inclusion|added to (?:the )?(?:\w+ )?index|joins? (?:the )?(?:\w+ )?index|"
    r"market structure|clearinghouse|custody rule|(?:launch\w*|list\w*|introduc\w*|begin\w*) (?:bitcoin |ether |crypto )?(?:futures|options)|"
    r"(?:lists?|listed|will list)\b.{0,40}\b(?:on|at) (?:binance|coinbase|kraken|nasdaq|nyse|robinhood|okx|bybit)|"
    r"exchange (?:acquires?|acquired|buys?)|acquires? (?:an? )?(?:\w+ )?exchange|tokeni[sz]ed? (?:stocks?|treasur\w+|funds?))\b")
MARKET_STRESS_RE = _rx(
    r"\b(liquidat(?:ions?|ed)|forced selling|capitulation|flash crash|contagion|bank run|margin calls?|wipes? out|wiped out)\b")
ETF_FLOWS_RE = _rx(r"\b(inflows?|outflows?|net flows?|flows? (?:into|out of))\b")
ANNOUNCEMENT_RE = _rx(
    r"\b(partner\w*|integrat\w*|launch\w*|announc\w*|unveil\w*|rolls? out|introduc\w*|teams? up|"
    r"collaborat\w*|adds? support|expands?|appoint\w*|names|hires?|raises?|funding round|secures?|"
    r"debuts?|rebrand\w*|pilot\w*)\b")
MARKET_WIDE_RE = _rx(
    r"\b(crypto(?:currency|currencies)? (?:market|markets|industry|sector|ecosystem|space|assets?)|"
    r"entire (?:crypto )?market|market[- ]wide|all (?:crypto|cryptocurrencies)|"
    r"stablecoin (?:market|supply|sector)|global (?:crypto|markets?)|crypto exchanges|"
    r"(?:crypto|digital asset|stablecoin)s? (?:rules|regulation|law|bill|legislation|framework|act)|"
    r"market structure|crypto (?:bill|act|law|rules|regulation)|crypto crackdown|crypto ban|ban on crypto|"
    r"crypto market structure)\b")
GENERIC_CRYPTO_TERM_RE = _rx(r"\b(crypto\w*|digital assets?|stablecoins?)\b")
