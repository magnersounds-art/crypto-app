# Standalone Crypto News Scoring System

A deterministic, explainable 0-100 importance score for crypto news, with story clustering, syndication-aware
confirmation, a separate popularity indicator, and BREAKING / HIGH_IMPORTANCE / TRENDING classification.

* **Standalone:** Python standard library only. No Streamlit, no network, no database, no dependency on the existing Crypto App.
* **Not integrated:** nothing here imports, modifies or replaces the app's files (`0_home.py`, `1_News_Feed.py`,
  `home_news_scoring.py`, `scoring_engine.py` …). The ZIP you supplied was used as reference only.
* **Deterministic:** the clock is a required `now` argument; identical input gives identical output regardless of input order.
* **Explained:** every component returns evidence strings; every story returns a one-line explanation and the pass/fail
  result of each classification gate.

## Quick start

```bash
cd standalone_news_scoring
python run_tests.py                 # runs the tests + mutation check, writes docs/TEST_REPORT.md
python examples/run_example.py      # scores fictional data, writes examples/example_output.json
```

```python
from datetime import datetime, timezone
from news_scoring import score_stories

now = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)      # always pass the clock
stories = score_stories(
    articles,                         # list of dicts: title, link, source, pub_dt (+ optional fields)
    external_signals,                 # optional: {site: {"headlines": [...], "score": 25.0, "signal_type": "..."}}
    now=now,
    history=earlier_articles,         # optional but recommended (see Limitations)
    include_out_of_window=False,      # default: drop stories older than 24h
)
for s in stories:
    print(s.score, s.classification, s.headline, s.explanation)
    d = s.to_dict()                   # JSON-serialisable
```

Use `run_scoring(...)` instead to also get counts of excluded/skipped inputs and warnings.

## Input contract

Articles are dicts shaped like the existing pipeline's:

| Field | Required | Notes |
|---|---|---|
| `title` | yes | Items without a non-empty string title are skipped and reported. |
| `link` | no | Used for URL normalisation, publisher identification and syndication evidence. |
| `source` | no | Feed display name; used when the link domain is unknown. |
| `pub_dt` | no | tz-aware `datetime` or ISO-8601 string with offset. Missing/invalid/naive/future → recency 0, flagged. |
| `summary` | no | Only dollar amounts are read from it, and only if the title has none. |
| `canonical_url`, `syndicated_from` | no | Optional syndication evidence. The current pipeline does not produce them. |
| `entities`, `topic` | no | Passed through as `supplied_entities`/`supplied_topic`; **not** used for scoring (own detection is used). |
| `weight` | no | **Ignored.** RSS feed weights are not used for credibility. |

`external_signals` has the existing shape `{source_name: {"headlines": [...], "score": float, "signal_type": str}}`.
`history` is a list of earlier articles in the same dict shape.

## Output (per story, `ScoredStory` / `.to_dict()`)

`score`, `attention_score` (alias of `score` — the new **importance** score), the six component points
(`significance`, `market_impact`, `source_credibility`, `independent_confirmation`, `novelty`, `recency`),
`components` (points, max, **evidence**, details for each), `classification` and `classification_detail` (every gate),
`explanation`, `popularity` (separate 0-100 indicator with matched publishers), `independent_publishers`,
`independent_publisher_names`, `independent_publishers_conservative`, `confirmation_confidence`,
`original_publisher`, `original_link`, `original_published_at`, `primary_source`, `article_count`,
`duplicate_article_count`, `syndicated_count`, `same_publisher_duplicates`, `entities`, `topic`, `event_class`, `routine`,
`in_window`, `window_status`, `age_minutes`, `articles` (each member's publisher, tier, role and reasons),
`cluster_evidence`, `uncertainty`, `limitations`.

## Architecture

| Module | Responsibility |
|---|---|
| `config.py` | All point values, gates, thresholds, and `Settings` |
| `lexicon.py` | Editable entity table and keyword/regex lists (data only) |
| `text.py`, `urls.py`, `dates.py` | Tokens/stemming/USD amounts, URL normalisation, safe date parsing |
| `events.py` | Headline analysis: entities, amounts, cues, event class, routine detection |
| `articles.py` | Raw dict → `Article` with publisher, analysis, features |
| `clustering.py` | Same-story test and clustering (compares against every member; contradiction veto) |
| `sources.py` + `data/source_registry.csv` | Editable publisher credibility registry and publisher resolution |
| `significance.py`, `market_impact.py` | Components A and B |
| `credibility.py`, `confirmation.py` | Components C and D (publisher independence, syndication, uncertainty) |
| `novelty.py`, `recency.py` | Components E and F |
| `popularity.py` | Separate attention indicator (never feeds the score) |
| `classification.py` | BREAKING / HIGH_IMPORTANCE / TRENDING / ROUTINE / GENERAL (never sees the total score) |
| `scorer.py` | Orchestration, explanation, output assembly |

## Editing the rules

* **Publisher credibility:** edit `news_scoring/data/source_registry.csv` (columns: `publisher_id, display_name, tier P/1/2/3,
  domains` (`;`-separated, optional `/path` prefix), `aliases`, `group` (ownership), `review_status`, `notes`), or pass
  `SourceRegistry.from_csv(path)` / `SourceRegistry.from_rows(rows)` via `registry=`. All starter rows are marked
  `starter_review_required`.
* **Entities and keywords:** `lexicon.py`. **Point values and gates:** `config.py`.
* **Runtime options:** `Settings(...)` — window length, trending threshold, clustering thresholds,
  `conservative_confirmation`.

## Brief → tests

| Brief requirement | Test(s) |
|---|---|
| 1-5 ETF, regulatory, exchange insolvency, exploit, protocol upgrade | `test_brief_scenarios` `test_01`-`test_05` |
| 6-7 price prediction, market recap | `test_06`, `test_07` |
| 8 syndicated copies | `test_08` |
| 9 same publisher in RSS + rankings | `test_09`, `test_sources_and_popularity` |
| 10 independent publishers | `test_10` |
| 11 primary source | `test_11`, `test_sources_and_popularity` |
| 12-13 follow-up / recycled | `test_12`, `test_13`, `TestNovelty` |
| 14 24-hour window | `test_14`, `TestRecencyTable` |
| 15-16 missing / invalid dates | `test_15`, `test_16`, `TestDateParsing` |
| 17 unrelated stories, same coin | `test_17`, `test_clustering.TestFalsePositives` |
| 18 popular but unimportant | `test_18`, `TestPopularity` |
| 19 important, limited coverage | `test_19` |
| 20 every BREAKING gate failing independently | `test_classification` (unit and end-to-end) |
| Score 0-100, caps, evidence | `TestBoundsAndEvidence` |
| No Streamlit / network / app imports | `test_standalone_guarantees` |

## Documents

* `docs/SCORING_RULES.md` — exactly how every component awards points
* `docs/LIMITATIONS.md` — known limitations of headline-only data
* `docs/TEST_REPORT.md` — actual results of the test run (regenerate with `python run_tests.py`)
* `examples/example_input.json`, `examples/example_output.json` — fictional example
