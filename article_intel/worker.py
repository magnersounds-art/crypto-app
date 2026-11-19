"""
Single background worker. Safe against Streamlit reruns / module reloads:
  1. a live thread named THREAD_NAME is reused (detected via threading.enumerate())
  2. collection runs take a DB-level run lock, so even two processes never fetch concurrently
  3. articles are leased in the DB, so none is fetched twice
Disable with env ARTICLE_INTEL_WORKER=0.
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Callable, Optional

from .collector import run_once
from .fetcher import Fetcher
from .store import ArticleStore

logger = logging.getLogger(__name__)
THREAD_NAME = "article-intel-worker"
DEFAULT_INTERVAL = 600
DEFAULT_INITIAL_DELAY = 30
_START_LOCK = threading.Lock()


class _WorkerThread(threading.Thread):
    def __init__(self, run_func: Callable[[], object], interval: float, initial_delay: float):
        super().__init__(name=THREAD_NAME, daemon=True)
        self.stop_event = threading.Event()
        self._run_func, self._interval, self._delay = run_func, interval, initial_delay

    def run(self):
        if self.stop_event.wait(self._delay):
            return
        while True:
            try:
                self._run_func()
            except Exception:
                logger.exception("article-intel worker run failed")
            if self.stop_event.wait(self._interval):
                return


def find_worker() -> Optional[threading.Thread]:
    for t in threading.enumerate():
        if t.name == THREAD_NAME and t.is_alive():
            return t
    return None


def start_background_worker(db_path=None, interval: float = DEFAULT_INTERVAL,
                            initial_delay: float = DEFAULT_INITIAL_DELAY,
                            run_func: Optional[Callable[[], object]] = None):
    if os.environ.get("ARTICLE_INTEL_WORKER", "1").strip().lower() in ("0", "false", "off", "no"):
        return None
    with _START_LOCK:
        existing = find_worker()
        if existing:
            return existing
        if run_func is None:
            store, fetcher = ArticleStore(db_path), Fetcher()
            run_func = lambda: run_once(store, fetcher)          # noqa: E731
        t = _WorkerThread(run_func, interval, initial_delay)
        t.start()
        return t


def stop_background_worker(timeout: float = 5.0) -> None:
    t = find_worker()
    if isinstance(t, _WorkerThread):
        t.stop_event.set()
        t.join(timeout)
