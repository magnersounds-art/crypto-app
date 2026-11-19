"""
Unit tests for Shill Tracker DB layer.
Uses a temporary SQLite file — never touches the live shill_tracker.db.
"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

# Allow importing from the package root that contains logic/
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import logic.shill_db as shill_db


@pytest.fixture()
def tmp_db(monkeypatch):
    """Isolate all DB ops onto a temporary file."""
    td = tempfile.TemporaryDirectory()
    db_path = Path(td.name) / "test_shill.db"
    monkeypatch.setattr(shill_db, "DB_PATH", db_path)
    shill_db.init_db()
    yield db_path
    td.cleanup()


def test_init_creates_source_id_column(tmp_db):
    import sqlite3
    conn = sqlite3.connect(str(tmp_db))
    cols = {r[1] for r in conn.execute("PRAGMA table_info(headlines)")}
    conn.close()
    assert "source_id" in cols


def test_log_headline_stores_publication_price_and_source_id(tmp_db):
    pub = datetime(2026, 9, 14, 12, 0, tzinfo=timezone.utc)
    hid = shill_db.log_headline(
        source_name="CTO Larsson",
        source_type="video",
        title="BTC Analysis",
        url="https://www.youtube.com/watch?v=abc12345678",
        category="Bitcoin",
        published_at=pub,
        hype_score=2.5,
        btc_price_at_post=58000.0,  # publication-time price
        source_id="UCFU-BE5HRJoudqIz1VDKlhQ",
    )
    assert hid is not None

    rows = shill_db.headlines_for_source("CTO Larsson", limit=10)
    assert len(rows) == 1
    assert rows[0]["btc_price_at_post"] == 58000.0
    assert rows[0]["source_id"] == "UCFU-BE5HRJoudqIz1VDKlhQ"
    assert rows[0]["hype_score"] == 2.5


def test_unique_url_idempotent(tmp_db):
    pub = datetime(2026, 9, 14, 12, 0, tzinfo=timezone.utc)
    kwargs = dict(
        source_name="CTO Larsson",
        source_type="video",
        title="Same video",
        url="https://www.youtube.com/watch?v=dup00000001",
        category="Bitcoin",
        published_at=pub,
        hype_score=1.0,
        btc_price_at_post=50000.0,
        source_id="UCFU-BE5HRJoudqIz1VDKlhQ",
    )
    a = shill_db.log_headline(**kwargs)
    b = shill_db.log_headline(**kwargs)
    assert a == b
    assert shill_db.count_headlines() == 1


def test_horizons_created_as_pending(tmp_db):
    pub = datetime(2026, 9, 14, 12, 0, tzinfo=timezone.utc)
    hid = shill_db.log_headline(
        source_name="Test",
        source_type="article",
        title="Hello",
        url="https://example.com/a1",
        category="General",
        published_at=pub,
        hype_score=0.0,
        btc_price_at_post=60000.0,
    )
    detail = shill_db.headlines_for_source("Test")
    assert len(detail) == 1
    for h in ("24h", "7d", "14d", "30d"):
        assert detail[0].get(f"{h}_status") == "pending"


def test_resolve_with_local_snapshot(tmp_db):
    pub = datetime.now(timezone.utc) - timedelta(hours=30)
    hid = shill_db.log_headline(
        source_name="SnapSrc",
        source_type="video",
        title="Old enough",
        url="https://example.com/v2",
        category="General",
        published_at=pub,
        hype_score=3.0,
        btc_price_at_post=50000.0,
        source_id="UC_TEST",
    )
    # Snapshot near 24h target
    target_24 = pub + timedelta(hours=24)
    shill_db.log_price_snapshot(55000.0, ts=target_24)

    n = shill_db.resolve_pending_horizons(max_rows=50, max_skew_hours=12)
    assert n >= 1

    detail = shill_db.headlines_for_source("SnapSrc")[0]
    assert detail["24h_status"] == "resolved"
    assert detail["24h_pct"] is not None
    # (55000 - 50000) / 50000 * 100 = 10%
    assert abs(detail["24h_pct"] - 10.0) < 0.01


def test_resolve_missing_without_fetcher(tmp_db):
    pub = datetime.now(timezone.utc) - timedelta(hours=30)
    shill_db.log_headline(
        source_name="NoSnap",
        source_type="article",
        title="No price data",
        url="https://example.com/v3",
        category="General",
        published_at=pub,
        hype_score=0.0,
        btc_price_at_post=50000.0,
    )
    n = shill_db.resolve_pending_horizons(max_rows=50, historical_fetcher=None)
    assert n >= 1
    detail = shill_db.headlines_for_source("NoSnap")[0]
    assert detail["24h_status"] == "missing"


def test_resolve_with_historical_fetcher(tmp_db):
    pub = datetime.now(timezone.utc) - timedelta(hours=30)

    def fake_hist(dt):
        return 52000.0

    shill_db.log_headline(
        source_name="HistSrc",
        source_type="video",
        title="Fetched hist",
        url="https://example.com/v4",
        category="General",
        published_at=pub,
        hype_score=1.0,
        btc_price_at_post=50000.0,
        source_id="UC_HIST",
    )
    n = shill_db.resolve_pending_horizons(
        max_rows=50, historical_fetcher=fake_hist, max_skew_hours=12
    )
    assert n >= 1
    detail = shill_db.headlines_for_source("HistSrc")[0]
    assert detail["24h_status"] == "resolved"
    assert abs(detail["24h_pct"] - 4.0) < 0.01  # 2000/50000


def test_leaderboard_window_and_grouping(tmp_db):
    now = datetime.now(timezone.utc)
    # Old video under same channel ID but different display name
    shill_db.log_headline(
        source_name="CTO Larsson",
        source_type="video",
        title="Old",
        url="https://example.com/old",
        category="Bitcoin",
        published_at=now - timedelta(days=60),
        hype_score=5.0,
        btc_price_at_post=40000.0,
        source_id="UC_LARSSON",
    )
    shill_db.log_headline(
        source_name="CTO LARSSON",  # different casing/display
        source_type="video",
        title="Recent",
        url="https://example.com/new",
        category="Bitcoin",
        published_at=now - timedelta(days=3),
        hype_score=7.0,
        btc_price_at_post=70000.0,
        source_id="UC_LARSSON",
    )
    # all-time: both grouped under same source_id
    board_all = shill_db.source_leaderboard(window="all")
    larsson = [b for b in board_all if b.get("source_id") == "UC_LARSSON"]
    assert len(larsson) == 1
    assert larsson[0]["n"] == 2

    # 7d window: only the recent one
    board_7d = shill_db.source_leaderboard(window="7d")
    larsson_7 = [b for b in board_7d if b.get("source_id") == "UC_LARSSON"]
    assert len(larsson_7) == 1
    assert larsson_7[0]["n"] == 1
    assert larsson_7[0]["avg_hype"] == 7.0


def test_horizon_status_counts(tmp_db):
    pub = datetime.now(timezone.utc) - timedelta(hours=30)
    shill_db.log_headline(
        source_name="Cnt",
        source_type="article",
        title="c",
        url="https://example.com/c1",
        category="General",
        published_at=pub,
        hype_score=0.0,
        btc_price_at_post=50000.0,
    )
    shill_db.log_price_snapshot(51000.0, ts=pub + timedelta(hours=24))
    shill_db.resolve_pending_horizons(max_rows=20, max_skew_hours=12)
    counts = shill_db.horizon_status_counts(window="all")
    assert counts["24h"]["resolved"] >= 1
    assert "pending" in counts["30d"]


def test_hype_scorer_basic():
    from logic.hype_scorer import score_hype
    assert score_hype("") == 0.0
    assert score_hype("quiet update") == 0.0
    assert score_hype("BTC to the moon 100x") > 5.0


def test_resolve_no_lock_with_historical_fetcher_writing_snapshots(tmp_db):
    """
    Reproduce the original locking bug:
    resolve_pending_horizons used to hold an open write connection while
    calling log_price_snapshot() (another connection + write).
    This must complete without sqlite3.OperationalError: database is locked.
    """
    import sqlite3
    pub = datetime.now(timezone.utc) - timedelta(hours=36)

    # Create several pending horizons so the loop iterates multiple times
    for i in range(8):
        shill_db.log_headline(
            source_name=f"LockSrc{i}",
            source_type="video",
            title=f"vid {i}",
            url=f"https://example.com/lock{i}",
            category="General",
            published_at=pub - timedelta(minutes=i),
            hype_score=1.0,
            btc_price_at_post=50000.0 + i,
            source_id=f"UC_LOCK_{i}",
        )

    write_count = {"n": 0}

    def fetcher_that_writes(dt):
        # Always miss local cache → forces log_price_snapshot inside resolve
        write_count["n"] += 1
        return 51000.0 + write_count["n"]

    # Must not raise OperationalError: database is locked
    n = shill_db.resolve_pending_horizons(
        max_rows=100,
        historical_fetcher=fetcher_that_writes,
        max_skew_hours=12,
    )
    assert n >= 8
    assert write_count["n"] >= 1

    # 24h should be resolved for these rows
    detail = shill_db.headlines_for_source("LockSrc0")[0]
    assert detail["24h_status"] == "resolved"
    assert detail["24h_pct"] is not None


def test_resolve_concurrent_style_double_call(tmp_db):
    """Two sequential resolve passes (simulating Streamlit rerun) must not lock."""
    pub = datetime.now(timezone.utc) - timedelta(hours=30)
    shill_db.log_headline(
        source_name="RerunSrc",
        source_type="article",
        title="rerun",
        url="https://example.com/rerun1",
        category="General",
        published_at=pub,
        hype_score=0.0,
        btc_price_at_post=48000.0,
    )
    shill_db.log_price_snapshot(49000.0, ts=pub + timedelta(hours=24))

    n1 = shill_db.resolve_pending_horizons(max_rows=50, max_skew_hours=12)
    n2 = shill_db.resolve_pending_horizons(max_rows=50, max_skew_hours=12)
    # Second pass should find nothing left pending that is due
    assert n1 >= 1
    assert n2 >= 0  # may be 0 if all already resolved
    detail = shill_db.headlines_for_source("RerunSrc")[0]
    assert detail["24h_status"] == "resolved"


def test_get_btc_price_at_caches_same_hour(monkeypatch):
    """Same UTC hour must not trigger a second network call."""
    import market_data as md
    md.reset_btc_hist_state()
    calls = {"n": 0}

    class FakeResp:
        status_code = 200
        def raise_for_status(self):
            pass
        def json(self):
            # one point at a fixed time
            return {"prices": [[1_700_000_000_000, 42000.0]]}

    def fake_get(*a, **k):
        calls["n"] += 1
        return FakeResp()

    monkeypatch.setattr(md.requests, "get", fake_get)
    dt = datetime(2026, 9, 14, 12, 30, tzinfo=timezone.utc)
    a = md.get_btc_price_at(dt)
    b = md.get_btc_price_at(dt.replace(minute=45))  # same hour
    assert a == 42000.0
    assert b == 42000.0
    assert calls["n"] == 1


def test_get_btc_price_at_429_sets_cooldown(monkeypatch):
    import market_data as md
    md.reset_btc_hist_state()

    class Fake429:
        status_code = 429
        headers = {"Retry-After": "45"}
        def raise_for_status(self):
            raise AssertionError("should not raise_for_status on 429 path")
        def json(self):
            return {}

    monkeypatch.setattr(md.requests, "get", lambda *a, **k: Fake429())
    dt = datetime(2026, 9, 14, 12, 0, tzinfo=timezone.utc)
    assert md.get_btc_price_at(dt) is None
    assert md.is_btc_hist_rate_limited() is True
    # Second call during cooldown must not hit network
    calls = {"n": 0}
    def boom(*a, **k):
        calls["n"] += 1
        raise AssertionError("should not network during cooldown")
    monkeypatch.setattr(md.requests, "get", boom)
    assert md.get_btc_price_at(dt) is None
    assert calls["n"] == 0


def test_resolve_defers_when_rate_limited(tmp_db, monkeypatch):
    """When historical fetcher is rate-limited, rows stay pending (not missing)."""
    import market_data as md
    md.reset_btc_hist_state()
    md._btc_hist_rate_limited_until = __import__("time").time() + 120

    pub = datetime.now(timezone.utc) - timedelta(hours=30)
    shill_db.log_headline(
        source_name="DeferSrc",
        source_type="video",
        title="defer me",
        url="https://example.com/defer1",
        category="General",
        published_at=pub,
        hype_score=1.0,
        btc_price_at_post=50000.0,
    )

    def fetcher(dt):
        raise AssertionError("fetcher should not be called while rate-limited")

    n = shill_db.resolve_pending_horizons(
        max_rows=50,
        historical_fetcher=fetcher,
        max_skew_hours=12,
        max_historical_fetches=12,
    )
    # No updates applied (deferred)
    assert n == 0
    detail = shill_db.headlines_for_source("DeferSrc")[0]
    assert detail["24h_status"] == "pending"


def test_resolve_caps_historical_fetches(tmp_db):
    """Only max_historical_fetches network-style fetches per resolve call."""
    import market_data as md
    md.reset_btc_hist_state()
    pub = datetime.now(timezone.utc) - timedelta(hours=40)
    for i in range(20):
        shill_db.log_headline(
            source_name=f"Cap{i}",
            source_type="article",
            title=f"c{i}",
            url=f"https://example.com/cap{i}",
            category="General",
            published_at=pub - timedelta(hours=i),
            hype_score=0.0,
            btc_price_at_post=50000.0,
        )
    calls = {"n": 0}

    def fetcher(dt):
        calls["n"] += 1
        return 51000.0

    n = shill_db.resolve_pending_horizons(
        max_rows=100,
        historical_fetcher=fetcher,
        max_skew_hours=1,  # force miss local unless exact
        max_historical_fetches=5,
    )
    assert calls["n"] <= 5
    # Some resolved (budget), some still pending (deferred)
    pending_left = 0
    for i in range(20):
        d = shill_db.headlines_for_source(f"Cap{i}")[0]
        if d.get("24h_status") == "pending":
            pending_left += 1
    assert pending_left >= 1
    assert n >= 1
