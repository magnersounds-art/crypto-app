"""Helpers called from 1_News_Feed.py. No network access happens here."""
from __future__ import annotations

import hashlib
import logging
import threading

from .store import ArticleStore
from .urlnorm import normalize_url
from .worker import start_background_worker

logger = logging.getLogger(__name__)
_lock = threading.Lock()
_store = None
_last_sig = None
STATE_KEY = "_article_intel_sig"


def _get_store():
    global _store
    if _store is None:
        _store = ArticleStore()
    return _store


def queue_articles_once(articles, state=None, store=None) -> int:
    """Queue feed articles (cheap INSERT OR IGNORE). Skips entirely if the article set is unchanged
    since the last call, so Streamlit reruns cost nothing. Returns number of newly queued rows."""
    global _last_sig
    items = []
    for a in articles or []:
        if a.get("type", "article") != "article" or not normalize_url(a.get("link")):
            continue
        items.append({"url": a["link"], "title": a.get("title"), "publisher": a.get("source"),
                      "published_at": a.get("pub_dt"), "category": a.get("category"),
                      "summary": a.get("summary")})
    sig = hashlib.sha1("\n".join(sorted(normalize_url(i["url"]) for i in items)).encode()).hexdigest()
    with _lock:
        if (state is not None and state.get(STATE_KEY) == sig) or (state is None and _last_sig == sig):
            return 0
        n = (store or _get_store()).enqueue(items)
        _last_sig = sig
        if state is not None:
            state[STATE_KEY] = sig
        return n


def ensure_worker() -> bool:
    """Start the single background worker if not already running. Returns True if one is alive."""
    return start_background_worker() is not None
