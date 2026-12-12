# Scoring rules

Every number below is implemented in `news_scoring/config.py` and `news_scoring/lexicon.py`.
**Fixed by the project brief:** the six component maxima (total 100), the BREAKING gates, the HIGH_IMPORTANCE
gate and the 5-point routine significance cap. **Everything else is a documented design decision** you can edit.

```
score = significance (0-30) + market_impact (0-25) + source_credibility (0-15)
      + independent_confirmation (0-10) + novelty (0-10) + recency (0-10)      → clamped to 0-100
```

Each component returns its points **and a list of evidence strings** (a component with no evidence raises an error).
The score never includes popularity, and the classification never receives the total score.

All analysis uses the **headline** (and, optionally, dollar amounts from an article `summary`). See `LIMITATIONS.md`.

---

## 1. Significance (0-30) — what actually happened

The headline is matched against event patterns; the **highest base** wins (others are listed as evidence, not added).

| Event class | Base (major) | Base (minor) | "Major" means |
|---|---:|---:|---|
| ETF approval/rejection decision (`etf_decision`) | 22 | 22 | — |
| Final regulatory/legislative/government action (`regulatory_final`) | 22 | 14 | named major actor or major cue (see below) |
| Central-bank decision (`central_bank`) | 20 | 20 | — |
| Exchange/platform failure or suspension (`exchange_failure`) | 22 | 12 | listed exchange or major cue |
| Network outage/failure (`network_failure`) | 20 | 10 | a listed asset or major cue |
| Stablecoin depeg/reserve/redemption event (`stablecoin_event`) | 18 | 10 | Tether/USDC/Circle or major cue |
| Protocol upgrade/launch (`protocol_upgrade`) | 15 | 8 | a listed asset or major cue |
| Institutional move (`institutional_move`) | 12 | 6 | listed institution/exchange/regulator, major cue, or amount ≥ $100M |
| Regulatory proceeding/proposal (`regulatory_proceeding`) | 12 | 6 | named regulator/government body |
| Market-structure change (`market_structure`) | 12 | 6 | named major actor or major cue |
| Market stress – liquidations etc. (`market_stress`) | 10 | 10 | — |
| ETF flows (`etf_flows`) | 8 | 8 | — |
| Routine announcement (`announcement`) | 6 | 6 | — |
| No recognised pattern (`unclassified`) | 3 | 3 | — |

**Security exploits** (`security_exploit`) are scaled by the stated dollar loss instead: no amount or < $1M → 6;
≥ $1M → 10; ≥ $10M → 16; ≥ $100M → 22.

**Modifiers** (added to the base, then clamped to 0-30):

| Modifier | Points |
|---|---:|
| Major actor named (institution, exchange, regulator, central bank, government body from the entity table) | +4 |
| First/record/landmark/historic/largest wording | +2 |
| Stated amount ≥ $100M (not applied to security exploits) | +4 |
| Stated amount ≥ $10M (if not ≥ $100M) | +2 |
| Speculative/future wording (could, might, reportedly, rumour, plans to, will, scheduled, upcoming, hopes, odds, expected, pending …) | −4 |

**Major cue** = major / largest / biggest / leading / top-N / global / systemic / executive order.
The word *may* only counts as speculative when it is not a month ("in May").

**Routine stories** (price predictions, "price today", market recaps/roundups, "what to expect", explainers, opinion,
and ordinary price-movement reports that match no event pattern): significance = 2 (+1 if a listed asset/actor is named),
**hard cap 5**.

## 2. Market impact (0-25)

`market impact = scope (0-15) + magnitude (0-6) + mechanism (0 or 4) − speculative (3)`, clamped; **routine stories are capped at 5**.

**Scope** — first rule that applies:

| # | Condition | Points |
|---|---|---:|
| 1 | Central-bank decision | 15 |
| 2 | Market-wide wording (crypto market/industry/sector, market structure, crypto bill/regulation, stablecoin market …) | 15 |
| 3 | Government action aimed at "crypto"/"digital assets"/"stablecoins" generally with no single asset named | 15 |
| 4 | Bitcoin **and** Ethereum both named | 15 |
| 5 | Bitcoin **or** Ethereum named | 12 |
| 6 | Tether/USDC/Circle named | 12 |
| 7 | A listed exchange named | 12 |
| 8 | Exchange failure with "major/largest/top-N" wording | 12 |
| 9 | Another listed large-cap asset named | 8 |
| 10 | Any other crypto context (treated as one project) | 3 |
| 11 | No crypto context at all | 0 |

**Magnitude** (largest USD amount found): ≥ $1B +6; ≥ $100M +4; ≥ $10M +2.

**Mechanism** (+4, once): ETF approval/flows; liquidations/forced selling; exchange or network suspension/failure;
stablecoin/liquidity development; major institutional buying/selling; market-wide regulatory consequence.

## 3. Source credibility (0-15)

Taken from the **editable registry** (`news_scoring/data/source_registry.csv`), never from RSS feed weights and never from
appearing on a ranking page.

| Tier | Meaning | Points |
|---|---|---:|
| P | Official primary source (regulator, government, central bank, exchange announcement, protocol foundation) | 15 |
| 1 | Established financial/wire publisher | 13 |
| 2 | Established crypto publisher | 11 |
| 3 | Less established publisher | 7 |
| unknown | Not in the registry | 4 |

