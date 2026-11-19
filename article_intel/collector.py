"""Collection run: claim <=10 due articles, fetch politely, extract, store."""
from __future__ import annotations

import logging
import os
import threading
import uuid
from typing import Optional

from .entities import extract_entities
from .extractor import MAX_TEXT_CHARS, extract_article, extract_from_summary, truncate_text
from .fetcher import Fetcher
from .signals import MAX_LINKS_STORED, classify_link, detect_signals
from .store import MAX_ATTEMPTS, ArticleStore
from .urlnorm import domain_of

logger = logging.getLogger(__name__)
MAX_PER_RUN = 10


def _payload(title, text, quality, method, published_at, links, markers, truncated):
    text, trunc2 = truncate_text(text or "", MAX_TEXT_CHARS)
    return {"text": text, "quality": quality, "method": method, "title": title, "published_at": published_at,
            "truncated": truncated or trunc2, "links": links,
            "mentions": extract_entities(title or "", text),
            "signals": detect_signals(title or "", text, markers)}


def _build_success(row: dict, res) -> dict:
    ex = extract_article(res.html, base_url=res.final_url or row["url"], rss_summary=row.get("rss_summary") or "")
    pub = domain_of(row["url"])
    links = [c for c in (classify_link(l["href"], l["anchor"], l["rel"], pub) for l in ex.links) if c]
    return _payload(ex.title, ex.text, ex.quality, ex.method, ex.published_at, links[:MAX_LINKS_STORED],
                    ex.markers, ex.truncated)


def _build_fallback(row: dict) -> dict:
    ex = extract_from_summary(row.get("rss_summary") or "")
    quality = "rss_summary_only" if ex.text else "title_only"
    return _payload(None, ex.text or "", quality, ex.method or "title", None, [], [], False) | {
        "mentions": extract_entities(row.get("title") or "", ex.text or ""),
        "signals": detect_signals(row.get("title") or "", ex.text or "", [])}


def process_article(store: ArticleStore, fetcher: Fetcher, row: dict, now=None) -> str:
    res = fetcher.fetch(row["url"])
    if res.ok:
        payload = _build_success(row, res)
        if row.get("title"):
            payload["title"] = None            # keep the feed title; store only fills blanks
        store.mark_collected(row["id"], payload, http_status=res.http_status, now=now)
        return "collected"
    terminal = (not res.retryable) or row["attempts"] >= MAX_ATTEMPTS
    status = store.mark_failed(
        row["id"], f"{res.outcome}: {res.error}", res.retryable, http_status=res.http_status,
        retry_after=res.retry_after,
        terminal_status="skipped" if res.outcome == "robots_disallowed" else "failed",
        fallback=_build_fallback(row) if terminal else None, now=now)
    return status


def run_once(store: ArticleStore, fetcher: Optional[Fetcher] = None, limit: int = MAX_PER_RUN, now=None,
             owner: Optional[str] = None, lock_ttl: int = 900) -> dict:
    """Process at most min(limit, 10) articles. Returns a summary dict. Never raises per-article."""
    limit = max(0, min(int(limit), MAX_PER_RUN))
    owner = owner or f"{os.getpid()}-{threading.get_ident()}-{uuid.uuid4().hex[:8]}"
    summary = {"claimed": 0, "collected": 0, "retry": 0, "failed": 0, "skipped": 0, "locked": False}
    if not store.acquire_run_lock(owner, lock_ttl, now):
        summary["locked"] = True
        return summary
    try:
        fetcher = fetcher or Fetcher()
        for row in store.claim_batch(limit, now):
            summary["claimed"] += 1
            try:
                status = process_article(store, fetcher, row, now)
            except Exception as e:                       # e.g. DB/extraction bug: count as failed attempt
                logger.exception("Article %s failed unexpectedly", row.get("id"))
                status = store.mark_failed(row["id"], f"internal error: {e}", True, now=now)
            summary[status if status in summary else "failed"] += 1
    finally:
        store.release_run_lock(owner)
    return summary
