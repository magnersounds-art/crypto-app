"""
home_overview.py — Market Overview categories for the Home page.

Seven categories. Metrics appear once (overview tiles OR expander, not both).
No invented support/resistance or fabricated volumes.
"""
from __future__ import annotations

from typing import Any, List, Optional


def fmt_usd(n) -> str:
    if n is None:
        return "—"
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "—"
    if abs(n) >= 1e12:
        return f"${n / 1e12:.2f}T"
    if abs(n) >= 1e9:
        return f"${n / 1e9:.1f}B"
    if abs(n) >= 1e6:
        return f"${n / 1e6:.1f}M"
    return f"${n:,.0f}"


def fmt_pct(n, digits=1) -> str:
    if n is None:
        return "—"
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "—"
    return f"{n:+.{digits}f}%"


def _tone(n) -> str:
    if n is None:
        return "neutral"
    if n > 0:
        return "pos"
    if n < 0:
        return "neg"
    return "neutral"


def direction_arrow(btc_24, eth_24) -> str:
    """↑ up, ↓ down, → sideways from BTC+ETH 24h."""
    if btc_24 is None and eth_24 is None:
        return "→"
    vals = [v for v in (btc_24, eth_24) if v is not None]
    avg = sum(vals) / len(vals)
    if avg >= 0.4:
        return "↑"
    if avg <= -0.4:
        return "↓"
    return "→"


def _pct(c, field="price_change_percentage_24h") -> Optional[float]:
    v = c.get(field) if isinstance(c, dict) else None
    if isinstance(v, (int, float)) and v == v:
        return float(v)
    return None


def _num(v):
    """'$9,255,555,010' / 9.2e9 / None -> float or None."""
    if isinstance(v, (int, float)) and v == v:
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.replace("$", "").replace(",", "").strip())
        except ValueError:
            return None
    return None


def trending_rows(coins_json, n=7):
    out = []
    for item in (coins_json or [])[:n]:
        c = item.get("item") or {}
        d = c.get("data") if isinstance(c.get("data"), dict) else {}
        chg = d.get("price_change_percentage_24h")
        if isinstance(chg, dict):
            chg = chg.get("usd")
        out.append({
            "name": c.get("name") or "?",
            "symbol": str(c.get("symbol") or "").upper(),
            "change": _num(chg),
            "mcap": _num(d.get("market_cap")),
            "score": c.get("score"),
        })
    return out


def fill_trending_mcaps(rows, sector_coins):
    if not rows:
        return rows
    by_sym = {str(c.get("symbol") or "").upper(): c.get("market_cap") for c in (sector_coins or [])}
    filled = []
    for r in rows:
        rr = dict(r)
        if rr.get("mcap") is None and rr.get("symbol") in by_sym:
            rr["mcap"] = by_sym[rr["symbol"]]
        filled.append(rr)
    return filled


def eligible_breadth_coins(sector_coins, binance_symbols: dict):
    """Coins with valid 24h % AND a mapped Binance pair."""
    out = []
    for c in sector_coins or []:
        if c.get("id") not in binance_symbols:
            continue
        ch = c.get("price_change_percentage_24h")
        if not isinstance(ch, (int, float)) or ch != ch:
            continue
        out.append(c)
    return out


def _breadth(sector_coins):
    valid = [c for c in (sector_coins or []) if _pct(c) is not None]
    if not valid:
        return None
    rising = sum(1 for c in valid if _pct(c) > 0)
    falling = sum(1 for c in valid if _pct(c) < 0)
    return {
        "rising": rising,
        "falling": falling,
        "total": len(valid),
        "pct_rising": round(100.0 * rising / len(valid), 1),
    }


_HIST_LABELS = {
    "total_mcap": "Total market cap", "btc_mcap": "BTC market cap", "eth_mcap": "ETH market cap",
    "stable_mcap": "Stablecoin market cap", "total3_mcap": "TOTAL3 market cap",
    "btc_dom": "BTC dominance", "eth_dom": "ETH dominance", "stable_dom": "Stablecoin dominance",
    "total3_dom": "TOTAL3 dominance",
}


