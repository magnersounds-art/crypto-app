"""Headline analysis: entities, amounts, cues and event class.

Everything here works from the headline (plus, optionally, dollar amounts in
an article summary).  No article body text is analysed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from . import config as C
from . import lexicon as L
from .text import normalise_title, parse_amounts_usd


@dataclass(frozen=True)
class Entity:
    id: str
    kind: str


@dataclass
class ClassMatch:
    id: str
    label: str
    base: int
    topic: str
    snippet: str
    scale_note: str = ""


@dataclass
class EventAnalysis:
    title: str
    entities: List[Entity]
    amounts: List[float]
    amounts_from_summary: bool
    cues: Dict[str, bool]
    cue_evidence: Dict[str, str]
    matches: List[ClassMatch]
    primary: ClassMatch
    is_routine: bool
    routine_reason: str
    gov_actor: bool
    major_actor: bool
    major_entity: bool
    major_cue: bool
    crypto_context: bool

    @property
    def entity_ids(self) -> List[str]:
        return sorted({e.id for e in self.entities})

    @property
    def max_amount(self) -> float:
        return max(self.amounts) if self.amounts else 0.0


CLASS_LABELS = {
    "etf_decision": ("ETF approval/rejection decision", "ETF & Institutional"),
    "regulatory_final": ("Final regulatory/legislative/government action", "Regulation"),
    "central_bank": ("Central-bank decision", "Macro & Central Banks"),
    "exchange_failure": ("Exchange/platform failure or suspension", "Exchange Risk"),
    "network_failure": ("Network outage or failure", "Protocol & Network"),
    "stablecoin_event": ("Stablecoin depeg/reserve/redemption event", "Stablecoins"),
    "security_exploit": ("Security breach/exploit", "Security"),
    "protocol_upgrade": ("Protocol upgrade/launch", "Protocol & Network"),
    "institutional_move": ("Institutional move", "ETF & Institutional"),
    "regulatory_proceeding": ("Regulatory proceeding/proposal", "Regulation"),
    "market_structure": ("Market-structure change", "Market Structure"),
    "market_stress": ("Market stress (liquidations etc.)", "Market Stress"),
    "etf_flows": ("ETF flows", "ETF & Institutional"),
    "announcement": ("Routine announcement", "Industry News"),
    "unclassified": ("No recognised event pattern", "General Crypto"),
    "routine": ("Routine reporting", "Market Commentary"),
}


def detect_entities(text: str) -> List[Entity]:
    found = {}
    for cid, kind, pats in L.ENTITY_PATTERNS:
        if any(p.search(text) for p in pats):
            found[cid] = Entity(cid, kind)
    return [found[k] for k in sorted(found)]


def _snip(rx, text) -> Optional[str]:
    m = rx.search(text)
    return m.group(0) if m else None


def _speculative(text: str):
    m = L.SPECULATIVE_RE.search(text)
    if m:
        return m.group(0)
    for m in L.MAY_RE.finditer(text):
        before = text[:m.start()].split()
        prev = before[-1].lower().strip(",:;-") if before else ""
        after = text[m.end():].strip().split()
        nxt = after[0] if after else ""
        if prev in L.MAY_PREV_NOT_SPEC or nxt[:1].isdigit():
            continue
        return m.group(0)
    return None


def _mk(cid, base, snippet, note=""):
    label, topic = CLASS_LABELS[cid]
    return ClassMatch(cid, label, int(base), topic, snippet, note)


def analyze(title: str, summary: str = "") -> EventAnalysis:
    text = normalise_title(title)
    low = text.lower()
    ents = detect_entities(text)
    kinds = {e.kind for e in ents}
    ids = {e.id for e in ents}

    amounts = parse_amounts_usd(text)
    from_summary = False
    if not amounts and summary:
        amounts = parse_amounts_usd(summary)
        from_summary = bool(amounts)
    max_amount = max(amounts) if amounts else 0.0

    cues, cue_ev = {}, {}
    cues["major_cue"] = bool(L.MAJOR_CUE_RE.search(low))
    cue_ev["major_cue"] = _snip(L.MAJOR_CUE_RE, low) or ""
    cues["first"] = bool(L.FIRST_CUE_RE.search(low))
    cue_ev["first"] = _snip(L.FIRST_CUE_RE, low) or ""
    spec = _speculative(low)
    cues["speculative"] = spec is not None
    cue_ev["speculative"] = spec or ""
    cues["recycled"] = bool(L.RECYCLED_RE.search(low))
    cue_ev["recycled"] = _snip(L.RECYCLED_RE, low) or ""

    gov_actor = bool(kinds & L.GOV_KINDS) or bool(L.GOV_WORDS_RE.search(low))
    major_actor = bool(kinds & L.ACTOR_KINDS)
    major_asset = bool(ids & L.TOP_ASSETS) or any(e.kind == "asset" for e in ents)
    major_entity = major_actor or major_asset or bool(kinds & {"stablecoin"})
    major_cue = cues["major_cue"]
    crypto_context = bool(kinds & (L.ASSET_KINDS | {"exchange"})) or bool(L.CRYPTO_WORDS_RE.search(low))
    scale_major = major_actor or major_cue or major_asset or bool(kinds & {"stablecoin"})

    matches: List[ClassMatch] = []
    S = C.SIGNIFICANCE_BASES

    def base(cid, major):
        return S[cid][0] if major else S[cid][1]

    # --- ETF decision ---------------------------------------------------
    if L.ETF_RE.search(low):
        s = _snip(L.ETF_DECISION_RE, low)
        if s:
            matches.append(_mk("etf_decision", base("etf_decision", True), s))
    # --- final regulatory / government action -----------------------------
    s = _snip(L.ACTION_FINAL_RE, low)
    if s and gov_actor:
        major = major_actor or major_cue
        matches.append(_mk("regulatory_final", base("regulatory_final", major), s,
                           "named major actor/cue" if major else "generic government actor only"))
    # --- central bank -----------------------------------------------------
    if ("central_bank" in kinds) and L.CB_DECISION_RE.search(low):
        matches.append(_mk("central_bank", base("central_bank", True), _snip(L.CB_DECISION_RE, low)))
    # --- exchange failure ---------------------------------------------------
    s = _snip(L.FAIL_RE, low)
    if s and (L.PLATFORM_RE.search(low) or "exchange" in kinds):
        major = ("exchange" in kinds) or major_cue
        matches.append(_mk("exchange_failure", base("exchange_failure", major), s,
                           "major exchange/cue" if major else "unnamed or minor platform"))
    # --- network failure ----------------------------------------------------
    if L.NET_CTX_RE.search(low):
        s = _snip(L.NET_FAIL_RE, low)
        if s:
            major = major_asset or major_cue
            matches.append(_mk("network_failure", base("network_failure", major), s,
                               "major chain/cue" if major else "minor chain"))
    # --- stablecoin ---------------------------------------------------------
    if L.STABLE_CTX_RE.search(low):
        s = _snip(L.STABLE_EVENT_RE, low)
        if s:
            major = bool(ids & L.MAJOR_STABLECOINS) or major_cue
            matches.append(_mk("stablecoin_event", base("stablecoin_event", major), s,
                               "major stablecoin/cue" if major else "minor stablecoin"))
    # --- security (scaled by stated loss) ----------------------------------
    s = _snip(L.SECURITY_RE, low)
    if s:
        b = C.SECURITY_BASE_DEFAULT
        note = "no dollar loss stated" if not amounts else "stated loss below $1M"
        for threshold, val in C.SECURITY_BASES:
            if max_amount >= threshold:
                b = val
                note = "stated loss >= $%s" % format(int(threshold), ",")
                break
        matches.append(_mk("security_exploit", b, s, note))
    # --- protocol upgrade ---------------------------------------------------
    for rx in L.UPGRADE_RES:
        s = _snip(rx, low)
        if s:
            major = major_asset or major_cue
            matches.append(_mk("protocol_upgrade", base("protocol_upgrade", major), s,
                               "major chain/cue" if major else "minor chain"))
            break
    # --- institutional ------------------------------------------------------
    s = _snip(L.INSTITUTION_VERB_RE, low)
    if s and (("institution" in kinds) or L.INSTITUTION_CTX_RE.search(low)):
        major = major_actor or major_cue or max_amount >= 1e8
        matches.append(_mk("institutional_move", base("institutional_move", major), s,
                           "major institution/cue/amount" if major else "minor institution"))
    # --- regulatory proceeding ---------------------------------------------
    s = _snip(L.PROCEEDING_RE, low)
    if s and gov_actor:
        major = major_actor
        matches.append(_mk("regulatory_proceeding", base("regulatory_proceeding", major), s,
                           "named major regulator" if major else "generic government actor only"))
    # --- market structure ---------------------------------------------------
    s = _snip(L.MARKET_STRUCTURE_RE, low)
    if s:
        major = major_actor or major_cue
        matches.append(_mk("market_structure", base("market_structure", major), s,
                           "major actor/cue" if major else "minor venue"))
    # --- market stress ------------------------------------------------------
    s = _snip(L.MARKET_STRESS_RE, low)
    if s:
        matches.append(_mk("market_stress", base("market_stress", True), s))
    # --- ETF flows ----------------------------------------------------------
    if L.ETF_RE.search(low):
        s = _snip(L.ETF_FLOWS_RE, low)
        if s:
            matches.append(_mk("etf_flows", base("etf_flows", True), s))
    # --- generic announcement ----------------------------------------------
    s = _snip(L.ANNOUNCEMENT_RE, low)
    if s:
        matches.append(_mk("announcement", base("announcement", True), s))

    # --- routine detection --------------------------------------------------
    is_routine, routine_reason = False, ""
    for rx in L.STRONG_ROUTINE:
        s = _snip(rx, low)
        if s:
            is_routine, routine_reason = True, "commentary/prediction/recap pattern %r" % s
            break
    if not is_routine and not matches:
        verb = _snip(L.WEAK_ROUTINE_VERB, low)
        if verb and L.WEAK_ROUTINE_CONTEXT.search(low):
            is_routine, routine_reason = True, "ordinary price-movement report (%r) with no event pattern" % verb

    if is_routine:
        primary = _mk("routine", 0, routine_reason)
    elif matches:
        primary = max(matches, key=lambda m: m.base)   # max() keeps the first of equal bases
    else:
        primary = _mk("unclassified", S["unclassified"][0], "")

    return EventAnalysis(
        title=text, entities=ents, amounts=amounts, amounts_from_summary=from_summary,
        cues=cues, cue_evidence=cue_ev, matches=matches, primary=primary,
        is_routine=is_routine, routine_reason=routine_reason, gov_actor=gov_actor,
        major_actor=major_actor, major_entity=major_entity, major_cue=major_cue,
        crypto_context=crypto_context,
    )
