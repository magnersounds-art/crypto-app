"""
defi_data.py — DeFiLlama metrics for the Home DeFi section.

Only endpoints confirmed by tools/probe_defillama.py (all 7 checks passed):
  /v2/historicalChainTvl          → total TVL + 24h/7d change
  /overview/dexs                  → aggregate DEX volume
  /v2/historicalChainTvl/{chain}  → Ethereum / Solana TVL change
  /overview/dexs/{chain}          → Ethereum / Solana DEX volume

Headline total TVL comes from historicalChainTvl (not sum of /v2/chains),
because summing chains double-counts shared TVL.

No API key. Cached by the caller (Streamlit @st.cache_data).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

import requests

logger = logging.getLogger(__name__)

BASE = "https://api.llama.fi"
TIMEOUT = 15
HEADERS = {"User-Agent": "crypto-app-home/1.0"}
CHAINS = ("Ethereum", "Solana")
MAX_STALE_HOURS = 36


def _get(path: str, params: Optional[dict] = None) -> Any:
    r = requests.get(BASE + path, params=params, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def _pct(new, old) -> Optional[float]:
    if not (_num(new) and _num(old) and old):
        return None
    return round((new / old - 1) * 100, 2)


def _series_stats(series: list) -> Optional[dict]:
    """Parse [{'date': unix_s, 'tvl': float}, ...] → latest + 1d/7d change."""
    pts = [p for p in series if isinstance(p, dict) and _num(p.get("date")) and _num(p.get("tvl"))]
    if len(pts) < 10:
        return None
    pts.sort(key=lambda p: p["date"])
    last = pts[-1]
    age_h = (datetime.now(timezone.utc).timestamp() - last["date"]) / 3600
    if age_h > MAX_STALE_HOURS:
        logger.warning("DeFiLlama series stale: %.1fh old", age_h)
        return None

    def at_or_before(ts):
        c = [p for p in pts if p["date"] <= ts]
        return c[-1] if c else None

    d1 = at_or_before(last["date"] - 86400 + 3600)
    d7 = at_or_before(last["date"] - 7 * 86400 + 3600)
    return {
        "latest": last["tvl"],
        "latest_date": datetime.fromtimestamp(last["date"], timezone.utc).isoformat(),
        "age_hours": round(age_h, 1),
        "change_1d_pct": _pct(last["tvl"], d1["tvl"]) if d1 else None,
        "change_7d_pct": _pct(last["tvl"], d7["tvl"]) if d7 else None,
    }


def fmt_usd(n) -> str:
    if not _num(n):
        return "—"
    n = float(n)
    if abs(n) >= 1_000_000_000_000:
        return f"${n / 1_000_000_000_000:.2f}T"
    if abs(n) >= 1_000_000_000:
        return f"${n / 1_000_000_000:.1f}B"
    if abs(n) >= 1_000_000:
        return f"${n / 1_000_000:.1f}M"
    return f"${n:,.0f}"


def fmt_pct(n) -> str:
    if not _num(n):
        return "—"
    return f"{n:+.1f}%"


def fetch_defi_overview() -> dict:
    """
    One structured payload for the Home DeFi section.
    Any failed sub-fetch yields None fields; the page renders '—' for those tiles.
    """
    out = {
        "ok": False,
        "tvl": None,
        "tvl_change_1d": None,
        "tvl_change_7d": None,
        "tvl_date": None,
        "dex_24h": None,
        "dex_change_1d": None,
        "dex_change_7d": None,
        "chains": {},
        "source": "DeFiLlama",
        "error": None,
    }
    try:
        # Total TVL + changes
        hist = _get("/v2/historicalChainTvl")
        stats = _series_stats(hist) if isinstance(hist, list) else None
        if stats:
            out["tvl"] = stats["latest"]
            out["tvl_change_1d"] = stats["change_1d_pct"]
            out["tvl_change_7d"] = stats["change_7d_pct"]
            out["tvl_date"] = stats["latest_date"]

        # Aggregate DEX volume
        dex = _get("/overview/dexs", {
            "excludeTotalDataChart": "true",
            "excludeTotalDataChartBreakdown": "true",
        })
        if isinstance(dex, dict):
            if _num(dex.get("total24h")):
                out["dex_24h"] = dex["total24h"]
            if _num(dex.get("change_1d")):
                out["dex_change_1d"] = round(float(dex["change_1d"]), 2)
            if _num(dex.get("change_7d")):
                out["dex_change_7d"] = round(float(dex["change_7d"]), 2)

        # Per-chain TVL + DEX (Ethereum, Solana only — confirmed in probe)
        for chain in CHAINS:
            entry = {"tvl": None, "tvl_change_1d": None, "tvl_change_7d": None,
                     "dex_24h": None, "dex_change_1d": None}
            try:
                ch = _series_stats(_get(f"/v2/historicalChainTvl/{chain}"))
                if ch:
                    entry["tvl"] = ch["latest"]
                    entry["tvl_change_1d"] = ch["change_1d_pct"]
                    entry["tvl_change_7d"] = ch["change_7d_pct"]
            except Exception as e:
                logger.warning("DeFiLlama %s TVL failed: %s", chain, e)
            try:
                cd = _get(f"/overview/dexs/{chain}", {
                    "excludeTotalDataChart": "true",
                    "excludeTotalDataChartBreakdown": "true",
                })
                if isinstance(cd, dict):
                    if _num(cd.get("total24h")):
                        entry["dex_24h"] = cd["total24h"]
                    if _num(cd.get("change_1d")):
                        entry["dex_change_1d"] = round(float(cd["change_1d"]), 2)
            except Exception as e:
                logger.warning("DeFiLlama %s DEX failed: %s", chain, e)
            out["chains"][chain] = entry

        out["ok"] = out["tvl"] is not None or out["dex_24h"] is not None
    except Exception as e:
        logger.warning("DeFiLlama overview failed: %s", e)
        out["error"] = str(e)
    return out


# ══════════════════════════════════════════════════════════════════════════════
# Chain-by-chain TVL history (7d / 30d) and traction signals
# ══════════════════════════════════════════════════════════════════════════════
# Consistency rule: for every chain, current / 7d / 30d TVL all come from the SAME series
# (/v2/historicalChainTvl/{chain}), so they share one TVL definition. /v2/chains is used only to LIST
# chains. A historical value is only used if a real data point exists within HIST_TOL of the target date;
# otherwise it is left None ("—" in the UI) — nothing is estimated or interpolated.
# Chains are never summed here (shared protocols/bridges overlap); the headline total stays DeFiLlama's own.
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

CORE_CHAINS = ("Ethereum", "Solana", "Base", "BSC", "Tron", "Bitcoin", "Hyperliquid", "Arbitrum",
               "Polygon", "Avalanche", "Sui", "Optimism", "TON", "Aptos", "Near")
# friendly name -> DeFiLlama names that mean the SAME chain (kept once, so it is never double counted)
ALIAS_GROUPS = {
    "BSC": ("bsc", "binance"),
    "Hyperliquid": ("hyperliquid l1", "hyperliquid"),
}
MIN_TVL = 10_000_000          # "significant": at least $10M of current TVL
MAX_CHAINS = 80
HIST_TOL = 36 * 3600          # a historical point must be within 36h of the target date
FLAT_BAND = 1.0               # |change| under 1% is treated as flat
SUSTAINED_7D, SUSTAINED_30D = 1.0, 5.0
EMERGING_MAX_TVL, EMERGING_30D, EMERGING_7D = 1_000_000_000, 20.0, 3.0


def _canon(name: str) -> str:
    n = (name or "").strip().lower()
    for friendly, names in ALIAS_GROUPS.items():
        if n in names:
            return friendly.lower()
    return n


def _nearest(pts: list, target: float, tol: float = HIST_TOL):
    best = min(pts, key=lambda p: abs(p["date"] - target))
    return best if abs(best["date"] - target) <= tol else None


def chain_history_stats(series) -> Optional[dict]:
    """Current + real 7d/30d-earlier TVL from one chain's series. None if the series is empty or stale."""
    if not isinstance(series, list):
        return None
    pts = [p for p in series if isinstance(p, dict) and _num(p.get("date")) and _num(p.get("tvl"))]
    if len(pts) < 2:
        return None
    pts.sort(key=lambda p: p["date"])
    last = pts[-1]
    age_h = (datetime.now(timezone.utc).timestamp() - last["date"]) / 3600
    if age_h > MAX_STALE_HOURS:
        return None
    out = {"current": float(last["tvl"]), "date": last["date"]}
    for key, days in (("tvl_7d", 7), ("tvl_30d", 30)):
        p = _nearest(pts[:-1], last["date"] - days * 86400)
        out[key] = float(p["tvl"]) if p else None
    return out


