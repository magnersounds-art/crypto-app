"""
market_store.py — Persistent SQLite storage for candles, trade samples, order-book snapshots.

- Survives app restarts
- Deduplicates by primary key
- Gap detection + backfill helpers for klines
- Background-friendly; no Streamlit dependency
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Default DB path (next to this package / artifacts)
_DEFAULT_DB = os.environ.get(
    "CRYPTO_APP_MARKET_DB",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "market_data.db"),
)

_lock = threading.Lock()
_local = threading.local()


def _conn(db_path: Optional[str] = None) -> sqlite3.Connection:
    path = db_path or _DEFAULT_DB
    # one connection per thread
    key = path
    conns = getattr(_local, "conns", None)
    if conns is None:
        _local.conns = {}
        conns = _local.conns
    if key not in conns:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        c = sqlite3.connect(path, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        conns[key] = c
        _init_schema(c)
    return conns[key]


def _init_schema(c: sqlite3.Connection) -> None:
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS klines (
            symbol   TEXT NOT NULL,
            interval TEXT NOT NULL,
            open_time INTEGER NOT NULL,
            open REAL, high REAL, low REAL, close REAL,
            volume REAL,
            close_time INTEGER,
            quote_volume REAL,
            trades INTEGER,
            PRIMARY KEY (symbol, interval, open_time)
        );
        CREATE INDEX IF NOT EXISTS idx_klines_sym_int_time
            ON klines(symbol, interval, open_time);

        CREATE TABLE IF NOT EXISTS agg_trades (
            symbol TEXT NOT NULL,
            agg_id INTEGER NOT NULL,
            price REAL NOT NULL,
            qty REAL NOT NULL,
            first_id INTEGER,
            last_id INTEGER,
            time_ms INTEGER NOT NULL,
            is_buyer_maker INTEGER,
            PRIMARY KEY (symbol, agg_id)
        );
        CREATE INDEX IF NOT EXISTS idx_agg_time ON agg_trades(symbol, time_ms);

        CREATE TABLE IF NOT EXISTS depth_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            ts_ms INTEGER NOT NULL,
            last_update_id INTEGER,
            bids_json TEXT NOT NULL,
            asks_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_depth_sym_ts ON depth_snapshots(symbol, ts_ms);

        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        """
    )
    c.commit()


@contextmanager
def transaction(db_path: Optional[str] = None):
    c = _conn(db_path)
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise


# ── Klines ───────────────────────────────────────────────────────────────────

