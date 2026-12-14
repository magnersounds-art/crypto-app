"""
sr_report.py — plain-text diagnostic report for the S/R section ("Copy S/R Analysis").

build_sr_report(sr, now_ms) is a pure function of the dict returned by support_resistance.fetch_btc_support_resistance()
(including its additive result["analysis"]["recent_daily"] / ["best_fit"]). It reads existing results only: anything that
is absent prints as "MISSING: <what> (<why>)" and is repeated in the DATA QUALITY section. Nothing is estimated.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

PRICE_MISMATCH_WARN_PCT = 0.5
H4_STALE_MS = 8 * 3_600_000      # a 4h candle series is stale if its newest candle opened > 8h ago (two periods)


def _g(d: Any, *keys: str, default: Any = None) -> Any:
    for k in keys:
        if not isinstance(d, dict) or k not in d or d[k] is None:
            return default
        d = d[k]
    return d


def _p(x: Any) -> str:
    if x is None:
        return "n/a"
    try:
        x = float(x)
    except (TypeError, ValueError):
        return str(x)
    return f"${x:,.2f}"


def _miss(what: str, why: str = "not provided by the calculation") -> str:
    return f"MISSING: {what} ({why})"


def _srcname(s: Any) -> str:
    """classify_level_source() returns {'source': code, 'label': text}; show the label."""
    if isinstance(s, dict):
        return str(s.get("label") or s.get("source") or s.get("kind") or "n/a")
    return "n/a" if s is None else str(s)


def _parse_utc(s: Optional[str]) -> Optional[int]:
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M UTC", "%Y-%m-%d"):
        try:
            return int(datetime.strptime(s, fmt).replace(tzinfo=timezone.utc).timestamp() * 1000)
        except ValueError:
            continue
    return None


def _ts(ms: Optional[int]) -> str:
    return "n/a" if ms is None else datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def collect_warnings(sr: Optional[Dict[str, Any]], now_ms: int) -> List[str]:
    w: List[str] = []
    if not isinstance(sr, dict) or not sr:
        return ["S/R result is empty - nothing could be reported"]
    if not sr.get("ok"):
        w.append(f"S/R calculation not ok: {sr.get('summary') or 'no reason given'}")
    for k in ("daily", "h4"):
        if not sr.get(k):
            w.append(f"{k} levels missing (that timeframe's data did not load)")
    an = sr.get("analysis")
    if not an:
        w.append("transparency analysis missing (evidence layer failed or was skipped): zone members, reactions, volume and best-fit are unavailable")
    else:
        ds = an.get("data_source") or {}
        if not ds.get("daily_candles"):
            w.append("no daily candles in the evidence data")
        if not ds.get("h4_candles"):
            w.append("no 4h candles in the evidence data")
        h4ts = _parse_utc(ds.get("latest_4h_candle_utc"))
        if h4ts is not None and now_ms - h4ts > H4_STALE_MS:
            w.append(f"STALE: newest 4h candle opened {ds.get('latest_4h_candle_utc')}")
        for side in ("support", "resistance"):
            if _g(an, "daily_analysis", "rebuild_check", side, "matches_existing") is False:
                w.append(f"daily {side} zones rebuilt for the evidence do NOT match the displayed zones - evidence/best-fit may describe different zones")
        if "coinbase" in (ds.get("secondary") or {}) and "unavailable" in str((ds.get("secondary") or {}).get("coinbase")):
            w.append("Coinbase cross-check unavailable")
        if "kraken" in (ds.get("secondary") or {}) and "unavailable" in str((ds.get("secondary") or {}).get("kraken")):
            w.append("Kraken cross-check unavailable")
        rd = an.get("recent_daily")
        if rd is None:
            w.append("recent daily low/high not computed")
        else:
            if rd.get("error"):
                w.append(f"recent daily low/high error: {rd['error']}")
            w += [f"recent daily: {x}" for x in rd.get("warnings") or []]
        bf = an.get("best_fit")
        if bf is None:
            w.append("best-fit not computed")
        else:
            if bf.get("error"):
                w.append(f"best-fit error: {bf['error']}")
            pct = bf.get("headline_price_vs_daily_close_pct")
            if pct is not None and pct > PRICE_MISMATCH_WARN_PCT:
                w.append(f"headline price differs from the evidence data's latest daily close by {pct:.2f}% - the two pipelines may be using different candles")
            for side in ("support", "resistance"):
                if isinstance(bf.get(side), dict) and not bf[side].get("selected_id"):
                    w.append(f"no best-fit {side} selected (pool size {bf[side].get('pool_size')})")
            for k, v in (bf.get("headline") or {}).items():
                src = v.get("source")
                code = src.get("source") if isinstance(src, dict) else None
                if v.get("level") is not None and code is not None and code != "confirmed_swing":
                    w.append(f"headline {k} {_p(v['level'])} is not a confirmed swing ({_srcname(src)})")
    return w


def _members(z: Dict[str, Any], limit: int = 12) -> List[str]:
    ms = z.get("members") or []
    lines = [f"      pivot {m.get('date') or '?'}  {_p(m.get('price'))}  weight {m.get('weight', 'n/a')}" for m in ms[:limit]]
    if len(ms) > limit:
        lines.append(f"      ... {len(ms) - limit} more pivots")
    return lines or ["      " + _miss("zone members")]


def _reactions(rx: Any) -> List[str]:
    if not isinstance(rx, dict) or not rx.get("ok", True) or "total" not in rx:
        return ["      " + _miss("reactions", (rx or {}).get("note", "not computed") if isinstance(rx, dict) else "not computed")]
    evs = rx.get("events") or []
    lines = [f"      reactions recorded {rx['total']}, independent {rx.get('independent')} (tolerance {rx.get('tolerance_pct_used')}%)"]
    for e in evs[:10]:
        lines.append(f"        {e.get('date')}  {_p(e.get('price'))}  {'formation swing' if e.get('is_formation_swing') else 'independent'}")
    vc = rx.get("volume_confirmation")
    lines.append(f"      volume confirmation: {vc['confirmed']}/{vc['checked']} reaction candles >= {vc['multiple']}x volume" if vc else "      " + _miss("reaction volume confirmation"))
    return lines


def _vol(v: Any) -> str:
    if not isinstance(v, dict):
        return _miss("volume density", "no volume profile for this band")
    return f"volume density {v.get('density_vs_average', float('nan')):.2f}x profile average, {v.get('pct_of_profile', float('nan')):.2f}% of profile volume"


def _zone_block(z: Dict[str, Any], price: Optional[float] = None, is_support: bool = True) -> List[str]:
    lvl = z.get("price")
    tag = ""
    if price is not None and lvl is not None:
        if is_support and lvl > price:
            tag = "  [ABOVE current price - not acting as support now]"
        elif (not is_support) and lvl < price:
            tag = "  [BELOW current price - not acting as resistance now]"
    L = [f"    zone {_p(z.get('min'))} - {_p(z.get('max'))}  level {_p(lvl)}  score {z.get('score', 'n/a')}  swings {z.get('n_swings')}  clustering {z.get('tolerance_pct')}{tag}"]
    L += _members(z)
    L += _reactions(z.get("reactions"))
    L.append("      " + _vol(z.get("volume_at_level")))
    return L


def _ev_block(label: str, ev: Any, none_note: Optional[str] = None) -> List[str]:
    if not isinstance(ev, dict) or ev.get("price") is None:
        return [f"  {label}: " + (none_note if isinstance(ev, dict) and none_note else _miss(label))]
    z = ev.get("zone") or {}
    L = [f"  {label}: {_p(ev['price'])}  ({ev.get('distance_pct')}% from price; source {_srcname(ev.get('source'))})"]
    L.append(f"    zone {_p(z.get('min'))} - {_p(z.get('max'))}, swings {z.get('n_swings')}, score {z.get('score', 'n/a')}")
    L += _members(z)
    L += _reactions(ev.get("reactions"))
    L.append("      " + _vol(ev.get("volume_at_level")))
    return L


def _recent(rd: Any) -> List[str]:
    if not isinstance(rd, dict):
        return [_miss("recent daily low/high", "not computed")]
    if rd.get("error"):
        return [_miss("recent daily low/high", rd["error"])]
    L = [f"  Rule: {rd.get('rule')}", f"  ATR14 (daily, completed candles): {_p(rd.get('atr14'))}   stale: {rd.get('stale')}"]
    lc = rd.get("latest_candle") or {}
    L.append(f"  Latest daily candle {lc.get('date')}: O {_p(lc.get('open'))} H {_p(lc.get('high'))} L {_p(lc.get('low'))} C {_p(lc.get('close'))}  "
             f"{'complete' if lc.get('complete') else 'INCOMPLETE (still forming; closes ' + str(lc.get('closes_at')) + ')'}")
    for k, name in (("recent_low", "Recent daily low (below price)"), ("recent_high", "Recent daily high (above price)")):
        r = rd.get(k)
        if r:
            L.append(f"  {name}: {_p(r['price'])} on {r['date']} - {r['status']}; candle {'complete' if r['candle_complete'] else 'INCOMPLETE'}; "
                     f"{r['completed_candles_since']} completed candle(s) since; prominence {r['prominence_atr']}x ATR; {r['distance_pct']}% from price")
            L.append("    NOT confirmed support/resistance" if not r["confirmed"] else "    meets the 2-candle rule (also a confirmed swing)")
        else:
            L.append(f"  {name}: none found")
    L.append("  Recent daily candles (UTC):")
    for c in rd.get("recent_candles") or []:
        L.append(f"    {c['date']}  H {_p(c['high'])}  L {_p(c['low'])}  C {_p(c['close'])}  {'complete' if c['complete'] else 'INCOMPLETE'}  {c.get('mark') or ''}".rstrip())
    L += [f"  note: {n}" for n in rd.get("notes") or []]
    return L


def _bestfit(bf: Any) -> List[str]:
    if not isinstance(bf, dict):
        return [_miss("best-fit", "not computed")]
    if not bf.get("ok"):
        return [_miss("best-fit", bf.get("error") or "calculation failed")]
    L = [f"  ATR14 daily: {_p(bf.get('atr14_daily'))}"]
    for side in ("support", "resistance"):
        s = bf.get(side) or {}
        L.append(f"  --- {side.upper()} (confirmed candidates only; pool {s.get('pool_size')}; wrong-side skipped {s.get('excluded_wrong_side')}) ---")
        L += [f"    {x}" for x in s.get("explanation") or []]
        far = s.get("out_of_range") or []
        if far:
            L.append(f"    beyond the {(s.get('max_distance_pct') or 0) * 100:.0f}% relevance window (listed, not ranked): "
                     + ", ".join(f"{_p(x['price'])} ({x['distance_pct']}%)" for x in far))
        L.append(f"    selected: {s.get('selected_id')}  nearest: {s.get('nearest_id')}  tie group: {s.get('tie_group_ids')}  top score: {s.get('top_score')}")
        for c in s.get("candidates") or []:
            tag = ("SELECTED " if c["id"] == s.get("selected_id") else "") + ("NEAREST " if c["id"] == s.get("nearest_id") else "") + ("" if c.get("eligible") else "INELIGIBLE")
            L.append(f"    [{c['id']}] {_p(c['price'])}  band {_p(c['min'])}-{_p(c['max'])}  score {c['total']}  coverage {c['coverage'] * 100:.0f}%  "
                     f"timeframes {c.get('tfs')}  sources {c.get('sources')}  {tag}".rstrip())
            for k, f in c["factors"].items():
                L.append(f"        {k:22s} w{f['weight']:>2}  value {'MISSING' if f['value'] is None else f['value']}  pts {'-' if f['points'] is None else f['points']}  | {f['detail']}")
            L.append("        events: " + ", ".join(f"{m['date']} {_p(m['price'])} w{m.get('weight') or '-'} {'+'.join(m['tfs'])}" for m in c["members"][:10]))
        L += [f"    excluded: {_p(e.get('price'))} - {e['reason']}" for e in s.get("excluded") or []]
    for k, v in (bf.get("headline") or {}).items():
        L.append(f"  headline {k}: {_p(v.get('level'))}  provenance {_srcname(v.get('source'))}")
    return L


def _settings(sr: Dict[str, Any], an: Dict[str, Any]) -> List[str]:
    L = []
    try:
        import support_resistance as s
        L.append(f"  daily: {s.DAILY_LIMIT} candles requested; pivots +/-{s.MEDIUM_N}d (w1) and +/-{s.STRONG_N}d (w2); prominence {s.PROM_MEDIUM:.1%}/{s.PROM_STRONG:.1%}; "
                 f"cluster {s.CLUSTER_PCT:.1%}; zone qualifies at score >= {s.MIN_ZONE_SCORE}")
    except Exception as e:
        L.append("  " + _miss("support_resistance constants", str(e)))
    L.append("  nearest daily: +/-2 swings over the last 120 daily candles; 4h: +/-3 swings over the last 90 four-hour candles")
    L.append(f"  candles used by headline levels: daily {_g(sr, 'daily', 'n_candles', default='n/a')}, 4h {_g(sr, 'h4', 'n_candles', default='n/a')}")
    ds = an.get("data_source") or {}
    L.append(f"  evidence data: daily {ds.get('daily_candles')} candles ({ds.get('daily_range')}), 4h {ds.get('h4_candles')} candles ({ds.get('h4_range')})")
    L.append(f"  volume profile basis: {ds.get('volume_profile_basis', _miss('volume profile basis'))}")
    L.append(f"  exchange {ds.get('exchange')} {ds.get('trading_pair')} {ds.get('market_type')}; cross-check {ds.get('secondary')}")
    cfg = _g(an, "best_fit", "config")
    L.append(f"  best-fit config: {cfg}" if cfg else "  " + _miss("best-fit config"))
    L.append(f"  recent-level settings: {_g(an, 'recent_daily', 'settings', default=_miss('recent settings'))}")
    return L


def build_sr_report(sr: Optional[Dict[str, Any]], now_ms: Optional[int] = None) -> str:
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    sr = sr if isinstance(sr, dict) else {}
    an = sr.get("analysis") if isinstance(sr.get("analysis"), dict) else {}
    ds = an.get("data_source") or {}
    L = ["BTC SUPPORT / RESISTANCE DIAGNOSTIC REPORT",
         "All numbers come from the app's own calculations. 'MISSING' means the value was not available; nothing is estimated.",
         "Terminology: CONFIRMED = passed the swing/zone rules; UNCONFIRMED recent levels are NOT support/resistance yet.",
         "", "1. PRICE AND DATA TIMESTAMPS",
         f"  Report generated: {_ts(now_ms)}",
         f"  BTC price (Binance spot, headline pipeline): {_p(sr.get('price'))}",
         f"  Evidence data retrieved: {ds.get('last_retrieval_utc', _miss('retrieval time'))}; analysis computed: {ds.get('analysis_computed_utc', 'n/a')}",
         f"  Latest daily candle (evidence data): {ds.get('latest_daily_candle_utc', 'n/a')};  latest 4h candle: {ds.get('latest_4h_candle_utc', 'n/a')}",
         f"  Source: {sr.get('source')}; method: {sr.get('method')}",
         "", "2. DISPLAYED LEVELS (existing calculations, unchanged)",
         f"  Headline nearest support {_p(sr.get('nearest_support'))} | nearest resistance {_p(sr.get('nearest_resistance'))} (4h preferred, daily fallback)",
         f"  Headline major support {_p(sr.get('major_support'))} | major resistance {_p(sr.get('major_resistance'))} (daily)"]
    for k, name in (("daily", "DAILY"), ("h4", "4H")):
        d = sr.get(k)
        if isinstance(d, dict):
            L.append(f"  {name}: nearest S {_p(d.get('nearest_support'))}  nearest R {_p(d.get('nearest_resistance'))}  "
                     f"major S {_p(d.get('major_support'))}  major R {_p(d.get('major_resistance'))}  candles {d.get('n_candles')}")
        else:
            L.append(f"  {name}: " + _miss(f"{name} levels", "timeframe did not load"))
    L += ["", "3. RECENT DAILY LOW / HIGH (what happened most recently - UNCONFIRMED unless stated)"] + _recent(an.get("recent_daily"))
    L += ["", "4. DAILY MAJOR ZONES (confirmed structure; pivots, scores, reactions, volume)"]
    da = an.get("daily_analysis")
    if isinstance(da, dict):
        L.append(f"  window: {da.get('window')}; rebuild check: {da.get('rebuild_check')}")
        none_note = "none - the daily calculation returned no major level on this side of price (no qualifying zone)"
        L += _ev_block("Major support", da.get("major_support"), none_note) + _ev_block("Major resistance", da.get("major_resistance"), none_note)
        for key, name, side in (("support_zones_detailed", "Qualifying support zones", "support"), ("resistance_zones_detailed", "Qualifying resistance zones", "resistance")):
            zs = da.get(key) or []
            total = _g(da, "rebuild_check", side, "rebuilt")
            L.append(f"  {name} (showing {len(zs)} of {total if total is not None else '?'}; the existing display lists a fixed number, highest-priced first for support):")
            for z in zs:
                L += _zone_block(z, sr.get("price"), side == "support")
            if not zs:
                L.append("    none")
        L.append(f"  volume basis: {da.get('volume_basis')}")
    else:
        L.append("  " + _miss("daily analysis", "transparency analysis unavailable"))
    L += ["", "5. 4H STRUCTURE"]
    h = an.get("4h_analysis")
    if isinstance(h, dict):
        L.append(f"  window: {h.get('window')}; rule: {h.get('swing_rule')}")
        L += _ev_block("4h nearest support", h.get("nearest_support")) + _ev_block("4h nearest resistance", h.get("nearest_resistance"))
    else:
        L.append("  " + _miss("4h analysis", "transparency analysis unavailable"))
    L += ["", "6. BEST-FIT SUPPORT AND RESISTANCE (confirmed candidates only)"] + _bestfit(an.get("best_fit"))
    L += ["", "7. CALCULATION SETTINGS, CANDLE COUNTS, COVERAGE"] + _settings(sr, an)
    try:
        from sr_zones import report_lines
        L += ["", "7B. USER-DEFINED ZONES (manual; NOT confirmed support/resistance)"] + report_lines(an.get("user_zones"))
    except Exception as e:
        L += ["", "7B. USER-DEFINED ZONES (manual)", f"  MISSING: could not build ({type(e).__name__}: {e})"]
    warns = collect_warnings(sr, now_ms)
    L += ["", "8. DATA QUALITY: MISSING / STALE / ERRORS"] + ([f"  - {x}" for x in warns] if warns else ["  none detected"])
    return "\n".join(L)
