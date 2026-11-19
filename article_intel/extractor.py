"""Article text + link extraction from HTML. Uses BeautifulSoup (already a dependency)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional, Tuple
from urllib.parse import urljoin

from bs4 import BeautifulSoup

MAX_TEXT_CHARS = 20000
MIN_FULL_WORDS = 120          # below this the text is labelled 'partial' (may be a genuinely short brief)
MAX_LINKS = 200

PAYWALL_PHRASES = (
    "subscribe to continue reading", "subscribers only", "sign in to continue reading",
    "log in to continue reading", "become a member to read", "to read the full article",
    "this article is for subscribers", "unlock this article", "premium content",
    "subscribe to read", "continue reading with a subscription",
)
_BOILERPLATE_RE = re.compile(
    r"^(read more|subscribe|sign up|follow us|share this|related:|also read|advertisement|"
    r"download the app|join our)", re.I)
_NOISE_SEGMENTS = {
    "related", "share", "sharing", "social", "newsletter", "promo", "promoted", "ads", "ad",
    "comment", "comments", "sidebar", "subscribe", "subscription", "cookie", "breadcrumb",
    "breadcrumbs", "recommended", "trending", "widget", "outbrain", "taboola", "banner",
    "signup", "toc",
}
_SPONSOR_CLASS_RE = re.compile(
    r"(^|[\s_-])(sponsored|advertorial|paid-?(post|content)|partner-?content|branded-?content)([\s_-]|$)", re.I)


@dataclass
class Extraction:
    text: str = ""
    quality: str = "empty"          # full | partial | rss_summary_only | empty
    method: str = ""
    title: Optional[str] = None
    published_at: Optional[str] = None
    links: List[dict] = field(default_factory=list)
    markers: List[dict] = field(default_factory=list)   # observed markup: {"kind","evidence"}
    paywall_detected: bool = False
    truncated: bool = False
    word_count: int = 0


def clean_text(s: str) -> str:
    s = re.sub(r"[ \t\r\f\v\u00a0]+", " ", s or "")
    s = re.sub(r"\n\s*\n+", "\n\n", s)
    return s.strip()


def html_to_text(fragment: str) -> str:
    if not fragment:
        return ""
    try:
        return clean_text(BeautifulSoup(fragment, "html.parser").get_text(" "))
    except Exception:
        return clean_text(re.sub(r"<[^>]+>", " ", fragment))


def truncate_text(text: str, limit: int = MAX_TEXT_CHARS) -> Tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    cut = text[:limit]
    sp = cut.rfind(" ")
    if sp > limit - 200:
        cut = cut[:sp]
    return cut.rstrip(), True


def _norm_dt(value) -> Optional[str]:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _class_noise(el) -> bool:
    classes = el.get("class") or []
    raw = " ".join(classes) if isinstance(classes, list) else str(classes)
    segs = re.split(r"[-_\s]+", (raw + " " + str(el.get("id") or "")).lower())
    return any(s in _NOISE_SEGMENTS or s.startswith("advert") for s in segs if s)


def _json_ld_articles(soup) -> List[dict]:
    found = []

    def walk(node):
        if isinstance(node, list):
            for n in node:
                walk(n)
        elif isinstance(node, dict):
            t = node.get("@type")
            types = t if isinstance(t, list) else [t]
            if any(isinstance(x, str) and x.endswith(("Article", "Posting")) for x in types):
                found.append(node)
            for v in node.values():
                if isinstance(v, (list, dict)):
                    walk(v)

    for s in soup.find_all("script", type="application/ld+json"):
        try:
            walk(json.loads(s.string or s.get_text() or ""))
        except Exception:
            continue
    return found


def _meta(soup, *names) -> Optional[str]:
    for n in names:
        tag = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
        if tag and tag.get("content"):
            return tag["content"].strip()
    return None


def _para_len(el) -> int:
    return sum(len(p.get_text(" ", strip=True)) for p in el.find_all("p"))


def _find_container(soup):
    body_like = soup.select("[itemprop=articleBody]")
    best = max(body_like, key=_para_len, default=None)
    if best is not None and _para_len(best) >= 200:
        return best, "html-itemprop"
    arts = soup.find_all("article")
    best = max(arts, key=_para_len, default=None)
    if best is not None and _para_len(best) >= 200:
        return best, "html-article"
    mains = soup.find_all("main")
    best = max(mains, key=_para_len, default=None)
    if best is not None and _para_len(best) >= 200:
        return best, "html-main"
    divs = soup.find_all(["div", "section"])
    best, score = None, 0
    for d in divs:
        s = sum(len(p.get_text(" ", strip=True)) for p in d.find_all("p", recursive=False))
        if s > score:
            best, score = d, s
    if best is not None and score >= 200:
        return best, "html-div"
    return (soup.body or soup), "html-body"


def _paragraphs(container) -> List[str]:
    out: List[str] = []
    for el in container.find_all(["p", "h2", "h3", "li"]):
        skip = False
        for parent in el.parents:
            if parent is container:
                break
            if getattr(parent, "attrs", None) is not None and _class_noise(parent):
                skip = True
                break
        if skip or _class_noise(el):
            continue
        t = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
        if len(t) < 25 or _BOILERPLATE_RE.match(t):
            continue
        if out and out[-1] == t:
            continue
        out.append(t)
    return out


def _links(container, base_url: str) -> List[dict]:
    out, seen = [], set()
    for a in container.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        if any(_class_noise(p) for p in a.parents if p is not container and getattr(p, "attrs", None) is not None):
            continue
        full = urljoin(base_url, href) if base_url else href
        if full in seen:
            continue
        seen.add(full)
        rel = a.get("rel") or []
        out.append({"href": full, "anchor": re.sub(r"\s+", " ", a.get_text(" ", strip=True))[:120],
                    "rel": [r.lower() for r in (rel if isinstance(rel, list) else [rel])]})
        if len(out) >= MAX_LINKS:
            break
    return out


def _markers(soup, container, ld) -> List[dict]:
    marks: List[dict] = []
    for node in ld:
        if node.get("sponsor"):
            marks.append({"kind": "schema_sponsor", "evidence": "JSON-LD 'sponsor' property"})
    for tag in soup.find_all("meta"):
        name = f"{tag.get('name', '')} {tag.get('property', '')}".lower()
        content = str(tag.get("content", "")).lower()
        if any(k in name for k in ("sponsor", "branded", "advertorial")) or \
           content in ("sponsored", "advertorial", "branded content", "paid post"):
            marks.append({"kind": "meta_sponsored", "evidence": f"meta {name.strip()}={content[:40]}"})
    holders = [soup.html, soup.body, container]
    if container is not None:
        holders += [p for p in container.parents if getattr(p, "attrs", None) is not None]
    for el in holders:
        if el is None or not getattr(el, "attrs", None):
            continue
        cls = " ".join(el.get("class") or [])
        if cls and _SPONSOR_CLASS_RE.search(cls):
            marks.append({"kind": "class_sponsored", "evidence": f"<{el.name} class=\"{cls[:60]}\">"})
    return marks


def extract_from_summary(rss_summary: str) -> Extraction:
    text = html_to_text(rss_summary)
    text, trunc = truncate_text(text)
    return Extraction(text=text, quality="rss_summary_only" if text else "empty",
                      method="rss_summary" if text else "", truncated=trunc,
                      word_count=len(text.split()))


def extract_article(html: str, base_url: str = "", rss_summary: str = "") -> Extraction:
    """Extract article text from HTML. Never raises; malformed HTML degrades to RSS summary."""
    try:
        soup = BeautifulSoup(html or "", "html.parser")
    except Exception:
        return extract_from_summary(rss_summary)
    if not (html or "").strip():
        return extract_from_summary(rss_summary)

    ld = _json_ld_articles(soup)
    title = _meta(soup, "og:title", "twitter:title") or (soup.title.get_text(strip=True) if soup.title else None)
    published = _norm_dt(_meta(soup, "article:published_time", "og:article:published_time", "datePublished")
                         or next((n.get("datePublished") for n in ld if n.get("datePublished")), None))
    paywall = any(str(n.get("isAccessibleForFree", "")).lower() == "false" for n in ld)

    for t in soup(["script", "style", "noscript", "nav", "aside", "footer", "form", "iframe",
                   "svg", "button", "figcaption"]):
        t.decompose()
    container, method = _find_container(soup)
    marks = _markers(soup, container, ld)

    text, used = "", ""
    for node in ld:
        body = node.get("articleBody")
        if isinstance(body, str) and len(body.strip()) >= 200:
            text, used = html_to_text(body), "json-ld"
            break
    if not text:
        text, used = "\n\n".join(_paragraphs(container)), method
    text = clean_text(text)

    summary_text = html_to_text(rss_summary)
    words = len(text.split())
    if words == 0 or (summary_text and words < len(summary_text.split())):
        if summary_text:
            ex = extract_from_summary(rss_summary)
            ex.title, ex.published_at, ex.markers, ex.paywall_detected = title, published, marks, paywall
            return ex
        return Extraction(title=title, published_at=published, markers=marks, paywall_detected=paywall)

    low = (text + " " + container.get_text(" ")).lower()
    if any(p in low for p in PAYWALL_PHRASES) or soup.find(class_=re.compile(r"paywall", re.I)):
        paywall = True
    quality = "partial" if (paywall or words < MIN_FULL_WORDS) else "full"
    text, trunc = truncate_text(text)
    return Extraction(text=text, quality=quality, method=used, title=title, published_at=published,
                      links=_links(container, base_url), markers=marks, paywall_detected=paywall,
                      truncated=trunc, word_count=len(text.split()))
