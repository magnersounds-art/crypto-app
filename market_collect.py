"""
market_collect.py — Fetch + persist Binance market data (klines, aggTrades, depth).

Uses binance_gate for rate limits and market_store for persistence.
Designed so Home page can call lightweight "ensure recent" helpers without blocking.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Tuple

import binance_gate
import market_store as store

logger = logging.getLogger(__name__)

SYMBOL = "BTCUSDT"


def fetch_and_store_klines(
    interval: str,
    limit: int = 500,
    symbol: str = SYMBOL,
) -> Dict[str, Any]:
    """Pull klines from Binance, upsert into SQLite, return coverage + rows written."""
    try:
        rows = binance_gate.request(
            "/api/v3/klines",
            {"symbol": symbol, "interval": interval, "limit": limit},
        )
    except binance_gate.BinanceError as e:
        logger.warning("klines fetch failed: %s", e)
        return {"ok": False, "error": str(e), "written": 0, "coverage": store.kline_coverage(symbol, interval)}

    if not isinstance(rows, list):
        return {"ok": False, "error": "bad response", "written": 0, "coverage": store.kline_coverage(symbol, interval)}

    written = store.upsert_klines(symbol, interval, rows)
    cov = store.kline_coverage(symbol, interval)
    return {"ok": True, "written": written, "coverage": cov, "rows": rows}


def backfill_kline_gaps(
    interval: str,
    symbol: str = SYMBOL,
    max_requests: int = 5,
) -> Dict[str, Any]:
    """Detect gaps in stored klines and attempt limited backfill."""
    step = store.INTERVAL_MS.get(interval)
    if not step:
        return {"ok": False, "error": f"unknown interval {interval}", "filled": 0}

    gaps = store.find_kline_gaps(symbol, interval, step)
    if not gaps:
        return {"ok": True, "gaps_found": 0, "filled": 0, "requests_used": 0, "message": "no gaps"}


    filled = 0
    requests_used = 0
    for gap_start, gap_end in gaps[:max_requests]:
        if requests_used >= max_requests:
            break
        # Binance klines: startTime / endTime
        try:
            rows = binance_gate.request(
                "/api/v3/klines",
                {
                    "symbol": symbol,
                    "interval": interval,
                    "startTime": gap_start,
                    "endTime": gap_end - 1,
                    "limit": 1000,
                },
            )
            requests_used += 1
            if isinstance(rows, list) and rows:
                filled += store.upsert_klines(symbol, interval, rows)
        except binance_gate.BinanceError as e:
            logger.warning("gap backfill failed %s-%s: %s", gap_start, gap_end, e)
            break

    return {
        "ok": True,
        "gaps_found": len(gaps),
        "filled": filled,
        "requests_used": requests_used,
        "coverage": store.kline_coverage(symbol, interval),
    }


def fetch_and_store_agg_trades(
    symbol: str = SYMBOL,
    limit: int = 1000,
    start_ms: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Fetch recent aggregate trades and store.
    Binance returns up to 1000 per call. For longer windows, paginate with fromId.
    """
    params: Dict[str, Any] = {"symbol": symbol, "limit": min(limit, 1000)}
    if start_ms is not None:
        params["startTime"] = start_ms

    try:
        trades = binance_gate.request("/api/v3/aggTrades", params)
    except binance_gate.BinanceError as e:
        logger.warning("aggTrades fetch failed: %s", e)
        return {
            "ok": False,
            "error": str(e),
            "written": 0,
            "coverage": store.agg_trade_coverage(symbol),
        }

    if not isinstance(trades, list):
        return {"ok": False, "error": "bad response", "written": 0, "coverage": store.agg_trade_coverage(symbol)}

    written = store.upsert_agg_trades(symbol, trades)
    cov = store.agg_trade_coverage(symbol)
    return {
        "ok": True,
        "written": written,
        "fetched": len(trades),
        "coverage": cov,
        "trades": trades,  # raw for immediate VP calc
    }


