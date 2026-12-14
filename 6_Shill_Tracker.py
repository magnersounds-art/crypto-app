"""
6_Shill_Tracker.py

Read-only Shill Tracker dashboard.
- Stat cards
- Source leaderboard (avg hype + accuracy per horizon) with date window
- Source drill-down table with pending/resolved horizons
- Auto BTC snapshot + auto-resolves pending horizons on load

Theme CSS is intentionally minimal (same pattern as the working baseline).
Avoid broad widget/text overrides that can break Streamlit rendering.
"""

from __future__ import annotations

import streamlit as st
import pandas as pd
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from logic.shill_db import (
    init_db,
    log_price_snapshot,
    resolve_pending_horizons,
    count_headlines,
    avg_hype,
    loudest_source,
    source_leaderboard,
    headlines_for_source,
    best_backtest_summary,
    horizon_status_counts,
)
from market_data import get_btc_price, get_btc_price_at

C_BG = "#000000"
C_WHITE = "#FFFFFF"
C_MUTED = "#B0B0B0"  # secondary text — readable on black (was #555555)
C_BORDER = "#222222"
C_GREEN = "#39FF14"
C_CYAN = "#00FFFF"
C_PINK = "#FF1493"
C_CARD = "#0a0a0a"
C_ORANGE = "#F7931A"

# Minimal theme CSS only — do not style all labels/spans/markdown globally
st.markdown(
    f"""
<style>
.stApp, .main, section.main, .block-container {{
    background-color: {C_BG} !important;
    color: {C_WHITE} !important;
    font-family: 'Courier New', monospace !important;
}}
section[data-testid="stSidebar"] {{
    background-color: #050505 !important;
    border-right: 1px solid {C_BORDER} !important;
}}
#MainMenu, footer, header {{ visibility: hidden; }}
div[data-testid="stDecoration"] {{ display: none; }}
.block-container {{ padding-top: 1.5rem; }}

.stat-grid {{
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 12px;
    margin-bottom: 18px;
}}
.stat-card {{
    background: {C_CARD};
    border: 1px solid {C_BORDER};
    border-radius: 6px;
    padding: 14px 16px;
}}
.stat-lbl {{
    font-size: 12px;
    color: {C_MUTED};
    text-transform: uppercase;
    letter-spacing: 0.08em;
    margin-bottom: 6px;
}}
.stat-val {{
    font-size: 24px;
    font-weight: 700;
    color: {C_GREEN};
    line-height: 1.2;
}}
.stat-sub {{
    font-size: 12px;
    color: {C_MUTED};
    margin-top: 4px;
}}

.section-hdr {{
    font-size: 14px;
    font-weight: 700;
    letter-spacing: 0.06em;
    color: {C_CYAN};
    border-bottom: 1px solid {C_BORDER};
    padding-bottom: 6px;
    margin: 20px 0 12px;
}}
</style>
""",
    unsafe_allow_html=True,
)

init_db()

# Automatic live BTC snapshot (no manual button); price fetch cached for 5 minutes
@st.cache_data(ttl=300, show_spinner=False)
def _btc_price_cached():
    """BTC price, fetched at most once per 5 minutes (page reruns reuse it)."""
    return get_btc_price().get("price")


try:
    _btc = _btc_price_cached()
    if _btc:
        log_price_snapshot(_btc)
except Exception:
    pass

# Automatic horizon resolution (existing rate limits / max 12 historical fetches)
_n_resolved = resolve_pending_horizons(
    max_rows=200,
    historical_fetcher=get_btc_price_at,
    max_skew_hours=12,
    max_historical_fetches=12,
)

st.markdown(
    f'<h1 style="color:{C_WHITE};font-size:26px;margin-bottom:2px;">📡 SHILL TRACKER</h1>',
    unsafe_allow_html=True,
)

st.markdown(
    f'<p style="color:{C_MUTED};font-size:15px;margin-top:-6px;margin-bottom:14px;line-height:1.4;">'
    f"Logged headlines · hype scores · BTC reaction by horizon · read-only from SQLite</p>",
    unsafe_allow_html=True,
)

if _n_resolved:
    st.markdown(
        f'<p style="color:{C_MUTED};font-size:13px;">'
        f"Auto-resolved {_n_resolved} horizon row(s) on load.</p>",
        unsafe_allow_html=True,
    )

n_head = count_headlines()
avg_h = avg_hype()
loud = loudest_source()
best = best_backtest_summary()

loud_txt = f"{loud[0]} ({loud[1]})" if loud else "—"
best_txt = f"{best['horizon']}  {best['avg_pct']:+.1f}%" if best else "—"
best_sub = f"n={best['n']} high-hype" if best else "need more resolved data"

st.markdown(
    f"""
<div class="stat-grid">
  <div class="stat-card">
    <div class="stat-lbl">Headlines logged</div>
    <div class="stat-val">{n_head}</div>
    <div class="stat-sub">articles + videos</div>
  </div>
  <div class="stat-card">
    <div class="stat-lbl">Avg hype score</div>
    <div class="stat-val">{avg_h if avg_h is not None else '—'}</div>
    <div class="stat-sub">0 – 10 scale</div>
  </div>
  <div class="stat-card">
    <div class="stat-lbl">Loudest source</div>
    <div class="stat-val" style="font-size:18px;">{loud_txt}</div>
    <div class="stat-sub">highest avg hype (≥3)</div>
  </div>
  <div class="stat-card">
    <div class="stat-lbl">Best backtest</div>
    <div class="stat-val" style="font-size:18px;">{best_txt}</div>
    <div class="stat-sub">{best_sub}</div>
  </div>
</div>
""",
    unsafe_allow_html=True,
)

