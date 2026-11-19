"""
logic/youtube_intel.py

YouTube Intelligence — free-tier Data API collection, persistence and light extraction.

- Stores videos + timestamped view-count snapshots in SQLite (youtube_intel.db).
- Enriches search results with videos.list (statistics + description) in batches.
- Extracts tickers/coin names, links, chapters and basic promo signals from title+description.
- Designed to be called from News Feed (trusted channels) and Coin Scanner (keyword search).
- Never assumes transcripts are available.

Quota notes (approx free tier 10 000 units/day):
  search.list  = 100 units
  videos.list  = 1 unit (up to 50 ids)
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "youtube_intel.db"

YT_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
YT_VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"

KNOWN_TICKERS = {
    "BTC", "ETH", "SOL", "XRP", "ADA", "DOGE", "SHIB", "PEPE", "WIF", "BONK",
    "FLOKI", "BRETT", "XMR", "ZEC", "DASH", "HNT", "RNDR", "RENDER", "FET",
    "TAO", "OCEAN", "AKT", "ONDO", "PENDLE", "MANTRA", "UNI", "AAVE", "LDO",
    "HYPE", "LINK", "AVAX", "DOT", "ATOM", "NEAR", "SUI", "APT", "ARB", "OP",
    "MATIC", "POL", "BNB", "TRX", "TON", "SEI", "INJ", "TIA", "JUP", "PYTH",
    "WLD", "STRK", "ZK", "EIGEN", "ENA", "W", "POPCAT", "MOG", "GIGA", "SPX",
    "FARTCOIN", "PNUT", "GOAT", "AI16Z", "VIRTUAL", "AIXBT",
}

KNOWN_NAMES = {
    "bitcoin", "ethereum", "solana", "ripple", "cardano", "dogecoin", "shiba",
    "monero", "zcash", "helium", "render", "fetch", "bittensor", "ocean protocol",
    "akash", "ondo", "pendle", "uniswap", "aave", "lido", "hyperliquid",
    "chainlink", "avalanche", "polkadot", "cosmos", "near", "sui", "aptos",
    "arbitrum", "optimism", "polygon", "binance", "tron", "sei", "injective",
    "celestia", "jupiter", "worldcoin", "eigenlayer", "ethena",
}

PROMO_PATTERNS = [
    re.compile(
        r"\b(use\s+(code|my\s+code|promo)|referral|affiliate|sponsored|partnered?\s+with|"
        r"link\s+in\s+(bio|description)|discount\s+code|sign\s+up\s+with|"
        r"join\s+with\s+my|claim\s+(your\s+)?(bonus|airdrop))\b",
        re.I,
    ),
    re.compile(r"(https?://)?(t\.me|telegram\.me|discord\.gg|bit\.ly|tinyurl|goo\.gl)/[^\s)>\]]+", re.I),
]

CHAPTER_RE = re.compile(
    r"(?m)^\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{2})\s+(.+?)(?:\s*$|\s{2,})",
    re.MULTILINE,
)

TICKER_RE = re.compile(
    r"(?<![A-Za-z0-9])\$([A-Z]{2,10})\b|(?<![A-Za-z0-9])([A-Z]{2,10})(?=/USD\b|\s+token\b|\s+coin\b)"
)
URL_RE = re.compile(r"https?://[^\s)>\]]+", re.I)
WORD_TICKER_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2,10})(?![A-Za-z0-9])")


def _iso(dt: Optional[datetime] = None) -> str:
    if dt is None:
        dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    """Create tables if they do not exist."""
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS videos (
                video_id        TEXT PRIMARY KEY,
                title           TEXT NOT NULL,
                channel_name    TEXT,
                channel_id      TEXT,
                description     TEXT,
                published_at    TEXT,
                url             TEXT NOT NULL,
                category        TEXT,
                duration        TEXT,
                source          TEXT,
                first_seen_at   TEXT NOT NULL,
                last_seen_at    TEXT NOT NULL,
                last_view_count INTEGER,
                coins_json      TEXT,
                links_json      TEXT,
                chapters_json   TEXT,
                promo_flags     TEXT,
                extracted_at    TEXT
            );

            CREATE TABLE IF NOT EXISTS view_snapshots (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id        TEXT NOT NULL,
                captured_at     TEXT NOT NULL,
                view_count      INTEGER NOT NULL,
                UNIQUE(video_id, captured_at),
                FOREIGN KEY(video_id) REFERENCES videos(video_id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_videos_published ON videos(published_at);
            CREATE INDEX IF NOT EXISTS idx_videos_channel ON videos(channel_id);
            CREATE INDEX IF NOT EXISTS idx_videos_source ON videos(source);
            CREATE INDEX IF NOT EXISTS idx_snapshots_video ON view_snapshots(video_id);
            CREATE INDEX IF NOT EXISTS idx_snapshots_captured ON view_snapshots(captured_at);
            """
        )
    logger.info("YouTube Intelligence DB initialised at %s", DB_PATH)


