"""
home_history.py — real, stored history for the Home Market Capitalisation / Dominance 7d & 30d comparisons.

Nothing here is estimated. A value is only shown if it was
  (a) recorded by this app from live Home data on that date ("snap"), or
  (b) returned by CoinGecko's historical endpoints for that date ("cg").
Missing days stay missing, and the UI shows "—" for them.

Store: <project>/data/home_history.json   {"days":  {"YYYY-MM-DD": {field: value, "_src": {field: "snap"|"cg"}}},
                                           "parts": {"stable": {coingecko_id: {"YYYY-MM-DD": mcap}}},
                                           "meta":  {"backfill": {metric: {status, http, error, fails, next_try, ...}}}}
Past days are frozen: only TODAY's entry is rewritten by live snapshots; backfill never overwrites a stored day.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional

import cg_gate

logger = logging.getLogger(__name__)
STORE = Path(__file__).resolve().parent.parent / "data" / "home_history.json"
KEEP_DAYS = 120
_LOCK = threading.RLock()

# CoinGecko ids for the same six stablecoins period_metrics sums (CoinPaprika ids there)
STABLE_CG = ("tether", "usd-coin", "dai", "first-digital-usd", "ethena-usde", "usds")
FIELDS = ("total_mcap", "btc_mcap", "eth_mcap", "stable_mcap", "total3_mcap",
          "btc_dom", "eth_dom", "stable_dom", "total3_dom")


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _load() -> dict:
    try:
        if STORE.exists():
            d = json.loads(STORE.read_text())
            if isinstance(d, dict) and isinstance(d.get("days"), dict):
                d.setdefault("meta", {})
                d.setdefault("parts", {})
                return d
    except Exception as e:
        logger.warning("home_history load failed: %s", e)
    return {"days": {}, "meta": {}, "parts": {}}


def _save(d: dict) -> None:
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
        d["days"] = {k: v for k, v in d["days"].items() if k >= cutoff}
        for cid, ser in (d.get("parts", {}).get("stable") or {}).items():
            d["parts"]["stable"][cid] = {k: v for k, v in ser.items() if k >= cutoff}
        tmp = STORE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d))
        tmp.replace(STORE)
    except Exception as e:
        logger.warning("home_history save failed: %s", e)


def _num(x) -> Optional[float]:
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def record_snapshot(values: Dict[str, Optional[float]]) -> None:
    """Record TODAY's live values (overwrites today's entry only; earlier days are never touched)."""
    with _LOCK:
        d = _load()
        day = d["days"].setdefault(_today(), {})
        src = day.setdefault("_src", {})
        for k in FIELDS:
            v = _num(values.get(k))
            if v is not None:
                day[k] = v
                src[k] = "snap"
        _save(d)


def _derive(entry: dict) -> dict:
    """Fill fields that follow arithmetically from stored ones (never from guesses)."""
    e = dict(entry)
    tot, b, et, st = (_num(e.get(k)) for k in ("total_mcap", "btc_mcap", "eth_mcap", "stable_mcap"))
    if tot and b is not None and et is not None and e.get("total3_mcap") is None:
        e["total3_mcap"] = max(0.0, tot - b - et)
    if tot:
        for mk, dk in (("btc_mcap", "btc_dom"), ("eth_mcap", "eth_dom"), ("stable_mcap", "stable_dom"),
                       ("total3_mcap", "total3_dom")):
            if e.get(dk) is None and _num(e.get(mk)) is not None:
                e[dk] = _num(e[mk]) / tot * 100.0
    return e


def get_day(days_ago: int, tolerance: int = 1) -> dict:
    """Stored values for the date `days_ago` back (±tolerance days if that exact day is absent)."""
    with _LOCK:
        d = _load()["days"]
    base = datetime.now(timezone.utc).date()
    for off in [0] + [s * k for k in range(1, tolerance + 1) for s in (1, -1)]:
        back = days_ago + off
        if back < 1:
            continue                               # never present today's value as history
        key = (base - timedelta(days=back)).strftime("%Y-%m-%d")
        if d.get(key):
            return _derive({k: v for k, v in d[key].items() if k != "_src"})
    return {}


def history_for_home() -> dict:
    return {"7d": get_day(7), "30d": get_day(30)}


def days_stored() -> int:
    with _LOCK:
        return len(_load()["days"])


# ── CoinGecko backfill (real historical data only) ─────────────────────────────────────────────
# Each downloadable series is its own "metric" with its own remembered status, so a failure never
# discards the others and the next run resumes exactly where it stopped:
#     btc_mcap · eth_mcap · stable:<id> (six stablecoins, stored separately) · total_mcap (global chart)
# A metric is only downloaded when the 7d / 30d lookups actually lack it, and only when its retry time
# has passed. Everything already stored is left alone (existing values are never overwritten).
WINDOW_DAYS = 45                                   # history requested per series (covers 30d lookups for weeks)
STABLE_KEYS = tuple(f"stable:{c}" for c in STABLE_CG)
KEYS = ("btc_mcap", "eth_mcap") + STABLE_KEYS + ("total_mcap",)
RETRY_DELAYS = (300, 900, 3600, 10800, 21600)      # after failure #1..#5+ : 5m, 15m, 1h, 3h, 6h
UNAVAILABLE_RETRY = 24 * 3600                      # API refused the request: try again tomorrow
MAX_ATTEMPTS = 3                                   # immediate attempts per metric per run
_RUN = threading.Lock()


def _label(key: str) -> str:
    return {"btc_mcap": "BTC market cap", "eth_mcap": "ETH market cap", "total_mcap": "Total market cap"}.get(
        key, "Stablecoin " + key.split(":", 1)[1] if key.startswith("stable:") else key)


def _near(series: dict, days_ago: int, tolerance: int = 1):
    base = datetime.now(timezone.utc).date()
    for off in [0] + [s * k for k in range(1, tolerance + 1) for s in (1, -1)]:
        back = days_ago + off
        if back < 1:
            continue
        v = series.get((base - timedelta(days=back)).strftime("%Y-%m-%d"))
        if v is not None:
            return v
    return None


def _field_series(d: dict, field: str) -> dict:
    return {day: e[field] for day, e in d["days"].items() if e.get(field) is not None}


def _covered(d: dict, key: str) -> bool:
    """True if the 7d AND 30d lookups already have this metric (so no download is needed)."""
    if key.startswith("stable:"):
        if all(_near(_field_series(d, "stable_mcap"), n) is not None for n in (7, 30)):
            return True                                  # the summed stablecoin figure is already there
        ser = (d["parts"].get("stable") or {}).get(key.split(":", 1)[1]) or {}
    else:
        ser = _field_series(d, key)
    return all(_near(ser, n) is not None for n in (7, 30))


def _meta(d: dict, key: str) -> dict:
    return d["meta"].setdefault("backfill", {}).setdefault(key, {})


def _is_due(d: dict, key: str, now: float) -> bool:
    return not _covered(d, key) and now >= float(_meta(d, key).get("next_try", 0))


def needs_backfill() -> bool:
    """True if at least one metric still lacks 7d/30d history AND is due for a (re)try."""
    with _LOCK:
        d = _load()
    now = time.time()
    return any(_is_due(d, k, now) for k in KEYS)


def _parse(payload, dotted: str) -> Dict[str, float]:
    arr = payload
    for part in dotted.split("."):
        arr = arr[part]
    out = {}
    for ts, v in arr:
        if v is None:
            continue
        out[datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%Y-%m-%d")] = float(v)   # last point of a day wins
    return out


def _request_for(key: str):
    if key == "total_mcap":
        return "/global/market_cap_chart", {"days": WINDOW_DAYS}, "market_cap_chart.market_cap"
    cid = {"btc_mcap": "bitcoin", "eth_mcap": "ethereum"}.get(key) or key.split(":", 1)[1]
    return f"/coins/{cid}/market_chart", {"vs_currency": "usd", "days": WINDOW_DAYS, "interval": "daily"}, "market_caps"


def _store_series(key: str, series: Dict[str, float]) -> int:
    """Persist one downloaded series. Never overwrites an existing value; today (live snapshot) is skipped."""
    today, n = _today(), 0
    with _LOCK:
        d = _load()
        if key.startswith("stable:"):
            part = d["parts"].setdefault("stable", {}).setdefault(key.split(":", 1)[1], {})
            for day, v in series.items():
                if day < today and v > 0 and day not in part:
                    part[day] = v
                    n += 1
            parts = d["parts"]["stable"]
            if all(c in parts for c in STABLE_CG):          # sum only the days where ALL six exist
                for day in set.intersection(*(set(parts[c]) for c in STABLE_CG)):
                    e = d["days"].setdefault(day, {})
                    if e.get("stable_mcap") is None:
                        e["stable_mcap"] = sum(parts[c][day] for c in STABLE_CG)
                        e.setdefault("_src", {})["stable_mcap"] = "cg"
        else:
            for day, v in series.items():
                if day < today and v > 0:
                    e = d["days"].setdefault(day, {})
                    if e.get(key) is None:
                        e[key] = v
                        e.setdefault("_src", {})[key] = "cg"
                        n += 1
        m = _meta(d, key)
        m.update({"status": "ok", "last_ok": time.time(), "last_attempt": time.time(), "error": None,
                  "http": None, "fails": 0, "next_try": 0, "days": len(series)})
        _save(d)
    return n


def _record_problem(key: str, status: str, error: str, http, next_try: float, count_fail: bool) -> None:
    with _LOCK:
        d = _load()
        m = _meta(d, key)
        m.update({"status": status, "error": error, "http": http, "last_attempt": time.time(), "next_try": next_try})
        if count_fail:
            m["fails"] = int(m.get("fails", 0)) + 1
        _save(d)


def _download(key: str) -> str:
    """Download one metric. Returns 'ok' | 'deferred' | 'unavailable' | 'failed'. Never raises."""
    path, params, dotted = _request_for(key)
    last_err = "unknown"
    for attempt in range(MAX_ATTEMPTS):
        try:
            series = _parse(cg_gate.request(path, params), dotted)
            if not series:
                raise cg_gate.HttpFailure(200, "response contained no data points")
            _store_series(key, series)
            return "ok"
        except cg_gate.RateLimited as e:
            last_err = str(e)
            if e.wait > cg_gate.MAX_INLINE_WAIT:       # long cool-down: stop trying now, resume later
                break
            continue                                    # short cool-down: the gate waits it out, then we retry
        except cg_gate.Unavailable as e:
            logger.warning("CoinGecko history %s: %s", key, e)
            _record_problem(key, "unavailable", str(e), e.http, time.time() + UNAVAILABLE_RETRY, True)
            return "unavailable"
        except (cg_gate.HttpFailure, cg_gate.NetworkFailure, KeyError, TypeError, ValueError) as e:
            last_err = str(e) or e.__class__.__name__
            logger.warning("CoinGecko history %s attempt %d/%d failed: %s", key, attempt + 1, MAX_ATTEMPTS, last_err)
            if attempt + 1 < MAX_ATTEMPTS:
                cg_gate._sleep(5 * (2 ** attempt))
                continue
            with _LOCK:
                fails = int(_meta(_load(), key).get("fails", 0))
            delay = RETRY_DELAYS[min(fails, len(RETRY_DELAYS) - 1)]
            _record_problem(key, "failed", last_err, getattr(e, "http", None), time.time() + delay, True)
            return "failed"
    # rate-limited and out of immediate attempts: remember, do NOT count as a failure, resume at the cool-down's end
    retry_at = max(cg_gate.blocked_until(), time.time() + 60)
    logger.warning("CoinGecko history %s deferred: %s (retry at %s UTC)", key, last_err,
                   datetime.fromtimestamp(retry_at, timezone.utc).strftime("%H:%M"))
    _record_problem(key, "deferred", last_err, 429, retry_at, False)
    return "deferred"


def backfill() -> dict:
    """Download whichever metrics still lack 7d/30d history and are due. Resumable: finished metrics are never
    re-downloaded, a failure is recorded and the loop carries on with the next metric."""
    result = {"downloaded": [], "failed": {}, "deferred": [], "unavailable": [], "skipped": None}
    if not _RUN.acquire(blocking=False):
        result["skipped"] = "already running"
        return result
    cg_gate.set_priority(True)                         # alt-volume backfill yields while this runs
    try:
        with _LOCK:
            d = _load()
        now = time.time()
        due = [k for k in KEYS if _is_due(d, k, now)]
        if not due:
            result["skipped"] = "nothing due"
            return result
        for key in due:
            outcome = _download(key)
            if outcome == "ok":
                result["downloaded"].append(key)
            elif outcome == "deferred":
                result["deferred"].append(key)
            elif outcome == "unavailable":
                result["unavailable"].append(key)
            else:
                with _LOCK:
                    result["failed"][key] = _meta(_load(), key).get("error")
    finally:
        cg_gate.set_priority(False)
        _RUN.release()
    return result


# ── Status for the dropdown footnote ───────────────────────────────────────────────────────────
def first_snapshot_date() -> Optional[str]:
    with _LOCK:
        d = _load()
    days = [k for k, e in d["days"].items() if (e.get("_src") or {}).get("total_mcap") == "snap"]
    return min(days) if days else None


def _when(ts) -> str:
    try:
        return datetime.fromtimestamp(float(ts), timezone.utc).strftime("%H:%M UTC")
    except (TypeError, ValueError, OSError):
        return ""


def history_status() -> dict:
    """Per-field state for the UI: ok | downloading | failed | api_unavailable | snapshots (+ reason, retry time).
    'snapshots' = no API source for it here, so it genuinely needs days of stored snapshots."""
    with _LOCK:
        d = _load()
    fields: Dict[str, dict] = {}

    def has(field):
        s = _field_series(d, field)
        return all(_near(s, n) is not None for n in (7, 30))

    def state_for(keys):
        """Combine the metrics a field depends on into one state."""
        worst = None
        for k in keys:
            m = _meta(d, k)
            st = m.get("status")
            if st == "failed":
                cand = {"state": "failed", "reason": m.get("error") or "download failed", "retry_at": _when(m.get("next_try")), "key": k}
            elif st == "unavailable":
                cand = {"state": "api_unavailable", "reason": m.get("error") or "API refused", "retry_at": _when(m.get("next_try")), "key": k}
            elif st == "deferred":
                cand = {"state": "downloading", "reason": m.get("error") or "rate-limited", "retry_at": _when(m.get("next_try")), "key": k}
            elif st == "ok" and _covered(d, k):
                continue
            else:
                cand = {"state": "downloading",
                        "reason": "waiting for its next download" if st == "ok" else "waiting for its first download",
                        "retry_at": "", "key": k}
            rank = {"failed": 3, "downloading": 2, "api_unavailable": 1}
            if worst is None or rank[cand["state"]] > rank[worst["state"]]:
                worst = cand
        return worst or {"state": "ok"}

    fields["btc_mcap"] = {"state": "ok"} if has("btc_mcap") else state_for(["btc_mcap"])
    fields["eth_mcap"] = {"state": "ok"} if has("eth_mcap") else state_for(["eth_mcap"])
    fields["stable_mcap"] = {"state": "ok"} if has("stable_mcap") else state_for(list(STABLE_KEYS))
    tot = {"state": "ok"} if has("total_mcap") else state_for(["total_mcap"])
    if tot["state"] == "api_unavailable":
        tot = dict(tot, state="snapshots")
    fields["total_mcap"] = tot
    t3 = {"state": "ok"} if has("total_mcap") and has("btc_mcap") and has("eth_mcap") else None
    if t3 is None:
        deps = [("Total market cap", tot), ("BTC market cap", fields["btc_mcap"]), ("ETH market cap", fields["eth_mcap"])]
        pick = next((x for x in deps if x[1]["state"] == "failed"), None) or \
               next((x for x in deps if x[1]["state"] == "downloading"), None) or \
               next((x for x in deps if x[1]["state"] == "snapshots"), None)
        t3 = dict(pick[1], reason=f"needs {pick[0]} history" + (f" ({pick[1].get('reason')})" if pick[1].get("reason") else "")) if pick else {"state": "snapshots"}
    fields["total3_mcap"] = t3
    for dk, mk in (("btc_dom", "btc_mcap"), ("eth_dom", "eth_mcap"), ("stable_dom", "stable_mcap")):
        parts = [("Total market cap", tot), (_label(mk), fields[mk])]
        if has("total_mcap") and has(mk):
            fields[dk] = {"state": "ok"}
            continue
        pick = next((x for x in parts if x[1]["state"] == "failed"), None) or \
               next((x for x in parts if x[1]["state"] == "downloading"), None) or \
               next((x for x in parts if x[1]["state"] == "snapshots"), None)
        fields[dk] = dict(pick[1], reason=f"needs {pick[0]} history" + (f" ({pick[1].get('reason')})" if pick[1].get("reason") else "")) if pick else {"state": "snapshots"}
    fields["total3_dom"] = fields["total3_mcap"] if fields["total3_mcap"]["state"] != "ok" else {"state": "ok"}
    return {"fields": fields, "first_snapshot": first_snapshot_date()}
