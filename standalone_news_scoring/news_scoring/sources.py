"""Editable publisher credibility registry and publisher resolution.

The registry is a plain CSV (see data/source_registry.csv).  It is deliberately
NOT derived from RSS feed weights or from appearing on a ranking page.
Publishers not listed resolve to tier "unknown" (4 credibility points).
"""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from .models import Publisher
from .urls import domain_of, path_of

VALID_TIERS = ("P", "1", "2", "3")
DEFAULT_PATH = Path(__file__).parent / "data" / "source_registry.csv"


def norm_name(name) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())


class SourceRegistry:
    def __init__(self, rows: Iterable[Dict[str, str]]):
        self.warnings: List[str] = []
        self._by_id: Dict[str, Publisher] = {}
        self._domains: List[tuple] = []     # (host, path_prefix, publisher)
        self._names: Dict[str, Publisher] = {}
        for n, row in enumerate(rows, start=2):
            self._add(n, row)

    # -- construction ----------------------------------------------------
    @classmethod
    def default(cls) -> "SourceRegistry":
        return cls.from_csv(DEFAULT_PATH)

    @classmethod
    def from_csv(cls, path) -> "SourceRegistry":
        with open(path, newline="", encoding="utf-8") as fh:
            return cls(list(csv.DictReader(fh)))

    @classmethod
    def from_rows(cls, rows: Iterable[Dict[str, str]]) -> "SourceRegistry":
        return cls(rows)

    def _add(self, line_no: int, row: Dict[str, str]) -> None:
        pid = (row.get("publisher_id") or "").strip()
        display = (row.get("display_name") or "").strip()
        tier = str(row.get("tier") or "").strip().upper()
        if not pid or not display or tier not in VALID_TIERS:
            self.warnings.append("registry row %d skipped (needs publisher_id, display_name and tier in %s): %r"
                                 % (line_no, "/".join(VALID_TIERS), row))
            return
        if pid in self._by_id:
            self.warnings.append("registry row %d skipped: duplicate publisher_id %r" % (line_no, pid))
            return
        aliases = tuple(a.strip() for a in (row.get("aliases") or "").split(";") if a.strip())
        pub = Publisher(id=pid, display=display, tier=tier, group=(row.get("group") or "").strip(),
                        matched_by="registry", aliases=aliases,
                        notes=((row.get("notes") or "").strip(),) if (row.get("notes") or "").strip() else ())
        self._by_id[pid] = pub
        for key in (pid, display) + aliases:
            self._names.setdefault(norm_name(key), pub)
        for entry in (row.get("domains") or "").split(";"):
            entry = entry.strip().lower()
            if not entry:
                continue
            host, _, rest = entry.partition("/")
            self._domains.append((host.lstrip("."), ("/" + rest) if rest else "", pub))

    # -- lookup ----------------------------------------------------------
    @property
    def publishers(self) -> Dict[str, Publisher]:
        return dict(self._by_id)

    def by_id(self, pid: str) -> Optional[Publisher]:
        return self._by_id.get(pid)

    def match_domain(self, link) -> Optional[Publisher]:
        host, path = domain_of(link), path_of(link).lower()
        best, best_key = None, (-1, -1)
        for d, prefix, pub in self._domains:
            if host == d or host.endswith("." + d):
                if prefix and not path.startswith(prefix):
                    continue
                key = (len(d), len(prefix))
                if key > best_key:
                    best, best_key = pub, key
        return best

    def match_name(self, name) -> Optional[Publisher]:
        return self._names.get(norm_name(name))

    def resolve(self, source, link) -> Publisher:
        """Identify the publisher of an article from its link domain and feed name."""
        by_dom = self.match_domain(link)
        by_name = self.match_name(source)
        notes = []
        if by_dom is not None:
            if by_name is not None and by_name.id != by_dom.id:
                notes.append("feed name %r and link domain disagree; using domain (%s)" % (source, by_dom.display))
            return _with(by_dom, "domain", notes)
        if by_name is not None:
            return _with(by_name, "name", notes)
        name = str(source or "").strip()
        if name:
            return Publisher(id="unlisted:" + norm_name(name), display=name, tier="unknown",
                             matched_by="unlisted_name", aliases=(name,))
        dom = domain_of(link)
        if dom:
            return Publisher(id="unlisted:" + norm_name(dom), display=dom, tier="unknown",
                             matched_by="unlisted_domain", aliases=(dom,))
        return Publisher(id=None, display="(unidentified)", tier="unknown", matched_by="none")

    def resolve_name(self, name) -> Publisher:
        """Identify a ranking-site/publisher from its display name only."""
        by_name = self.match_name(name)
        if by_name is not None:
            return _with(by_name, "name", [])
        n = str(name or "").strip()
        if n:
            return Publisher(id="unlisted:" + norm_name(n), display=n, tier="unknown",
                             matched_by="unlisted_name", aliases=(n,))
        return Publisher(id=None, display="(unidentified)", tier="unknown", matched_by="none")


def _with(pub: Publisher, matched_by: str, notes: List[str]) -> Publisher:
    return Publisher(id=pub.id, display=pub.display, tier=pub.tier, group=pub.group,
                     matched_by=matched_by, aliases=pub.aliases, notes=pub.notes + tuple(notes))