def _row(name: str, st_: dict) -> dict:
    cur = st_["current"]
    row = {"chain": name, "tvl": cur}
    for key, tag in (("tvl_7d", "7d"), ("tvl_30d", "30d")):
        then = st_.get(key)
        row[key] = then
        row[f"chg_{tag}_usd"] = (cur - then) if then is not None else None
        row[f"chg_{tag}_pct"] = _pct(cur, then) if then else None
    return row


def classify_traction(rows: list) -> dict:
    """Tag each row and build the summary groups. Missing history -> no tag (never guessed)."""
    groups = {"sustained": [], "emerging": [], "gain_7d": [], "lose_7d": [], "gain_30d": [], "lose_30d": []}
    for r in rows:
        tags = []
        p7, p30 = r.get("chg_7d_pct"), r.get("chg_30d_pct")
        if p7 is not None:
            if p7 >= FLAT_BAND:
                groups["gain_7d"].append(r); tags.append("gaining 7d")
            elif p7 <= -FLAT_BAND:
                groups["lose_7d"].append(r); tags.append("losing 7d")
        if p30 is not None:
            if p30 >= FLAT_BAND:
                groups["gain_30d"].append(r); tags.append("gaining 30d")
            elif p30 <= -FLAT_BAND:
                groups["lose_30d"].append(r); tags.append("losing 30d")
        if p7 is not None and p30 is not None and p7 >= SUSTAINED_7D and p30 >= SUSTAINED_30D:
            groups["sustained"].append(r); tags.append("sustained")
        if (p7 is not None and p30 is not None and r["tvl"] < EMERGING_MAX_TVL
                and p30 >= EMERGING_30D and p7 >= EMERGING_7D):
            groups["emerging"].append(r); tags.append("emerging")
        r["tags"] = tags
    groups["gain_7d"].sort(key=lambda r: -r["chg_7d_pct"])
    groups["gain_30d"].sort(key=lambda r: -r["chg_30d_pct"])
    groups["lose_7d"].sort(key=lambda r: r["chg_7d_pct"])
    groups["lose_30d"].sort(key=lambda r: r["chg_30d_pct"])
    groups["sustained"].sort(key=lambda r: -r["chg_30d_pct"])
    groups["emerging"].sort(key=lambda r: -r["chg_30d_pct"])
    return groups


