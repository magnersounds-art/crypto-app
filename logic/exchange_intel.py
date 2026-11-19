"""
Exchange Intelligence orchestration.

Collects live public data, persists snapshots, and produces observation /
interpretation summaries for the dashboard.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from logic.exchange_clients import EXCHANGES, collect_all
from logic import exchange_intel_db as db

logger = logging.getLogger(__name__)

# Heuristic thresholds (observations, not signals)
HIGH_FUNDING = 0.0005          # 0.05% per period
EXTREME_FUNDING = 0.001        # 0.10%
HIGH_LS_RATIO = 2.0             # long/short
LOW_LS_RATIO = 0.5
OI_RAPID_PCT = 5.0             # % change over lookback


def ensure_db() -> None:
    db.init_db()


def collect_and_store(
    bases: Optional[List[str]] = None,
    exchange_names: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Fetch from exchanges, store non-duplicate snapshots, return live payload."""
    ensure_db()
    live = collect_all(bases=bases, exchange_names=exchange_names)

    n_f = db.insert_funding(live.get("funding") or [])
    n_oi = db.insert_oi(live.get("open_interest") or [])
    n_ls = db.insert_long_short(live.get("long_short") or [])
    n_ob = db.insert_orderbook(live.get("orderbook") or [])
    n_liq = db.insert_liquidations(live.get("liquidations") or [])

    try:
        for ex, st in (live.get("status") or {}).items():
            for metric, val in (st.get("metrics") or {}).items():
                db.log_collection(ex, metric, val, "; ".join(st.get("errors") or [])[:200])
    except Exception as e:
        logger.warning("collection_log write failed: %s", e)

    live["stored"] = {
        "funding": n_f,
        "open_interest": n_oi,
        "long_short": n_ls,
        "orderbook": n_ob,
        "liquidations": n_liq,
    }
    live["db_counts"] = db.snapshot_counts()
    return live


def enrich_with_history(live: Dict[str, Any]) -> Dict[str, Any]:
    """Attach OI change stats from local history where available."""
    changes = []
    for row in live.get("open_interest") or []:
        ex, sym = row["exchange"], row["symbol"]
        for hrs in (1, 24, 168):
            ch = db.oi_change(ex, sym, hrs)
            if ch:
                changes.append(ch)
    live["oi_changes"] = changes
    live["latest_from_db"] = {
        "funding": db.latest_funding(),
        "open_interest": db.latest_oi(),
        "long_short": db.latest_long_short(),
        "orderbook": db.latest_orderbook(),
        "liquidations_24h": db.liquidations_recent(hours=24),
    }
    return live


