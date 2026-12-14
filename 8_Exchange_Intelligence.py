"""
8_Exchange_Intelligence.py

Exchange Intelligence dashboard — public market data from Binance, Bitget,
Bybit and OKX. Collects and stores historical snapshots locally for analysis.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "logic") not in sys.path:
    sys.path.insert(0, str(ROOT / "logic"))

from logic.exchange_intel import (
    collect_and_store,
    enrich_with_history,
    build_analysis,
    metric_availability_matrix,
    ensure_db,
)
from logic import exchange_intel_db as db

# ── Theme (aligned with existing Crypto App) ─────────────────────────────────
C_BG = "#000000"
C_WHITE = "#FFFFFF"
C_MUTED = "#A0A0A0"
C_BORDER = "#222222"
C_GREEN = "#39FF14"
C_CYAN = "#00FFFF"
C_PINK = "#FF1493"
C_RED = "#FF3131"
C_CARD = "#0a0a0a"
C_GOLD = "#FFD700"
C_ORANGE = "#FF5F1F"
C_PURPLE = "#A855F7"

st.markdown(
    f"""
<style>
section[data-testid="stSidebar"] {{ background: #050505 !important; }}
div[data-testid="stAppViewContainer"] {{ background: {C_BG}; }}
.ei-card {{
    background: {C_CARD};
    border: 1px solid {C_BORDER};
    border-radius: 8px;
    padding: 14px 16px;
    margin-bottom: 10px;
}}
.ei-lbl {{
    font-size: 12px; color: {C_MUTED}; text-transform: uppercase;
    letter-spacing: 0.06em; font-family: 'Courier New', monospace;
}}
.ei-val {{
    font-size: 22px; font-weight: 700; color: {C_WHITE};
    font-family: 'Courier New', monospace; margin-top: 4px;
}}
.ei-sub {{ font-size: 13px; color: {C_MUTED}; margin-top: 2px; }}
.ei-flag-high {{ color: {C_RED}; font-weight: 700; }}
.ei-flag-medium {{ color: {C_ORANGE}; font-weight: 600; }}
.ei-flag-low {{ color: {C_CYAN}; }}
.ei-section {{
    font-size: 18px; font-weight: 700; color: {C_CYAN};
    font-family: 'Courier New', monospace; letter-spacing: 0.04em;
    margin: 18px 0 10px 0; border-bottom: 1px solid {C_BORDER}; padding-bottom: 6px;
}}
.ei-obs {{ color: {C_WHITE}; font-size: 14px; line-height: 1.55; margin: 4px 0; }}
.ei-int {{ color: {C_GOLD}; font-size: 14px; line-height: 1.55; margin: 4px 0; }}
.ei-disc {{ color: {C_MUTED}; font-size: 12px; margin-top: 10px; }}
.ei-na {{ color: {C_MUTED}; font-style: italic; }}
</style>
""",
    unsafe_allow_html=True,
)


def _fmt_rate(r) -> str:
    if r is None:
        return "—"
    return f"{r * 100:+.4f}%"


def _fmt_usd(v) -> str:
    if v is None:
        return "—"
    if abs(v) >= 1_000_000_000:
        return f"${v/1e9:.2f}B"
    if abs(v) >= 1_000_000:
        return f"${v/1e6:.2f}M"
    if abs(v) >= 1_000:
        return f"${v/1e3:.1f}K"
    return f"${v:,.0f}"


def _fmt_pct(v) -> str:
    if v is None:
        return "—"
    return f"{v:+.2f}%"


def _rate_color(r) -> str:
    if r is None:
        return C_MUTED
    if r > 0:
        return C_GREEN
    if r < 0:
        return C_RED
    return C_WHITE


def metric_card(label: str, value: str, sub: str = "", color: str = C_WHITE) -> str:
    return f"""
<div class="ei-card" style="border-color:{color}55;background:{color}12;">
  <div class="ei-lbl" style="color:{color};">{label}</div>
  <div class="ei-val" style="color:{color};">{value}</div>
  <div class="ei-sub">{sub}</div>
</div>
"""


# ── Page ─────────────────────────────────────────────────────────────────────
st.markdown(
    f'<h1 style="color:{C_CYAN};font-family:Courier New,monospace;margin-bottom:4px;">'
    f"EXCHANGE INTELLIGENCE</h1>",
    unsafe_allow_html=True,
)
st.markdown(
    f'<p style="color:{C_MUTED};font-size:14px;margin-top:0;">'
    f"Public derivatives data · Binance · Bitget · Bybit · OKX · local historical snapshots</p>",
    unsafe_allow_html=True,
)

ensure_db()

col_a, col_b, col_c = st.columns([2, 1, 1])
with col_a:
    symbols = st.multiselect("Assets", ["BTC", "ETH"], default=["BTC", "ETH"])
with col_b:
    force = st.button("Refresh & collect", type="primary", use_container_width=True)
with col_c:
    show_raw = st.checkbox("Show raw status", value=False)

if not symbols:
    st.warning("Select at least one asset.")
    st.stop()

# Collect at most once per 5 minutes per asset selection (the DB also dedupes by time window).
# Page reruns (checkboxes etc.) reuse the cached result; the button clears this cache only.
@st.cache_data(ttl=300, show_spinner=False)
def _collect_cached(bases):
    live = collect_and_store(bases=list(bases))
    live = enrich_with_history(live)
    return live, build_analysis(live)


if force:
    _collect_cached.clear()

with st.spinner("Collecting public exchange data…"):
    live, analysis = _collect_cached(tuple(symbols))

# ── Status strip ─────────────────────────────────────────────────────────────
st.markdown('<div class="ei-section">EXCHANGE STATUS</div>', unsafe_allow_html=True)
status = live.get("status") or {}
cols = st.columns(4)
for i, name in enumerate(["binance", "bitget", "bybit", "okx"]):
    stt = status.get(name) or {}
    ok = stt.get("ok")
    color = C_GREEN if ok else C_RED
    label = "ONLINE" if ok else "NO DATA"
    metrics_ok = sum(1 for v in (stt.get("metrics") or {}).values() if v == "ok")
    metrics_tot = len(stt.get("metrics") or {})
    with cols[i]:
        st.markdown(
            metric_card(
                name.upper(),
                label,
                f"{metrics_ok}/{metrics_tot} metrics" if metrics_tot else "no attempts",
                color,
            ),
            unsafe_allow_html=True,
        )

stored = live.get("stored") or {}
counts = live.get("db_counts") or {}
st.caption(
    f"This cycle stored — funding: {stored.get('funding', 0)}, OI: {stored.get('open_interest', 0)}, "
    f"L/S: {stored.get('long_short', 0)}, books: {stored.get('orderbook', 0)}, "
    f"liqs: {stored.get('liquidations', 0)} · "
    f"DB totals — funding {counts.get('funding', 0)}, OI {counts.get('open_interest', 0)}, "
    f"L/S {counts.get('long_short', 0)}, books {counts.get('orderbook', 0)}, "
    f"liqs {counts.get('liquidations', 0)}"
)

# ── Analysis summary ─────────────────────────────────────────────────────────
st.markdown('<div class="ei-section">MARKET INTERPRETATION</div>', unsafe_allow_html=True)

flags = analysis.get("flags") or []
if flags:
    for f in flags:
        lvl = f.get("level", "low")
        cls = f"ei-flag-{lvl}"
        st.markdown(f'<div class="{cls}">⚑ {f.get("text")}</div>', unsafe_allow_html=True)

with st.expander("Observations (facts from data)", expanded=True):
    for o in analysis.get("observations") or []:
        st.markdown(f'<div class="ei-obs">• {o}</div>', unsafe_allow_html=True)

with st.expander("Interpretations (heuristic context — not signals)", expanded=True):
    ints = analysis.get("interpretations") or []
    if ints:
        for t in ints:
            st.markdown(f'<div class="ei-int">• {t}</div>', unsafe_allow_html=True)
    else:
        st.markdown(
            f'<div class="ei-na">No strong interpretive flags this cycle. '
            f"Continue collecting history for richer context.</div>",
            unsafe_allow_html=True,
        )

st.markdown(
    f'<div class="ei-disc">{analysis.get("disclaimer", "")}</div>',
    unsafe_allow_html=True,
)

# ── Funding rates ────────────────────────────────────────────────────────────
st.markdown('<div class="ei-section">FUNDING RATES</div>', unsafe_allow_html=True)
funding = live.get("funding") or []
if funding:
    rows = []
    for r in funding:
        if r["symbol"] not in symbols:
            continue
        rows.append({
            "Exchange": r["exchange"].title(),
            "Symbol": r["symbol"],
            "Funding": _fmt_rate(r.get("funding_rate")),
            "Mark": _fmt_usd(r.get("mark_price")) if r.get("mark_price") else "—",
            "Next funding": r.get("next_funding_ts") or "—",
            "Collected": r.get("collected_at") or "—",
            "_rate": r.get("funding_rate"),
        })
    if rows:
        # Cards
        n = min(len(rows), 4)
        fcols = st.columns(n)
        for i, row in enumerate(rows[:n]):
            color = _rate_color(row["_rate"])
            with fcols[i]:
                st.markdown(
                    metric_card(
                        f"{row['Exchange']} {row['Symbol']}",
                        row["Funding"],
                        f"Mark {row['Mark']}",
                        color,
                    ),
                    unsafe_allow_html=True,
                )
        df = pd.DataFrame([{k: v for k, v in r.items() if not k.startswith("_")} for r in rows])
        st.dataframe(df, use_container_width=True, hide_index=True)
    else:
        st.markdown(f'<div class="ei-na">No funding rows for selected symbols.</div>', unsafe_allow_html=True)
else:
    st.markdown(
        f'<div class="ei-na">Funding rates unavailable from all exchanges this cycle.</div>',
        unsafe_allow_html=True,
    )

# ── Open interest ────────────────────────────────────────────────────────────
st.markdown('<div class="ei-section">OPEN INTEREST</div>', unsafe_allow_html=True)
oi = live.get("open_interest") or []
if oi:
    rows = []
    for r in oi:
        if r["symbol"] not in symbols:
            continue
        rows.append({
            "Exchange": r["exchange"].title(),
            "Symbol": r["symbol"],
            "OI (contracts)": f"{r.get('open_interest'):,.3f}" if r.get("open_interest") is not None else "—",
            "OI (USD)": _fmt_usd(r.get("open_interest_usd")),
            "Mark": _fmt_usd(r.get("mark_price")) if r.get("mark_price") else "—",
            "Collected": r.get("collected_at") or "—",
        })
    if rows:
        df = pd.DataFrame(rows)
        st.dataframe(df, use_container_width=True, hide_index=True)
    # Historical changes from local DB
    changes = [c for c in (live.get("oi_changes") or []) if c["symbol"] in symbols]
    if changes:
        st.markdown("**OI changes from local history**")
        ch_rows = []
        for c in changes:
            label = f"{c['hours']}h" if c["hours"] < 48 else f"{int(c['hours']/24)}d"
            ch_rows.append({
                "Exchange": c["exchange"].title(),
                "Symbol": c["symbol"],
                "Window": label,
                "Change": _fmt_pct(c.get("pct_change")),
                "From": c.get("from_at"),
                "To": c.get("to_at"),
            })
        st.dataframe(pd.DataFrame(ch_rows), use_container_width=True, hide_index=True)
    else:
        st.caption(
            "OI change over 1h / 24h / 7d appears after enough local snapshots have been stored. "
            "Keep opening this page (or automate collection) to build history."
        )
else:
    st.markdown(
        f'<div class="ei-na">Open interest unavailable from all exchanges this cycle.</div>',
        unsafe_allow_html=True,
    )

# ── Long / short ─────────────────────────────────────────────────────────────
st.markdown('<div class="ei-section">LONG / SHORT POSITIONING</div>', unsafe_allow_html=True)
ls = live.get("long_short") or []
if ls:
    rows = []
    for r in ls:
        if r["symbol"] not in symbols:
            continue
        lr, sr = r.get("long_ratio"), r.get("short_ratio")
        rows.append({
            "Exchange": r["exchange"].title(),
            "Symbol": r["symbol"],
            "Type": r.get("ratio_type") or "—",
            "Long %": f"{lr*100:.1f}%" if lr is not None and lr <= 1.5 else (f"{lr:.3f}" if lr is not None else "—"),
            "Short %": f"{sr*100:.1f}%" if sr is not None and sr <= 1.5 else (f"{sr:.3f}" if sr is not None else "—"),
            "L/S ratio": f"{r.get('long_short_ratio'):.3f}" if r.get("long_short_ratio") is not None else "—",
            "Collected": r.get("collected_at") or "—",
        })
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        st.caption(
            "Account ratios reflect number of accounts, not position size. "
            "Extreme readings are observations of crowding, not confirmed stop levels."
        )
else:
    st.markdown(
        f'<div class="ei-na">Long/short ratios unavailable this cycle.</div>',
        unsafe_allow_html=True,
    )

# ── Liquidations ─────────────────────────────────────────────────────────────
st.markdown('<div class="ei-section">LIQUIDATIONS (REPORTED)</div>', unsafe_allow_html=True)
liqs = live.get("liquidations") or []
# Also show stored recent
stored_liqs = [x for x in (live.get("latest_from_db") or {}).get("liquidations_24h") or [] if x.get("symbol") in symbols]
display_liqs = liqs if liqs else stored_liqs
if display_liqs:
    rows = []
    for r in display_liqs[:80]:
        if r.get("symbol") not in symbols:
            continue
        rows.append({
            "Exchange": str(r.get("exchange", "")).title(),
            "Symbol": r.get("symbol"),
            "Side": r.get("side") or "—",
            "Price": _fmt_usd(r.get("price")),
            "Qty": f"{r.get('quantity'):.4f}" if r.get("quantity") is not None else "—",
            "Notional": _fmt_usd(r.get("notional_usd")),
            "Event time": r.get("event_time") or r.get("collected_at") or "—",
        })
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        st.caption(
            "These are actual liquidation fills returned by public endpoints where available. "
            "They are not estimated liquidation heatmaps or stop-loss clusters."
        )
    else:
        st.markdown(f'<div class="ei-na">No liquidations for selected symbols.</div>', unsafe_allow_html=True)
else:
    st.markdown(
        f'<div class="ei-na">No reported liquidations in this cycle. '
        f"OKX often provides recent fills; other venues may not expose this publicly.</div>",
        unsafe_allow_html=True,
    )

# ── Order book liquidity ─────────────────────────────────────────────────────
st.markdown('<div class="ei-section">ORDER BOOK LIQUIDITY</div>', unsafe_allow_html=True)
books = live.get("orderbook") or []
if books:
    rows = []
    for r in books:
        if r["symbol"] not in symbols:
            continue
        imb = r.get("imbalance")
        rows.append({
            "Exchange": r["exchange"].title(),
            "Symbol": r["symbol"],
            "Mid": _fmt_usd(r.get("mid_price")) if r.get("mid_price") else "—",
            "Bid depth (USD)": _fmt_usd(r.get("bid_depth_usd")),
            "Ask depth (USD)": _fmt_usd(r.get("ask_depth_usd")),
            "Imbalance": f"{imb:+.3f}" if imb is not None else "—",
            "Levels": f"{r.get('bid_levels')}/{r.get('ask_levels')}",
            "Collected": r.get("collected_at") or "—",
        })
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        st.caption(
            "Depth is the sum of visible size × price over the retrieved top levels only. "
            "Large orders can appear, move or cancel between snapshots."
        )
else:
    st.markdown(
        f'<div class="ei-na">Order-book depth unavailable this cycle.</div>',
        unsafe_allow_html=True,
    )

# ── Historical / capability ──────────────────────────────────────────────────
st.markdown('<div class="ei-section">HISTORICAL DATASET & COVERAGE</div>', unsafe_allow_html=True)
st.markdown(
    """
Snapshots are written to a local SQLite database (`exchange_intel.db`) on each
successful collection. Duplicate keys within a short window are skipped so
reloading the page does not spam the store. Collection runs when this page loads —
it does not require opening every section.

**Stored fields:** funding rate, mark/index, open interest (contracts + USD when
available), long/short account ratios, order-book depth summaries, and reported
liquidation events when the venue returns them.

Over time this supports:
- OI and funding change windows (1h / 24h / 7d)
- Comparing actual liquidations to prior OI/funding regimes
- Future estimated liquidation-pressure models (not in this version)
"""
)

avail = metric_availability_matrix()
avail_rows = []
for ex, metrics in avail.items():
    row = {"Exchange": ex.title()}
    row.update({k.replace("_", " ").title(): v for k, v in metrics.items()})
    avail_rows.append(row)
st.dataframe(pd.DataFrame(avail_rows), use_container_width=True, hide_index=True)

if show_raw:
    st.markdown('<div class="ei-section">RAW STATUS</div>', unsafe_allow_html=True)
    st.json(status)

st.markdown(
    f'<p style="font-size:11px;color:#333;text-align:center;margin-top:24px;">'
    f"EXCHANGE INTELLIGENCE · PUBLIC DATA ONLY · NO TRADING · NO API KEYS</p>",
    unsafe_allow_html=True,
)