st.markdown('<div class="section-hdr">SOURCE LEADERBOARD</div>', unsafe_allow_html=True)

# selectbox: readable without aggressive radio CSS
lb_window = st.selectbox(
    "Leaderboard window",
    options=["7d", "30d", "90d", "all"],
    index=1,
)

board = source_leaderboard(window=lb_window)
if board:
    rows = []
    for b in board:
        rows.append(
            {
                "Source": b["source"],
                "N": b["n"],
                "Avg Hype": b["avg_hype"],
                "Avg Entry $": b["avg_entry"],
                "24h %": b.get("acc_24h"),
                "24h n": b.get("n_24h", 0),
                "7d %": b.get("acc_7d"),
                "7d n": b.get("n_7d", 0),
                "14d %": b.get("acc_14d"),
                "14d n": b.get("n_14d", 0),
                "30d %": b.get("acc_30d"),
                "30d n": b.get("n_30d", 0),
            }
        )
    bdf = pd.DataFrame(rows)
    st.dataframe(
        bdf,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Avg Hype": st.column_config.NumberColumn(format="%.2f"),
            "Avg Entry $": st.column_config.NumberColumn(format="$%.0f"),
            "24h %": st.column_config.NumberColumn(format="%+.2f%%"),
            "7d %": st.column_config.NumberColumn(format="%+.2f%%"),
            "14d %": st.column_config.NumberColumn(format="%+.2f%%"),
            "30d %": st.column_config.NumberColumn(format="%+.2f%%"),
            "24h n": st.column_config.NumberColumn(format="%d"),
            "7d n": st.column_config.NumberColumn(format="%d"),
            "14d n": st.column_config.NumberColumn(format="%d"),
            "30d n": st.column_config.NumberColumn(format="%d"),
        },
    )
    try:
        counts = horizon_status_counts(window=lb_window)
        parts = []
        for h in ("24h", "7d", "14d", "30d"):
            c = counts.get(h, {})
            parts.append(
                f"{h}: {c.get('resolved', 0)}r / {c.get('missing', 0)}m / {c.get('pending', 0)}p"
            )
        st.markdown(
            f'<p style="color:{C_MUTED};font-size:13px;">'
            f"Window={lb_window} · % use resolved only · "
            + " · ".join(parts)
            + "</p>",
            unsafe_allow_html=True,
        )
    except Exception:
        pass
else:
    st.info("Leaderboard empty — log headlines from the News Feed first.")

st.markdown('<div class="section-hdr">SOURCE DRILL-DOWN</div>', unsafe_allow_html=True)

source_names = [b["source"] for b in board] if board else []
source_id_map = {b["source"]: b.get("source_id") for b in board} if board else {}
if source_names:
    chosen = st.selectbox("Source", options=source_names)
    detail = headlines_for_source(
        chosen,
        limit=80,
        source_id=source_id_map.get(chosen),
        window=lb_window,
    )
    if detail:
        ddf = pd.DataFrame(detail)
        cols = [
            "published_at",
            "title",
            "hype_score",
            "btc_price_at_post",
            "24h_pct",
            "7d_pct",
            "14d_pct",
            "30d_pct",
            "24h_status",
            "7d_status",
            "14d_status",
            "30d_status",
            "url",
        ]
        present = [c for c in cols if c in ddf.columns]
        show = ddf[present].copy()
        show = show.rename(
            columns={
                "published_at": "Published",
                "title": "Title",
                "hype_score": "Hype",
                "btc_price_at_post": "BTC @ post",
                "24h_pct": "24h %",
                "7d_pct": "7d %",
                "14d_pct": "14d %",
                "30d_pct": "30d %",
                "24h_status": "24h",
                "7d_status": "7d",
                "14d_status": "14d",
                "30d_status": "30d",
                "url": "URL",
            }
        )
        st.dataframe(
            show,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Hype": st.column_config.NumberColumn(format="%.2f"),
                "BTC @ post": st.column_config.NumberColumn(format="$%.0f"),
                "24h %": st.column_config.NumberColumn(format="%+.2f%%"),
                "7d %": st.column_config.NumberColumn(format="%+.2f%%"),
                "14d %": st.column_config.NumberColumn(format="%+.2f%%"),
                "30d %": st.column_config.NumberColumn(format="%+.2f%%"),
                "URL": st.column_config.LinkColumn("URL"),
            },
        )
    else:
        st.markdown(
            f'<p style="color:{C_MUTED};font-size:13px;">'
            f"No rows for this source in the selected window.</p>",
            unsafe_allow_html=True,
        )
else:
    st.markdown(
        f'<p style="color:{C_MUTED};font-size:13px;">No sources available yet.</p>',
        unsafe_allow_html=True,
    )
