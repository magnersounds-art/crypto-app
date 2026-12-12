"""
binance_gate.py — Polite rate-limit gate for Binance public market data.

- Serialises requests with a minimum gap
- Honours Retry-After on HTTP 429
- Exponential backoff on repeated 429s
- Typed errors for callers
- No API key required (public endpoints only)
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict, Optional

import requests

logger = logging.getLogger(__name__)

HEADERS = {"User-Agent": "crypto-app-home/1.0"}
TIMEOUT = 20

# Public hosts. api.binance.com is tried FIRST: data-api.binance.vision was shown to time out
# repeatedly while api.binance.com responds quickly. The vision host stays as the secondary fallback.
HOSTS = [
    "https://api.binance.com",
    "https://data-api.binance.vision",
]

MIN_GAP = 0.35          # seconds between any two requests (well under weight limits)
BACKOFF_BASE = 30       # first 429 cool-down (seconds)
BACKOFF_MAX = 300       # cap
_now = time.time
_sleep = time.sleep

_lock = threading.Lock()
_state: Dict[str, Any] = {
    "last_request": 0.0,
    "blocked_until": 0.0,
    "consecutive_429": 0,
    "host_idx": 0,
}


class BinanceError(Exception):
    http: Optional[int] = None


class RateLimited(BinanceError):
    def __init__(self, retry_at: float, wait: float, http: int = 429):
        super().__init__(f"Binance rate-limited (HTTP 429), retry in {int(wait)}s")
        self.retry_at, self.wait, self.http = retry_at, wait, http


class HttpFailure(BinanceError):
    def __init__(self, http: Optional[int], detail: str = ""):
        super().__init__(
            f"HTTP {http}{': ' + detail if detail else ''}" if http else (detail or "request failed")
        )
        self.http = http


class NetworkFailure(BinanceError):
    pass


def reset_for_tests() -> None:
    with _lock:
        _state.update({
            "last_request": 0.0,
            "blocked_until": 0.0,
            "consecutive_429": 0,
            "host_idx": 0,
        })


def blocked_until() -> float:
    return float(_state["blocked_until"])


def _retry_after(resp) -> Optional[float]:
    try:
        v = resp.headers.get("Retry-After")
        return float(v) if v is not None else None
    except (TypeError, ValueError, AttributeError):
        return None


def request(
    path: str,
    params: Optional[dict] = None,
    *,
    max_wait: float = 90.0,
) -> Any:
    """
    GET public Binance endpoint. Returns parsed JSON.
    Raises RateLimited / HttpFailure / NetworkFailure.
    """
    params = params or {}
    deadline = _now() + max_wait

    with _lock:
        # Honour existing cool-down
        blocked = _state["blocked_until"]
        if blocked > _now():
            wait = blocked - _now()
            if wait > max_wait:
                raise RateLimited(blocked, wait)
            # release lock while sleeping
        else:
            wait = 0.0

    if wait > 0:
        _sleep(min(wait, max(0.0, deadline - _now())))

    last_err: Optional[Exception] = None
    hosts = list(HOSTS)
    # rotate starting host
    start = int(_state["host_idx"]) % len(hosts)
    ordered = hosts[start:] + hosts[:start]

    for host in ordered:
        if _now() > deadline:
            break
        url = host.rstrip("/") + path

        with _lock:
            gap = MIN_GAP - (_now() - _state["last_request"])
            if gap > 0:
                _sleep(gap)
            _state["last_request"] = _now()

        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
        except requests.RequestException as e:
            last_err = NetworkFailure(str(e))
            logger.warning("Binance network error %s: %s", url, e)
            continue

        if r.status_code == 429:
            ra = _retry_after(r)
            with _lock:
                _state["consecutive_429"] += 1
                n = _state["consecutive_429"]
                cool = ra if ra is not None else min(BACKOFF_MAX, BACKOFF_BASE * (2 ** (n - 1)))
                _state["blocked_until"] = _now() + cool
                _state["host_idx"] = (_state["host_idx"] + 1) % len(HOSTS)
            logger.warning("Binance 429 on %s — cool-down %.0fs (Retry-After=%s)", path, cool, ra)
            raise RateLimited(_state["blocked_until"], cool)

        if r.status_code != 200:
            last_err = HttpFailure(r.status_code, r.text[:200])
            logger.warning("Binance HTTP %s on %s: %s", r.status_code, path, r.text[:120])
            # try next host for 4xx/5xx except 429 (already handled)
            with _lock:
                _state["host_idx"] = (_state["host_idx"] + 1) % len(HOSTS)
            continue

        # success — remember which host worked so later calls start there instead of
        # re-trying a host that just failed (a dead host costs a full TIMEOUT per call)
        with _lock:
            _state["consecutive_429"] = 0
            _state["host_idx"] = HOSTS.index(host)
        try:
            return r.json()
        except ValueError as e:
            raise HttpFailure(r.status_code, f"invalid JSON: {e}") from e

    if isinstance(last_err, BinanceError):
        raise last_err
    raise NetworkFailure(str(last_err) if last_err else "all hosts failed")