def _yt_error_message(r: requests.Response) -> str:
    try:
        j = r.json().get("error", {})
        reason = (j.get("errors") or [{}])[0].get("reason", "")
        msg = j.get("message", "")
    except Exception:
        reason, msg = "", (r.text or "")[:150]
    if reason in ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"):
        return "YOUTUBE API QUOTA USED UP FOR TODAY (resets ~midnight Pacific)"
    return f"YOUTUBE API HTTP {r.status_code} {reason} {msg}"[:220]


def _fmt_duration(iso: str) -> str:
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m or not any(m.groups()):
        return ""
    h, mi, s = (int(x or 0) for x in m.groups())
    return f"{h}:{mi:02d}:{s:02d}" if h else f"{mi}:{s:02d}"


def fetch_video_details(api_key: str, video_ids: Sequence[str]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Batch videos.list (up to 50 ids). Cost: 1 unit per call."""
    if not api_key or not video_ids:
        return [], None
    out: List[Dict[str, Any]] = []
    err: Optional[str] = None
    unique_ids = list(dict.fromkeys(vid for vid in video_ids if vid))
    for i in range(0, len(unique_ids), 50):
        chunk = unique_ids[i : i + 50]
        try:
            r = requests.get(
                YT_VIDEOS_URL,
                params={
                    "part": "snippet,statistics,contentDetails",
                    "id": ",".join(chunk),
                    "key": api_key,
                },
                timeout=15,
            )
            if r.status_code != 200:
                err = _yt_error_message(r)
                logger.warning("videos.list failed: %s", err)
                break
            for item in r.json().get("items", []):
                sn = item.get("snippet") or {}
                st = item.get("statistics") or {}
                cd = item.get("contentDetails") or {}
                vc = st.get("viewCount")
                out.append({
                    "video_id": item.get("id", ""),
                    "title": sn.get("title") or "",
                    "channel_name": sn.get("channelTitle") or "",
                    "channel_id": sn.get("channelId") or "",
                    "description": sn.get("description") or "",
                    "published_at": sn.get("publishedAt") or "",
                    "url": f"https://www.youtube.com/watch?v={item.get('id', '')}",
                    "duration": _fmt_duration(cd.get("duration", "")),
                    "view_count": int(vc) if vc is not None else None,
                })
        except Exception as e:
            err = str(e)
            logger.warning("videos.list exception: %s", e)
            break
    return out, err


def extract_intelligence(title: str, description: str = "") -> Dict[str, Any]:
    """Lightweight extraction. Surfaces potential promo signals — not proven shilling."""
    text = f"{title or ''}\n{description or ''}"
    text_lower = text.lower()

    coins: List[str] = []
    seen = set()

    for m in TICKER_RE.finditer(title or ""):
        t = (m.group(1) or m.group(2) or "").upper()
        if t and t not in seen and (t in KNOWN_TICKERS or len(t) >= 3):
            seen.add(t)
            coins.append(t)

    for m in WORD_TICKER_RE.finditer(title or ""):
        t = (m.group(1) or "").upper()
        if t in KNOWN_TICKERS and t not in seen:
            seen.add(t)
            coins.append(t)

    for m in TICKER_RE.finditer(description or ""):
        t = (m.group(1) or m.group(2) or "").upper()
        if t and t not in seen and t in KNOWN_TICKERS:
            seen.add(t)
            coins.append(t)

    for m in WORD_TICKER_RE.finditer(description or ""):
        t = (m.group(1) or "").upper()
        if t in KNOWN_TICKERS and t not in seen:
            seen.add(t)
            coins.append(t)

    name_to_ticker = {
        "bitcoin": "BTC", "ethereum": "ETH", "solana": "SOL",
        "dogecoin": "DOGE", "monero": "XMR", "cardano": "ADA",
    }
    for name in KNOWN_NAMES:
        if name in text_lower:
            label = name_to_ticker.get(name, name.title())
            if label not in seen:
                seen.add(label)
                coins.append(label)

    links = list(dict.fromkeys(URL_RE.findall(text)))[:20]

    chapters = []
    for m in CHAPTER_RE.finditer(description or ""):
        h, mi, s, label = m.group(1), m.group(2), m.group(3), (m.group(4) or "").strip()
        if not label or len(label) > 80:
            continue
        ts = f"{int(h):d}:{int(mi):02d}:{int(s):02d}" if h else f"{int(mi)}:{int(s):02d}"
        chapters.append({"ts": ts, "label": label})
    chapters = chapters[:30]

    promo_flags = []
    for pat in PROMO_PATTERNS:
        if pat.search(text):
            promo_flags.append("promo_language_or_shortlink")
            break
    if any(re.search(r"(ref=|referral|invite|code=)", u, re.I) for u in links):
        promo_flags.append("referral_link")
    if any("t.me/" in u.lower() or "discord.gg" in u.lower() for u in links):
        promo_flags.append("community_invite")

    return {
        "coins": coins[:15],
        "links": links,
        "chapters": chapters,
        "promo_flags": list(dict.fromkeys(promo_flags)),
    }


def upsert_video(
    video_id: str,
    title: str,
    url: str,
    *,
    channel_name: str = "",
    channel_id: str = "",
    description: str = "",
    published_at: str = "",
    category: str = "",
    duration: str = "",
    source: str = "unknown",
    view_count: Optional[int] = None,
    run_extraction: bool = True,
) -> bool:
    if not video_id or not url:
        return False
    now = _iso()
    coins_json = links_json = chapters_json = promo_flags = extracted_at = None
    if run_extraction:
        ext = extract_intelligence(title, description)
        coins_json = json.dumps(ext["coins"])
        links_json = json.dumps(ext["links"])
        chapters_json = json.dumps(ext["chapters"])
        promo_flags = json.dumps(ext["promo_flags"])
        extracted_at = now

    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT video_id FROM videos WHERE video_id = ?",
                (video_id,),
            ).fetchone()
            if row:
                conn.execute(
                    """
                    UPDATE videos SET
                        title = ?, channel_name = ?, channel_id = ?,
                        description = COALESCE(NULLIF(?, ''), description),
                        published_at = COALESCE(NULLIF(?, ''), published_at),
                        category = COALESCE(NULLIF(?, ''), category),
                        duration = COALESCE(NULLIF(?, ''), duration),
                        source = COALESCE(NULLIF(?, ''), source),
                        last_seen_at = ?,
                        last_view_count = COALESCE(?, last_view_count),
                        coins_json = COALESCE(NULLIF(?, '[]'), coins_json),
                        links_json = COALESCE(NULLIF(?, '[]'), links_json),
                        chapters_json = COALESCE(NULLIF(?, '[]'), chapters_json),
                        promo_flags = COALESCE(NULLIF(?, '[]'), promo_flags),
                        extracted_at = COALESCE(?, extracted_at)
                    WHERE video_id = ?
                    """,
                    (
                        title, channel_name, channel_id,
                        description, published_at, category, duration, source,
                        now, view_count,
                        coins_json, links_json, chapters_json, promo_flags, extracted_at,
                        video_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO videos (
                        video_id, title, channel_name, channel_id, description,
                        published_at, url, category, duration, source,
                        first_seen_at, last_seen_at, last_view_count,
                        coins_json, links_json, chapters_json, promo_flags, extracted_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        video_id, title, channel_name, channel_id, description,
                        published_at, url, category, duration, source,
                        now, now, view_count,
                        coins_json, links_json, chapters_json, promo_flags, extracted_at,
                    ),
                )

            if view_count is not None and view_count >= 0:
                captured = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
                conn.execute(
                    """
                    INSERT OR IGNORE INTO view_snapshots (video_id, captured_at, view_count)
                    VALUES (?, ?, ?)
                    """,
                    (video_id, _iso(captured), int(view_count)),
                )
        return True
    except Exception as e:
        logger.warning("upsert_video failed for %s: %s", video_id, e)
        return False


def upsert_videos_batch(
    details: Sequence[Dict[str, Any]],
    *,
    source: str = "unknown",
    category: str = "",
) -> int:
    n = 0
    for d in details:
        vid = d.get("video_id") or d.get("id") or ""
        ok = upsert_video(
            vid,
            d.get("title") or "",
            d.get("url") or f"https://www.youtube.com/watch?v={vid}",
            channel_name=d.get("channel_name") or d.get("channel") or "",
            channel_id=d.get("channel_id") or "",
            description=d.get("description") or d.get("desc") or "",
            published_at=d.get("published_at") or "",
            category=category or d.get("category") or "",
            duration=d.get("duration") or "",
            source=source,
            view_count=d.get("view_count") if d.get("view_count") is not None else d.get("views"),
            run_extraction=True,
        )
        if ok:
            n += 1
    return n


def enrich_and_store(
    api_key: str,
    basic_videos: Sequence[Dict[str, Any]],
    *,
    source: str = "trusted_network",
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Enrich search results with videos.list, persist, return enriched list + error."""
    if not basic_videos:
        return [], None

    ids = []
    by_id = {}
    for v in basic_videos:
        vid = v.get("video_id") or v.get("id")
        if not vid and v.get("link"):
            m = re.search(r"[?&]v=([\w-]{11})", v["link"])
            if m:
                vid = m.group(1)
        if not vid:
            continue
        ids.append(vid)
        by_id[vid] = v

    details, err = fetch_video_details(api_key, ids)
    detail_by_id = {d["video_id"]: d for d in details}

    enriched = []
    for vid, base in by_id.items():
        d = detail_by_id.get(vid, {})
        merged = {
            **base,
            "video_id": vid,
            "title": d.get("title") or base.get("title") or "",
            "channel": d.get("channel_name") or base.get("channel") or "",
            "channel_name": d.get("channel_name") or base.get("channel") or "",
            "channel_id": d.get("channel_id") or base.get("channel_id") or "",
            "description": d.get("description") or base.get("description") or base.get("desc") or "",
            "published_at": d.get("published_at") or (
                base["pub_dt"].strftime("%Y-%m-%dT%H:%M:%SZ") if base.get("pub_dt") else ""
            ),
            "url": d.get("url") or base.get("link") or f"https://www.youtube.com/watch?v={vid}",
            "link": d.get("url") or base.get("link") or f"https://www.youtube.com/watch?v={vid}",
            "duration": d.get("duration") or "",
            "views": d.get("view_count"),
            "view_count": d.get("view_count"),
            "category": base.get("category") or "",
        }
        upsert_video(
            vid,
            merged["title"],
            merged["url"],
            channel_name=merged["channel_name"],
            channel_id=merged["channel_id"],
            description=merged["description"],
            published_at=merged["published_at"],
            category=merged["category"],
            duration=merged["duration"],
            source=source,
            view_count=merged["view_count"],
            run_extraction=True,
        )
        enriched.append(merged)

    return enriched, err


def get_view_growth(video_id: str, hours: int = 48) -> Optional[Dict[str, Any]]:
    cutoff = _iso(datetime.now(timezone.utc) - timedelta(hours=hours))
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT captured_at, view_count FROM view_snapshots
            WHERE video_id = ? AND captured_at >= ?
            ORDER BY captured_at ASC
            """,
            (video_id, cutoff),
        ).fetchall()
    if len(rows) < 2:
        return None
    first, last = rows[0], rows[-1]
    delta = int(last["view_count"]) - int(first["view_count"])
    return {
        "from": first["captured_at"],
        "to": last["captured_at"],
        "views_from": int(first["view_count"]),
        "views_to": int(last["view_count"]),
        "delta": delta,
        "hours": hours,
    }


def get_recent_videos(limit: int = 50, hours: int = 168, source: Optional[str] = None) -> List[Dict[str, Any]]:
    cutoff = _iso(datetime.now(timezone.utc) - timedelta(hours=hours))
    with _connect() as conn:
        if source:
            rows = conn.execute(
                """
                SELECT * FROM videos
                WHERE published_at >= ? AND source = ?
                ORDER BY published_at DESC LIMIT ?
                """,
                (cutoff, source, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM videos
                WHERE published_at >= ? OR last_seen_at >= ?
                ORDER BY COALESCE(published_at, last_seen_at) DESC LIMIT ?
                """,
                (cutoff, cutoff, limit),
            ).fetchall()
    return [_row_to_dict(r) for r in rows]


