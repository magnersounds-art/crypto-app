"""
SQLite persistence for collected articles (SEPARATE file: article_intel.db).

Never touches shill_tracker.db or any other database. Only CREATE ... IF NOT EXISTS is used.
Status lifecycle:  pending -> in_progress -> collected | retry -> ... | failed | skipped
`attempts` is incremented when an attempt STARTS (claim), so a crashing worker cannot loop forever.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, List, Optional

from .urlnorm import normalize_url

DEFAULT_DB_PATH = Path(os.environ.get("ARTICLE_INTEL_DB") or Path(__file__).resolve().parent.parent / "article_intel.db")
MAX_ATTEMPTS = 3
LEASE_SECONDS = 600
BACKOFF_BASE_SECONDS = 15 * 60
MAX_BACKOFF_SECONDS = 24 * 3600
SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
  id INTEGER PRIMARY KEY,
  canonical_url TEXT NOT NULL UNIQUE,
  url TEXT NOT NULL,
  title TEXT, publisher TEXT, published_at TEXT, feed_category TEXT, rss_summary TEXT,
  first_seen_at TEXT NOT NULL,
  collected_at TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  content_quality TEXT,
  extraction_method TEXT,
  text TEXT, text_chars INTEGER, text_truncated INTEGER DEFAULT 0, text_hash TEXT, duplicate_of INTEGER,
  http_status INTEGER, attempts INTEGER NOT NULL DEFAULT 0,
  last_attempt_at TEXT, next_attempt_at TEXT, lease_until TEXT, last_error TEXT
);
CREATE INDEX IF NOT EXISTS idx_articles_queue ON articles(status, next_attempt_at);
CREATE INDEX IF NOT EXISTS idx_articles_hash ON articles(text_hash);
CREATE INDEX IF NOT EXISTS idx_articles_pub ON articles(published_at);
CREATE TABLE IF NOT EXISTS entities (
  id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL, key TEXT NOT NULL, name TEXT, symbol TEXT,
  UNIQUE(entity_type, key)
);
CREATE TABLE IF NOT EXISTS mentions (
  id INTEGER PRIMARY KEY,
  article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
  entity_id INTEGER NOT NULL REFERENCES entities(id),
  surface TEXT, match_basis TEXT, confidence TEXT, count INTEGER, snippet TEXT,
  UNIQUE(article_id, entity_id)
);
CREATE INDEX IF NOT EXISTS idx_mentions_entity ON mentions(entity_id);
CREATE TABLE IF NOT EXISTS links (
  id INTEGER PRIMARY KEY,
  article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
  url TEXT NOT NULL, domain TEXT, link_type TEXT, anchor TEXT, basis TEXT, evidence TEXT,
  UNIQUE(article_id, url)
);
CREATE INDEX IF NOT EXISTS idx_links_domain ON links(domain);
CREATE TABLE IF NOT EXISTS signals (
  id INTEGER PRIMARY KEY,
  article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
  signal_type TEXT NOT NULL, basis TEXT NOT NULL, pattern TEXT, snippet TEXT, confidence TEXT
);
CREATE INDEX IF NOT EXISTS idx_signals_article ON signals(article_id);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt) -> Optional[str]:
    if dt is None:
        return None
    if isinstance(dt, str):
        return dt
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def text_fingerprint(text: str) -> str:
    return hashlib.sha256(re.sub(r"\W+", " ", (text or "").lower()).strip().encode("utf-8")).hexdigest()


def backoff_seconds(attempts: int, retry_after: Optional[float] = None) -> float:
    base = min(BACKOFF_BASE_SECONDS * (4 ** max(0, attempts - 1)), MAX_BACKOFF_SECONDS)
    return min(max(base, retry_after or 0), MAX_BACKOFF_SECONDS)


class ArticleStore:
    def __init__(self, path=None):
        self.path = Path(path or DEFAULT_DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init()

    def _connect(self):
        conn = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init(self):
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
                conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        finally:
            conn.close()

    @contextmanager
    def _tx(self):
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def _read(self, sql, params=()):
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    # ── queue ─────────────────────────────────────────────────────────────
    def enqueue(self, items: Iterable[dict], now=None) -> int:
        """Insert articles not yet known (by canonical URL). Returns number of NEW rows."""
        now_s = iso(now or utcnow())
        new = 0
        with self._tx() as c:
            for it in items:
                canon = normalize_url(it.get("url"))
                if not canon:
                    continue
                cur = c.execute(
                    "INSERT OR IGNORE INTO articles(canonical_url,url,title,publisher,published_at,feed_category,"
                    "rss_summary,first_seen_at,status,next_attempt_at) VALUES(?,?,?,?,?,?,?,?,'pending',?)",
                    (canon, it["url"].strip(), (it.get("title") or "")[:500], it.get("publisher"),
                     iso(it.get("published_at")), it.get("category"), (it.get("summary") or "")[:2000],
                     now_s, now_s))
                new += cur.rowcount
        return new

    def claim_batch(self, limit: int, now=None) -> List[dict]:
        """Atomically claim up to `limit` due articles (newest first) and count the attempt."""
        now_dt = now or utcnow()
        now_s = iso(now_dt)
        lease = iso(now_dt + timedelta(seconds=LEASE_SECONDS))
        with self._tx() as c:
            rows = c.execute(
                "SELECT * FROM articles WHERE (status IN ('pending','retry') AND next_attempt_at<=?) "
                "OR (status='in_progress' AND lease_until<?) "
                "ORDER BY COALESCE(published_at, first_seen_at) DESC, id DESC LIMIT ?",
                (now_s, now_s, max(0, limit))).fetchall()
            ids = [r["id"] for r in rows]
            for i in ids:
                c.execute("UPDATE articles SET status='in_progress', lease_until=?, last_attempt_at=?, "
                          "attempts=attempts+1 WHERE id=?", (lease, now_s, i))
            return [dict(r, attempts=r["attempts"] + 1) for r in rows]

    # ── results ───────────────────────────────────────────────────────────
    def _save_children(self, c, article_id: int, payload: dict) -> None:
        for t in ("mentions", "links", "signals"):
            c.execute(f"DELETE FROM {t} WHERE article_id=?", (article_id,))
        for m in payload.get("mentions", []):
            c.execute("INSERT OR IGNORE INTO entities(entity_type,key,name,symbol) VALUES(?,?,?,?)",
                      (m.entity_type, m.key, m.name, m.symbol))
            eid = c.execute("SELECT id FROM entities WHERE entity_type=? AND key=?",
                            (m.entity_type, m.key)).fetchone()[0]
            c.execute("INSERT OR REPLACE INTO mentions(article_id,entity_id,surface,match_basis,confidence,count,snippet)"
                      " VALUES(?,?,?,?,?,?,?)",
                      (article_id, eid, m.surface, m.match_basis, m.confidence, m.count, m.snippet))
        for l in payload.get("links", []):
            c.execute("INSERT OR IGNORE INTO links(article_id,url,domain,link_type,anchor,basis,evidence) "
                      "VALUES(?,?,?,?,?,?,?)",
                      (article_id, l["url"], l["domain"], l["link_type"], l["anchor"], l["basis"], l["evidence"]))
        for s in payload.get("signals", []):
            c.execute("INSERT INTO signals(article_id,signal_type,basis,pattern,snippet,confidence) VALUES(?,?,?,?,?,?)",
                      (article_id, s["signal_type"], s["basis"], s["pattern"], s["snippet"], s["confidence"]))

    def _save_content(self, c, article_id: int, payload: dict, status: str, error, http_status, now_s, next_at=None):
        text = payload.get("text") or ""
        digest = text_fingerprint(text) if len(text) >= 200 else None
        dup = None
        if digest:
            r = c.execute("SELECT MIN(id) FROM articles WHERE text_hash=? AND id<>?", (digest, article_id)).fetchone()
            dup = r[0]
        c.execute(
            "UPDATE articles SET status=?, collected_at=?, content_quality=?, extraction_method=?, text=?, text_chars=?,"
            " text_truncated=?, text_hash=?, duplicate_of=?, http_status=?, last_error=?, lease_until=NULL,"
            " next_attempt_at=?, title=COALESCE(NULLIF(title,''),?), published_at=COALESCE(published_at,?) WHERE id=?",
            (status, now_s, payload.get("quality"), payload.get("method"), text, len(text),
             1 if payload.get("truncated") else 0, digest, dup, http_status, error, next_at,
             payload.get("title"), payload.get("published_at"), article_id))
        self._save_children(c, article_id, payload)

    def mark_collected(self, article_id: int, payload: dict, http_status=None, now=None) -> None:
        with self._tx() as c:
            self._save_content(c, article_id, payload, "collected", None, http_status, iso(now or utcnow()))

    def mark_failed(self, article_id: int, error: str, retryable: bool, http_status=None, retry_after=None,
                    terminal_status: str = "failed", fallback: Optional[dict] = None, now=None) -> str:
        """Record a failed attempt. Returns the new status ('retry', 'failed' or 'skipped')."""
        now_dt = now or utcnow()
        now_s = iso(now_dt)
        with self._tx() as c:
            row = c.execute("SELECT attempts FROM articles WHERE id=?", (article_id,)).fetchone()
            attempts = row["attempts"] if row else MAX_ATTEMPTS
            if retryable and attempts < MAX_ATTEMPTS:
                nxt = iso(now_dt + timedelta(seconds=backoff_seconds(attempts, retry_after)))
                c.execute("UPDATE articles SET status='retry', last_error=?, http_status=?, lease_until=NULL,"
                          " next_attempt_at=? WHERE id=?", (error[:500], http_status, nxt, article_id))
                return "retry"
            if fallback:
                self._save_content(c, article_id, fallback, terminal_status, error[:500], http_status, now_s)
            else:
                c.execute("UPDATE articles SET status=?, last_error=?, http_status=?, lease_until=NULL,"
                          " next_attempt_at=NULL WHERE id=?", (terminal_status, error[:500], http_status, article_id))
            return terminal_status

    # ── run lock (prevents worker + CLI fetching at the same time) ────────
    def acquire_run_lock(self, owner: str, ttl_seconds: int = 900, now=None) -> bool:
        now_dt = now or utcnow()
        now_s, exp = iso(now_dt), iso(now_dt + timedelta(seconds=ttl_seconds))
        with self._tx() as c:
            r = c.execute("SELECT value, updated_at FROM meta WHERE key='run_lock'").fetchone()
            if r and r["value"] != owner and r["updated_at"] > now_s:
                return False
            c.execute("INSERT OR REPLACE INTO meta(key,value,updated_at) VALUES('run_lock',?,?)", (owner, exp))
            return True

    def release_run_lock(self, owner: str) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM meta WHERE key='run_lock' AND value=?", (owner,))

    # ── reads ─────────────────────────────────────────────────────────────
    def counts(self) -> dict:
        return {r["status"]: r["n"] for r in self._read("SELECT status, COUNT(*) n FROM articles GROUP BY status")}

    def get_by_url(self, url: str) -> Optional[dict]:
        rows = self._read("SELECT * FROM articles WHERE canonical_url=?", (normalize_url(url),))
        return rows[0] if rows else None

    def get_article(self, article_id: int) -> Optional[dict]:
        rows = self._read("SELECT * FROM articles WHERE id=?", (article_id,))
        return rows[0] if rows else None

    def mentions_for(self, article_id: int) -> List[dict]:
        return self._read("SELECT e.entity_type, e.key, e.name, e.symbol, m.surface, m.match_basis, m.confidence,"
                          " m.count, m.snippet FROM mentions m JOIN entities e ON e.id=m.entity_id"
                          " WHERE m.article_id=? ORDER BY e.entity_type, e.key", (article_id,))

    def links_for(self, article_id: int) -> List[dict]:
        return self._read("SELECT * FROM links WHERE article_id=? ORDER BY id", (article_id,))

    def signals_for(self, article_id: int) -> List[dict]:
        return self._read("SELECT * FROM signals WHERE article_id=? ORDER BY id", (article_id,))