def build_analysis(live: Dict[str, Any]) -> Dict[str, Any]:
    """
    Produce structured observations and interpretations.
    Clearly separates facts from interpretations.
    """
    observations: List[str] = []
    interpretations: List[str] = []
    flags: List[Dict[str, str]] = []

    funding = live.get("funding") or []
    oi = live.get("open_interest") or []
    ls = live.get("long_short") or []
    books = live.get("orderbook") or []
    oi_changes = live.get("oi_changes") or []
    liqs = live.get("liquidations") or live.get("latest_from_db", {}).get("liquidations_24h") or []

    # ── Funding ──
    if funding:
        rates = [(r["exchange"], r["symbol"], r.get("funding_rate")) for r in funding if r.get("funding_rate") is not None]
        by_sym: Dict[str, List] = {}
        for ex, sym, rate in rates:
            by_sym.setdefault(sym, []).append((ex, rate))

        for sym, pairs in by_sym.items():
            vals = [p[1] for p in pairs]
            avg = sum(vals) / len(vals)
            observations.append(
                f"Observation: {sym} funding across {len(pairs)} exchange(s) "
                f"ranges {[f'{e}:{r*100:.4f}%' for e, r in pairs]}; mean {avg*100:.4f}%."
            )
            high = [(e, r) for e, r in pairs if abs(r) >= HIGH_FUNDING]
            extreme = [(e, r) for e, r in pairs if abs(r) >= EXTREME_FUNDING]
            if extreme:
                for e, r in extreme:
                    side = "positive (longs pay shorts)" if r > 0 else "negative (shorts pay longs)"
                    flags.append({"level": "high", "text": f"{sym} on {e}: extreme funding {r*100:.4f}% — {side}."})
                    interpretations.append(
                        f"Interpretation: Extreme {side} funding on {e} for {sym} often coincides with "
                        f"crowded positioning; it does not guarantee a reversal."
                    )
            elif high:
                for e, r in high:
                    flags.append({"level": "medium", "text": f"{sym} on {e}: elevated funding {r*100:.4f}%."})
            # Cross-exchange divergence
            if len(vals) >= 2:
                spread = max(vals) - min(vals)
                if abs(spread) >= HIGH_FUNDING:
                    observations.append(
                        f"Observation: {sym} funding spread across exchanges is {spread*100:.4f}%."
                    )
                    interpretations.append(
                        f"Interpretation: Persistent funding divergence for {sym} can reflect "
                        f"venue-specific positioning or lag; arb flows may narrow it over time."
                    )
    else:
        observations.append("Observation: No funding rates retrieved in this collection cycle.")

    # ── Open interest ──
    if oi:
        for row in oi:
            usd = row.get("open_interest_usd")
            if usd is not None:
                observations.append(
                    f"Observation: {row['symbol']} open interest on {row['exchange']}: "
                    f"${usd:,.0f} (contracts {row.get('open_interest')})."
                )
            else:
                observations.append(
                    f"Observation: {row['symbol']} open interest on {row['exchange']}: "
                    f"{row.get('open_interest')} contracts (USD notional unavailable)."
                )
    for ch in oi_changes:
        pct = ch.get("pct_change")
        if pct is None:
            continue
        hrs = ch["hours"]
        label = f"{hrs}h" if hrs < 48 else f"{int(hrs/24)}d"
        observations.append(
            f"Observation: {ch['symbol']} OI on {ch['exchange']} changed {pct:+.2f}% over ~{label} "
            f"(local history)."
        )
        if abs(pct) >= OI_RAPID_PCT:
            flags.append({
                "level": "high" if abs(pct) >= OI_RAPID_PCT * 2 else "medium",
                "text": f"{ch['symbol']} {ch['exchange']}: rapid OI move {pct:+.2f}% (~{label}).",
            })
            if pct > 0:
                interpretations.append(
                    f"Interpretation: Rising OI on {ch['exchange']} for {ch['symbol']} means new "
                    f"positions are being opened. Direction of price over the same window (not measured "
                    f"here in isolation) determines whether this looks like trend continuation or short build-up."
                )
            else:
                interpretations.append(
                    f"Interpretation: Falling OI on {ch['exchange']} for {ch['symbol']} suggests "
                    f"positions are being closed (deleveraging), which can reduce liquidation fuel."
                )

    # ── Long / short ──
    if ls:
        for row in ls:
            ratio = row.get("long_short_ratio")
            long_r = row.get("long_ratio")
            short_r = row.get("short_ratio")
            if ratio is not None:
                observations.append(
                    f"Observation: {row['symbol']} long/short ({row.get('ratio_type')}) on "
                    f"{row['exchange']}: ratio={ratio:.3f}"
                    + (f" (long={long_r:.2%}, short={short_r:.2%})" if long_r is not None and short_r is not None else "")
                    + "."
                )
                if ratio >= HIGH_LS_RATIO:
                    flags.append({"level": "medium", "text": f"{row['symbol']} {row['exchange']}: long-heavy ratio {ratio:.2f}."})
                    interpretations.append(
                        f"Interpretation: Long-heavy account ratio on {row['exchange']} for {row['symbol']} "
                        f"is crowded long positioning among accounts — not the same as size-weighted positions."
                    )
                elif ratio <= LOW_LS_RATIO and ratio > 0:
                    flags.append({"level": "medium", "text": f"{row['symbol']} {row['exchange']}: short-heavy ratio {ratio:.2f}."})
                    interpretations.append(
                        f"Interpretation: Short-heavy account ratio on {row['exchange']} for {row['symbol']} "
                        f"suggests more accounts are short; verify with OI and funding before drawing conclusions."
                    )
    else:
        observations.append("Observation: No public long/short ratios available in this cycle.")

    # ── Order book ──
    if books:
        for row in books:
            bid = row.get("bid_depth_usd")
            ask = row.get("ask_depth_usd")
            imb = row.get("imbalance")
            mid = row.get("mid_price")
            if bid is not None and ask is not None:
                observations.append(
                    f"Observation: {row['symbol']} order-book depth on {row['exchange']} "
                    f"(top levels): bid ${bid:,.0f} / ask ${ask:,.0f}"
                    + (f", mid ${mid:,.1f}" if mid else "")
                    + (f", imbalance {imb:+.3f}" if imb is not None else "")
                    + "."
                )
                if imb is not None and abs(imb) >= 0.35:
                    side = "bid-heavy (more visible buy liquidity)" if imb > 0 else "ask-heavy (more visible sell liquidity)"
                    flags.append({"level": "low", "text": f"{row['symbol']} {row['exchange']}: book {side}."})
                    interpretations.append(
                        f"Interpretation: Visible book imbalance ({side}) on {row['exchange']} is only "
                        f"the displayed depth — hidden liquidity and rapid order updates can change this quickly."
                    )
    else:
        observations.append("Observation: No order-book depth retrieved in this cycle.")

    # ── Liquidations (actual) ──
    if liqs:
        long_n = sum(1 for x in liqs if (x.get("side") or "").lower() == "long")
        short_n = sum(1 for x in liqs if (x.get("side") or "").lower() == "short")
        notionals = [x.get("notional_usd") or 0 for x in liqs]
        total_n = sum(notionals)
        observations.append(
            f"Observation: {len(liqs)} recorded liquidation event(s) in the sample "
            f"(long={long_n}, short={short_n}"
            + (f", notional ~${total_n:,.0f}" if total_n else "")
            + "). These are exchange-reported fills, not estimates."
        )
        if long_n > short_n * 2 and long_n >= 5:
            interpretations.append(
                "Interpretation: Sample shows more long liquidations than short — consistent with "
                "downside price pressure flushing longs in the window covered by the API."
            )
        elif short_n > long_n * 2 and short_n >= 5:
            interpretations.append(
                "Interpretation: Sample shows more short liquidations than long — consistent with "
                "upside price pressure flushing shorts in the covered window."
            )
    else:
        observations.append(
            "Observation: No liquidation events returned. Many venues do not expose a full public "
            "liquidation history; absence of data is not absence of liquidations."
        )

    # ── Coverage ──
    status = live.get("status") or {}
    working = [e for e, s in status.items() if s.get("ok")]
    missing = [e for e, s in status.items() if not s.get("ok")]
    if working:
        observations.append(f"Observation: Data received from: {', '.join(working)}.")
    if missing:
        observations.append(
            f"Observation: No usable data from: {', '.join(missing)} "
            f"(geo-block, rate limit, or endpoint unavailable — values are not substituted with zero)."
        )

    summary = {
        "observations": observations,
        "interpretations": interpretations,
        "flags": flags,
        "disclaimer": (
            "Observations are factual summaries of retrieved public data. Interpretations are "
            "heuristic context only, not trading signals. Estimated liquidation clusters are not "
            "implemented in this version; only actual reported liquidations are shown when available."
        ),
    }
    return summary


def metric_availability_matrix() -> Dict[str, Dict[str, str]]:
    """Static capability map for UI (what each exchange public API typically offers)."""
    return {
        "binance": {
            "funding": "yes",
            "open_interest": "yes",
            "long_short": "yes (account ratio)",
            "orderbook": "yes",
            "liquidations": "limited / often restricted",
            "funding_history": "yes",
        },
        "bitget": {
            "funding": "yes",
            "open_interest": "yes",
            "long_short": "yes (account ratio)",
            "orderbook": "yes",
            "liquidations": "endpoint unstable / may be unavailable",
            "funding_history": "yes",
        },
        "bybit": {
            "funding": "yes",
            "open_interest": "yes",
            "long_short": "yes (account ratio)",
            "orderbook": "yes",
            "liquidations": "not in this version",
            "funding_history": "via tickers / separate",
        },
        "okx": {
            "funding": "yes",
            "open_interest": "yes",
            "long_short": "yes (rubik account ratio)",
            "orderbook": "yes",
            "liquidations": "yes (recent filled)",
            "funding_history": "yes",
        },
    }