def get_attention_signals(limit: int = 15, min_delta: int = 500, hours: int = 48) -> List[Dict[str, Any]]:
    cutoff = _iso(datetime.now(timezone.utc) - timedelta(hours=hours))
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT v.*, s.captured_at AS snap_at, s.view_count AS snap_views
            FROM videos v
            JOIN view_snapshots s ON s.video_id = v.video_id
            WHERE s.captured_at >= ?
            ORDER BY v.video_id, s.captured_at ASC
            """,
            (cutoff,),
        ).fetchall()

    by_vid: Dict[str, List] = {}
    meta: Dict[str, Dict] = {}
    for r in rows:
        d = dict(r)
        vid = d["video_id"]
        meta[vid] = d
        by_vid.setdefault(vid, []).append((d["snap_at"], int(d["snap_views"])))

    signals = []
    for vid, snaps in by_vid.items():
        if len(snaps) < 2:
            continue
        delta = snaps[-1][1] - snaps[0][1]
        if delta < min_delta:
            continue
        m = meta[vid]
        signals.append({
            "video_id": vid,
            "title": m.get("title"),
            "channel_name": m.get("channel_name"),
            "url": m.get("url"),
            "last_view_count": m.get("last_view_count"),
            "view_delta": delta,
            "delta_hours": hours,
            "coins": _safe_json(m.get("coins_json"), []),
            "promo_flags": _safe_json(m.get("promo_flags"), []),
            "published_at": m.get("published_at"),
            "category": m.get("category"),
        })

    signals.sort(key=lambda x: (x["view_delta"], x.get("last_view_count") or 0), reverse=True)
    return signals[:limit]


def get_repeated_promotions(hours: int = 168, min_count: int = 2) -> List[Dict[str, Any]]:
    cutoff = _iso(datetime.now(timezone.utc) - timedelta(hours=hours))
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT video_id, channel_name, channel_id, title, coins_json, promo_flags, published_at, url
            FROM videos
            WHERE published_at >= ? AND coins_json IS NOT NULL AND coins_json != '[]'
            """,
            (cutoff,),
        ).fetchall()

    by_coin: Dict[str, List] = defaultdict(list)
    for r in rows:
        coins = _safe_json(r["coins_json"], [])
        for c in coins:
            by_coin[c].append({
                "channel": r["channel_name"],
                "channel_id": r["channel_id"],
                "title": r["title"],
                "url": r["url"],
                "published_at": r["published_at"],
                "promo_flags": _safe_json(r["promo_flags"], []),
            })

    out = []
    for coin, mentions in by_coin.items():
        channels = {m["channel"] for m in mentions if m.get("channel")}
        if len(mentions) < min_count:
            continue
        out.append({
            "coin": coin,
            "mention_count": len(mentions),
            "unique_channels": len(channels),
            "channels": sorted(channels),
            "has_promo_language": any(m.get("promo_flags") for m in mentions),
            "samples": mentions[:5],
        })
    out.sort(key=lambda x: (x["unique_channels"], x["mention_count"]), reverse=True)
    return out


