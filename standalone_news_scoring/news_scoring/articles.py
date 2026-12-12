"""Input parsing: raw dicts -> Article objects with derived features."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

from .dates import parse_pub_dt
from .events import EventAnalysis, analyze
from .models import Publisher
from .sources import SourceRegistry
from .text import ACTION_TOKENS, ASSET_TOKENS, title_key, tokens
from .urls import normalize_url
from . import lexicon as L


@dataclass(frozen=True)
class StoryFeatures:
    key: str
    tokens: frozenset
    anchors: frozenset
    assets: frozenset
    orgs: frozenset
    amounts: tuple
    actions: frozenset
    primary_class: str
    norm_url: Optional[str] = None
    canonical: Optional[str] = None


def build_features(title: str, analysis: EventAnalysis, norm_url=None, canonical=None) -> StoryFeatures:
    toks = frozenset(tokens(title))
    ents = analysis.entities
    return StoryFeatures(
        key=title_key(title), tokens=toks,
        anchors=frozenset(t for t in toks if t not in ASSET_TOKENS),
        assets=frozenset(e.id for e in ents if e.kind in L.ASSET_KINDS),
        orgs=frozenset(e.id for e in ents if e.kind in L.ORG_KINDS),
        amounts=tuple(analysis.amounts),
        actions=frozenset(t for t in toks if t in ACTION_TOKENS),
        primary_class=analysis.primary.id, norm_url=norm_url, canonical=canonical)


@dataclass
class Article:
    index: int
    title: str
    link: str
    source: str
    pub_dt: Optional[datetime]
    date_status: str
    summary: str
    canonical_url: Optional[str]
    syndicated_from: str
    supplied_entities: List[str]
    supplied_topic: str
    norm_url: Optional[str]
    publisher: Publisher
    analysis: EventAnalysis
    features: StoryFeatures

    def sort_key(self):
        return (self.pub_dt is None, self.pub_dt.timestamp() if self.pub_dt else 0.0,
                self.publisher.id or "", self.features.key, self.link, self.index)


def parse_article(raw: Any, index: int, now: datetime, registry: SourceRegistry,
                  future_tolerance_minutes: float = 5.0) -> Optional[Article]:
    """Build an Article from a dict.  Returns None if there is no usable title.
    The ``weight`` field (RSS editorial weight) is intentionally ignored."""
    if not isinstance(raw, dict):
        return None
    title = raw.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    link = raw.get("link") if isinstance(raw.get("link"), str) else ""
    source = raw.get("source") if isinstance(raw.get("source"), str) else ""
    summary = raw.get("summary") if isinstance(raw.get("summary"), str) else ""
    canon = raw.get("canonical_url") if isinstance(raw.get("canonical_url"), str) else None
    synd = raw.get("syndicated_from") if isinstance(raw.get("syndicated_from"), str) else ""
    ents = raw.get("entities")
    supplied_entities = sorted({str(e).strip().lower() for e in ents if str(e).strip()}) if isinstance(ents, (list, tuple, set)) else []
    topic = raw.get("topic") if isinstance(raw.get("topic"), str) else ""
    pub_dt, status = parse_pub_dt(raw.get("pub_dt"), now, future_tolerance_minutes)
    analysis = analyze(title, summary)
    norm_url = normalize_url(link)
    return Article(
        index=index, title=title.strip(), link=link, source=source, pub_dt=pub_dt, date_status=status,
        summary=summary, canonical_url=normalize_url(canon) if canon else None, syndicated_from=synd.strip(),
        supplied_entities=supplied_entities, supplied_topic=topic.strip(), norm_url=norm_url,
        publisher=registry.resolve(source, link), analysis=analysis,
        features=build_features(title, analysis, norm_url, normalize_url(canon) if canon else None))
