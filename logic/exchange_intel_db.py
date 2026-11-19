"""
SQLite persistence for Exchange Intelligence.

Stores timestamped snapshots of funding, open interest, long/short ratios,
order-book depth summaries and liquidation events. Designed for additive
growth and deduplication so page loads can safely attempt collection without
flooding the DB.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
# Project-local DB; journal_mode DELETE is more portable than WAL on some mounts.
DB_PATH = BASE_DIR / "exchange_intel.db"

# Minimum seconds between identical-key snapshots (avoids spam on rapid reloads)
MIN_SNAPSHOT_INTERVAL_SEC = {
    "funding": 240,
    "open_interest": 240,
    "long_short": 300,
    "orderbook": 180,
    "liquidation": 60,
}


def _connect() -> sqlite3.Connection:
    import time as _time
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    last_err: Exception | None = None
    for attempt in range(5):
        try:
            conn = sqlite3.connect(str(DB_PATH), timeout=30)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA journal_mode=DELETE;")
            except sqlite3.Error:
                pass
            try:
                conn.execute("PRAGMA synchronous=NORMAL;")
            except sqlite3.Error:
                pass
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.execute("PRAGMA busy_timeout=30000;")
            return conn
        except sqlite3.Error as e:
            last_err = e
            _time.sleep(0.05 * (attempt + 1))
    raise last_err  # type: ignore[misc]


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS funding_snapshots (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                exchange        TEXT NOT NULL,
                symbol          TEXT NOT NULL,
                funding_rate    REAL,
                mark_price      REAL,
                index_price     REAL,
                next_funding_ts TEXT,
                collected_at    TEXT NOT NULL,
                UNIQUE(exchange, symbol, collected_at)
            );
            CREATE INDEX IF NOT EXISTS idx_funding_ex_sym_ts
                ON funding_snapshots(exchange, symbol, collected_at);

            CREATE TABLE IF NOT EXISTS oi_snapshots (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                exchange        TEXT NOT NULL,
                symbol          TEXT NOT NULL,
                open_interest   REAL,
                open_interest_usd REAL,
                mark_price      REAL,
                collected_at    TEXT NOT NULL,
                UNIQUE(exchange, symbol, collected_at)
            );
            CREATE INDEX IF NOT EXISTS idx_oi_ex_sym_ts
                ON oi_snapshots(exchange, symbol, collected_at);

            CREATE TABLE IF NOT EXISTS long_short_snapshots (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                exchange        TEXT NOT NULL,
                symbol          TEXT NOT NULL,
                long_ratio      REAL,
                short_ratio     REAL,
                long_short_ratio REAL,
                ratio_type      TEXT,
                collected_at    TEXT NOT NULL,
                UNIQUE(exchange, symbol, ratio_type, collected_at)
            );
            CREATE INDEX IF NOT EXISTS idx_ls_ex_sym_ts
                ON long_short_snapshots(exchange, symbol, collected_at);

            CREATE TABLE IF NOT EXISTS orderbook_snapshots (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                exchange        TEXT NOT NULL,
                symbol          TEXT NOT NULL,
                mid_price       REAL,
                bid_depth_usd   REAL,
                ask_depth_usd   REAL,
                bid_levels      INTEGER,
                ask_levels      INTEGER,
                imbalance       REAL,
                raw_summary     TEXT,
                collected_at    TEXT NOT NULL,
                UNIQUE(exchange, symbol, collected_at)
            );
            CREATE INDEX IF NOT EXISTS idx_ob_ex_sym_ts
                ON orderbook_snapshots(exchange, symbol, collected_at);

            CREATE TABLE IF NOT EXISTS liquidation_events (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                exchange        TEXT NOT NULL,
                symbol          TEXT NOT NULL,
                side            TEXT,
                price           REAL,
                quantity        REAL,
                notional_usd    REAL,
                event_time      TEXT,
                collected_at    TEXT NOT NULL,
                UNIQUE(exchange, symbol, event_time, side, price, quantity)
            );
            CREATE INDEX IF NOT EXISTS idx_liq_ex_sym_ts
                ON liquidation_events(exchange, symbol, event_time);

            CREATE TABLE IF NOT EXISTS collection_log (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                exchange        TEXT NOT NULL,
                metric          TEXT NOT NULL,
                status          TEXT NOT NULL,
                detail          TEXT,
                collected_at    TEXT NOT NULL
            );
            """
        )


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _recent_enough(conn: sqlite3.Connection, table: str, exchange: str, symbol: str,
                   interval_sec: int, extra_where: str = "", extra_params: tuple = ()) -> bool:
    """True if a row exists within interval_sec for this key."""
    sql = f"""
        SELECT collected_at FROM {table}
        WHERE exchange = ? AND symbol = ? {extra_where}
        ORDER BY collected_at DESC LIMIT 1
    """
    row = conn.execute(sql, (exchange, symbol) + extra_params).fetchone()
    if not row:
        return False
    try:
        last = datetime.strptime(row["collected_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - last).total_seconds() < interval_sec
    except Exception:
        return False


def log_collection(exchange: str, metric: str, status: str, detail: str = "") -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO collection_log (exchange, metric, status, detail, collected_at) VALUES (?,?,?,?,?)",
            (exchange, metric, status, detail[:500], _now_iso()),
        )


def insert_funding(rows: List[Dict[str, Any]]) -> int:
    """Insert funding snapshots; skip if too recent for same exchange+symbol."""
    if not rows:
        return 0
    inserted = 0
    with _connect() as conn:
        for r in rows:
            ex, sym = r["exchange"], r["symbol"]
            if _recent_enough(conn, "funding_snapshots", ex, sym, MIN_SNAPSHOT_INTERVAL_SEC["funding"]):
                continue
            try:
                conn.execute(
                    """INSERT OR IGNORE INTO funding_snapshots
                       (exchange, symbol, funding_rate, mark_price, index_price, next_funding_ts, collected_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (
                        ex, sym,
                        r.get("funding_rate"),
                        r.get("mark_price"),
                        r.get("index_price"),
                        r.get("next_funding_ts"),
                        r.get("collected_at") or _now_iso(),
                    ),
                )
                inserted += 1
            except Exception as e:
                logger.warning("funding insert %s %s: %s", ex, sym, e)
    return inserted


def insert_oi(rows: List[Dict[str, Any]]) -> int:
    if not rows:
        return 0
    inserted = 0
    with _connect() as conn:
        for r in rows:
            ex, sym = r["exchange"], r["symbol"]
            if _recent_enough(conn, "oi_snapshots", ex, sym, MIN_SNAPSHOT_INTERVAL_SEC["open_interest"]):
                continue
            try:
                conn.execute(
                    """INSERT OR IGNORE INTO oi_snapshots
                       (exchange, symbol, open_interest, open_interest_usd, mark_price, collected_at)
                       VALUES (?,?,?,?,?,?)""",
                    (
                        ex, sym,
                        r.get("open_interest"),
                        r.get("open_interest_usd"),
                        r.get("mark_price"),
                        r.get("collected_at") or _now_iso(),
                    ),
                )
                inserted += 1
            except Exception as e:
                logger.warning("oi insert %s %s: %s", ex, sym, e)
    return inserted


def insert_long_short(rows: List[Dict[str, Any]]) -> int:
    if not rows:
        return 0
    inserted = 0
    with _connect() as conn:
        for r in rows:
            ex, sym = r["exchange"], r["symbol"]
            rtype = r.get("ratio_type") or "accounts"
            if _recent_enough(conn, "long_short_snapshots", ex, sym,
                              MIN_SNAPSHOT_INTERVAL_SEC["long_short"],
                              "AND ratio_type = ?", (rtype,)):
                continue
            try:
                conn.execute(
                    """INSERT OR IGNORE INTO long_short_snapshots
                       (exchange, symbol, long_ratio, short_ratio, long_short_ratio, ratio_type, collected_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (
                        ex, sym,
                        r.get("long_ratio"),
                        r.get("short_ratio"),
                        r.get("long_short_ratio"),
                        rtype,
                        r.get("collected_at") or _now_iso(),
                    ),
                )
                inserted += 1
            except Exception as e:
                logger.warning("ls insert %s %s: %s", ex, sym, e)
    return inserted


def insert_orderbook(rows: List[Dict[str, Any]]) -> int:
    if not rows:
        return 0
    inserted = 0
    with _connect() as conn:
        for r in rows:
            ex, sym = r["exchange"], r["symbol"]
            if _recent_enough(conn, "orderbook_snapshots", ex, sym, MIN_SNAPSHOT_INTERVAL_SEC["orderbook"]):
                continue
            try:
                raw = r.get("raw_summary")
                if isinstance(raw, (dict, list)):
                    raw = json.dumps(raw)
                conn.execute(
                    """INSERT OR IGNORE INTO orderbook_snapshots
                       (exchange, symbol, mid_price, bid_depth_usd, ask_depth_usd,
                        bid_levels, ask_levels, imbalance, raw_summary, collected_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        ex, sym,
                        r.get("mid_price"),
                        r.get("bid_depth_usd"),
                        r.get("ask_depth_usd"),
                        r.get("bid_levels"),
                        r.get("ask_levels"),
                        r.get("imbalance"),
                        raw,
                        r.get("collected_at") or _now_iso(),
                    ),
                )
                inserted += 1
            except Exception as e:
                logger.warning("ob insert %s %s: %s", ex, sym, e)
    return inserted


def insert_liquidations(rows: List[Dict[str, Any]]) -> int:
    if not rows:
        return 0
    inserted = 0
    with _connect() as conn:
        for r in rows:
            try:
                conn.execute(
                    """INSERT OR IGNORE INTO liquidation_events
                       (exchange, symbol, side, price, quantity, notional_usd, event_time, collected_at)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        r["exchange"], r["symbol"],
                        r.get("side"),
                        r.get("price"),
                        r.get("quantity"),
                        r.get("notional_usd"),
                        r.get("event_time"),
                        r.get("collected_at") or _now_iso(),
                    ),
                )
                if conn.total_changes:
                    inserted += 1
            except Exception as e:
                logger.warning("liq insert: %s", e)
    return inserted


def latest_funding(symbol: Optional[str] = None) -> List[Dict[str, Any]]:
    with _connect() as conn:
        if symbol:
            rows = conn.execute(
                """
                SELECT f.* FROM funding_snapshots f
                INNER JOIN (
                    SELECT exchange, symbol, MAX(collected_at) AS mx
                    FROM funding_snapshots WHERE symbol = ?
                    GROUP BY exchange, symbol
                ) t ON f.exchange = t.exchange AND f.symbol = t.symbol AND f.collected_at = t.mx
                ORDER BY f.exchange
                """,
                (symbol,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT f.* FROM funding_snapshots f
                INNER JOIN (
                    SELECT exchange, symbol, MAX(collected_at) AS mx
                    FROM funding_snapshots GROUP BY exchange, symbol
                ) t ON f.exchange = t.exchange AND f.symbol = t.symbol AND f.collected_at = t.mx
                ORDER BY f.symbol, f.exchange
                """
            ).fetchall()
        return [dict(r) for r in rows]


def latest_oi(symbol: Optional[str] = None) -> List[Dict[str, Any]]:
    with _connect() as conn:
        if symbol:
            rows = conn.execute(
                """
                SELECT o.* FROM oi_snapshots o
                INNER JOIN (
                    SELECT exchange, symbol, MAX(collected_at) AS mx
                    FROM oi_snapshots WHERE symbol = ?
                    GROUP BY exchange, symbol
                ) t ON o.exchange = t.exchange AND o.symbol = t.symbol AND o.collected_at = t.mx
                ORDER BY o.exchange
                """,
                (symbol,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT o.* FROM oi_snapshots o
                INNER JOIN (
                    SELECT exchange, symbol, MAX(collected_at) AS mx
                    FROM oi_snapshots GROUP BY exchange, symbol
                ) t ON o.exchange = t.exchange AND o.symbol = t.symbol AND o.collected_at = t.mx
                ORDER BY o.symbol, o.exchange
                """
            ).fetchall()
        return [dict(r) for r in rows]


def latest_long_short(symbol: Optional[str] = None) -> List[Dict[str, Any]]:
    with _connect() as conn:
        if symbol:
            rows = conn.execute(
                """
                SELECT l.* FROM long_short_snapshots l
                INNER JOIN (
                    SELECT exchange, symbol, ratio_type, MAX(collected_at) AS mx
                    FROM long_short_snapshots WHERE symbol = ?
                    GROUP BY exchange, symbol, ratio_type
                ) t ON l.exchange = t.exchange AND l.symbol = t.symbol
                   AND l.ratio_type = t.ratio_type AND l.collected_at = t.mx
                ORDER BY l.exchange
                """,
                (symbol,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT l.* FROM long_short_snapshots l
                INNER JOIN (
                    SELECT exchange, symbol, ratio_type, MAX(collected_at) AS mx
                    FROM long_short_snapshots
                    GROUP BY exchange, symbol, ratio_type
                ) t ON l.exchange = t.exchange AND l.symbol = t.symbol
                   AND l.ratio_type = t.ratio_type AND l.collected_at = t.mx
                ORDER BY l.symbol, l.exchange
                """
            ).fetchall()
        return [dict(r) for r in rows]


def latest_orderbook(symbol: Optional[str] = None) -> List[Dict[str, Any]]:
    with _connect() as conn:
        if symbol:
            rows = conn.execute(
                """
                SELECT o.* FROM orderbook_snapshots o
                INNER JOIN (
                    SELECT exchange, symbol, MAX(collected_at) AS mx
                    FROM orderbook_snapshots WHERE symbol = ?
                    GROUP BY exchange, symbol
                ) t ON o.exchange = t.exchange AND o.symbol = t.symbol AND o.collected_at = t.mx
                ORDER BY o.exchange
                """,
                (symbol,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT o.* FROM orderbook_snapshots o
                INNER JOIN (
                    SELECT exchange, symbol, MAX(collected_at) AS mx
                    FROM orderbook_snapshots GROUP BY exchange, symbol
                ) t ON o.exchange = t.exchange AND o.symbol = t.symbol AND o.collected_at = t.mx
                ORDER BY o.symbol, o.exchange
                """
            ).fetchall()
        return [dict(r) for r in rows]


def oi_history(exchange: str, symbol: str, hours: int = 168) -> List[Dict[str, Any]]:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _connect() as conn:
        rows = conn.execute(
            """SELECT * FROM oi_snapshots
               WHERE exchange = ? AND symbol = ? AND collected_at >= ?
               ORDER BY collected_at ASC""",
            (exchange, symbol, cutoff),
        ).fetchall()
        return [dict(r) for r in rows]


def funding_history(exchange: str, symbol: str, hours: int = 168) -> List[Dict[str, Any]]:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _connect() as conn:
        rows = conn.execute(
            """SELECT * FROM funding_snapshots
               WHERE exchange = ? AND symbol = ? AND collected_at >= ?
               ORDER BY collected_at ASC""",
            (exchange, symbol, cutoff),
        ).fetchall()
        return [dict(r) for r in rows]


def liquidations_recent(symbol: Optional[str] = None, hours: int = 24) -> List[Dict[str, Any]]:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _connect() as conn:
        if symbol:
            rows = conn.execute(
                """SELECT * FROM liquidation_events
                   WHERE symbol = ? AND COALESCE(event_time, collected_at) >= ?
                   ORDER BY COALESCE(event_time, collected_at) DESC LIMIT 200""",
                (symbol, cutoff),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT * FROM liquidation_events
                   WHERE COALESCE(event_time, collected_at) >= ?
                   ORDER BY COALESCE(event_time, collected_at) DESC LIMIT 200""",
                (cutoff,),
            ).fetchall()
        return [dict(r) for r in rows]


def snapshot_counts() -> Dict[str, int]:
    with _connect() as conn:
        return {
            "funding": conn.execute("SELECT COUNT(*) FROM funding_snapshots").fetchone()[0],
            "open_interest": conn.execute("SELECT COUNT(*) FROM oi_snapshots").fetchone()[0],
            "long_short": conn.execute("SELECT COUNT(*) FROM long_short_snapshots").fetchone()[0],
            "orderbook": conn.execute("SELECT COUNT(*) FROM orderbook_snapshots").fetchone()[0],
            "liquidations": conn.execute("SELECT COUNT(*) FROM liquidation_events").fetchone()[0],
        }


def oi_change(exchange: str, symbol: str, hours: float) -> Optional[Dict[str, Any]]:
    """Compare latest OI to closest snapshot at least `hours` ago."""
    with _connect() as conn:
        latest = conn.execute(
            """SELECT * FROM oi_snapshots WHERE exchange=? AND symbol=?
               ORDER BY collected_at DESC LIMIT 1""",
            (exchange, symbol),
        ).fetchone()
        if not latest:
            return None
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        older = conn.execute(
            """SELECT * FROM oi_snapshots WHERE exchange=? AND symbol=? AND collected_at <= ?
               ORDER BY collected_at DESC LIMIT 1""",
            (exchange, symbol, cutoff),
        ).fetchone()
        if not older:
            return None
        lo = dict(latest)
        oo = dict(older)
        base = oo.get("open_interest_usd") or oo.get("open_interest")
        cur = lo.get("open_interest_usd") or lo.get("open_interest")
        if base is None or cur is None or base == 0:
            return None
        pct = (cur - base) / base * 100.0
        return {
            "exchange": exchange,
            "symbol": symbol,
            "hours": hours,
            "from_usd": oo.get("open_interest_usd"),
            "to_usd": lo.get("open_interest_usd"),
            "from_oi": oo.get("open_interest"),
            "to_oi": lo.get("open_interest"),
            "pct_change": pct,
            "from_at": oo["collected_at"],
            "to_at": lo["collected_at"],
        }
