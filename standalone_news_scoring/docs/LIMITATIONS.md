# Known limitations of headline-only data

The existing pipeline provides `title`, `link`, `source`, `pub_dt` (plus `weight`, `entities`, `topic`). It does **not**
carry article body text, author, canonical URL or syndication metadata, and the ranking signals contain headline text only
(no URLs, timestamps or rank positions). Everything below follows from that. Items marked *(observed)* were reproduced
while building this system.

## 1. What a headline cannot tell the scorer

* **Event detection is pattern matching.** Unusual wording can be missed or misread. *(observed)* "Strategy buys 10,000 BTC"
  and "Circle files for IPO" score 3 significance (no pattern, institution not in the entity table); "Mt Gox moves 10,000 BTC"
  likewise.
* **Scope is inferred from names in the entity table** (`lexicon.py`). An unlisted exchange, institution or chain is treated as
  minor. *(observed)* "Nimbus Exchange files for bankruptcy" scores 12 significance, while "**Major** exchange Nimbus …" scores 22,
  because exchange size is invisible without a listed name or wording such as major/largest/top-N.
* **Amounts are USD only.** "10,000 BTC", euros and pounds are ignored, so a large token-denominated move gets no magnitude credit.
* **Negation and context are shallow.** Speculation words reduce the score, but headlines like "SEC denies it will approve…"
  are still read as a decision (*observed*: 22 significance after the −4 speculation penalty).
* **English only.** *(observed)* A German ETF-approval headline scored 7.
* **Substance vs. hype:** the scorer sees no article text, so a calm headline over a major story (or the reverse) is mis-weighted.

## 2. Independence and syndication cannot be proven

* Independent confirmation relies on URLs, declared syndication fields and attribution wording. Two outlets that
  independently write near-identical headlines look the same as a wire copy. Such cases are **counted but flagged** as
  possible undetected syndication, with a conservative count, a confidence level and an uncertainty message. A rewritten copy
  with a different URL, no attribution and different wording is indistinguishable from an independent report.
* If the upstream pipeline already de-duplicates clones before scoring (its `_dedupe` was not supplied), syndicated copies may
  never reach this system, and confirmation will look weaker than reality.
* Ownership groups are only known if you fill the `group` column in the registry (it is empty by default; no ownership claims
  were invented).

## 3. Clustering is deliberately conservative

* It prefers **not merging** to merging, because false merges inflate confirmation. The cost is that two rewrites of one
  event with very different wording can stay as separate stories, each with fewer publishers.
* It needs distinctive shared words; headlines that share only an asset or company name are never merged.
* Event-type and action conflict checks use keyword groups; unusual wording can bypass them.

## 4. Novelty needs history

* Without a supplied `history`, novelty cannot exceed 8 and every story carries an uncertainty note. The current pipeline does not
  store earlier articles, so you must supply them (any earlier articles in the same dict shape).
* A history match uses the same headline-similarity test, so a genuinely new event described with the same words as an old one
  can be scored as a repeat.

## 5. Time

* Recency uses the **earliest** valid timestamp; a re-reported old story stays old. A timestamp that is wrong but plausible
  (e.g. a feed publishing local time labelled as UTC) cannot be detected.
* Naive (timezone-less) timestamps are rejected rather than guessed. If your pipeline emits them, convert to UTC first.

## 6. Credibility registry is a starting point

* `source_registry.csv` rows are marked `starter_review_required`. Tier assignments are judgements, **not** derived from RSS
  weights or ranking pages. Publishers not listed (e.g. Yahoo Finance) score as "unknown" (4 points) until you classify them.
* The exchange announcement paths (e.g. `binance.com/en/support/announcement`) should be checked against the real URLs you use.

## 7. Score vs. classification

* Fresh, well-sourced but **routine** stories still collect points from recency, novelty and credibility (a typical routine
  price-prediction story scored about 35/100 in the example). **Use the classification, not the raw score alone**, to decide
  importance. The old ">80 means breaking" rule should not be reused with `attention_score`.
* Popularity needs a strict headline match to the story; a ranking site that words the headline very differently will not be matched.

## 8. Not validated against real market outcomes

The rules were checked against fictional and generic headlines and 108 automated tests. They have **not** been calibrated
against real historical news or actual market moves.