def fetch_recent_agg_trades_window(
    symbol: str = SYMBOL,
    target_count: int = 3000,
) -> Dict[str, Any]:
    """
    Pull multiple pages of recent aggTrades (newest first via successive fromId walking backward is hard;
    we walk forward from oldest of last batch by using endTime / startTime).

    Practical approach: get latest 1000, then request earlier windows by startTime/endTime
    derived from the oldest trade we have, until target_count or API limit.
    """
    all_trades: List[dict] = []
    seen_ids = set()

    # first page: most recent
    r = fetch_and_store_agg_trades(symbol=symbol, limit=1000)
    if not r.get("ok"):
        return r
    batch = r.get("trades") or []
    for t in batch:
        aid = t.get("a")
        if aid not in seen_ids:
            seen_ids.add(aid)
            all_trades.append(t)

    pages = 1
    while len(all_trades) < target_count and pages < 8:
        if not all_trades:
            break
        oldest_ms = min(int(t["T"]) for t in all_trades)
        # fetch trades ending just before oldest
        try:
            trades = binance_gate.request(
                "/api/v3/aggTrades",
                {
                    "symbol": symbol,
                    "endTime": oldest_ms - 1,
                    "limit": 1000,
                },
            )
        except binance_gate.BinanceError as e:
            logger.warning("aggTrades page failed: %s", e)
            break
        pages += 1
        if not isinstance(trades, list) or not trades:
            break
        store.upsert_agg_trades(symbol, trades)
        new = 0
        for t in trades:
            aid = t.get("a")
            if aid not in seen_ids:
                seen_ids.add(aid)
                all_trades.append(t)
                new += 1
        if new == 0:
            break

    all_trades.sort(key=lambda t: int(t["T"]))
    cov = store.agg_trade_coverage(symbol)
    return {
        "ok": True,
        "fetched": len(all_trades),
        "pages": pages,
        "coverage": cov,
        "trades": all_trades,
    }


def fetch_and_store_depth(
    symbol: str = SYMBOL,
    limit: int = 100,
) -> Dict[str, Any]:
    """Snapshot order book, persist, prune old snapshots."""
    try:
        data = binance_gate.request(
            "/api/v3/depth",
            {"symbol": symbol, "limit": limit},
        )
    except binance_gate.BinanceError as e:
        logger.warning("depth fetch failed: %s", e)
        return {"ok": False, "error": str(e)}

    if not isinstance(data, dict) or "bids" not in data or "asks" not in data:
        return {"ok": False, "error": "bad depth response"}

    def _parse_side(side):
        out = []
        for level in side:
            try:
                out.append([float(level[0]), float(level[1])])
            except (TypeError, ValueError, IndexError):
                continue
        return out

    bids = _parse_side(data["bids"])
    asks = _parse_side(data["asks"])
    ts_ms = int(time.time() * 1000)
    last_id = data.get("lastUpdateId")
    snap_id = store.save_depth_snapshot(symbol, ts_ms, last_id, bids, asks)
    store.prune_old_depth(symbol, keep=120)

    return {
        "ok": True,
        "ts_ms": ts_ms,
        "last_update_id": last_id,
        "snapshot_id": snap_id,
        "bids": bids,
        "asks": asks,
        "n_bids": len(bids),
        "n_asks": len(asks),
    }


def _store_fresh(symbol: str, max_age_ms: int) -> Dict[str, Any]:
    """Return trades from store if last trade is newer than max_age_ms."""
    cov = store.agg_trade_coverage(symbol)
    last = cov.get("last_ms")
    now = int(time.time() * 1000)
    if last and (now - last) <= max_age_ms and (cov.get("count") or 0) >= 200:
        trades = store.get_agg_trades(symbol, limit=5000)
        return {
            "ok": True,
            "fetched": len(trades),
            "pages": 0,
            "coverage": cov,
            "trades": [
                {
                    "a": t["agg_id"], "p": str(t["price"]), "q": str(t["qty"]),
                    "f": t["first_id"], "l": t["last_id"], "T": t["time_ms"],
                    "m": bool(t["is_buyer_maker"]),
                }
                for t in trades
            ],
            "from_store": True,
        }
    return {"ok": False}


