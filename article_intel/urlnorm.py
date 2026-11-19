"""URL normalisation: one stable canonical key per article."""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Query parameters that only track the click, never change the page.
TRACKING_PARAMS = frozenset({
    "fbclid", "gclid", "dclid", "msclkid", "yclid", "igshid", "mc_cid", "mc_eid",
    "_hsenc", "_hsmi", "ref", "referrer", "ref_src", "ref_url", "cmpid", "cmp",
    "ncid", "ocid", "s_cid", "spm", "taid", "ito", "sr_share", "guccounter",
    "guce_referrer", "guce_referrer_sig", "soc_src", "soc_trk", "wt.mc_id",
})


def _is_tracking(key: str) -> bool:
    k = key.lower()
    return k.startswith("utm_") or k in TRACKING_PARAMS


def normalize_url(url) -> Optional[str]:
    """Return a canonical form of `url`, or None if it is not a usable http(s) URL.

    - http/https are treated as the same page (canonical scheme is https)
    - host lower-cased, leading 'www.' and default ports removed
    - fragment, userinfo and tracking parameters removed
    - remaining query parameters sorted; duplicate/trailing slashes collapsed
    The canonical form is used only as a de-duplication KEY; fetching uses the
    original URL.
    """
    if not url or not isinstance(url, str):
        return None
    url = url.strip()
    if not url or url == "#":
        return None
    if url.startswith("//"):
        url = "https:" + url
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https"):
        return None
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or " " in host:
        return None
    if host.startswith("www."):
        host = host[4:]
    netloc = host if not port or port in (80, 443) else f"{host}:{port}"
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    pairs = sorted(
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not _is_tracking(k)
    )
    return urlunsplit(("https", netloc, path, urlencode(pairs), ""))


def domain_of(url) -> str:
    """Host without 'www.' (empty string if unparseable)."""
    try:
        host = (urlsplit(str(url)).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host
