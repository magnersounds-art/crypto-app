"""URL normalisation (own implementation; the existing app's urlnorm.py was
used only as a behavioural reference)."""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAMS = frozenset({
    "fbclid", "gclid", "dclid", "msclkid", "yclid", "igshid", "mc_cid", "mc_eid",
    "_hsenc", "_hsmi", "ref", "referrer", "ref_src", "ref_url", "cmpid", "cmp",
    "ncid", "ocid", "s_cid", "spm", "taid", "ito", "sr_share", "guccounter",
    "guce_referrer", "guce_referrer_sig", "soc_src", "soc_trk", "wt.mc_id",
    "at_medium", "at_campaign", "mkt_tok", "vero_id",
})


def _is_tracking(key: str) -> bool:
    k = key.lower()
    return k.startswith("utm_") or k in TRACKING_PARAMS


def normalize_url(url) -> Optional[str]:
    """Canonical de-duplication key for ``url`` or None if unusable.

    http/https unified, host lower-cased, ``www.`` / default ports / fragments /
    userinfo / tracking parameters removed, query sorted, duplicate and trailing
    slashes collapsed, trailing ``/amp`` removed.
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
    netloc = host if not port or port in (80, 443) else "%s:%s" % (host, port)
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    path = re.sub(r"/amp/?$", "", path) or "/"
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    pairs = sorted(
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not _is_tracking(k)
    )
    return urlunsplit(("https", netloc, path, urlencode(pairs), ""))


def domain_of(url) -> str:
    """Host without ``www.`` ('' if unparseable)."""
    if not isinstance(url, str):
        return ""
    try:
        host = (urlsplit(url.strip()).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def path_of(url) -> str:
    if not isinstance(url, str):
        return ""
    try:
        return urlsplit(url.strip()).path or "/"
    except ValueError:
        return ""


def url_slug(url) -> Optional[str]:
    """Distinctive last path segment (>=20 chars, >=3 hyphenated words), else None.

    Two different domains serving the same long slug is strong evidence of a
    syndicated/mirrored copy.  Short or numeric segments are ignored.
    """
    n = normalize_url(url)
    if not n:
        return None
    segs = [s for s in urlsplit(n).path.split("/") if s]
    if not segs:
        return None
    last = re.sub(r"\.(html?|php|aspx?)$", "", segs[-1].lower())
    words = [w for w in last.split("-") if w]
    if len(last) >= 20 and len(words) >= 3:
        return last
    return None
