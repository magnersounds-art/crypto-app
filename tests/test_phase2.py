"""
Phase 2 tests: trade VP, order book, market_store, binance_gate rate-limit logic.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, ".")

from sr_analysis import volume_profile_from_trades, analyse_order_book, volume_profile_from_candles
import market_store as store
import binance_gate


class TestTradeVolumeProfile(unittest.TestCase):
    def test_basic(self):
        trades = [
            {"p": "100", "q": "1", "T": 1000},
            {"p": "100.5", "q": "5", "T": 1001},
            {"p": "101", "q": "1", "T": 1002},
            {"p": "99", "q": "1", "T": 1003},
        ]
        vp = volume_profile_from_trades(trades, n_bins=10)
        self.assertTrue(vp["ok"])
        self.assertEqual(vp["source"], "trades")
        self.assertIn("trade-based", vp["method"])
        self.assertIsNotNone(vp["poc"])
        self.assertIsNotNone(vp["vah"])
        self.assertIsNotNone(vp["val"])
        self.assertGreaterEqual(vp["vah"], vp["val"])
        self.assertEqual(vp["coverage"]["n_trades"], 4)
        self.assertAlmostEqual(vp["coverage"]["total_qty"], 8.0)

    def test_empty(self):
        vp = volume_profile_from_trades([])
        self.assertFalse(vp["ok"])
        self.assertIsNone(vp["poc"])

    def test_stored_format(self):
        trades = [{"price": 50.0, "qty": 2.0, "time_ms": 1}]
        vp = volume_profile_from_trades(trades, n_bins=5)
        self.assertTrue(vp["ok"])


class TestOrderBook(unittest.TestCase):
    def test_imbalance_and_walls(self):
        bids = [[100.0, 1.0], [99.0, 10.0], [98.0, 1.0]]  # wall at 99
        asks = [[101.0, 1.0], [102.0, 1.0], [103.0, 1.0]]
        ob = analyse_order_book(bids, asks, mid_price=100.5, wall_mult=2.0, ts_ms=int(time.time() * 1000))
        self.assertTrue(ob["ok"])
        self.assertGreater(ob["imbalance"], 0)  # more bid volume
        self.assertTrue(any(w["price"] == 99.0 for w in ob["walls"]))
        self.assertIsNotNone(ob["stale_seconds"])

    def test_empty(self):
        ob = analyse_order_book([], [])
        self.assertFalse(ob["ok"])

    def test_persistent_walls(self):
        bids = [[100.0, 5.0], [99.0, 1.0]]
        asks = [[101.0, 1.0]]
        prev = [
            {"bids": [[100.0, 6.0], [98.0, 1.0]], "asks": [[101.0, 1.0]]},
            {"bids": [[100.05, 5.5], [97.0, 1.0]], "asks": [[101.0, 1.0]]},
        ]
        ob = analyse_order_book(bids, asks, mid_price=100.5, wall_mult=2.0, previous_snapshots=prev)
        self.assertTrue(ob["ok"])
        # 100 should be persistent
        self.assertTrue(any(abs(w["price"] - 100.0) < 0.1 for w in ob["persistent_walls"]))


class TestMarketStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.db = self.tmp.name
        # force schema
        store._conn(self.db)

    def tearDown(self):
        try:
            os.unlink(self.db)
        except OSError:
            pass

    def test_klines_upsert_and_coverage(self):
        rows = [
            [1_000, "10", "12", "9", "11", "100", 1_060, "1000", 10],
            [1_000 + 86_400_000, "11", "13", "10", "12", "110", 1_060 + 86_400_000, "1100", 11],
        ]
        n = store.upsert_klines("BTCUSDT", "1d", rows, db_path=self.db)
        self.assertEqual(n, 2)
        # duplicate should replace not double
        n2 = store.upsert_klines("BTCUSDT", "1d", rows, db_path=self.db)
        self.assertEqual(n2, 2)
        cov = store.kline_coverage("BTCUSDT", "1d", db_path=self.db)
        self.assertEqual(cov["count"], 2)
        got = store.get_klines("BTCUSDT", "1d", db_path=self.db)
        self.assertEqual(len(got), 2)

    def test_gap_detection(self):
        step = 86_400_000
        rows = [
            [1_000, "10", "12", "9", "11", "1", 0, "1", 1],
            [1_000 + step, "10", "12", "9", "11", "1", 0, "1", 1],
            [1_000 + 4 * step, "10", "12", "9", "11", "1", 0, "1", 1],  # gap of 2 candles
        ]
        store.upsert_klines("BTCUSDT", "1d", rows, db_path=self.db)
        gaps = store.find_kline_gaps("BTCUSDT", "1d", step, db_path=self.db)
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0][0], 1_000 + 2 * step)

    def test_agg_trades(self):
        trades = [
            {"a": 1, "p": "100", "q": "0.5", "f": 1, "l": 1, "T": 5000, "m": True},
            {"a": 2, "p": "101", "q": "1.0", "f": 2, "l": 2, "T": 5001, "m": False},
        ]
        store.upsert_agg_trades("BTCUSDT", trades, db_path=self.db)
        # ignore duplicate
        store.upsert_agg_trades("BTCUSDT", trades, db_path=self.db)
        cov = store.agg_trade_coverage("BTCUSDT", db_path=self.db)
        self.assertEqual(cov["count"], 2)
        got = store.get_agg_trades("BTCUSDT", db_path=self.db)
        self.assertEqual(len(got), 2)

    def test_depth_snapshot(self):
        sid = store.save_depth_snapshot(
            "BTCUSDT", 12345, 99,
            [[100.0, 1.0]], [[101.0, 2.0]],
            db_path=self.db,
        )
        self.assertIsNotNone(sid)
        snaps = store.get_depth_snapshots("BTCUSDT", db_path=self.db)
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["bids"][0][0], 100.0)


class TestBinanceGate(unittest.TestCase):
    def setUp(self):
        binance_gate.reset_for_tests()

    def test_success(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = [{"a": 1}]
        mock_resp.headers = {}
        with patch("binance_gate.requests.get", return_value=mock_resp):
            data = binance_gate.request("/api/v3/aggTrades", {"symbol": "BTCUSDT", "limit": 1})
        self.assertEqual(data, [{"a": 1}])

    def test_429_raises_rate_limited(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 429
        mock_resp.headers = {"Retry-After": "2"}
        mock_resp.text = "rate"
        with patch("binance_gate.requests.get", return_value=mock_resp):
            with self.assertRaises(binance_gate.RateLimited) as ctx:
                binance_gate.request("/api/v3/depth", {"symbol": "BTCUSDT"}, max_wait=1)
        self.assertEqual(ctx.exception.http, 429)
        self.assertGreater(binance_gate.blocked_until(), time.time() - 1)

    def test_http_error(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_resp.text = "err"
        mock_resp.headers = {}
        with patch("binance_gate.requests.get", return_value=mock_resp):
            with self.assertRaises(binance_gate.HttpFailure):
                binance_gate.request("/api/v3/ping", max_wait=1)


class TestCandleVpStillWorks(unittest.TestCase):
    def test_fallback(self):
        vp = volume_profile_from_candles(
            [110, 112], [100, 102], [10, 20], n_bins=10
        )
        self.assertTrue(vp["ok"])
        self.assertIn("candle-estimate", vp["method"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
