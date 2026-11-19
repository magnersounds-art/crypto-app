"""
alt_volume.py — stored per-coin daily volume history for the monitored altcoin basket (BTC/ETH excluded).

Data per coin: CoinGecko 24h total_volume (the same field the Home sector snapshot already uses), so
"current" and "30-day average" are on the same basis. History is stored daily in
<project>/data/alt_volume_history.json and is made of
  * live snapshots (today's value for every coin, taken from the Home sector data), and
  * CoinGecko /coins/{id}/market_chart daily total_volumes (real history, back-filled a few coins at a time).

The 30-day average for a coin needs at least MIN_DAYS completed days in the last 30; coins without that are
left out of BOTH the average and the comparison (never estimated). Coverage is reported so nothing is hidden.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

import cg_gate

logger = logging.getLogger(__name__)
STORE = Path(__file__).resolve().parent.parent / "data" / "alt_volume_history.json"
WINDOW = 30
MIN_DAYS = 25
KEEP_DAYS = 90
_LOCK = threading.RLock()
_RUNNING = threading.Event()


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _load() -> dict:
    try:
        if STORE.exists():
            d = json.loads(STORE.read_text())
            if isinstance(d, dict) and isinstance(d.get("coins"), dict):
                d.setdefault("meta", {})
                return d
    except Exception as e:
        logger.warning("alt_volume load failed: %s", e)
    return {"coins": {}, "meta": {}}


def _save(d: dict) -> None:
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
        for cid in d["coins"]:
            d["coins"][cid] = {k: v for k, v in d["coins"][cid].items() if k >= cutoff}
        tmp = STORE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d))
        tmp.replace(STORE)
    except Exception as e:
        logger.warning("alt_volume save failed: %s", e)


def _valid(x) -> Optional[float]:
    return float(x) if isinstance(x, (int, float)) and x == x and x >= 0 else None


def basket(sector_coins) -> List[dict]:
    return [c for c in (sector_coins or []) if c.get("id") not in ("bitcoin", "ethereum")]


def record_snapshot(sector_coins) -> None:
    """Store today's 24h volume for every basket coin (rewrites today's value only)."""
    with _LOCK:
        d = _load()
        t = _today()
        for c in basket(sector_coins):
            v = _valid(c.get("total_volume"))
            if v is not None and c.get("id"):
                d["coins"].setdefault(c["id"], {})[t] = v
        _save(d)


def _completed_days(hist: Dict[str, float]) -> List[float]:
    base = datetime.now(timezone.utc).date()
    days = [(base - timedelta(days=k)).strftime("%Y-%m-%d") for k in range(1, WINDOW + 1)]   # excludes today
    return [hist[k] for k in days if k in hist and _valid(hist[k]) is not None]


def stats(sector_coins) -> dict:
    """Aggregate from individual coins: combined mcap, combined 24h volume, 30d avg daily volume, % vs avg."""
    alts = basket(sector_coins)
    with _LOCK:
        d = _load()
    mcap = sum(_valid(c.get("market_cap")) or 0.0 for c in alts)
    n_mcap = sum(1 for c in alts if _valid(c.get("market_cap")) is not None)
    vol = sum(_valid(c.get("total_volume")) or 0.0 for c in alts)
    n_vol = sum(1 for c in alts if _valid(c.get("total_volume")) is not None)

    cur_m = avg_m = 0.0
    n_hist = 0
    for c in alts:
        cur = _valid(c.get("total_volume"))
        hist = _completed_days(d["coins"].get(c.get("id"), {}))
        if cur is None or len(hist) < MIN_DAYS:
            continue
        cur_m += cur
        avg_m += sum(hist) / len(hist)
        n_hist += 1
    ratio = (cur_m / avg_m) if n_hist and avg_m > 0 else None
    return {
        "mcap": mcap if n_mcap else None, "n_mcap": n_mcap,
        "vol_24h": vol if n_vol else None, "n_vol": n_vol,
        "vol_avg_30d": avg_m if n_hist else None,
        "vol_ratio_30d": round(ratio, 2) if ratio is not None else None,
        "vol_pct_vs_avg": round((ratio - 1.0) * 100, 1) if ratio is not None else None,
        "n_hist": n_hist, "n_total": len(alts),
    }


def coins_needing_history(sector_coins) -> List[str]:
    with _LOCK:
        d = _load()
    return [c["id"] for c in basket(sector_coins)
            if c.get("id") and len(_completed_days(d["coins"].get(c["id"], {}))) < MIN_DAYS]


def _fetch_coin(cid: str) -> Dict[str, float]:
    """One coin's daily 24h volumes via the shared CoinGecko gate (low priority: yields to the market-cap
    history backfill and shares the global rate-limit cool-down)."""
    payload = cg_gate.request(f"/coins/{cid}/market_chart",
                              {"vs_currency": "usd", "days": WINDOW + 2, "interval": "daily"},
                              low_priority=True)
    out = {}
    for ts, v in payload.get("total_volumes", []):
        out[datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%Y-%m-%d")] = float(v)
    return out


def backfill(sector_coins, sleep_s: float = 0.0, max_coins: int = 60) -> dict:
    """Back-fill real daily history for coins that lack it, one at a time through the shared CoinGecko gate
    (which paces requests and pauses everything on a rate-limit). One run at a time; a coin already stored is
    never fetched again; stops cleanly on a rate-limit and resumes where it left off next run."""
    res = {"fetched": 0, "errors": []}
    if _RUNNING.is_set():
        res["skipped"] = "already running"
        return res
    _RUNNING.set()
    try:
        with _LOCK:
            meta = _load()["meta"]
        if time.time() < float(meta.get("backoff_until", 0)):
            res["skipped"] = "backing off"
            return res
        for cid in coins_needing_history(sector_coins)[:max_coins]:
            try:
                series = _fetch_coin(cid)
            except cg_gate.RateLimited as e:
                res["errors"].append(f"{cid}: {e}")
                logger.warning("alt-volume backfill paused: %s", e)
                with _LOCK:
                    d = _load()
                    d["meta"]["backoff_until"] = max(e.retry_at, time.time() + 60)
                    _save(d)
                break
            except cg_gate.Deferred as e:
                res["skipped"] = "yielding to market-cap history"
                logger.info("alt-volume backfill yielding: %s", e)
                break
            except cg_gate.Unavailable as e:
                res["errors"].append(f"{cid}: {e}")
                logger.warning("alt-volume backfill: %s", e)
                with _LOCK:
                    d = _load()
                    d["meta"]["backoff_until"] = time.time() + 6 * 3600
                    _save(d)
                break
            except Exception as e:
                res["errors"].append(f"{cid}: {e}")
                logger.warning("alt-volume history %s failed: %s", cid, e)
                continue
            with _LOCK:
                d = _load()
                coin = d["coins"].setdefault(cid, {})
                today = _today()
                for day, v in series.items():
                    if day < today and day not in coin and _valid(v) is not None:
                        coin[day] = v
                _save(d)
            res["fetched"] += 1
    finally:
        _RUNNING.clear()
    return res