def upsert_klines(symbol: str, interval: str, rows: List[list], db_path: Optional[str] = None) -> int:
    """Insert/replace kline rows. Each row is Binance kline array. Returns rows written."""
    if not rows:
        return 0
    with transaction(db_path) as c:
        n = 0
        for r in rows:
            try:
                c.execute(
                    """
                    INSERT OR REPLACE INTO klines
                    (symbol, interval, open_time, open, high, low, close, volume,
                     close_time, quote_volume, trades)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        symbol, interval,
                        int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]),
                        int(r[6]) if len(r) > 6 else None,
                        float(r[7]) if len(r) > 7 else None,
                        int(r[8]) if len(r) > 8 else None,
                    ),
                )
                n += 1
            except (TypeError, ValueError, IndexError) as e:
                logger.warning("skip bad kline: %s", e)
        return n


def get_klines(
    symbol: str,
    interval: str,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
    limit: int = 1000,
    db_path: Optional[str] = None,
) -> List[dict]:
    """
    Candles for one symbol/interval, ALWAYS returned oldest -> newest.

    * No ``start_ms`` (the "recent candles" read, e.g. ``limit=500`` for the daily analysis):
      returns the NEWEST ``limit`` candles (at or before ``end_ms`` when given). Previously this
      returned the OLDEST ``limit`` rows, so once the store held more than ``limit`` candles the
      newest ones silently disappeared.
    * ``start_ms`` given (range / paging read): returns the FIRST ``limit`` candles at or after
      ``start_ms`` (optionally up to ``end_ms``) — unchanged behaviour.
    """
    q = "SELECT * FROM klines WHERE symbol=? AND interval=?"
    args: list = [symbol, interval]
    if start_ms is not None:
        q += " AND open_time >= ?"
        args.append(start_ms)
    if end_ms is not None:
        q += " AND open_time <= ?"
        args.append(end_ms)
    c = _conn(db_path)
    if start_ms is None:
        # newest `limit` rows (served by the (symbol, interval, open_time) primary key), then chronological
        rows = [dict(r) for r in c.execute(q + " ORDER BY open_time DESC LIMIT ?", args + [limit]).fetchall()]
        rows.reverse()
        return rows
    return [dict(r) for r in c.execute(q + " ORDER BY open_time ASC LIMIT ?", args + [limit]).fetchall()]


def kline_coverage(symbol: str, interval: str, db_path: Optional[str] = None) -> Dict[str, Any]:
    c = _conn(db_path)
    row = c.execute(
        """
        SELECT MIN(open_time) AS first_ms, MAX(open_time) AS last_ms, COUNT(*) AS n
        FROM klines WHERE symbol=? AND interval=?
        """,
        (symbol, interval),
    ).fetchone()
    return {
        "first_ms": row["first_ms"],
        "last_ms": row["last_ms"],
        "count": row["n"] or 0,
    }


def find_kline_gaps(
    symbol: str,
    interval: str,
    expected_step_ms: int,
    db_path: Optional[str] = None,
) -> List[Tuple[int, int]]:
    """
    Return list of (gap_start_ms, gap_end_ms) where candles are missing.
    gap_start is the open_time after which data is missing; gap_end is the next present open_time.
    """
    rows = get_klines(symbol, interval, limit=50000, db_path=db_path)
    if len(rows) < 2:
        return []
    gaps = []
    for i in range(1, len(rows)):
        prev = rows[i - 1]["open_time"]
        cur = rows[i]["open_time"]
        if cur - prev > expected_step_ms * 1.5:
            gaps.append((prev + expected_step_ms, cur))
    return gaps


# ── Agg trades ───────────────────────────────────────────────────────────────

def upsert_agg_trades(symbol: str, trades: List[dict], db_path: Optional[str] = None) -> int:
    """
    trades: list of dicts with keys a (aggId), p (price), q (qty), f, l, T (time), m (buyer maker)
    or raw Binance aggTrade objects.
    """
    if not trades:
        return 0
    with transaction(db_path) as c:
        n = 0
        for t in trades:
            try:
                if "a" in t:
                    agg_id = int(t["a"])
                    price = float(t["p"])
                    qty = float(t["q"])
                    first_id = int(t.get("f") or 0)
                    last_id = int(t.get("l") or 0)
                    time_ms = int(t["T"])
                    is_bm = 1 if t.get("m") else 0
                else:
                    agg_id = int(t["agg_id"])
                    price = float(t["price"])
                    qty = float(t["qty"])
                    first_id = int(t.get("first_id") or 0)
                    last_id = int(t.get("last_id") or 0)
                    time_ms = int(t["time_ms"])
                    is_bm = int(t.get("is_buyer_maker") or 0)
                c.execute(
                    """
                    INSERT OR IGNORE INTO agg_trades
                    (symbol, agg_id, price, qty, first_id, last_id, time_ms, is_buyer_maker)
                    VALUES (?,?,?,?,?,?,?,?)
                    """,
                    (symbol, agg_id, price, qty, first_id, last_id, time_ms, is_bm),
                )
                n += c.total_changes  # approximate; IGNORE may not increment
            except (TypeError, ValueError, KeyError) as e:
                logger.warning("skip bad agg trade: %s", e)
        # recount written via changes is messy with IGNORE; return attempted
        return len(trades)


def get_agg_trades(
    symbol: str,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
    limit: int = 5000,
    db_path: Optional[str] = None,
) -> List[dict]:
    q = "SELECT * FROM agg_trades WHERE symbol=?"
    args: list = [symbol]
    if start_ms is not None:
        q += " AND time_ms >= ?"
        args.append(start_ms)
    if end_ms is not None:
        q += " AND time_ms <= ?"
        args.append(end_ms)
    q += " ORDER BY time_ms ASC LIMIT ?"
    args.append(limit)
    c = _conn(db_path)
    return [dict(r) for r in c.execute(q, args).fetchall()]


def agg_trade_coverage(symbol: str, db_path: Optional[str] = None) -> Dict[str, Any]:
    c = _conn(db_path)
    row = c.execute(
        """
        SELECT MIN(time_ms) AS first_ms, MAX(time_ms) AS last_ms, COUNT(*) AS n,
               SUM(qty) AS total_qty
        FROM agg_trades WHERE symbol=?
        """,
        (symbol,),
    ).fetchone()
    return {
        "first_ms": row["first_ms"],
        "last_ms": row["last_ms"],
        "count": row["n"] or 0,
        "total_qty": row["total_qty"] or 0.0,
    }


# ── Depth snapshots ──────────────────────────────────────────────────────────

def save_depth_snapshot(
    symbol: str,
    ts_ms: int,
    last_update_id: Optional[int],
    bids: List[List[float]],
    asks: List[List[float]],
    db_path: Optional[str] = None,
) -> int:
    import json
    with transaction(db_path) as c:
        cur = c.execute(
            """
            INSERT INTO depth_snapshots (symbol, ts_ms, last_update_id, bids_json, asks_json)
            VALUES (?,?,?,?,?)
            """,
            (symbol, ts_ms, last_update_id, json.dumps(bids), json.dumps(asks)),
        )
        return int(cur.lastrowid)


def get_depth_snapshots(
    symbol: str,
    since_ms: Optional[int] = None,
    limit: int = 50,
    db_path: Optional[str] = None,
) -> List[dict]:
    import json
    q = "SELECT * FROM depth_snapshots WHERE symbol=?"
    args: list = [symbol]
    if since_ms is not None:
        q += " AND ts_ms >= ?"
        args.append(since_ms)
    q += " ORDER BY ts_ms DESC LIMIT ?"
    args.append(limit)
    c = _conn(db_path)
    out = []
    for r in c.execute(q, args).fetchall():
        d = dict(r)
        d["bids"] = json.loads(d.pop("bids_json"))
        d["asks"] = json.loads(d.pop("asks_json"))
        out.append(d)
    return out


def prune_old_depth(symbol: str, keep: int = 100, db_path: Optional[str] = None) -> int:
    """Keep only the newest `keep` snapshots for symbol."""
    with transaction(db_path) as c:
        row = c.execute(
            "SELECT id FROM depth_snapshots WHERE symbol=? ORDER BY ts_ms DESC LIMIT -1 OFFSET ?",
            (symbol, keep),
        ).fetchall()
        ids = [r["id"] for r in row]
        if not ids:
            return 0
        c.executemany("DELETE FROM depth_snapshots WHERE id=?", [(i,) for i in ids])
        return len(ids)


# ── Interval helpers ─────────────────────────────────────────────────────────

INTERVAL_MS = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}
