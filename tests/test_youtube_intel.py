
"""Tests for logic/youtube_intel.py — no live YouTube API calls."""
from __future__ import annotations
import json
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path

_tmp = tempfile.TemporaryDirectory()
_db_path = Path(_tmp.name) / "youtube_intel_test.db"

import logic.youtube_intel as yt
yt.DB_PATH = _db_path


class TestExtraction(unittest.TestCase):
    def test_ticker_from_title(self):
        ext = yt.extract_intelligence("Why $SOL and ETH are pumping today", "")
        self.assertIn("SOL", ext["coins"])
        self.assertIn("ETH", ext["coins"])

    def test_name_mapping(self):
        ext = yt.extract_intelligence("Bitcoin price analysis", "Long-form ethereum discussion")
        self.assertIn("BTC", ext["coins"])
        self.assertIn("ETH", ext["coins"])

    def test_promo_language(self):
        ext = yt.extract_intelligence(
            "New launch",
            "Use code CRYPTO20 for a discount. Join https://t.me/mysignal",
        )
        self.assertTrue(ext["promo_flags"])

    def test_referral_link(self):
        ext = yt.extract_intelligence("Title", "Sign up https://exchange.com/join?ref=ABC123")
        self.assertIn("referral_link", ext["promo_flags"])

    def test_chapters(self):
        desc = "0:00 Intro\n1:30 Market overview\n12:05 $BTC chart\n"
        ext = yt.extract_intelligence("Weekly update", desc)
        self.assertGreaterEqual(len(ext["chapters"]), 2)
        self.assertEqual(ext["chapters"][0]["ts"], "0:00")

    def test_links(self):
        ext = yt.extract_intelligence("x", "See https://example.com/a and https://foo.io/b")
        self.assertEqual(len(ext["links"]), 2)


class TestPersistence(unittest.TestCase):
    def setUp(self):
        if _db_path.exists():
            _db_path.unlink()
        yt.init_db()

    def test_upsert_and_dedupe(self):
        ok = yt.upsert_video(
            "vid001", "Test $SOL video", "https://www.youtube.com/watch?v=vid001",
            channel_name="Tester", channel_id="UC123",
            description="Use code SAVE for bonus https://t.me/x",
            published_at="2026-10-20T12:00:00Z", source="test", view_count=1000,
        )
        self.assertTrue(ok)
        ok2 = yt.upsert_video(
            "vid001", "Test $SOL video updated", "https://www.youtube.com/watch?v=vid001",
            channel_name="Tester", view_count=2500, source="test",
        )
        self.assertTrue(ok2)
        rows = yt.get_recent_videos(limit=10, hours=24 * 365)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["last_view_count"], 2500)
        self.assertIn("SOL", rows[0]["coins"])
        self.assertTrue(rows[0]["promo_flags"])

    def test_view_snapshots_hour_bucket(self):
        yt.upsert_video("vid002", "A", "https://www.youtube.com/watch?v=vid002",
                        view_count=100, source="test", published_at="2026-10-26T10:00:00Z")
        yt.upsert_video("vid002", "A", "https://www.youtube.com/watch?v=vid002",
                        view_count=100, source="test")
        summary = yt.stats_summary()
        self.assertEqual(summary["videos"], 1)
        self.assertEqual(summary["snapshots"], 1)

    def test_attention_signals_need_two_snapshots(self):
        yt.upsert_video("vid003", "Growing", "https://www.youtube.com/watch?v=vid003",
                        view_count=1000, source="test", published_at="2026-10-26T08:00:00Z")
        with yt._connect() as conn:
            older = (datetime.now(timezone.utc) - timedelta(hours=6)).replace(
                minute=0, second=0, microsecond=0)
            conn.execute(
                "INSERT OR IGNORE INTO view_snapshots (video_id, captured_at, view_count) VALUES (?,?,?)",
                ("vid003", yt._iso(older), 500),
            )
        signals = yt.get_attention_signals(limit=10, min_delta=100, hours=48)
        self.assertIn("vid003", [s["video_id"] for s in signals])

    def test_repeated_promotions(self):
        yt.upsert_video("a1", "Talk $PEPE", "https://www.youtube.com/watch?v=a1",
                        channel_name="ChA", published_at=yt._iso(), source="test")
        yt.upsert_video("a2", "More $PEPE", "https://www.youtube.com/watch?v=a2",
                        channel_name="ChB", published_at=yt._iso(), source="test")
        reps = yt.get_repeated_promotions(hours=24, min_count=2)
        self.assertIn("PEPE", [r["coin"] for r in reps])


class TestFetchDetailsMocked(unittest.TestCase):
    def test_empty_ids(self):
        details, err = yt.fetch_video_details("fake-key", [])
        self.assertEqual(details, [])
        self.assertIsNone(err)

    def test_quota_error_message(self):
        class FakeResp:
            status_code = 403
            text = '{"error":{"errors":[{"reason":"quotaExceeded"}],"message":"quota"}}'
            def json(self):
                return json.loads(self.text)
        msg = yt._yt_error_message(FakeResp())
        self.assertIn("QUOTA", msg.upper())


if __name__ == "__main__":
    unittest.main()
