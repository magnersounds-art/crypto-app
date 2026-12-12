"""Story clustering and duplicate detection.

Two headlines are the *same story* only when they share enough distinctive
words AND do not contradict each other (different amounts, different assets or
organisations, opposite developments, different event types).  Sharing only a
coin or company name is never enough.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Tuple

from . import lexicon as L
from .articles import Article, StoryFeatures
from .config import Settings
from .text import OPPOSING


@dataclass(frozen=True)
class Relation:
    verdict: str                 # "same" | "conflict" | "different"
    jaccard: float
    containment: float
    shared: Tuple[str, ...]
    reason: str


def _amounts_conflict(a: StoryFeatures, b: StoryFeatures, tol: float) -> bool:
    if not a.amounts or not b.amounts:
        return False
    return not any(abs(x - y) <= tol * max(x, y) for x in a.amounts for y in b.amounts)


def _action_conflict(a: StoryFeatures, b: StoryFeatures, jac: float, s: Settings) -> str:
    only_a, only_b = a.actions - b.actions, b.actions - a.actions
    for x, y in OPPOSING:
        if (x in only_a and y in only_b) or (y in only_a and x in only_b):
            return "opposing developments (%s vs %s)" % (x, y)
    if a.actions and b.actions and not (a.actions & b.actions) and jac < s.class_conflict_jaccard:
        return "different actions (%s vs %s)" % (",".join(sorted(a.actions)), ",".join(sorted(b.actions)))
    return ""


def relation(a: StoryFeatures, b: StoryFeatures, s: Settings) -> Relation:
    # identical URL (incl. canonical)
    if a.norm_url and (a.norm_url == b.norm_url or (b.canonical and a.norm_url == b.canonical)
                       or (a.canonical and a.canonical == b.norm_url)):
        return Relation("same", 1.0, 1.0, (), "identical or canonical URL")
    inter = a.tokens & b.tokens
    union = a.tokens | b.tokens
    jac = len(inter) / len(union) if union else 0.0
    smaller = min(len(a.tokens), len(b.tokens))
    cont = len(inter) / smaller if smaller else 0.0
    shared_anchors = len(a.anchors & b.anchors)
    shared = tuple(sorted(inter))

    if a.key and a.key == b.key:
        if _amounts_conflict(a, b, s.amount_tolerance):
            return Relation("conflict", 1.0, 1.0, shared, "identical wording but different amounts")
        return Relation("same", 1.0, 1.0, shared, "identical headline")

    if not inter or shared_anchors < s.cluster_min_shared_anchors:
        return Relation("different", jac, cont, shared, "fewer than %d distinctive shared words" % s.cluster_min_shared_anchors)
    if jac < s.cluster_candidate_jaccard and cont < s.cluster_candidate_containment:
        return Relation("different", jac, cont, shared, "low word overlap")

    # contradictions between otherwise-similar headlines
    if _amounts_conflict(a, b, s.amount_tolerance):
        return Relation("conflict", jac, cont, shared, "different dollar amounts")
    if a.assets and b.assets and not (a.assets & b.assets):
        return Relation("conflict", jac, cont, shared, "different assets (%s vs %s)" % (",".join(sorted(a.assets)), ",".join(sorted(b.assets))))
    if a.orgs and b.orgs and not (a.orgs & b.orgs):
        return Relation("conflict", jac, cont, shared, "different organisations (%s vs %s)" % (",".join(sorted(a.orgs)), ",".join(sorted(b.orgs))))
    act = _action_conflict(a, b, jac, s)
    if act:
        return Relation("conflict", jac, cont, shared, act)
    skip = {"unclassified"}
    if (a.primary_class not in skip and b.primary_class not in skip and a.primary_class != b.primary_class
            and jac < s.class_conflict_jaccard):
        return Relation("conflict", jac, cont, shared, "different event types (%s vs %s)" % (a.primary_class, b.primary_class))

    if jac >= s.cluster_jaccard:
        return Relation("same", jac, cont, shared, "headline similarity %.2f" % jac)
    if cont >= s.cluster_containment and len(inter) >= s.cluster_containment_min_shared:
        return Relation("same", jac, cont, shared, "one headline contained in the other (%.2f)" % cont)
    return Relation("different", jac, cont, shared, "below similarity thresholds")


@dataclass
class Cluster:
    articles: List[Article] = field(default_factory=list)
    evidence: List[str] = field(default_factory=list)


def cluster_articles(articles: List[Article], s: Settings) -> List[Cluster]:
    """Greedy, order-independent clustering (articles processed in time order).

    A new article joins the best-matching cluster only if it matches at least
    one member and contradicts NO member, so it is compared with every member
    rather than just the first.
    """
    clusters: List[Cluster] = []
    for art in sorted(articles, key=lambda x: x.sort_key()):
        best, best_rel, best_member, best_score = None, None, None, -1.0
        for cl in clusters:
            rels = [(m, relation(art.features, m.features, s)) for m in cl.articles]
            if any(r.verdict == "conflict" for _, r in rels):
                continue
            same = [(m, r) for m, r in rels if r.verdict == "same"]
            if not same:
                continue
            m, r = max(same, key=lambda t: t[1].jaccard)
            if r.jaccard > best_score:
                best, best_rel, best_member, best_score = cl, r, m, r.jaccard
        if best is None:
            clusters.append(Cluster([art], []))
        else:
            best.articles.append(art)
            best.evidence.append("%r (%s) joined cluster via %r (%s): %s; shared words: %s" % (
                art.title, art.publisher.display, best_member.title, best_member.publisher.display,
                best_rel.reason, ", ".join(best_rel.shared) or "n/a"))
    return clusters
