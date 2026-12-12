"""Plain data containers."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class Publisher:
    id: Optional[str]            # None = could not be identified
    display: str
    tier: str                    # "P", "1", "2", "3" or "unknown"
    group: str = ""              # optional ownership group (editable in the registry)
    matched_by: str = "none"     # domain | name | unlisted_name | unlisted_domain | none
    aliases: tuple = ()
    notes: tuple = ()


@dataclass
class ComponentResult:
    name: str
    points: int
    max_points: int
    evidence: List[str]
    details: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if not self.evidence:
            raise ValueError("component %r produced no supporting evidence" % self.name)
        self.points = int(max(0, min(self.max_points, round(self.points))))

    def to_dict(self) -> Dict[str, Any]:
        return {"points": self.points, "max_points": self.max_points,
                "evidence": list(self.evidence), "details": _jsonable(self.details)}


def _jsonable(obj):
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        items = sorted(obj, key=str) if isinstance(obj, (set, frozenset)) else obj
        return [_jsonable(v) for v in items]
    return obj


@dataclass
class ScoredStory:
    story_id: str
    headline: str
    score: int
    components: Dict[str, ComponentResult]
    classification: str
    classification_detail: Dict[str, Any]
    explanation: str
    popularity: Dict[str, Any]
    independent_publishers: int
    independent_publisher_names: List[str]
    independent_publishers_conservative: int
    confirmation_confidence: str
    original_publisher: Optional[str]
    original_link: Optional[str]
    original_published_at: Optional[datetime]
    primary_source: Optional[str]
    article_count: int
    duplicate_article_count: int
    syndicated_count: int
    same_publisher_duplicates: int
    entities: List[str]
    supplied_entities: List[str]
    topic: str
    supplied_topic: str
    event_class: str
    routine: bool
    in_window: Optional[bool]
    window_status: str
    age_minutes: Optional[int]
    articles: List[Dict[str, Any]]
    cluster_evidence: List[str]
    uncertainty: List[str]
    limitations: List[str]

    @property
    def attention_score(self) -> int:
        """Compatibility alias: the NEW importance score (not popularity)."""
        return self.score

    def to_dict(self) -> Dict[str, Any]:
        comps = {k: v.to_dict() for k, v in self.components.items()}
        d = {
            "story_id": self.story_id,
            "headline": self.headline,
            "score": self.score,
            "attention_score": self.attention_score,
            "significance": comps["significance"]["points"],
            "market_impact": comps["market_impact"]["points"],
            "source_credibility": comps["source_credibility"]["points"],
            "independent_confirmation": comps["independent_confirmation"]["points"],
            "novelty": comps["novelty"]["points"],
            "recency": comps["recency"]["points"],
            "components": comps,
            "classification": self.classification,
            "classification_detail": _jsonable(self.classification_detail),
            "explanation": self.explanation,
            "popularity": _jsonable(self.popularity),
            "independent_publishers": self.independent_publishers,
            "independent_publisher_names": list(self.independent_publisher_names),
            "independent_publishers_conservative": self.independent_publishers_conservative,
            "confirmation_confidence": self.confirmation_confidence,
            "original_publisher": self.original_publisher,
            "original_link": self.original_link,
            "original_published_at": self.original_published_at.isoformat() if self.original_published_at else None,
            "primary_source": self.primary_source,
            "article_count": self.article_count,
            "duplicate_article_count": self.duplicate_article_count,
            "syndicated_count": self.syndicated_count,
            "same_publisher_duplicates": self.same_publisher_duplicates,
            "entities": list(self.entities),
            "supplied_entities": list(self.supplied_entities),
            "topic": self.topic,
            "supplied_topic": self.supplied_topic,
            "event_class": self.event_class,
            "routine": self.routine,
            "in_window": self.in_window,
            "window_status": self.window_status,
            "age_minutes": self.age_minutes,
            "articles": _jsonable(self.articles),
            "cluster_evidence": list(self.cluster_evidence),
            "uncertainty": list(self.uncertainty),
            "limitations": list(self.limitations),
        }
        return d


@dataclass
class ScoringReport:
    stories: List[ScoredStory]
    excluded_out_of_window: int = 0
    excluded_undated: int = 0
    skipped_inputs: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
