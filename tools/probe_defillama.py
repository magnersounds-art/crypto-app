"""
probe_defillama.py - test every DeFiLlama endpoint the Home DeFi tiles would depend on.

Run from the project root:   python tools/probe_defillama.py
Writes:                      defillama_probe_report.json   (send this back before any DeFi code is written)

Nothing here assumes an endpoint works. Each check records HTTP status, latency, the response shape,
the fields it needs, and sanity checks on the numbers. A check passes only if the data is usable AND
fresh. Free API, no key, one request per check (about 8 calls in total).
"""
import json
import sys
import time
from datetime import datetime, timezone

import requests

BASE = "https://api.llama.fi"
TIMEOUT = 20
HEADERS = {"User-Agent": "crypto-app-home-probe/1.0"}
CHAINS = ["Ethereum", "Solana"]          # chains used for the Chain Performance probe
MAX_STALE_HOURS = 36                     # a history/volume series older than this is not "current"

results = []


def get(path, params=None):
    t0 = time.time()
    try:
        r = requests.get(BASE + path, params=params, headers=HEADERS, timeout=TIMEOUT)
        ms = int((time.time() - t0) * 1000)
        body = None
        try:
            body = r.json()
        except Exception:
            pass
        return r.status_code, ms, body, dict(r.headers)
    except Exception as e:
        return None, int((time.time() - t0) * 1000), None, {"error": str(e)}


def record(name, path, status, ms, ok, notes, values=None):
    results.append({"check": name, "endpoint": path, "http": status, "ms": ms,
                    "pass": bool(ok), "notes": notes, "values": values or {}})
    print(f"[{'PASS' if ok else 'FAIL'}] {name:<34} HTTP {status}  {ms} ms   {'; '.join(notes)[:150]}")


def num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def pct(new, old):
    return None if not (num(new) and num(old) and old) else round((new / old - 1) * 100, 3)


def series_stats(series):
    """series: [{'date': unix_s, 'tvl': float}] -> latest, 1d and 7d change, age in hours, problems."""
    problems = []
    pts = [p for p in series if isinstance(p, dict) and num(p.get("date")) and num(p.get("tvl"))]
    if len(pts) < 10:
        return None, ["fewer than 10 valid points"]
    pts.sort(key=lambda p: p["date"])
    last = pts[-1]
    age_h = (datetime.now(timezone.utc).timestamp() - last["date"]) / 3600
    if age_h > MAX_STALE_HOURS:
        problems.append(f"latest point is {age_h:.0f}h old")

    def at_or_before(ts):
        c = [p for p in pts if p["date"] <= ts]
        return c[-1] if c else None

    d1, d7 = at_or_before(last["date"] - 86400 + 3600), at_or_before(last["date"] - 7 * 86400 + 3600)
    return {"latest": last["tvl"], "latest_date": datetime.fromtimestamp(last["date"], timezone.utc).isoformat(),
            "age_hours": round(age_h, 1), "change_1d_pct": pct(last["tvl"], d1["tvl"]) if d1 else None,
            "change_7d_pct": pct(last["tvl"], d7["tvl"]) if d7 else None, "points": len(pts)}, problems


# 1. Chain TVL list -------------------------------------------------------------------------------
st, ms, body, _ = get("/v2/chains")
chains_sum = None
if isinstance(body, list) and body:
    named = {c.get("name"): c.get("tvl") for c in body if isinstance(c, dict)}
    chains_sum = sum(v for v in named.values() if num(v))
    miss = [c for c in CHAINS if not num(named.get(c))]
    record("Chain TVL list", "/v2/chains", st, ms, st == 200 and not miss,
           [f"{len(body)} chains", f"missing: {miss}" if miss else "Ethereum + Solana present",
            "NOTE: sum of chains double counts shared TVL - not used as the headline total"],
           {c: named.get(c) for c in CHAINS} | {"chains_sum": chains_sum})
else:
    record("Chain TVL list", "/v2/chains", st, ms, False, ["not a non-empty list"])

# 2. Total DeFi TVL + 24h/7d change (all-chains history) ------------------------------------------
st, ms, body, _ = get("/v2/historicalChainTvl")
total = None
if st == 200 and isinstance(body, list):
    total, problems = series_stats(body)
    ok = total is not None and not problems and total["change_1d_pct"] is not None
    if total and chains_sum:
        problems.append(f"chains_sum / total = {chains_sum / total['latest']:.2f}")
    record("Total TVL + 24h/7d change", "/v2/historicalChainTvl", st, ms, ok,
           problems or ["fresh, 1d and 7d change computable"], total)
else:
    record("Total TVL + 24h/7d change", "/v2/historicalChainTvl", st, ms, False, ["no usable series"])

# 3. DEX volume ------------------------------------------------------------------------------------
dex_params = {"excludeTotalDataChart": "true", "excludeTotalDataChartBreakdown": "true"}
st, ms, body, _ = get("/overview/dexs", dex_params)
if st == 200 and isinstance(body, dict):
    need = ["total24h", "total7d", "change_1d"]
    have = {k: body.get(k) for k in need + ["change_7d", "change_1m", "total30d"]}
    ok = all(num(body.get(k)) for k in ("total24h", "total7d"))
    notes = [f"missing {k}" for k in need if not num(body.get(k))] or ["24h and 7d totals present"]
    if num(body.get("total24h")) and num(body.get("total7d")):
        ratio = body["total24h"] / (body["total7d"] / 7)
        notes.append(f"24h vs 7d daily avg = {ratio:.2f}x")
        ok = ok and 0.1 < ratio < 10
    record("DEX volume (all chains)", "/overview/dexs", st, ms, ok, notes, have)
else:
    record("DEX volume (all chains)", "/overview/dexs", st, ms, False, ["not a dict response"])

# 4. Chain performance: per-chain TVL history -----------------------------------------------------
for chain in CHAINS:
    st, ms, body, _ = get(f"/v2/historicalChainTvl/{chain}")
    if st == 200 and isinstance(body, list):
        s, problems = series_stats(body)
        ok = s is not None and not problems and s["change_1d_pct"] is not None and s["change_7d_pct"] is not None
        record(f"Chain TVL change: {chain}", f"/v2/historicalChainTvl/{chain}", st, ms, ok,
               problems or ["fresh, 1d and 7d change computable"], s)
    else:
        record(f"Chain TVL change: {chain}", f"/v2/historicalChainTvl/{chain}", st, ms, False, ["no usable series"])

# 5. Chain performance: per-chain DEX volume -------------------------------------------------------
for chain in CHAINS:
    st, ms, body, _ = get(f"/overview/dexs/{chain}", dex_params)
    ok = st == 200 and isinstance(body, dict) and num(body.get("total24h"))
    record(f"Chain DEX volume: {chain}", f"/overview/dexs/{chain}", st, ms, ok,
           ["24h total present"] if ok else ["total24h missing or bad status"],
           {k: body.get(k) for k in ("total24h", "total7d", "change_1d")} if isinstance(body, dict) else {})

# Report -------------------------------------------------------------------------------------------
passed = sum(r["pass"] for r in results)
print(f"\n{passed}/{len(results)} checks passed")
with open("defillama_probe_report.json", "w", encoding="utf-8") as f:
    json.dump({"run_at_utc": datetime.now(timezone.utc).isoformat(), "results": results}, f, indent=2, default=str)
print("Wrote defillama_probe_report.json")
sys.exit(0 if passed == len(results) else 1)
