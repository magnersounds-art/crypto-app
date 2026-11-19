"""
logic/shill_db.py

SQLite persistence for the Shill Tracker.

Tables
------
headlines
    One row per article / video logged at ingest time.
    Optional source_id (stable YouTube channel ID) for reliable grouping.
price_snapshots
    Hourly (or on-demand) BTC USD price history.
horizon_prices
    Pending → resolved price + % change at 24h / 7d / 14d / 30d.

Safe additive migration: existing DBs gain source_id via ALTER TABLE.
"""

from __future__ import annotations

import sqlite3
import logging
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any, Iterable, Tuple, Callable

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "shill_tracker.db"

HORIZONS_HOURS = {
    "24h": 24,
    "7d": 24 * 7,
    "14d": 24 * 14,
    "30d": 24 * 30,
}

WINDOW_HOURS = {
    "7d": 24 * 7,
    "30d": 24 * 30,
    "90d": 24 * 90,
    "all": None,
}


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=30000;")  # ms; cooperate with connect timeout
    return conn


def init_db() -> None:
    """Create tables if they do not exist; add source_id column if missing."""
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS headlines (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                source_name     TEXT NOT NULL,
                source_type     TEXT NOT NULL CHECK(source_type IN ('article','video')),
                title           TEXT NOT NULL,
                url             TEXT NOT NULL,
                category        TEXT,
                published_at    TEXT NOT NULL,
                logged_at       TEXT NOT NULL,
                hype_score      REAL NOT NULL DEFAULT 0,
                btc_price_at_post REAL,
                source_id       TEXT,
                UNIQUE(url)
            );

            CREATE TABLE IF NOT EXISTS price_snapshots (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp   TEXT NOT NULL UNIQUE,
                price       REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS horizon_prices (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                headline_id     INTEGER NOT NULL,
                horizon         TEXT NOT NULL CHECK(horizon IN ('24h','7d','14d','30d')),
                target_at       TEXT NOT NULL,
                btc_price       REAL,
                pct_change      REAL,
                status          TEXT NOT NULL DEFAULT 'pending'
                                    CHECK(status IN ('pending','resolved','missing')),
                resolved_at     TEXT,
                UNIQUE(headline_id, horizon),
                FOREIGN KEY(headline_id) REFERENCES headlines(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_headlines_published
                ON headlines(published_at);
            CREATE INDEX IF NOT EXISTS idx_headlines_source
                ON headlines(source_name);
            CREATE INDEX IF NOT EXISTS idx_headlines_source_id
                ON headlines(source_id);
            CREATE INDEX IF NOT EXISTS idx_horizon_status
                ON horizon_prices(status, target_at);
            CREATE INDEX IF NOT EXISTS idx_snapshots_ts
                ON price_snapshots(timestamp);
            """
        )
        # Additive migration for DBs created before source_id existed
        cols = {
            r[1]
            for r in conn.execute("PRAGMA table_info(headlines)").fetchall()
        }
        if "source_id" not in cols:
            conn.execute("ALTER TABLE headlines ADD COLUMN source_id TEXT")
            logger.info("Migrated headlines: added source_id column")
    logger.info("Shill Tracker DB initialised at %s", DB_PATH)


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def log_price_snapshot(price: float, ts: Optional[datetime] = None) -> bool:
    if price is None or price <= 0:
        return False
    if ts is None:
        ts = datetime.now(timezone.utc)
    ts = ts.replace(minute=0, second=0, microsecond=0)
    try:
        with _connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO price_snapshots (timestamp, price) VALUES (?, ?)",
                (_iso(ts), float(price)),
            )
        return True
    except Exception as e:
        logger.warning("log_price_snapshot failed: %s", e)
        return False


def get_closest_price(target: datetime, max_skew_hours: int = 3) -> Optional[float]:
    target_iso = _iso(target)
    window_start = _iso(target - timedelta(hours=max_skew_hours))
    window_end = _iso(target + timedelta(hours=max_skew_hours))
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT price, timestamp FROM price_snapshots
            WHERE timestamp BETWEEN ? AND ?
            ORDER BY ABS(strftime('%s', timestamp) - strftime('%s', ?)) ASC
            LIMIT 1
            """,
            (window_start, window_end, target_iso),
        ).fetchone()
    return float(row["price"]) if row else None


def get_price_series(hours: int = 24 * 30) -> List[Dict[str, Any]]:
    cutoff = _iso(datetime.now(timezone.utc) - timedelta(hours=hours))
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT timestamp, price FROM price_snapshots
            WHERE timestamp >= ?
            ORDER BY timestamp ASC
            """,
            (cutoff,),
        ).fetchall()
    return [{"timestamp": r["timestamp"], "price": r["price"]} for r in rows]


def log_headline(
    *,
    source_name: str,
    source_type: str,
    title: str,
    url: str,
    category: str,
    published_at: datetime,
    hype_score: float,
    btc_price_at_post: Optional[float] = None,
    source_id: Optional[str] = None,
) -> Optional[int]:
    if not url or not title:
        return None
    pub_iso = _iso(published_at)
    now_iso = _iso(datetime.now(timezone.utc))
    try:
        with _connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO headlines
                    (source_name, source_type, title, url, category,
                     published_at, logged_at, hype_score, btc_price_at_post, source_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_name,
                    source_type,
                    title,
                    url,
                    category or "General",
                    pub_iso,
                    now_iso,
                    float(hype_score),
                    btc_price_at_post,
                    source_id,
                ),
            )
            if cur.rowcount == 0:
                # Already exists — optionally backfill source_id if we now know it
                if source_id:
                    conn.execute(
                        """
                        UPDATE headlines
                        SET source_id = COALESCE(source_id, ?)
                        WHERE url = ?
                        """,
                        (source_id, url),
                    )
                row = conn.execute(
                    "SELECT id FROM headlines WHERE url = ?", (url,)
                ).fetchone()
                return int(row["id"]) if row else None

            headline_id = cur.lastrowid

            for horizon, hours in HORIZONS_HOURS.items():
                target = published_at + timedelta(hours=hours)
                conn.execute(
                    """
                    INSERT OR IGNORE INTO horizon_prices
                        (headline_id, horizon, target_at, status)
                    VALUES (?, ?, ?, 'pending')
                    """,
                    (headline_id, horizon, _iso(target)),
                )
            return int(headline_id)
    except Exception as e:
        logger.warning("log_headline failed for %s: %s", url, e)
        return None


def log_headlines_batch(
    items: Iterable[Dict[str, Any]],
    btc_price: Optional[float] = None,
) -> int:
    inserted = 0
    for it in items:
        hid = log_headline(
            source_name=it["source_name"],
            source_type=it["source_type"],
            title=it["title"],
            url=it["url"],
            category=it.get("category", "General"),
            published_at=it["published_at"],
            hype_score=it.get("hype_score", 0.0),
            btc_price_at_post=it.get("btc_price_at_post", btc_price),
            source_id=it.get("source_id"),
        )
        if hid is not None:
            inserted += 1
    return inserted


def resolve_pending_horizons(
    max_rows: int = 500,
    historical_fetcher: Optional[Callable[[datetime], Optional[float]]] = None,
    max_skew_hours: int = 12,
    max_historical_fetches: int = 12,
) -> int:
    """
    Resolve pending horizons whose target_at has passed.

    Locking-safe design (three short phases, no nested connections):
      1. SELECT pending rows and close the connection.
      2. Look up / fetch prices (may open short connections via
         get_closest_price / log_price_snapshot — no write txn held).
      3. Apply all UPDATEs in one brief write transaction.

    Historical API usage is capped by max_historical_fetches per call.
    When the fetcher is rate-limited (returns None while still limited),
    the row is left **pending** so a later run can retry — not marked missing.
    Genuine absence of price data (no fetcher / exhausted budget) marks missing.
    """
    now = datetime.now(timezone.utc)
    now_iso = _iso(now)

    # Optional rate-limit probe (market_data.is_btc_hist_rate_limited)
    _rate_limited_fn = None
    try:
        from market_data import is_btc_hist_rate_limited as _rate_limited_fn
    except Exception:
        pass

    # Phase 1: read pending rows, release connection immediately
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT hp.id AS hp_id, hp.headline_id, hp.horizon, hp.target_at,
                   h.btc_price_at_post, h.published_at
            FROM horizon_prices hp
            JOIN headlines h ON h.id = hp.headline_id
            WHERE hp.status = 'pending' AND hp.target_at <= ?
            ORDER BY hp.target_at ASC
            LIMIT ?
            """,
            (now_iso, max_rows),
        ).fetchall()
        pending = [dict(r) for r in rows]

    if not pending:
        return 0

    # Phase 2: resolve prices without holding any write lock
    updates = []  # list of (status, btc_price, pct_change, hp_id)  status may be skip
    hist_fetches = 0
    for row in pending:
        target = _parse_iso(row["target_at"])
        price = get_closest_price(target, max_skew_hours=max_skew_hours)
        entry_price = row["btc_price_at_post"]
        defer = False  # leave pending when rate-limited / budget exhausted mid-way

        if price is None and historical_fetcher is not None:
            if hist_fetches >= max_historical_fetches:
                defer = True
            elif _rate_limited_fn is not None and _rate_limited_fn():
                defer = True
            else:
                try:
                    price = historical_fetcher(target)
                    hist_fetches += 1
                    if price is not None and price > 0:
                        log_price_snapshot(price, ts=target)
                        # Re-check local store may help nearby targets in this batch
                    elif _rate_limited_fn is not None and _rate_limited_fn():
                        # 429 during this fetch — do not mark missing
                        defer = True
                except Exception as e:
                    logger.warning("historical_fetcher failed: %s", e)
                    price = None

        if defer:
            # Leave status=pending; no UPDATE row
            continue

        if price is None or entry_price is None or entry_price <= 0:
            updates.append(("missing", None, None, row["hp_id"]))
        else:
            pct = ((price - entry_price) / entry_price) * 100.0
            updates.append(("resolved", float(price), round(pct, 4), row["hp_id"]))

    if not updates:
        return 0

    # Phase 3: single short write transaction for all UPDATEs.
    with _connect() as conn:
        for status, btc_price, pct_change, hp_id in updates:
            if status == "missing":
                conn.execute(
                    """
                    UPDATE horizon_prices
                    SET status = 'missing', resolved_at = ?
                    WHERE id = ? AND status = 'pending'
                    """,
                    (now_iso, hp_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE horizon_prices
                    SET btc_price = ?, pct_change = ?, status = 'resolved',
                        resolved_at = ?
                    WHERE id = ? AND status = 'pending'
                    """,
                    (btc_price, pct_change, now_iso, hp_id),
                )

    return len(updates)


def horizon_status_counts(
    window: str = "all",
) -> Dict[str, Dict[str, int]]:
    """Return {horizon: {status: count}} optionally limited to a publish window."""
    out: Dict[str, Dict[str, int]] = {
        h: {"resolved": 0, "missing": 0, "pending": 0} for h in HORIZONS_HOURS
    }
    hours = WINDOW_HOURS.get(window)
    with _connect() as conn:
        if hours is None:
            rows = conn.execute(
                """
                SELECT hp.horizon, hp.status, COUNT(*) AS c
                FROM horizon_prices hp
                GROUP BY hp.horizon, hp.status
                """
            ).fetchall()
        else:
            cutoff = _iso(datetime.now(timezone.utc) - timedelta(hours=hours))
            rows = conn.execute(
                """
                SELECT hp.horizon, hp.status, COUNT(*) AS c
                FROM horizon_prices hp
                JOIN headlines h ON h.id = hp.headline_id
                WHERE h.published_at >= ?
                GROUP BY hp.horizon, hp.status
                """,
                (cutoff,),
            ).fetchall()
    for r in rows:
        h, s, c = r["horizon"], r["status"], int(r["c"])
        if h in out and s in out[h]:
            out[h][s] = c
    return out


def count_headlines() -> int:
    with _connect() as conn:
        return int(conn.execute("SELECT COUNT(*) AS c FROM headlines").fetchone()["c"])


def avg_hype() -> Optional[float]:
    with _connect() as conn:
        row = conn.execute("SELECT AVG(hype_score) AS a FROM headlines").fetchone()
    return round(float(row["a"]), 2) if row and row["a"] is not None else None


def loudest_source() -> Optional[Tuple[str, float]]:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT source_name, AVG(hype_score) AS avg_h, COUNT(*) AS n
            FROM headlines
            GROUP BY source_name
            HAVING n >= 3
            ORDER BY avg_h DESC
            LIMIT 1
            """
        ).fetchone()
    if not row:
        return None
    return row["source_name"], round(float(row["avg_h"]), 2)


def source_leaderboard(window: str = "all") -> List[Dict[str, Any]]:
    """
    Leaderboard grouped by stable source_id when present, else source_name.
    window: '7d' | '30d' | '90d' | 'all'
    Each horizon % is AVG of resolved only; also returns n_resolved per horizon.
    """
    hours = WINDOW_HOURS.get(window)
    cutoff = None
    if hours is not None:
        cutoff = _iso(datetime.now(timezone.utc) - timedelta(hours=hours))

    with _connect() as conn:
        if cutoff:
            sources = conn.execute(
                """
                SELECT
                    COALESCE(source_id, source_name) AS group_key,
                    MAX(source_name) AS source_name,
                    MAX(source_id) AS source_id,
                    COUNT(*) AS n,
                    AVG(hype_score) AS avg_hype,
                    AVG(btc_price_at_post) AS avg_entry
                FROM headlines
                WHERE published_at >= ?
                GROUP BY COALESCE(source_id, source_name)
                ORDER BY avg_hype DESC
                """,
                (cutoff,),
            ).fetchall()
            horiz = conn.execute(
                """
                SELECT
                    COALESCE(h.source_id, h.source_name) AS group_key,
                    hp.horizon,
                    AVG(hp.pct_change) AS avg_pct,
                    COUNT(*) AS n_resolved
                FROM horizon_prices hp
                JOIN headlines h ON h.id = hp.headline_id
                WHERE hp.status = 'resolved' AND h.published_at >= ?
                GROUP BY COALESCE(h.source_id, h.source_name), hp.horizon
                """,
                (cutoff,),
            ).fetchall()
        else:
            sources = conn.execute(
                """
                SELECT
                    COALESCE(source_id, source_name) AS group_key,
                    MAX(source_name) AS source_name,
                    MAX(source_id) AS source_id,
                    COUNT(*) AS n,
                    AVG(hype_score) AS avg_hype,
                    AVG(btc_price_at_post) AS avg_entry
                FROM headlines
                GROUP BY COALESCE(source_id, source_name)
                ORDER BY avg_hype DESC
                """
            ).fetchall()
            horiz = conn.execute(
                """
                SELECT
                    COALESCE(h.source_id, h.source_name) AS group_key,
                    hp.horizon,
                    AVG(hp.pct_change) AS avg_pct,
                    COUNT(*) AS n_resolved
                FROM horizon_prices hp
                JOIN headlines h ON h.id = hp.headline_id
                WHERE hp.status = 'resolved'
                GROUP BY COALESCE(h.source_id, h.source_name), hp.horizon
                """
            ).fetchall()

    horiz_map: Dict[str, Dict[str, Any]] = {}
    for r in horiz:
        key = r["group_key"]
        horiz_map.setdefault(key, {})[r["horizon"]] = {
            "avg_pct": round(float(r["avg_pct"]), 2),
            "n": int(r["n_resolved"]),
        }

    out = []
    for s in sources:
        key = s["group_key"]
        entry = {
            "source": s["source_name"],
            "source_id": s["source_id"],
            "n": int(s["n"]),
            "avg_hype": round(float(s["avg_hype"]), 2),
            "avg_entry": round(float(s["avg_entry"]), 2) if s["avg_entry"] else None,
        }
        for h in ("24h", "7d", "14d", "30d"):
            info = horiz_map.get(key, {}).get(h)
            if info:
                entry[f"acc_{h}"] = info["avg_pct"]
                entry[f"n_{h}"] = info["n"]
            else:
                entry[f"acc_{h}"] = None
                entry[f"n_{h}"] = 0
        out.append(entry)
    return out


def headlines_for_source(
    source_name: str,
    limit: int = 100,
    source_id: Optional[str] = None,
    window: str = "all",
) -> List[Dict[str, Any]]:
    hours = WINDOW_HOURS.get(window)
    cutoff = None
    if hours is not None:
        cutoff = _iso(datetime.now(timezone.utc) - timedelta(hours=hours))

    with _connect() as conn:
        if source_id:
            if cutoff:
                rows = conn.execute(
                    """
                    SELECT h.id, h.title, h.url, h.category, h.published_at,
                           h.hype_score, h.btc_price_at_post, h.source_type, h.source_id
                    FROM headlines h
                    WHERE h.source_id = ? AND h.published_at >= ?
                    ORDER BY h.published_at DESC
                    LIMIT ?
                    """,
                    (source_id, cutoff, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT h.id, h.title, h.url, h.category, h.published_at,
                           h.hype_score, h.btc_price_at_post, h.source_type, h.source_id
                    FROM headlines h
                    WHERE h.source_id = ?
                    ORDER BY h.published_at DESC
                    LIMIT ?
                    """,
                    (source_id, limit),
                ).fetchall()
        else:
            if cutoff:
                rows = conn.execute(
                    """
                    SELECT h.id, h.title, h.url, h.category, h.published_at,
                           h.hype_score, h.btc_price_at_post, h.source_type, h.source_id
                    FROM headlines h
                    WHERE h.source_name = ? AND h.published_at >= ?
                    ORDER BY h.published_at DESC
                    LIMIT ?
                    """,
                    (source_name, cutoff, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT h.id, h.title, h.url, h.category, h.published_at,
                           h.hype_score, h.btc_price_at_post, h.source_type, h.source_id
                    FROM headlines h
                    WHERE h.source_name = ?
                    ORDER BY h.published_at DESC
                    LIMIT ?
                    """,
                    (source_name, limit),
                ).fetchall()

        out = []
        for r in rows:
            item = dict(r)
            hrows = conn.execute(
                """
                SELECT horizon, btc_price, pct_change, status
                FROM horizon_prices
                WHERE headline_id = ?
                """,
                (r["id"],),
            ).fetchall()
            for hr in hrows:
                item[f"{hr['horizon']}_price"] = hr["btc_price"]
                item[f"{hr['horizon']}_pct"] = hr["pct_change"]
                item[f"{hr['horizon']}_status"] = hr["status"]
            out.append(item)
    return out


def recent_headlines(hours: int = 24 * 7, limit: int = 500) -> List[Dict[str, Any]]:
    cutoff = _iso(datetime.now(timezone.utc) - timedelta(hours=hours))
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT id, source_name, source_type, title, url, category,
                   published_at, hype_score, btc_price_at_post, source_id
            FROM headlines
            WHERE published_at >= ?
            ORDER BY published_at DESC
            LIMIT ?
            """,
            (cutoff, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def best_backtest_summary() -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT hp.horizon,
                   AVG(hp.pct_change) AS avg_pct,
                   COUNT(*) AS n
            FROM horizon_prices hp
            JOIN headlines h ON h.id = hp.headline_id
            WHERE hp.status = 'resolved' AND h.hype_score >= 5.0
            GROUP BY hp.horizon
            HAVING n >= 3
            ORDER BY avg_pct DESC
            """
        ).fetchall()
    if not rows:
        return None
    best = rows[0]
    return {
        "horizon": best["horizon"],
        "avg_pct": round(float(best["avg_pct"]), 2),
        "n": int(best["n"]),
    }
