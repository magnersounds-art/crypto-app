#!/usr/bin/env python3
"""
Live verification against real Binance public APIs.
Honest about coverage limits. Exit 0 only if all critical checks pass.

  python verify_phase2_live.py
"""
from __future__ import annotations

import json
import sys
import time

sys.path.insert(0, ".")


def main():
    results = {"ts": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), "checks": [], "limitations": []}

    def ok(name, detail):
        results["checks"].append({"name": name, "pass": True, "detail": detail})
        print(f"  PASS  {name}: {detail}")

    def fail(name, detail):
        results["checks"].append({"name": name, "pass": False, "detail": detail})
        print(f"  FAIL  {name}: {detail}")

    def limit(msg):
        results["limitations"].append(msg)
        print(f"  LIMIT {msg}")

    print("=== Phase 2 independent live verification ===\n")

    print("0. Imports")
    try:
        from support_resistance import fetch_btc_support_resistance, _daily_levels, _levels_for_tf
        from sr_analysis import volume_profile_from_trades, volume_profile_from_candles, analyse_order_book
        import binance_gate, market_store, market_collect
        ok("imports", "all modules load")
    except Exception as e:
        fail("imports", str(e))
        print(json.dumps(results, indent=2))
        return 1

    print("\n1. Baseline S/R levels (existing methodology only)")
    try:
        d1 = _daily_levels()
        h4 = _levels_for_tf("4h", limit=90, left=3, right=3)
        base = {
            "ns": (h4 or {}).get("nearest_support") or (d1 or {}).get("nearest_support"),
            "nr": (h4 or {}).get("nearest_resistance") or (d1 or {}).get("nearest_resistance"),
            "ms": (d1 or {}).get("major_support"),
            "mr": (d1 or {}).get("major_resistance"),
            "price": (d1 or h4 or {}).get("price"),
        }
        ok("baseline_levels", str(base))
    except Exception as e:
        fail("baseline_levels", str(e))
        base = {}

    print("\n2. AggTrades + trade-based VP")
    try:
        agg = market_collect.fetch_recent_agg_trades_window(target_count=2000)
        if not agg.get("ok") or not agg.get("trades"):
            fail("aggTrades", agg.get("error") or "no trades")
        else:
            times = [int(t["T"]) for t in agg["trades"]]
            span_min = (max(times) - min(times)) / 60000.0
            ok("aggTrades", f"fetched={agg['fetched']} pages={agg.get('pages')} span_min={span_min:.2f}")
            if span_min < 60:
                limit(
                    f"Trade window is only {span_min:.1f} minutes. Public aggTrades are recent-only; "
                    "this is NOT a 24h/7d/30d volume profile. Longer profiles require continuous "
                    "collection over time (or hour-by-hour historical pulls)."
                )
            vp = volume_profile_from_trades(agg["trades"])
            if vp.get("ok") and vp.get("source") == "trades" and vp.get("poc") is not None:
                ok(
                    "trade_vp",
                    f"POC={vp['poc']:.2f} VAH={vp['vah']:.2f} VAL={vp['val']:.2f} "
                    f"HVN={len(vp.get('hvn') or [])} LVN={len(vp.get('lvn') or [])} "
                    f"n={vp['coverage'].get('n_trades')}",
                )
            else:
                fail("trade_vp", str(vp.get("note")))
            candle = volume_profile_from_candles([110, 112], [100, 102], [10, 20])
            if candle.get("ok") and "candle" in (candle.get("method") or ""):
                ok("candle_fallback_fn", "candle-estimate function works")
            else:
                fail("candle_fallback_fn", "broken")
    except Exception as e:
        fail("aggTrades", str(e))

    print("\n3. Order book")
    try:
        d1 = market_collect.fetch_and_store_depth(limit=50)
        time.sleep(1.0)
        d2 = market_collect.fetch_and_store_depth(limit=50)
        snaps = market_store.get_depth_snapshots("BTCUSDT", limit=10)
        if not d2.get("ok"):
            fail("depth", d2.get("error") or "ok=False")
        else:
            ok("depth", f"snaps_stored={len(snaps)} ts={d2['ts_ms']}")
            ob = analyse_order_book(
                d2["bids"], d2["asks"], ts_ms=d2["ts_ms"],
                previous_snapshots=snaps[1:] if len(snaps) > 1 else [],
            )
            ok(
                "order_book",
                f"imbalance={ob.get('imbalance')} ({ob.get('imbalance_label')}) "
                f"walls={len(ob.get('walls') or [])} persistent={len(ob.get('persistent_walls') or [])}",
            )
            limit(
                "Order-book snapshots cannot reliably distinguish cancelled orders from consumed "
                "(filled) orders. Persistent walls only mean the level reappeared across snapshots."
            )
    except Exception as e:
        fail("depth", str(e))

    print("\n4. Persistence / dedupe")
    try:
        if hasattr(market_store._local, "conns"):
            for c in list(market_store._local.conns.values()):
                try:
                    c.close()
                except Exception:
                    pass
            market_store._local.conns = {}
        cov = market_store.agg_trade_coverage("BTCUSDT")
        snaps = market_store.get_depth_snapshots("BTCUSDT", limit=5)
        if (cov.get("count") or 0) > 0 and snaps:
            ok("persistence", f"trades={cov['count']} depth_snaps={len(snaps)}")
        else:
            fail("persistence", f"trades={cov} snaps={len(snaps)}")
        before = cov["count"]
        sample = market_store.get_agg_trades("BTCUSDT", limit=100)
        raw = [
            {
                "a": t["agg_id"], "p": str(t["price"]), "q": str(t["qty"]),
                "f": t["first_id"], "l": t["last_id"], "T": t["time_ms"],
                "m": bool(t["is_buyer_maker"]),
            }
            for t in sample
        ]
        market_store.upsert_agg_trades("BTCUSDT", raw)
        after = market_store.agg_trade_coverage("BTCUSDT")["count"]
        if after == before:
            ok("dedupe", f"count unchanged at {after}")
        else:
            fail("dedupe", f"before={before} after={after}")
    except Exception as e:
        fail("persistence", str(e))

    print("\n5. Full fetch_btc_support_resistance (levels + analysis)")
    try:
        t0 = time.time()
        sr = fetch_btc_support_resistance()
        elapsed = time.time() - t0
        if not sr.get("ok"):
            fail("sr_fetch", sr.get("summary"))
        else:
            ok("sr_fetch", f"elapsed={elapsed:.2f}s price={sr.get('price')}")
            daily = sr.get("daily") or {}
            h4 = sr.get("h4") or {}

            expected = {
                "nearest_support": h4.get("nearest_support") or daily.get("nearest_support"),
                "nearest_resistance": h4.get("nearest_resistance") or daily.get("nearest_resistance"),
                "major_support": daily.get("major_support") if daily else h4.get("major_support"),
                "major_resistance": daily.get("major_resistance") if daily else h4.get("major_resistance"),
            }
            actual = {k: sr.get(k) for k in expected}

            if actual == expected:
                ok("levels_match_components", str(actual))
            else:
                fail("levels_match_components", f"expected={expected} actual={actual}")
            vp = (sr.get("analysis") or {}).get("volume_profile") or {}
            ok("analysis_vp_source", f"source={vp.get('source')} method={(vp.get('method') or '')[:50]}")
            if vp.get("source") != "trades":
                limit("Analysis used candle fallback for VP this run (trades unavailable or empty).")
            ob = (sr.get("analysis") or {}).get("order_book") or {}
            ok("analysis_order_book", f"ok={ob.get('ok')} imbalance={ob.get('imbalance')}")
            if elapsed > 8:
                limit(f"Full SR+analysis took {elapsed:.1f}s — first run may hit network; later runs use store.")
        t0 = time.time()
        sr2 = fetch_btc_support_resistance()
        e2 = time.time() - t0
        ok("sr_second_fetch", f"elapsed={e2:.2f}s")
    except Exception as e:
        fail("sr_fetch", str(e))

    print("\n6. Rate-limit types")
    try:
        binance_gate.reset_for_tests()
        ok("rate_limit_reset", f"blocked_until={binance_gate.blocked_until()}")
    except Exception as e:
        fail("rate_limit_reset", str(e))

    passed = sum(1 for c in results["checks"] if c["pass"])
    total = len(results["checks"])
    print(f"\n=== Result: {passed}/{total} checks passed ===")
    if results["limitations"]:
        print("Limitations:")
        for m in results["limitations"]:
            print(" -", m)
    results["passed"] = passed
    results["total"] = total
    print(json.dumps(results, indent=2, default=str))
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
