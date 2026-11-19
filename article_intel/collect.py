"""
Command-line runner.

  python -m article_intel.collect --seed-from-rss --limit 10   # queue from rss_active.csv, then collect
  python -m article_intel.collect                              # collect from the existing queue
  python -m article_intel.collect --stats                      # show queue counts only
"""
from __future__ import annotations

import argparse
import csv
import logging
import sys
import time
from calendar import timegm
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .collector import MAX_PER_RUN, run_once
from .store import ArticleStore

ROOT = Path(__file__).resolve().parent.parent


def seed_from_rss(store: ArticleStore, csv_path=None, parse=None, window_hours: int = 24, per_feed: int = 15) -> int:
    """Queue recent entries from the same RSS sources the News Feed uses (mirrors its 24h window)."""
    if parse is None:
        import feedparser                       # already a project dependency
        parse = feedparser.parse
    csv_path = Path(csv_path or ROOT / "rss_active.csv")
    cutoff = datetime.now(timezone.utc) - timedelta(hours=window_hours)
    items = []
    with open(csv_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            url = row.get("rss_url") or row.get("url") or row.get("feed_url")
            if not url:
                continue
            try:
                feed = parse(url)
            except Exception as e:
                print(f"  feed failed ({url}): {e}", file=sys.stderr)
                continue
            for e in list(feed.get("entries", []))[:per_feed]:
                tp = e.get("published_parsed") or e.get("updated_parsed")
                if not tp:
                    continue
                dt = datetime.fromtimestamp(timegm(tp), timezone.utc)
                if dt < cutoff:
                    continue
                items.append({"url": e.get("link"), "title": e.get("title"),
                              "publisher": row.get("name") or row.get("source"), "published_at": dt,
                              "category": row.get("category"), "summary": e.get("summary", "")})
    return store.enqueue(items)


def main(argv=None, fetcher=None, parse=None) -> int:
    ap = argparse.ArgumentParser(description="Collect articles queued by the News Feed.")
    ap.add_argument("--limit", type=int, default=MAX_PER_RUN, help=f"max articles this run (hard cap {MAX_PER_RUN})")
    ap.add_argument("--db", help="path to article_intel.db (default: repo root)")
    ap.add_argument("--seed-from-rss", action="store_true", help="queue recent entries from rss_active.csv first")
    ap.add_argument("--rss-csv", help="path to rss csv (default rss_active.csv)")
    ap.add_argument("--stats", action="store_true", help="print queue counts and exit")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING)
    store = ArticleStore(args.db)
    if args.limit > MAX_PER_RUN:
        print(f"note: --limit capped at {MAX_PER_RUN}")
    if args.seed_from_rss:
        print(f"queued {seed_from_rss(store, args.rss_csv, parse)} new article(s) from RSS")
    if not args.stats:
        print("run:", run_once(store, fetcher, limit=args.limit))
    print("queue:", store.counts())
    return 0


if __name__ == "__main__":
    sys.exit(main())
