"""
article_intel — Article Collection for the Crypto App.

Turns articles already shown in the News Feed into a persistent database of
crypto intelligence (coins, projects, people, promotional signals, links).

Storage is a SEPARATE SQLite file (article_intel.db). The existing
shill_tracker.db and every other database are never opened or modified.

Modules
-------
urlnorm    URL normalisation / canonical key
fetcher    polite HTTP fetcher (robots.txt, pacing, timeouts, size cap)
extractor  article text + link extraction from HTML (no extra dependencies)
entities   coin / ticker / org / person extraction with ambiguity guards
signals    link classification + promotional-signal detection
store      SQLite persistence, queue, retries, leases
collector  run_once(): claim <=10 articles, fetch, extract, store
worker     single background worker thread (safe against Streamlit reruns)
integration  tiny helpers called by 1_News_Feed.py
collect    command-line runner:  python -m article_intel.collect

Example future queries (plain SQL, no scoring built yet)
--------------------------------------------------------
-- coins appearing across multiple articles in the last 48h
SELECT e.key, COUNT(DISTINCT m.article_id) AS n
FROM mentions m JOIN entities e ON e.id = m.entity_id
JOIN articles a ON a.id = m.article_id
WHERE a.first_seen_at >= datetime('now','-48 hours') GROUP BY e.key ORDER BY n DESC;

-- identical text syndicated across publishers
SELECT text_hash, COUNT(DISTINCT publisher) FROM articles
WHERE text_hash IS NOT NULL GROUP BY text_hash HAVING COUNT(DISTINCT publisher) > 1;

Repeated mentions are NOT evidence of manipulation. Signals carry a `basis`
(observed_markup / stated_text / inferred) so facts and inferences stay apart.
"""

__all__ = [
    "urlnorm", "fetcher", "extractor", "entities", "signals",
    "store", "collector", "worker", "integration",
]
