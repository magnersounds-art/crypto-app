"""
7_YouTube_Intel.py — YouTube Intelligence page.

Detailed analysis of collected videos: attention (view growth), repeated
project mentions, promo-flagged content, and recent inventory.

Data is populated by News Feed (trusted channels) and Coin Scanner searches.
No extra API calls on this page.
"""

from __future__ import annotations

import streamlit as st
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).parent.resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "logic") not in sys.path:
    sys.path.insert(0, str(ROOT / "logic"))

st.set_page_config(page_title="YouTube Intel", page_icon="▶", layout="wide")

C_WHITE = "#FFFFFF"
C_MUTED = "#555555"
C_YT = "#A855F7"
C_NEW = "#FF1493"
C_GREEN = "#39FF14"
C_GOLD = "#FFD700"

st.markdown(f"""
<style>
.block-container {{ padding-top: 1.2rem; }}
.yt-card {{
  background:#0a0a0a; border:1px solid #222; border-radius:8px;
  padding:12px 14px; margin-bottom:10px;
}}
.yt-title a {{ color:{C_YT}; text-decoration:none; font-weight:600; font-size:14px; }}
.yt-meta {{ color:{C_WHITE}; font-size:11px; margin-top:4px; display:flex; gap:12px; flex-wrap:wrap; }}
.yt-badge {{
  display:inline-block; border:1px solid {C_YT}; color:{C_YT};
  font-size:10px; padding:1px 6px; margin-right:4px; border-radius:3px;
}}
.yt-promo {{ border-color:{C_NEW}; color:{C_NEW}; }}
.yt-delta {{ color:{C_GREEN}; font-weight:700; }}
h1, h2, h3 {{ color:{C_WHITE}; }}
</style>
""", unsafe_allow_html=True)

try:
    from logic import youtube_intel as yt_intel
    yt_intel.init_db()
    _OK, _ERR = True, ""
except Exception as e:
    _OK, _ERR = False, str(e)

st.markdown(f'<h1 style="color:{C_WHITE};font-size:24px;margin-bottom:4px;">▶ YOUTUBE INTELLIGENCE</h1>', unsafe_allow_html=True)
st.markdown(
    f'<p style="color:{C_MUTED};font-size:12px;margin-bottom:16px;">'
    f'Free-tier collection from News Feed trusted channels + Coin Scanner searches. '
    f'Potential promo signals are flagged — not proven shilling. '
    f'Transcripts are not available via the Data API.</p>',
    unsafe_allow_html=True,
)

if not _OK:
    st.error(f"YouTube Intelligence module unavailable: {_ERR}")
    st.stop()

summary = yt_intel.stats_summary()
c1, c2, c3 = st.columns(3)
c1.metric("Videos stored", summary.get("videos", 0))
c2.metric("View snapshots", summary.get("snapshots", 0))
c3.metric("Seen last 48h", summary.get("seen_last_48h", 0))
st.markdown("---")

st.subheader("Attention signals (view growth)")
signals = yt_intel.get_attention_signals(limit=20, min_delta=200, hours=72)
if not signals:
    st.info(
        "No multi-snapshot view growth yet. Open News Feed (with YOUTUBE_API_KEY) "
        "or run a Coin Scanner search, wait for a later refresh, then return here."
    )
else:
    for s in signals:
        coins = ", ".join(s.get("coins") or []) or "—"
        flags = s.get("promo_flags") or []
        flag_html = "".join(f'<span class="yt-badge yt-promo">{f}</span>' for f in flags)
        delta = s.get("view_delta") or 0
        views = s.get("last_view_count")
        views_s = f"{views:,}" if isinstance(views, int) else "—"
        st.markdown(f"""
<div class="yt-card">
  <div class="yt-title"><a href="{s.get('url')}" target="_blank">{s.get('title') or 'Untitled'}</a></div>
  <div class="yt-meta">
    <span style="color:{C_YT};font-weight:700;">{s.get('channel_name') or '—'}</span>
    <span class="yt-delta">+{delta:,} views / {s.get('delta_hours')}h</span>
    <span>{views_s} total</span>
    <span>coins: {coins}</span>
  </div>
  <div style="margin-top:6px;">{flag_html}</div>
</div>
""", unsafe_allow_html=True)