def get_promo_flagged(limit: int = 30, hours: int = 168) -> List[Dict[str, Any]]:
    cutoff = _iso(datetime.now(timezone.utc) - timedelta(hours=hours))
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM videos
            WHERE published_at >= ?
              AND promo_flags IS NOT NULL
              AND promo_flags != '[]'
              AND promo_flags != 'null'
            ORDER BY published_at DESC LIMIT ?
            """,
            (cutoff, limit),
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def stats_summary() -> Dict[str, Any]:
    with _connect() as conn:
        n_vid = conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
        n_snap = conn.execute("SELECT COUNT(*) FROM view_snapshots").fetchone()[0]
        recent = conn.execute(
            "SELECT COUNT(*) FROM videos WHERE last_seen_at >= ?",
            (_iso(datetime.now(timezone.utc) - timedelta(hours=48)),),
        ).fetchone()[0]
    return {"videos": n_vid, "snapshots": n_snap, "seen_last_48h": recent}


def _row_to_dict(r: sqlite3.Row) -> Dict[str, Any]:
    d = dict(r)
    d["coins"] = _safe_json(d.get("coins_json"), [])
    d["links"] = _safe_json(d.get("links_json"), [])
    d["chapters"] = _safe_json(d.get("chapters_json"), [])
    d["promo_flags"] = _safe_json(d.get("promo_flags"), [])
    return d


def _safe_json(s: Any, default: Any) -> Any:
    if not s:
        return default
    try:
        return json.loads(s)
    except Exception:
        return default
