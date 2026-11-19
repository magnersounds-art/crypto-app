"""
Polite HTTP fetcher.

- honours robots.txt (checked on every redirect hop; Crawl-delay respected)
- identifies itself honestly (no browser spoofing, no paywall circumvention)
- at most one request per host every `min_delay` seconds
- connect/read timeouts, streamed body with a hard size cap, HTML only
- never raises: every outcome is returned as a FetchResult
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Tuple
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests

from .urlnorm import normalize_url

logger = logging.getLogger(__name__)

ROBOTS_TOKEN = "CryptoAppArticleCollector"
USER_AGENT = f"{ROBOTS_TOKEN}/1.0 (personal research tool; honours robots.txt)"
MAX_BYTES = 2 * 1024 * 1024
ROBOTS_MAX_BYTES = 512 * 1024
DEFAULT_MIN_DELAY = 3.0
DEFAULT_TIMEOUT = (5, 15)          # (connect, read) seconds
ROBOTS_OK_TTL = 6 * 3600
ROBOTS_UNAVAILABLE_TTL = 600
HTML_TYPES = ("text/html", "application/xhtml+xml")
REDIRECT_CODES = (301, 302, 303, 307, 308)
BLOCKED_CODES = (401, 402, 403, 451)
MAX_RETRY_AFTER = 24 * 3600


@dataclass
class FetchResult:
    ok: bool
    outcome: str                    # ok | robots_disallowed | robots_unavailable | blocked | not_found |
                                    # rate_limited | server_error | timeout | network_error | bad_content |
                                    # too_many_redirects | invalid_url | client_error
    retryable: bool
    http_status: Optional[int] = None
    html: str = ""
    final_url: str = ""
    error: str = ""
    retry_after: Optional[float] = None
    truncated: bool = False


def _decode(body: bytes, content_type: str = "") -> str:
    m = re.search(r"charset=([\w\-]+)", content_type or "", re.I)
    if not m:
        m = re.search(rb"<meta[^>]+charset=[\"']?([\w\-]+)", body[:4096], re.I)
        enc = m.group(1).decode("ascii", "ignore") if m else ""
    else:
        enc = m.group(1)
    for candidate in (enc, "utf-8"):
        if not candidate:
            continue
        try:
            return body.decode(candidate)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("cp1252", errors="replace")


def _parse_retry_after(value) -> Optional[float]:
    try:
        return max(0.0, min(float(value), MAX_RETRY_AFTER))
    except (TypeError, ValueError):
        return None


class Fetcher:
    def __init__(
        self,
        session=None,
        *,
        user_agent: str = USER_AGENT,
        min_delay: float = DEFAULT_MIN_DELAY,
        timeout=DEFAULT_TIMEOUT,
        max_bytes: int = MAX_BYTES,
        max_redirects: int = 4,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.session = session or requests.Session()
        self.user_agent = user_agent
        self.min_delay = float(min_delay)
        self.timeout = timeout
        self.max_bytes = int(max_bytes)
        self.max_redirects = int(max_redirects)
        self._clock = clock
        self._sleep = sleep
        self._last_request: Dict[str, float] = {}
        self._host_delay: Dict[str, float] = {}
        # origin -> (expires_at, parser | None, state)  state: ok | allow_all | unavailable
        self._robots: Dict[str, Tuple[float, Optional[RobotFileParser], str]] = {}

    # ── pacing ────────────────────────────────────────────────────────────
    def _pace(self, host: str) -> None:
        delay = max(self.min_delay, self._host_delay.get(host, 0.0))
        last = self._last_request.get(host)
        if last is not None:
            wait = delay - (self._clock() - last)
            if wait > 0:
                self._sleep(wait)
        self._last_request[host] = self._clock()

    # ── body reading ──────────────────────────────────────────────────────
    def _read_body(self, resp, limit: int) -> Tuple[bytes, bool]:
        chunks, total, truncated = [], 0, False
        for chunk in resp.iter_content(chunk_size=65536):
            if not chunk:
                continue
            chunks.append(chunk)
            total += len(chunk)
            if total >= limit:
                truncated = True
                break
        return b"".join(chunks)[:limit], truncated

    # ── robots.txt ────────────────────────────────────────────────────────
    def _robots_for(self, origin: str, host: str):
        now = self._clock()
        cached = self._robots.get(origin)
        if cached and cached[0] > now:
            return cached[1], cached[2]
        parser, state, ttl = None, "unavailable", ROBOTS_UNAVAILABLE_TTL
        self._pace(host)
        try:
            resp = self.session.get(
                origin + "/robots.txt",
                headers={"User-Agent": self.user_agent, "Accept": "text/plain,*/*;q=0.5"},
                timeout=self.timeout, stream=True, allow_redirects=True,
            )
            try:
                status = resp.status_code
                if 200 <= status < 300:
                    body, _ = self._read_body(resp, ROBOTS_MAX_BYTES)
                    parser = RobotFileParser()
                    parser.parse(_decode(body, resp.headers.get("Content-Type", "")).splitlines())
                    state, ttl = "ok", ROBOTS_OK_TTL
                    cd = parser.crawl_delay(ROBOTS_TOKEN)
                    if cd:
                        self._host_delay[host] = max(self._host_delay.get(host, 0.0), float(cd))
                elif status == 429 or status >= 500:
                    state = "unavailable"
                else:                       # other 4xx → no robots.txt → allowed (RFC 9309)
                    state, ttl = "allow_all", ROBOTS_OK_TTL
            finally:
                resp.close()
        except Exception as e:              # network failure: do not guess "allowed"
            logger.info("robots.txt unavailable for %s: %s", origin, e)
        self._robots[origin] = (now + ttl, parser, state)
        return parser, state

    def _allowed(self, url: str) -> Optional[bool]:
        """True/False per robots.txt; None if robots.txt could not be determined."""
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        parser, state = self._robots_for(origin, parts.hostname or "")
        if state == "allow_all":
            return True
        if state == "ok" and parser is not None:
            return parser.can_fetch(ROBOTS_TOKEN, url)
        return None

    # ── main entry ────────────────────────────────────────────────────────
    def fetch(self, url: str) -> FetchResult:
        try:
            return self._fetch(url)
        except Exception as e:              # defensive: the collector must never crash on one URL
            logger.exception("Unexpected fetch error for %s", url)
            return FetchResult(False, "network_error", True, error=f"unexpected: {e}")

    def _fetch(self, url: str) -> FetchResult:
        current = url
        for _hop in range(self.max_redirects + 1):
            if not normalize_url(current):
                return FetchResult(False, "invalid_url", False, error=f"invalid url: {current!r}")
            allowed = self._allowed(current)
            if allowed is None:
                return FetchResult(False, "robots_unavailable", True,
                                   error="robots.txt could not be retrieved; not fetching")
            if allowed is False:
                return FetchResult(False, "robots_disallowed", False,
                                   error="disallowed by robots.txt")
            self._pace(urlsplit(current).hostname or "")
            try:
                resp = self.session.get(
                    current,
                    headers={"User-Agent": self.user_agent,
                             "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1"},
                    timeout=self.timeout, stream=True, allow_redirects=False,
                )
            except requests.exceptions.Timeout as e:
                return FetchResult(False, "timeout", True, error=f"timeout: {e}")
            except Exception as e:
                return FetchResult(False, "network_error", True, error=f"network error: {e}")
            try:
                status = resp.status_code
                if status in REDIRECT_CODES:
                    loc = resp.headers.get("Location")
                    if not loc:
                        return FetchResult(False, "client_error", False, http_status=status,
                                           error="redirect without Location")
                    current = urljoin(current, loc)
                    continue
                return self._classify(resp, current)
            finally:
                resp.close()
        return FetchResult(False, "too_many_redirects", False, error="too many redirects")

    def _classify(self, resp, url: str) -> FetchResult:
        status = resp.status_code
        if 200 <= status < 300:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if ctype and not any(t in ctype for t in HTML_TYPES):
                return FetchResult(False, "bad_content", False, http_status=status,
                                   error=f"not HTML: {ctype}")
            try:
                body, truncated = self._read_body(resp, self.max_bytes)
            except requests.exceptions.Timeout as e:
                return FetchResult(False, "timeout", True, http_status=status, error=f"read timeout: {e}")
            except Exception as e:
                return FetchResult(False, "network_error", True, http_status=status,
                                   error=f"read error: {e}")
            if not body.strip():
                return FetchResult(False, "bad_content", True, http_status=status, error="empty body")
            return FetchResult(True, "ok", False, http_status=status,
                               html=_decode(body, ctype), final_url=url, truncated=truncated)
        if status in BLOCKED_CODES:
            return FetchResult(False, "blocked", False, http_status=status,
                               error=f"access refused (HTTP {status})")
        if status in (404, 410):
            return FetchResult(False, "not_found", False, http_status=status, error=f"HTTP {status}")
        if status == 429:
            return FetchResult(False, "rate_limited", True, http_status=status, error="HTTP 429",
                               retry_after=_parse_retry_after(resp.headers.get("Retry-After")))
        if status == 408 or status >= 500:
            return FetchResult(False, "server_error", True, http_status=status, error=f"HTTP {status}")
        return FetchResult(False, "client_error", False, http_status=status, error=f"HTTP {status}")