st.subheader("Repeated project mentions")
st.caption(
    "Same ticker/project appearing across multiple videos or creators in the last 7 days. "
    "Indicates attention concentration — not automatic proof of coordinated shilling."
)
reps = yt_intel.get_repeated_promotions(hours=168, min_count=2)
if not reps:
    st.info("No repeated coin mentions stored yet.")
else:
    for r in reps[:25]:
        promo = " · promo language seen" if r.get("has_promo_language") else ""
        chans = ", ".join(r.get("channels") or [])[:120]
        st.markdown(f"""
<div class="yt-card">
  <div style="color:{C_GOLD};font-weight:700;font-size:15px;">{r.get('coin')}</div>
  <div class="yt-meta">
    <span>{r.get('mention_count')} mentions</span>
    <span>{r.get('unique_channels')} channels</span>
    <span>{chans}</span>
    <span style="color:{C_NEW};">{promo}</span>
  </div>
</div>
""", unsafe_allow_html=True)

st.subheader("Potential promotional signals")
st.caption("Videos whose title/description matched referral/affiliate/short-link or promo language patterns.")
flagged = yt_intel.get_promo_flagged(limit=25, hours=168)
if not flagged:
    st.info("No promo-flagged videos in the current window.")
else:
    for v in flagged:
        flags = v.get("promo_flags") or []
        flag_html = "".join(f'<span class="yt-badge yt-promo">{f}</span>' for f in flags)
        coins = ", ".join(v.get("coins") or []) or "—"
        links = v.get("links") or []
        link_preview = ""
        if links:
            link_preview = "<br/>".join(
                f'<a href="{u}" target="_blank" style="color:#88f;font-size:11px;">{u[:80]}</a>'
                for u in links[:3]
            )
        st.markdown(f"""
<div class="yt-card">
  <div class="yt-title"><a href="{v.get('url')}" target="_blank">{v.get('title') or 'Untitled'}</a></div>
  <div class="yt-meta">
    <span style="color:{C_YT};font-weight:700;">{v.get('channel_name') or '—'}</span>
    <span>{v.get('published_at') or ''}</span>
    <span>coins: {coins}</span>
  </div>
  <div style="margin-top:6px;">{flag_html}</div>
  <div style="margin-top:6px;">{link_preview}</div>
</div>
""", unsafe_allow_html=True)

st.subheader("Recent stored videos")
recent = yt_intel.get_recent_videos(limit=40, hours=168)
if not recent:
    st.info("Database is empty. Load News Feed or scan a coin to collect videos.")
else:
    for v in recent:
        views = v.get("last_view_count")
        views_s = f"{views:,} views" if isinstance(views, int) else ""
        coins = ", ".join(v.get("coins") or [])
        chapters = v.get("chapters") or []
        ch_s = f" · {len(chapters)} chapters" if chapters else ""
        st.markdown(f"""
<div class="yt-card">
  <div class="yt-title"><a href="{v.get('url')}" target="_blank">{v.get('title') or 'Untitled'}</a></div>
  <div class="yt-meta">
    <span style="color:{C_YT};font-weight:700;">{v.get('channel_name') or '—'}</span>
    <span>{v.get('published_at') or ''}</span>
    <span>{views_s}</span>
    <span>{v.get('duration') or ''}</span>
    <span>{v.get('source') or ''}</span>
    <span>{coins}</span>
    <span>{ch_s}</span>
  </div>
</div>
""", unsafe_allow_html=True)

st.markdown(
    f'<p style="color:{C_MUTED};font-size:11px;margin-top:24px;">'
    f'Updated {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")} · '
    f'DB: youtube_intel.db · Free API only</p>',
    unsafe_allow_html=True,
)