def ensure_recent_data(
    symbol: str = SYMBOL,
    kline_intervals: Optional[List[str]] = None,
    *,
    light: bool = True,
) -> Dict[str, Any]:
    """
    Refresh used by analysis path.

    light=True (default, for Home):
      - Prefer store if aggTrades are < 3 min old
      - One page of aggTrades max if refresh needed
      - One depth snapshot
      - Skip multi-page trade walks and gap backfill (those are for background)

    light=False (deeper collect):
      - Multi-page aggTrades (~3k)
      - Gap backfill (capped)
    """
    kline_intervals = kline_intervals or ["1d", "4h"]
    out: Dict[str, Any] = {"symbol": symbol, "klines": {}, "agg": None, "depth": None, "light": light}

    for iv in kline_intervals:
        limit = 500 if iv == "1d" else 200
        step = store.INTERVAL_MS.get(iv, 86_400_000)
        cov = store.kline_coverage(symbol, iv)
        last = cov.get("last_ms")
        now_ms = int(time.time() * 1000)
        # Network refresh only if store empty/stale; light path reuses store within one interval
        need_net = (not last) or (now_ms - last > step) or (cov.get("count") or 0) < 20
        if need_net or not light:
            out["klines"][iv] = fetch_and_store_klines(iv, limit=limit, symbol=symbol)
        else:
            rows = store.get_klines(symbol, iv, limit=limit)
            raw = [
                [r["open_time"], r["open"], r["high"], r["low"], r["close"], r["volume"],
                 r.get("close_time"), r.get("quote_volume"), r.get("trades")]
                for r in rows
            ]
            out["klines"][iv] = {
                "ok": True, "written": 0, "coverage": cov, "rows": raw, "from_store": True,
            }
        if not light:
            try:
                out["klines"][iv]["backfill"] = backfill_kline_gaps(iv, symbol=symbol, max_requests=2)
            except Exception as e:
                out["klines"][iv]["backfill"] = {"ok": False, "error": str(e)}

    if light:
        cached = _store_fresh(symbol, max_age_ms=180_000)  # 3 minutes
        if cached.get("ok"):
            out["agg"] = cached
        else:
            # single page only — do not walk history on the Home path
            out["agg"] = fetch_and_store_agg_trades(symbol=symbol, limit=1000)
    else:
        out["agg"] = fetch_recent_agg_trades_window(symbol=symbol, target_count=3000)

    # Depth: reuse snapshot < 60s old on light path
    if light:
        snaps = store.get_depth_snapshots(symbol, limit=1)
        if snaps and (int(time.time() * 1000) - snaps[0]["ts_ms"]) < 60_000:
            out["depth"] = {
                "ok": True,
                "ts_ms": snaps[0]["ts_ms"],
                "last_update_id": snaps[0].get("last_update_id"),
                "snapshot_id": snaps[0].get("id"),
                "bids": snaps[0]["bids"],
                "asks": snaps[0]["asks"],
                "n_bids": len(snaps[0]["bids"]),
                "n_asks": len(snaps[0]["asks"]),
                "from_store": True,
            }
        else:
            out["depth"] = fetch_and_store_depth(symbol=symbol, limit=100)
    else:
        out["depth"] = fetch_and_store_depth(symbol=symbol, limit=100)
    return out



def deep_collect(symbol: str = SYMBOL) -> Dict[str, Any]:
    """Explicit deeper collection (background / manual). Not used on Home critical path."""
    return ensure_recent_data(symbol=symbol, light=False)