def _history_note(missing, status) -> str:
    """Footnote for a table that still has dashes. Says WHY, in three distinct ways:
       failed       -> a CoinGecko download failed (reason + retry time)
       downloading  -> still being downloaded
       snapshots    -> no API history exists for it here; it builds up from daily snapshots (dates given)."""
    if not missing:
        return ""
    if not status or not status.get("fields"):
        return "— = no historical value available for that date yet."
    from datetime import date, timedelta
    groups = {}
    for fld in sorted(missing):
        st = (status["fields"].get(fld) or {})
        state = st.get("state") or "snapshots"
        if state == "ok":
            continue                                   # value exists elsewhere; dash is just a missing date
        key = (state, st.get("reason") or "", st.get("retry_at") or "")
        groups.setdefault(key, []).append(_HIST_LABELS.get(fld, fld))
    parts = []
    for (state, reason, retry), labels in groups.items():
        who = ", ".join(labels)
        if state == "failed":
            parts.append(f"{who}: API download failed ({reason})" + (f" — will retry at {retry}." if retry else "."))
        elif state == "downloading":
            extra = f" ({reason}{', retrying at ' + retry if retry else ''})" if reason else ""
            parts.append(f"{who}: history is still downloading from CoinGecko{extra}.")
        else:
            fs = status.get("first_snapshot")
            if fs:
                try:
                    d0 = date.fromisoformat(fs)
                    when = f" — 7d values from {(d0 + timedelta(days=7)).strftime('%d %b')}, 30d from {(d0 + timedelta(days=30)).strftime('%d %b')}."
                except ValueError:
                    when = "."
            else:
                when = " — counting starts with today's snapshot."
            parts.append(f"{who}: no history is available from the free API, so it builds from daily snapshots{when}")
    return "— " + " ".join(parts) if parts else ""


