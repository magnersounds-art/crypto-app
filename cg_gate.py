"""
cg_gate.py — ONE shared, polite gate for CoinGecko HISTORY requests (free public API, no key).

Why: the market-cap history backfill and the altcoin-volume backfill both call CoinGecko. The free tier
rate-limits (HTTP 429), and two uncoordinated loops make that far more likely. This gate

  * serialises every history request (one at a time) with a minimum gap between requests,
  * remembers a rate-limit cool-down GLOBALLY: a 429 seen by either backfill pauses both,
    honouring the server's Retry-After header (else 60s, doubling to 10 min on repeats),
  * lets the market-cap backfill take priority: the low-priority (alt-volume) caller waits while it runs,
  * raises typed errors so callers can tell "rate-limited" from "API refused" from "network/HTTP failure".
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Optional

import requests

logger = logging.getLogger(__name__)

CG = "https://api.coingecko.com/api/v3"
HEADERS = {"User-Agent": "crypto-app-home/1.0"}
TIMEOUT = 20
MIN_GAP = 6.5               # seconds between any two history requests
MAX_INLINE_WAIT = 120       # wait out a cool-down only if it is at most this long; otherwise defer
BACKOFF_BASE, BACKOFF_MAX = 60, 600
PRIORITY_POLL = 2.0         # seconds between checks while yielding to priority work
PRIORITY_POLLS_MAX = 900    # ~30 min, then the low-priority caller defers instead of waiting forever
UNAVAILABLE_CODES = (401, 402, 403)

_now = time.time            # patchable in tests
_sleep = time.sleep         # patchable in tests
_lock = threading.Lock()
_state = {"last_request": 0.0, "blocked_until": 0.0, "consecutive_429": 0}
_priority = threading.Event()


class CGError(Exception):
    http: Optional[int] = None


class RateLimited(CGError):
    def __init__(self, retry_at: float, wait: float, http: Optional[int] = 429):
        super().__init__(f"rate-limited (HTTP 429), retry in {int(wait)}s")
        self.retry_at, self.wait, self.http = retry_at, wait, http


class Unavailable(CGError):
    def __init__(self, http: int, detail: str = ""):
        super().__init__(f"API refused (HTTP {http}){': ' + detail if detail else ''}")
        self.http = http


class HttpFailure(CGError):
    def __init__(self, http: Optional[int], detail: str = ""):
        super().__init__(f"HTTP {http}{': ' + detail if detail else ''}" if http else (detail or "request failed"))
        self.http = http


class NetworkFailure(CGError):
    pass


class Deferred(CGError):
    """A low-priority caller gave way to priority work for too long."""


def set_priority(on: bool) -> None:
    (_priority.set if on else _priority.clear)()


def priority_active() -> bool:
    return _priority.is_set()


def blocked_until() -> float:
    return _state["blocked_until"]


def reset_for_tests() -> None:
    _state.update({"last_request": 0.0, "blocked_until": 0.0, "consecutive_429": 0})
    _priority.clear()


def _retry_after(resp) -> Optional[float]:
    try:
        v = resp.headers.get("Retry-After")
        return float(v) if v is not None else None
    except (TypeError, ValueError, AttributeError):
        return None


def request(path: str, params: Optional[dict] = None, *, low_priority: bool = False):
    """GET {CG}{path} and return parsed JSON, or raise a CGError subclass."""
    if low_priority:
        for _ in range(PRIORITY_POLLS_MAX):
            if not _priority.is_set():
                break
            _sleep(PRIORITY_POLL)
        else:
            raise Deferred("yielded to market-cap history for too long")
    with _lock:
        now = _now()
        block_wait = _state["blocked_until"] - now
        if block_wait > MAX_INLINE_WAIT:
            raise RateLimited(_state["blocked_until"], block_wait)
        wait = max(block_wait, MIN_GAP - (now - _state["last_request"]), 0.0)
        if wait > 0:
            _sleep(wait)
        _state["last_request"] = _now()
        try:
            r = requests.get(CG + path, params=params, headers=HEADERS, timeout=TIMEOUT)
        except requests.RequestException as e:
            raise NetworkFailure(f"network error: {e}") from e
        if r.status_code == 429:
            ra = _retry_after(r)
            if ra is None:
                ra = min(BACKOFF_BASE * (2 ** _state["consecutive_429"]), BACKOFF_MAX)
            _state["consecutive_429"] += 1
            _state["blocked_until"] = _now() + ra
            raise RateLimited(_state["blocked_until"], ra)
        if r.status_code in UNAVAILABLE_CODES:
            raise Unavailable(r.status_code)
        if r.status_code != 200:
            raise HttpFailure(r.status_code)
        _state["consecutive_429"] = 0
        try:
            return r.json()
        except ValueError as e:
            raise HttpFailure(200, "invalid JSON") from e