def fetch_chain_tvl_table(min_tvl: float = MIN_TVL, max_chains: int = MAX_CHAINS) -> dict:
    """Ranked chain TVL table with real 7d/30d comparisons. Any failure leaves ok=False with an error."""
    out = {"ok": False, "rows": [], "groups": {}, "missing_core": [], "failed": 0, "error": None, "as_of": None}
    try:
        listing = _get("/v2/chains")
        if not isinstance(listing, list):
            raise ValueError("unexpected /v2/chains response")
        best = {}                                           # canonical name -> listing entry (no double counting)
        for c in listing:
            nm, tvl = c.get("name"), c.get("tvl")
            if not nm or not _num(tvl):
                continue
            k = _canon(nm)
            if k not in best or tvl > best[k]["tvl"]:
                best[k] = {"name": nm, "tvl": float(tvl)}
        ranked = sorted(best.values(), key=lambda e: -e["tvl"])
        picks = [e for e in ranked if e["tvl"] >= min_tvl / 2][:max_chains]   # list-level pre-filter (looser)
        picked_keys = {_canon(e["name"]) for e in picks}
        for core in CORE_CHAINS:                           # core chains are always attempted
            k = _canon(core)
            if k not in picked_keys and k in best:
                picks.append(best[k]); picked_keys.add(k)
        out["missing_core"] = [c for c in CORE_CHAINS if _canon(c) not in best]

        def work(entry):
            try:
                s = chain_history_stats(_get(f"/v2/historicalChainTvl/{quote(entry['name'])}"))
            except Exception as e:
                logger.warning("DeFiLlama chain %s failed: %s", entry["name"], e)
                return entry, None, True
            return entry, s, False

        with ThreadPoolExecutor(max_workers=12) as ex:
            results = list(ex.map(work, picks))
        rows, latest = [], 0
        for entry, s, failed in results:
            if failed:
                out["failed"] += 1
                continue
            if not s:
                continue
            friendly = next((f for f, names in ALIAS_GROUPS.items() if entry["name"].lower() in names), entry["name"])
            if s["current"] < min_tvl and friendly not in CORE_CHAINS:
                continue
            rows.append(_row(friendly, s))
            latest = max(latest, s["date"])
        rows.sort(key=lambda r: -r["tvl"])
        out["rows"] = rows
        out["groups"] = classify_traction(rows)
        out["as_of"] = datetime.fromtimestamp(latest, timezone.utc).isoformat() if latest else None
        out["ok"] = bool(rows)
        if not rows:
            out["error"] = "no chain history returned"
    except Exception as e:
        logger.warning("DeFiLlama chain table failed: %s", e)
        out["error"] = str(e)
    return out