def build_categories(market_data, sector_coins, trending=None, periods=None, rsi_rows=None, sr_data=None, volume_table=None, sentiment_payload=None, history=None, snapshot_out=None, history_status=None) -> list:
    md = market_data or {}
    periods = periods or {}
    history = history or {}
    h7, h30 = history.get("7d") or {}, history.get("30d") or {}
    fg = md.get("fear_greed") or {}
    glbl = dict(md.get("global") or {})
    # Prefer CoinPaprika global from period_metrics when market_data global is empty/stale
    _pg = periods.get("global") or {}
    for _k in ("total_mcap", "total_volume", "btc_dominance", "eth_dominance",
               "stable_dominance", "mcap_change_24h", "stable_mcap"):
        if _pg.get(_k) is not None and glbl.get(_k) is None:
            glbl[_k] = _pg[_k]
        elif _pg.get(_k) is not None and _k in ("btc_dominance", "eth_dominance", "stable_dominance",
                                                  "total_mcap", "mcap_change_24h", "stable_mcap"):
            # period_metrics global is authoritative for Home when present
            glbl[_k] = _pg[_k]
    btc_p = periods.get("btc") or {}
    eth_p = periods.get("eth") or {}
    alts = periods.get("alts") or {}

    btc_24 = btc_p.get("chg_24h", (md.get("btc") or {}).get("change_24h"))
    btc_7 = btc_p.get("chg_7d")
    btc_30 = btc_p.get("chg_30d")
    eth_24 = eth_p.get("chg_24h", (md.get("eth") or {}).get("change_24h"))
    eth_7 = eth_p.get("chg_7d")
    eth_30 = eth_p.get("chg_30d")
    alt_24 = alts.get("chg_24h")
    alt_7 = alts.get("chg_7d")
    alt_30 = alts.get("chg_30d")

    try:
        from rsi_data import BINANCE_SYMBOLS as _BN_MAP
    except Exception:
        _BN_MAP = {}
    # Breadth uses every monitored coin with a valid 24h % (CoinGecko), not only the ones with a Binance pair.
    br = _breadth(sector_coins)
    if rsi_rows is not None:
        rsi_rows = [r for r in rsi_rows if r.get("rsi") is not None]

    btc_dom = glbl.get("btc_dominance")
    eth_dom = glbl.get("eth_dominance")
    stable_dom = glbl.get("stable_dominance")
    stable_parts = glbl.get("stable_parts") or {}
    mcap_chg = glbl.get("mcap_change_24h")
    total_vol = glbl.get("total_volume")
    if isinstance(total_vol, (int, float)):
        total_vol = fmt_usd(total_vol)

    btc_mcap = btc_p.get("mcap")
    eth_mcap = eth_p.get("mcap")
    total_mcap_raw = glbl.get("total_mcap")
    try:
        total_mcap_raw = float(total_mcap_raw) if total_mcap_raw is not None else None
    except (TypeError, ValueError):
        total_mcap_raw = None
    if total_mcap_raw is None and btc_mcap and btc_dom:
        try:
            total_mcap_raw = float(btc_mcap) / (float(btc_dom) / 100.0)
        except (TypeError, ValueError, ZeroDivisionError):
            total_mcap_raw = None
    total_mcap_fmt = fmt_usd(total_mcap_raw) if total_mcap_raw is not None else None

    total3_mcap = None
    if total_mcap_raw is not None and btc_mcap is not None and eth_mcap is not None:
        total3_mcap = max(0.0, float(total_mcap_raw) - float(btc_mcap) - float(eth_mcap))
    stable_mcap = glbl.get("stable_mcap")
    if stable_mcap is None and total_mcap_raw is not None and stable_dom is not None:
        stable_mcap = float(total_mcap_raw) * float(stable_dom) / 100.0

    total3_dom = None
    if btc_dom is not None and eth_dom is not None:
        total3_dom = round(max(0.0, 100.0 - float(btc_dom) - float(eth_dom)), 1)

    categories = []

    # ── 1. Market Direction ──────────────────────────────────────────────────
    dir_parts = []
    # Short vs medium vs longer horizon
    if btc_24 is not None and btc_7 is not None:
        if btc_24 > 0 and btc_7 < 0:
            dir_parts.append("BTC is recovering over 24h against a weaker 7-day trend.")
        elif btc_24 < 0 and btc_7 > 0:
            dir_parts.append("BTC is soft over 24h despite a stronger 7-day trend.")
    if btc_30 is not None and eth_30 is not None:
        if btc_30 < 0 and eth_30 < 0:
            dir_parts.append("The 30-day backdrop for BTC and ETH remains negative.")
        elif btc_30 > 0 and eth_30 > 0:
            dir_parts.append("The 30-day backdrop for BTC and ETH is positive.")
    if alt_24 is not None and btc_24 is not None:
        if (btc_24 >= 0 and alt_24 >= 0) or (btc_24 < 0 and alt_24 < 0):
            dir_parts.append("Majors and the monitored alt basket are aligned over 24h.")
        else:
            dir_parts.append("Majors and the monitored alt basket are diverging over 24h.")
    if not dir_parts:
        dir_parts.append("Multi-timeframe direction data is incomplete.")

    dir_tone = "neutral"
    if btc_24 is not None and eth_24 is not None:
        if btc_24 > 0 and eth_24 > 0:
            dir_tone = "pos"
        elif btc_24 < 0 and eth_24 < 0:
            dir_tone = "neg"

    # Overview: compact 3-row performance table as one tile + one summary tile
    perf_lines = [
        {"left": f"BTC  {fmt_pct(btc_24)}", "right": f"7d {fmt_pct(btc_7)} · 30d {fmt_pct(btc_30)}",
         "tone": _tone(btc_24)},
        {"left": f"ETH  {fmt_pct(eth_24)}", "right": f"7d {fmt_pct(eth_7)} · 30d {fmt_pct(eth_30)}",
         "tone": _tone(eth_24)},
        {"left": f"Alts {fmt_pct(alt_24)}", "right": f"7d {fmt_pct(alt_7)} · 30d {fmt_pct(alt_30)}",
         "tone": _tone(alt_24)},
    ]
    dir_line = dir_parts[0] if dir_parts else "Direction data incomplete."
    categories.append({
        "title": "Market Direction",
        "tone": dir_tone,
        "sentences": [dir_line] + dir_parts[1:2],
        "arrow": "",
        "key": [
            {"label": "Performance", "tone": dir_tone, "lines": perf_lines},
            {"label": "BTC 24h", "value": fmt_pct(btc_24), "tone": _tone(btc_24), "sub": None},
        ],
        # expander: full table only (no duplicate of the headline 24h tile meaning)
        "all": [],
        "table": {
            "headers": ["Asset", "24h", "7d", "30d"],
            "rows": [
                ["BTC", fmt_pct(btc_24), fmt_pct(btc_7), fmt_pct(btc_30)],
                ["ETH", fmt_pct(eth_24), fmt_pct(eth_7), fmt_pct(eth_30)],
                ["Alts (basket)", fmt_pct(alt_24), fmt_pct(alt_7), fmt_pct(alt_30)],
            ],
            "note": "",
        },
        "legend": None,
    })

    # ── 2. Trading Activity & Volume ─────────────────────────────────────────
    btc_vol = btc_p.get("vol_24h") or (md.get("btc") or {}).get("volume_24h")
    eth_vol = eth_p.get("vol_24h") or (md.get("eth") or {}).get("volume_24h")
    alt_vol = alts.get("vol_24h")
    btc_vr = btc_p.get("vol_ratio_30d") or (md.get("btc_vol_30d") or {}).get("ratio")
    eth_vr = eth_p.get("vol_ratio_30d")
    alt_vr = alts.get("vol_ratio_30d")  # may be None

    act = []
    if btc_vr is not None and eth_vr is not None:
        if btc_vr >= 1.1 and eth_vr >= 1.1:
            act.append("BTC and ETH volume are both above their 30-day averages — participation is elevated.")
        elif btc_vr <= 0.9 and eth_vr <= 0.9:
            act.append("BTC and ETH volume are both below their 30-day averages — participation is soft.")
        else:
            act.append("BTC and ETH volume are mixed versus their 30-day averages.")
    elif btc_vr is not None:
        act.append(f"BTC volume is {btc_vr:.2f}× its 30-day average.")
    else:
        act.append("Volume context is limited until averages are available.")
    if alt_vol is not None:
        act.append(f"Monitored alt basket 24h volume totals {fmt_usd(alt_vol)}.")
    if not act:
        act.append("Volume data is incomplete.")

    categories.append({
        "title": "Trading Activity & Volume",
        "tone": "neutral",
        "sentences": act[:2],
        "key": [],
        "all": [],
        "table": volume_table or {
            "headers": ["Group", "Volume 24h", "30d avg", "vs 30d", "% vs avg", "Notes"],
            "rows": [],
            "note": "Volume table unavailable.",
        },
        "legend": None,
    })

    # ── 3. Market Breadth ────────────────────────────────────────────────────
    br_sent = []
    if br:
        if br["pct_rising"] >= 55:
            br_sent.append("Breadth is constructive across the monitored basket.")
        elif br["pct_rising"] < 40:
            br_sent.append("Breadth is weak across the monitored basket.")
        else:
            br_sent.append("Breadth is mixed across the monitored basket.")
        br_sent[0] += f" ({br['rising']}/{br['total']} rising)."
    if btc_24 is not None and alt_24 is not None:
        if btc_24 - alt_24 >= 0.5:
            br_sent.append("BTC is outperforming the alt basket over 24h.")
        elif alt_24 - btc_24 >= 0.5:
            br_sent.append("The alt basket is outperforming BTC over 24h.")
    if not br_sent:
        br_sent.append("Breadth data is unavailable.")

    both_pos = btc_24 is not None and alt_24 is not None and btc_24 >= 0 and alt_24 >= 0
    both_neg = btc_24 is not None and alt_24 is not None and btc_24 < 0 and alt_24 < 0
    vs_tone = "pos" if both_pos else ("neg" if both_neg else "neutral")
    vs_tile = {
        "label": "BTC vs Alts 24h",
        "tone": vs_tone,
        "lines": [
            {"left": "BTC", "right": fmt_pct(btc_24), "tone": _tone(btc_24)},
            {"left": "Alts", "right": fmt_pct(alt_24), "tone": _tone(alt_24)},
        ],
    } if btc_24 is not None and alt_24 is not None else {
        "label": "BTC vs Alts 24h", "value": "—", "tone": "neutral", "sub": "needs coin list"
    }
    count_sub = f"{br['rising']}/{br['total']}" if br else None

    categories.append({
        "title": "Market Breadth",
        "tone": _tone((br["pct_rising"] - 50) if br else None),
        "sentences": br_sent[:2],
        "key": [
            {"label": "% Majors Rising", "value": f"{br['pct_rising']:.0f}%" if br else "—",
             "tone": _tone((br["pct_rising"] - 50) if br else None),
             "sub": count_sub, "sub_emphasis": True},
            vs_tile,
        ],
        # expander: RSI table — no repeat of % rising / count
        "all": [],
        "rsi_table": rsi_rows or [],
        "rsi_note": "",
        "legend": None,
    })

    # ── 4. Market Capitalisation ─────────────────────────────────────────────
    cap_sent = []
    if mcap_chg is not None:
        cap_sent.append(f"Total crypto market cap is {fmt_pct(mcap_chg)} over 24h.")
    if total3_mcap is not None:
        cap_sent.append(f"TOTAL3 (ex-BTC, ex-ETH) is about {fmt_usd(total3_mcap)}.")
    if not cap_sent:
        cap_sent.append("Market-cap figures are incomplete.")

    def _hist_cell(now_v, then_v, pct=True):
        if then_v is None:
            return "—", "—"
        then_s = fmt_usd(then_v)
        if now_v is None or not then_v:
            return then_s, "—"
        return then_s, f"{(float(now_v) - float(then_v)) / float(then_v) * 100:+.1f}%"

    _cap_rows_src = [
        ("Total Market Cap", total_mcap_raw, "total_mcap"),
        ("BTC Market Cap", btc_mcap, "btc_mcap"),
        ("ETH Market Cap", eth_mcap, "eth_mcap"),
        ("Stablecoin Market Cap", stable_mcap, "stable_mcap"),
        ("TOTAL3 Market Cap", total3_mcap, "total3_mcap"),
    ]
    cap_rows, _missing = [], set()
    for _lbl, _now, _k in _cap_rows_src:
        a7, c7 = _hist_cell(_now, h7.get(_k))
        a30, c30 = _hist_cell(_now, h30.get(_k))
        if a7 == "—" or a30 == "—":
            _missing.add(_k)
        cap_rows.append([_lbl, fmt_usd(_now) if _now is not None else "—", a7, c7, a30, c30])

    categories.append({
        "title": "Market Capitalisation",
        "tone": _tone(mcap_chg),
        "sentences": cap_sent[:2],
        "key": [
            {"label": "Total Market Cap", "value": total_mcap_fmt or fmt_usd(total_mcap_raw),
             "tone": _tone(mcap_chg), "sub": fmt_pct(mcap_chg) if mcap_chg is not None else None},
            {"label": "BTC Market Cap", "value": fmt_usd(btc_mcap), "tone": "neutral", "sub": None},
        ],
        "all": [
            {"label": "ETH Market Cap", "value": fmt_usd(eth_mcap), "tone": "neutral", "sub": None},
            {"label": "Stablecoin Market Cap", "value": fmt_usd(stable_mcap), "tone": "neutral",
             "sub": f"{stable_dom:.1f}% of total" if stable_dom is not None else None},
            {"label": "TOTAL3 Market Cap", "value": fmt_usd(total3_mcap), "tone": "neutral",
             "sub": "ex-BTC · ex-ETH"},
        ],
        "table": {
            "headers": ["Metric", "Now", "7d ago", "7d chg", "30d ago", "30d chg"],
            "rows": cap_rows,
            "note": _history_note(_missing, history_status),
        },
        "legend": None,
    })

    # ── 5. Market Dominance ──────────────────────────────────────────────────
    dom_sent = []
    if btc_dom is not None:
        if btc_dom >= 55:
            dom_sent.append("BTC dominance is elevated — capital is concentrated in Bitcoin.")
        elif btc_dom <= 45:
            dom_sent.append("BTC dominance is relatively low.")
        else:
            dom_sent.append("BTC dominance is mid-range.")
    if stable_dom is not None:
        if stable_dom >= 12:
            dom_sent.append("Stablecoin share is high.")
        elif stable_dom <= 8:
            dom_sent.append("Stablecoin share is relatively tight.")
    if not dom_sent:
        dom_sent.append("Dominance data is incomplete.")

    top_stables = sorted(stable_parts.items(), key=lambda x: -x[1])[:3]
    stable_sub = " + ".join(f"{k} {v:.1f}%" for k, v in top_stables) if top_stables else "broader set"

    def _dom_cell(now_v, then_v):
        if then_v is None:
            return "—"
        if now_v is None:
            return f"{float(then_v):.1f}%"
        return f"{float(then_v):.1f}% ({float(now_v) - float(then_v):+.1f}pp)"

    _dom_src = [
        ("BTC Dominance", btc_dom, "btc_dom", ""),
        ("ETH Dominance", eth_dom, "eth_dom", ""),
        ("Stablecoin Dominance", stable_dom, "stable_dom", stable_sub),
        ("TOTAL3 Dominance", total3_dom, "total3_dom", ""),
    ]
    dom_rows, _dmissing = [], set()
    for _lbl, _now, _k, _detail in _dom_src:
        c7, c30 = _dom_cell(_now, h7.get(_k)), _dom_cell(_now, h30.get(_k))
        if c7 == "—" or c30 == "—":
            _dmissing.add(_k)
        dom_rows.append([_lbl, f"{_now:.1f}%" if _now is not None else "—", c7, c30, _detail])

    categories.append({
        "title": "Market Dominance",
        "tone": "neutral",
        "sentences": dom_sent[:2],
        "key": [],
        "all": [],
        "table": {
            "headers": ["Metric", "Now", "7d ago", "30d ago", "Detail"],
            "rows": dom_rows,
            "note": _history_note(_dmissing, history_status),
        },
        "legend": None,
    })

    # ── 6. Support & Resistance (calculated from BTC OHLC) ───────────────────
    from support_resistance import fmt_level as _fmt_lvl
    sr = sr_data if isinstance(sr_data, dict) else (md.get("support_resistance") or {})
    sr_transparency_html = None
    if sr.get("ok"):
        sr_sent = [sr.get("summary") or "BTC structure from Binance OHLC swings."]
        h4 = sr.get("h4") or {}
        d1 = sr.get("daily") or {}
        def _tf_row(label, tf_dict, key, tf_label, fallback_tf_dict, fallback_label):
            """Use the stated timeframe's own level; if it is missing, show the other timeframe's level
            labelled as that timeframe — never a daily level labelled 4h."""
            v = (tf_dict or {}).get(key)
            if v is not None:
                return [label, _fmt_lvl(v), tf_label]
            fb = (fallback_tf_dict or {}).get(key)
            if fb is not None:
                return [label, _fmt_lvl(fb), f"{fallback_label} ({tf_label} unavailable)"]
            return [label, "—", tf_label]

        sr_table = {
            "headers": ["Level", "Price", "Timeframe"],
            "rows": [
                _tf_row("Nearest support", h4, "nearest_support", "4h", d1, "1d"),
                _tf_row("Nearest resistance", h4, "nearest_resistance", "4h", d1, "1d"),
                _tf_row("Major support", d1, "major_support", "1d", h4, "4h"),
                _tf_row("Major resistance", d1, "major_resistance", "1d", h4, "4h"),
                ["Last price", _fmt_lvl(sr.get("price")), "—"],
            ],
            "note": sr.get("method") or "Swing highs/lows of candle high/low — not percentage offsets.",
        }
        try:
            from sr_recent import ui_timeframe_text
            _an = sr.get("analysis") or {}
            _rd, _bf = _an.get("recent_daily") or {}, _an.get("best_fit") or {}
            _extra = []
            if _rd.get("ok"):
                _extra.append(["Recent daily low", _fmt_lvl((_rd.get("recent_low") or {}).get("price")), ui_timeframe_text(_rd.get("recent_low"))])
                _extra.append(["Recent daily high", _fmt_lvl((_rd.get("recent_high") or {}).get("price")), ui_timeframe_text(_rd.get("recent_high"))])
            for _side, _lab in (("support", "Best-fit support"), ("resistance", "Best-fit resistance")):
                _s = _bf.get(_side) or {}
                _c = next((c for c in _s.get("candidates", []) if c["id"] == _s.get("selected_id")), None)
                if _c:
                    _extra.append([_lab, _fmt_lvl(_c["price"]), f"confirmed, evidence {_c['total']:.0f}/100"])
            sr_table["rows"][4:4] = _extra          # index 4 = just before "Last price"
        except Exception:
            pass                                    # display only: never break the S/R table
        try:
            from sr_display import refine_major_rows
            sr_table["rows"] = refine_major_rows(sr_table["rows"], sr, _fmt_lvl)
        except Exception:
            pass                                    # display only: never break the S/R table
        try:
            from sr_zones import zone_rows
            sr_table["rows"][-1:-1] = zone_rows((sr.get("analysis") or {}).get("user_zones"), _fmt_lvl)   # before "Last price"
        except Exception:
            pass                                    # display only: never break the S/R table
        sr_key = sr_all = []
        # Transparency dropdown content (closed by default in the UI layer)
        if sr.get("analysis"):
            try:
                from sr_analysis import analysis_to_html
                sr_transparency_html = analysis_to_html(sr["analysis"])
            except Exception:
                sr_transparency_html = None
    else:
        sr_sent = [sr.get("summary") or "BTC support/resistance unavailable."]
        sr_table = {
            "headers": ["Level", "Price", "Timeframe"],
            "rows": [["Status", "Unavailable", "—"]],
            "note": sr_sent[0],
        }
        sr_key = sr_all = []

    categories.append({
        "title": "Support & Resistance",
        "tone": "neutral",
        "sentences": sr_sent[:2],
        "key": sr_key,
        "all": sr_all,
        "table": sr_table,
        "legend": None,
        "transparency_html": sr_transparency_html,
    })


    # ── 7. Market Sentiment (multi-indicator) ────────────────────────────────
    sp = sentiment_payload if isinstance(sentiment_payload, dict) else None
    if sp and sp.get("overall"):
        overall = sp["overall"]
        sent = [f"Market Sentiment — {overall}."]
        if sp.get("summary"):
            # avoid duplicating the overall label if already in summary
            s = sp["summary"]
            if not s.startswith("Overall"):
                sent.append(s)
            else:
                sent = [s]
        sent_table = sp.get("table")
        # tone from classification
        if "BULLISH" in overall and "BEARISH" not in overall:
            s_tone = "pos"
        elif "BEARISH" in overall:
            s_tone = "neg"
        else:
            s_tone = "neutral"
    else:
        # fallback to F&G-only from market_data
        fv = fg.get("value")
        prev = fg.get("previous")
        week = fg.get("week_ago")
        sent = []
        if fv is not None:
            sent.append(f"Fear & Greed is {fv} ({fg.get('label') or ''}).")
            if prev is not None and week is not None:
                sent.append(f"Yesterday: {prev} | 7 days ago: {week}.")
        else:
            sent.append("Market sentiment feeds unavailable.")
        sent_table = None
        s_tone = "pos" if (fv or 0) >= 55 else ("neg" if fv is not None and fv < 45 else "neutral")

    categories.append({
        "title": "Market Sentiment",
        "tone": s_tone,
        "sentences": sent[:2],
        "key": [],
        "all": [],
        "table": sent_table,
        "legend": None,
    })


    if snapshot_out is not None:       # today's live values, for the stored daily history
        snapshot_out.update({
            "total_mcap": total_mcap_raw, "btc_mcap": btc_mcap, "eth_mcap": eth_mcap,
            "stable_mcap": stable_mcap, "total3_mcap": total3_mcap,
            "btc_dom": btc_dom, "eth_dom": eth_dom, "stable_dom": stable_dom, "total3_dom": total3_dom,
        })
    return categories