The story takes the **best tier among its counted (independent) publishers**. Syndicated copies and duplicates cannot
raise it. If no publisher can be identified: 0.

## 4. Independent confirmation (0-10)

Counts **distinct original publishers**.

| Counted publishers | Points |
|---:|---:|
| 1 | 2 |
| 2 | 6 |
| 3 | 8 |
| 4 or more | 10 |

Primary source present: 8 if alone, **10** if at least one other publisher also reports it.

**Not counted:** a second article from the same publisher or ownership group; an article with hard evidence of copying
(same long URL slug on another domain, canonical URL on another domain, a `syndicated_from` field naming another publisher,
or attribution such as "via CoinDesk"/"according to The Block" naming another non-primary publisher in the cluster);
a publisher that cannot be identified; **any external ranking appearance**.

**Uncertainty:** a counted publisher whose headline is near-identical (token similarity ≥ 0.85) to an earlier counted
headline is listed as *possible undetected syndication*. It is still counted by default, but the story reports
`independent_publishers_conservative`, `confirmation_confidence = "medium"` and an uncertainty message.
`Settings(conservative_confirmation=True)` makes scoring and the BREAKING gate use the conservative count.

## 5. Novelty (0-10)

| Situation | Points |
|---|---:|
| New event, **checked against supplied history** with no match | 10 |
| New event, **no history supplied** (unverified – limitation flagged) | 8 |
| Matches earlier coverage but adds a new amount, development, entity or event type | 7 |
| Recycled-story wording (recap, rehash, "once again", "last week's" …), no history match | 3 |
| Matches earlier coverage and adds nothing new | 2 |
| Recycled wording **and** matches earlier coverage | 1 |

An empty `history` list is treated as "not supplied". **Age caps** (on the story's earliest valid time): older than 24h → max 5;
older than 48h → max 2; no valid time at all → max 5.

## 6. Recency (0-10)

Age of the **earliest** valid publication time in the story (so a late copy cannot refresh an old story):

| Age ≤ | 1h | 2h | 4h | 6h | 9h | 12h | 16h | 20h | 24h | > 24h |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Points | 10 | 9 | 8 | 7 | 6 | 5 | 4 | 2 | 1 | 0 |

Missing, unparseable, timezone-less ("naive") and future-dated (> 5 min ahead of `now`) times are **never** treated as
fresh: recency 0, window status `unknown_date`. Naive times are not assumed to be UTC.

**Window:** stories whose earliest valid time is older than 24h are excluded unless `include_out_of_window=True`
(they are then scored with recency 0 and `in_window=False`). Undated stories are included by default and flagged
(`include_undated=False` removes them).

---

## Popularity (separate 0-100 indicator — never added to the score)

For each external ranking site, the headlines are strictly matched to the story with the same same-story test used
for clustering. Each **distinct ranking publisher** contributes its configured `score` (sanitised: NaN/invalid → 25,
negative → 0, > 100 → 100); a publisher listed on several pages counts once. Total capped at 100. Level: `none` (0),
`low` (< 50), `trending` (≥ 50, i.e. two distinct publishers at the current weights). Ranking appearances never
change any importance component and never count as confirmation or credibility.

## Classification (reads component values and flags; never the total score)

**BREAKING** — *all* of:

1. significance ≥ 20
2. market impact ≥ 15
3. novelty ≥ 6
4. not routine
5. source support: ≥ 2 independent publishers **or** a counted Tier P or Tier 1 source

**HIGH_IMPORTANCE** — significance ≥ 15 and not routine (and not BREAKING).

**TRENDING** — popularity ≥ 50 (and neither of the above). This label means *attention only*; a routine story can be
TRENDING but can never be BREAKING or HIGH_IMPORTANCE.

Otherwise **ROUTINE** (routine flag) or **GENERAL**. The result lists every gate with its value, the requirement and
pass/fail.

## Clustering (same-story test)

Two articles are the same story if they share a normalised/canonical URL, an identical normalised headline, or enough
distinctive words (token Jaccard ≥ 0.50, or ≥ 75% of the shorter headline contained with ≥ 3 shared words) with at
least 2 shared non-asset words — **unless** they contradict each other:

* different stated dollar amounts (15% tolerance),
* different assets (Bitcoin ETF vs Ethereum ETF) or different organisations (SEC sues Coinbase vs Binance),
* opposing developments (approves/rejects, halts/resumes, hack/recovery, sue/settle, buy/sell, cut/hike …),
* different event types when similarity is below 0.60.

A new article joins a cluster only if it matches at least one member and contradicts **none**.

## Design decisions added during implementation (not in the original proposal)

1. "Minor" base values for classes where the project's scale cannot be known from the headline (so one small project is
   not scored like the whole market).
2. Market stress (liquidations) and ETF-flow classes, because the brief lists them under market impact.
3. Routine stories are also capped at 5 for market impact.
4. "Executive order" counts as a major cue and government actor.
5. Scheduling/future/hope wording ("will", "scheduled", "hopes", "odds", "pending") is speculative.
6. The noun "approval" is not a decision unless phrased as gained ("wins/gets/secures approval").
7. Recycled wording without history scores 3; empty history counts as not supplied.