def overall_market_summary(market_data, sector_coins, periods=None) -> str:
    md = market_data or {}
    periods = periods or {}
    btc_24 = (periods.get("btc") or {}).get("chg_24h", (md.get("btc") or {}).get("change_24h"))
    eth_24 = (periods.get("eth") or {}).get("chg_24h", (md.get("eth") or {}).get("change_24h"))
    btc_7 = (periods.get("btc") or {}).get("chg_7d")
    alt_24 = (periods.get("alts") or {}).get("chg_24h")
    fv = (md.get("fear_greed") or {}).get("value")
    btc_dom = (md.get("global") or {}).get("btc_dominance")
    br = _breadth(sector_coins)
    bits = []
    if btc_24 is not None and eth_24 is not None:
        if btc_24 < -1 and eth_24 < -1:
            bits.append("Risk-off session with majors lower")
        elif btc_24 > 1 and eth_24 > 1:
            bits.append("Risk-on session with majors higher")
        else:
            bits.append("Mixed session for the majors")
    if btc_7 is not None and btc_24 is not None and btc_24 > 0 and btc_7 < 0:
        bits.append("24h bounce against a weaker week")
    if br:
        bits.append("breadth supportive" if br["pct_rising"] >= 55 else (
            "breadth weak" if br["pct_rising"] < 40 else "breadth mixed"))
    if btc_24 is not None and alt_24 is not None:
        if btc_24 - alt_24 >= 0.5:
            bits.append("BTC leading alts")
        elif alt_24 - btc_24 >= 0.5:
            bits.append("alts leading BTC")
    if fv is not None:
        bits.append(f"F&G {fv}")
    if btc_dom is not None:
        bits.append(f"BTC dom {btc_dom:.0f}%")
    if not bits:
        return "Market summary unavailable — waiting on data."
    head, *rest = bits
    return (head[0].upper() + head[1:] + (" · " + " · ".join(rest) if rest else "") + ".")
