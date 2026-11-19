"""
Public REST clients for crypto derivative exchanges.

No API keys. Each exchange adapter returns normalised dicts or raises / returns
empty on failure so the orchestrator can continue with other venues.

Supported (modular — add new classes and register in EXCHANGES):
  - Binance USDT-M futures (via www.binance.com when fapi is geo-blocked)
  - Bitget USDT futures
  - Bybit linear
  - OKX SWAP
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import requests

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 12
USER_AGENT = "CryptoApp-ExchangeIntel/1.0"

SYMBOLS = {
    "BTC": {
        "binance": "BTCUSDT",
        "bitget": "BTCUSDT",
        "bybit": "BTCUSDT",
        "okx": "BTC-USDT-SWAP",
    },
    "ETH": {
        "binance": "ETHUSDT",
        "bitget": "ETHUSDT",
        "bybit": "ETHUSDT",
        "okx": "ETH-USDT-SWAP",
    },
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ms_to_iso(ms: Optional[int | float | str]) -> Optional[str]:
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None


def _get(url: str, params: Optional[dict] = None, timeout: int = DEFAULT_TIMEOUT) -> Tuple[Optional[Any], Optional[str]]:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    try:
        r = requests.get(url, params=params, headers=headers, timeout=timeout)
        if r.status_code == 200:
            return r.json(), None
        return None, f"HTTP {r.status_code}: {r.text[:180]}"
    except requests.Timeout:
        return None, "timeout"
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


# ── Base ─────────────────────────────────────────────────────────────────────

class ExchangeClient:
    name: str = "base"

    def fetch_funding(self, base: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def fetch_open_interest(self, base: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def fetch_long_short(self, base: str) -> Optional[Dict[str, Any]]:
        return None  # optional

    def fetch_orderbook(self, base: str, depth: int = 20) -> Optional[Dict[str, Any]]:
        return None

    def fetch_liquidations(self, base: str, limit: int = 20) -> List[Dict[str, Any]]:
        return []

    def fetch_funding_history(self, base: str, limit: int = 20) -> List[Dict[str, Any]]:
        return []


def _summarise_book(bids: List, asks: List, mid: Optional[float]) -> Dict[str, Any]:
    """bids/asks as [[price, qty], ...]"""
    def depth_usd(levels: List, side: str) -> float:
        total = 0.0
        for row in levels:
            try:
                p, q = float(row[0]), float(row[1])
                total += p * q
            except Exception:
                continue
        return total

    bid_usd = depth_usd(bids, "bid")
    ask_usd = depth_usd(asks, "ask")
    imb = None
    if bid_usd + ask_usd > 0:
        imb = (bid_usd - ask_usd) / (bid_usd + ask_usd)
    return {
        "mid_price": mid,
        "bid_depth_usd": bid_usd,
        "ask_depth_usd": ask_usd,
        "bid_levels": len(bids),
        "ask_levels": len(asks),
        "imbalance": imb,
        "raw_summary": {
            "top_bids": bids[:5],
            "top_asks": asks[:5],
        },
    }


# ── Binance ──────────────────────────────────────────────────────────────────

class BinanceClient(ExchangeClient):
    name = "binance"
    # Primary public host; fallback when regional restriction hits fapi.binance.com
    BASES = [
        "https://www.binance.com",
        "https://fapi.binance.com",
    ]

    def _url(self, path: str) -> List[str]:
        return [b + path for b in self.BASES]

    def _try(self, path: str, params: Optional[dict] = None) -> Tuple[Optional[Any], Optional[str]]:
        last_err = None
        for base in self.BASES:
            data, err = _get(base + path, params=params)
            if data is not None:
                return data, None
            last_err = err
        return None, last_err

    def _sym(self, base: str) -> str:
        return SYMBOLS[base]["binance"]

    def fetch_funding(self, base: str) -> Optional[Dict[str, Any]]:
        data, err = self._try("/fapi/v1/premiumIndex", {"symbol": self._sym(base)})
        if not data:
            logger.info("binance funding %s: %s", base, err)
            return None
        return {
            "exchange": self.name,
            "symbol": base,
            "funding_rate": float(data.get("lastFundingRate") or 0),
            "mark_price": float(data.get("markPrice") or 0) or None,
            "index_price": float(data.get("indexPrice") or 0) or None,
            "next_funding_ts": _ms_to_iso(data.get("nextFundingTime")),
            "collected_at": _now_iso(),
        }

    def fetch_open_interest(self, base: str) -> Optional[Dict[str, Any]]:
        data, err = self._try("/fapi/v1/openInterest", {"symbol": self._sym(base)})
        if not data:
            logger.info("binance oi %s: %s", base, err)
            return None
        oi = float(data.get("openInterest") or 0)
        mark = None
        prem, _ = self._try("/fapi/v1/premiumIndex", {"symbol": self._sym(base)})
        if prem:
            mark = float(prem.get("markPrice") or 0) or None
        oi_usd = oi * mark if mark else None
        return {
            "exchange": self.name,
            "symbol": base,
            "open_interest": oi,
            "open_interest_usd": oi_usd,
            "mark_price": mark,
            "collected_at": _now_iso(),
        }

    def fetch_long_short(self, base: str) -> Optional[Dict[str, Any]]:
        data, err = self._try(
            "/futures/data/globalLongShortAccountRatio",
            {"symbol": self._sym(base), "period": "5m", "limit": 1},
        )
        if not data or not isinstance(data, list) or not data:
            logger.info("binance ls %s: %s", base, err)
            return None
        row = data[0]
        long_a = float(row.get("longAccount") or 0)
        short_a = float(row.get("shortAccount") or 0)
        ratio = float(row.get("longShortRatio") or 0)
        return {
            "exchange": self.name,
            "symbol": base,
            "long_ratio": long_a,
            "short_ratio": short_a,
            "long_short_ratio": ratio,
            "ratio_type": "accounts",
            "collected_at": _now_iso(),
        }

    def fetch_orderbook(self, base: str, depth: int = 20) -> Optional[Dict[str, Any]]:
        data, err = self._try("/fapi/v1/depth", {"symbol": self._sym(base), "limit": depth})
        if not data:
            logger.info("binance book %s: %s", base, err)
            return None
        bids = data.get("bids") or []
        asks = data.get("asks") or []
        mid = None
        try:
            if bids and asks:
                mid = (float(bids[0][0]) + float(asks[0][0])) / 2
        except Exception:
            pass
        summary = _summarise_book(bids, asks, mid)
        return {
            "exchange": self.name,
            "symbol": base,
            **summary,
            "collected_at": _now_iso(),
        }

    def fetch_funding_history(self, base: str, limit: int = 20) -> List[Dict[str, Any]]:
        data, err = self._try("/fapi/v1/fundingRate", {"symbol": self._sym(base), "limit": limit})
        if not data or not isinstance(data, list):
            return []
        out = []
        for row in data:
            out.append({
                "exchange": self.name,
                "symbol": base,
                "funding_rate": float(row.get("fundingRate") or 0),
                "mark_price": float(row.get("markPrice") or 0) or None,
                "next_funding_ts": _ms_to_iso(row.get("fundingTime")),
                "collected_at": _ms_to_iso(row.get("fundingTime")) or _now_iso(),
            })
        return out


# ── Bitget ───────────────────────────────────────────────────────────────────

class BitgetClient(ExchangeClient):
    name = "bitget"
    BASE = "https://api.bitget.com"

    def _sym(self, base: str) -> str:
        return SYMBOLS[base]["bitget"]

    def fetch_funding(self, base: str) -> Optional[Dict[str, Any]]:
        data, err = _get(
            f"{self.BASE}/api/v2/mix/market/current-fund-rate",
            {"symbol": self._sym(base), "productType": "USDT-FUTURES"},
        )
        if not data or data.get("code") not in ("00000", 0, "0"):
            logger.info("bitget funding %s: %s %s", base, err, data)
            return None
        rows = data.get("data") or []
        if not rows:
            return None
        row = rows[0] if isinstance(rows, list) else rows
        mark = None
        tick, _ = _get(
            f"{self.BASE}/api/v2/mix/market/ticker",
            {"symbol": self._sym(base), "productType": "USDT-FUTURES"},
        )
        if tick and tick.get("code") in ("00000", 0, "0"):
            trows = tick.get("data") or []
            if trows:
                t = trows[0] if isinstance(trows, list) else trows
                try:
                    mark = float(t.get("lastPr") or t.get("markPrice") or 0) or None
                except Exception:
                    pass
        return {
            "exchange": self.name,
            "symbol": base,
            "funding_rate": float(row.get("fundingRate") or 0),
            "mark_price": mark,
            "index_price": None,
            "next_funding_ts": _ms_to_iso(row.get("nextUpdate")),
            "collected_at": _now_iso(),
        }

    def fetch_open_interest(self, base: str) -> Optional[Dict[str, Any]]:
        data, err = _get(
            f"{self.BASE}/api/v2/mix/market/open-interest",
            {"symbol": self._sym(base), "productType": "USDT-FUTURES"},
        )
        if not data or data.get("code") not in ("00000", 0, "0"):
            logger.info("bitget oi %s: %s", base, err)
            return None
        payload = data.get("data") or {}
        lst = payload.get("openInterestList") or []
        if not lst:
            return None
        row = lst[0]
        oi = float(row.get("size") or 0)
        mark = None
        tick, _ = _get(
            f"{self.BASE}/api/v2/mix/market/ticker",
            {"symbol": self._sym(base), "productType": "USDT-FUTURES"},
        )
        if tick and tick.get("code") in ("00000", 0, "0"):
            trows = tick.get("data") or []
            if trows:
                t = trows[0] if isinstance(trows, list) else trows
                try:
                    mark = float(t.get("lastPr") or 0) or None
                except Exception:
                    pass
        return {
            "exchange": self.name,
            "symbol": base,
            "open_interest": oi,
            "open_interest_usd": oi * mark if mark else None,
            "mark_price": mark,
            "collected_at": _now_iso(),
        }

    def fetch_long_short(self, base: str) -> Optional[Dict[str, Any]]:
        data, err = _get(
            f"{self.BASE}/api/v2/mix/market/account-long-short",
            {"symbol": self._sym(base), "productType": "USDT-FUTURES", "period": "5m"},
        )
        if not data or data.get("code") not in ("00000", 0, "0"):
            logger.info("bitget ls %s: %s", base, err)
            return None
        rows = data.get("data") or []
        if not rows:
            return None
        row = rows[0] if isinstance(rows, list) else rows
        long_r = float(row.get("longAccountRatio") or 0)
        short_r = float(row.get("shortAccountRatio") or 0)
        ratio = (long_r / short_r) if short_r else None
        return {
            "exchange": self.name,
            "symbol": base,
            "long_ratio": long_r,
            "short_ratio": short_r,
            "long_short_ratio": ratio,
            "ratio_type": "accounts",
            "collected_at": _now_iso(),
        }

    def fetch_orderbook(self, base: str, depth: int = 20) -> Optional[Dict[str, Any]]:
        data, err = _get(
            f"{self.BASE}/api/v2/mix/market/merge-depth",
            {"symbol": self._sym(base), "productType": "USDT-FUTURES", "limit": str(depth)},
        )
        if not data or data.get("code") not in ("00000", 0, "0"):
            logger.info("bitget book %s: %s", base, err)
            return None
        payload = data.get("data") or {}
        bids = payload.get("bids") or []
        asks = payload.get("asks") or []
        mid = None
        try:
            if bids and asks:
                mid = (float(bids[0][0]) + float(asks[0][0])) / 2
        except Exception:
            pass
        summary = _summarise_book(bids, asks, mid)
        return {
            "exchange": self.name,
            "symbol": base,
            **summary,
            "collected_at": _now_iso(),
        }

    def fetch_funding_history(self, base: str, limit: int = 20) -> List[Dict[str, Any]]:
        data, err = _get(
            f"{self.BASE}/api/v2/mix/market/history-fund-rate",
            {"symbol": self._sym(base), "productType": "USDT-FUTURES", "pageSize": str(limit)},
        )
        if not data or data.get("code") not in ("00000", 0, "0"):
            return []
        out = []
        for row in data.get("data") or []:
            out.append({
                "exchange": self.name,
                "symbol": base,
                "funding_rate": float(row.get("fundingRate") or 0),
                "mark_price": None,
                "next_funding_ts": _ms_to_iso(row.get("fundingTime")),
                "collected_at": _ms_to_iso(row.get("fundingTime")) or _now_iso(),
            })
        return out


# ── Bybit ────────────────────────────────────────────────────────────────────

class BybitClient(ExchangeClient):
    name = "bybit"
    BASE = "https://api.bybit.com"

    def _sym(self, base: str) -> str:
        return SYMBOLS[base]["bybit"]

    def fetch_funding(self, base: str) -> Optional[Dict[str, Any]]:
        data, err = _get(
            f"{self.BASE}/v5/market/tickers",
            {"category": "linear", "symbol": self._sym(base)},
        )
        if not data or data.get("retCode") not in (0, "0"):
            logger.info("bybit funding %s: %s", base, err or data)
            return None
        rows = (data.get("result") or {}).get("list") or []
        if not rows:
            return None
        row = rows[0]
        return {
            "exchange": self.name,
            "symbol": base,
            "funding_rate": float(row.get("fundingRate") or 0),
            "mark_price": float(row.get("markPrice") or 0) or None,
            "index_price": float(row.get("indexPrice") or 0) or None,
            "next_funding_ts": _ms_to_iso(row.get("nextFundingTime")),
            "collected_at": _now_iso(),
        }

    def fetch_open_interest(self, base: str) -> Optional[Dict[str, Any]]:
        data, err = _get(
            f"{self.BASE}/v5/market/open-interest",
            {"category": "linear", "symbol": self._sym(base), "intervalTime": "5min", "limit": 1},
        )
        if not data or data.get("retCode") not in (0, "0"):
            # Fallback: ticker often includes openInterest
            tick, _ = _get(
                f"{self.BASE}/v5/market/tickers",
                {"category": "linear", "symbol": self._sym(base)},
            )
            if tick and tick.get("retCode") in (0, "0"):
                rows = (tick.get("result") or {}).get("list") or []
                if rows:
                    row = rows[0]
                    oi = float(row.get("openInterest") or 0)
                    mark = float(row.get("markPrice") or 0) or None
                    return {
                        "exchange": self.name,
                        "symbol": base,
                        "open_interest": oi,
                        "open_interest_usd": float(row.get("openInterestValue") or 0) or (oi * mark if mark else None),
                        "mark_price": mark,
                        "collected_at": _now_iso(),
                    }
            logger.info("bybit oi %s: %s", base, err)
            return None
        rows = (data.get("result") or {}).get("list") or []
        if not rows:
            return None
        row = rows[0]
        oi = float(row.get("openInterest") or 0)
        mark = None
        tick, _ = _get(
            f"{self.BASE}/v5/market/tickers",
            {"category": "linear", "symbol": self._sym(base)},
        )
        if tick and tick.get("retCode") in (0, "0"):
            trows = (tick.get("result") or {}).get("list") or []
            if trows:
                mark = float(trows[0].get("markPrice") or 0) or None
        return {
            "exchange": self.name,
            "symbol": base,
            "open_interest": oi,
            "open_interest_usd": oi * mark if mark else None,
            "mark_price": mark,
            "collected_at": _now_iso(),
        }

    def fetch_long_short(self, base: str) -> Optional[Dict[str, Any]]:
        data, err = _get(
            f"{self.BASE}/v5/market/account-ratio",
            {"category": "linear", "symbol": self._sym(base), "period": "5min", "limit": 1},
        )
        if not data or data.get("retCode") not in (0, "0"):
            logger.info("bybit ls %s: %s", base, err)
            return None
        rows = (data.get("result") or {}).get("list") or []
        if not rows:
            return None
        row = rows[0]
        buy = float(row.get("buyRatio") or 0)
        sell = float(row.get("sellRatio") or 0)
        ratio = (buy / sell) if sell else None
        return {
            "exchange": self.name,
            "symbol": base,
            "long_ratio": buy,
            "short_ratio": sell,
            "long_short_ratio": ratio,
            "ratio_type": "accounts",
            "collected_at": _now_iso(),
        }

    def fetch_orderbook(self, base: str, depth: int = 20) -> Optional[Dict[str, Any]]:
        data, err = _get(
            f"{self.BASE}/v5/market/orderbook",
            {"category": "linear", "symbol": self._sym(base), "limit": depth},
        )
        if not data or data.get("retCode") not in (0, "0"):
            logger.info("bybit book %s: %s", base, err)
            return None
        result = data.get("result") or {}
        bids = result.get("b") or []
        asks = result.get("a") or []
        mid = None
        try:
            if bids and asks:
                mid = (float(bids[0][0]) + float(asks[0][0])) / 2
        except Exception:
            pass
        summary = _summarise_book(bids, asks, mid)
        return {
            "exchange": self.name,
            "symbol": base,
            **summary,
            "collected_at": _now_iso(),
        }


# ── OKX ──────────────────────────────────────────────────────────────────────

class OKXClient(ExchangeClient):
    name = "okx"
    BASE = "https://www.okx.com"

    def _sym(self, base: str) -> str:
        return SYMBOLS[base]["okx"]

    def fetch_funding(self, base: str) -> Optional[Dict[str, Any]]:
        data, err = _get(
            f"{self.BASE}/api/v5/public/funding-rate",
            {"instId": self._sym(base)},
        )
        if not data or data.get("code") not in ("0", 0):
            logger.info("okx funding %s: %s", base, err)
            return None
        rows = data.get("data") or []
        if not rows:
            return None
        row = rows[0]
        mark = None
        md, _ = _get(
            f"{self.BASE}/api/v5/public/mark-price",
            {"instType": "SWAP", "instId": self._sym(base)},
        )
        if md and md.get("code") in ("0", 0) and md.get("data"):
            try:
                mark = float(md["data"][0].get("markPx") or 0) or None
            except Exception:
                pass
        return {
            "exchange": self.name,
            "symbol": base,
            "funding_rate": float(row.get("fundingRate") or 0),
            "mark_price": mark,
            "index_price": None,
            "next_funding_ts": _ms_to_iso(row.get("fundingTime") or row.get("nextFundingTime")),
            "collected_at": _now_iso(),
        }

    def fetch_open_interest(self, base: str) -> Optional[Dict[str, Any]]:
        data, err = _get(
            f"{self.BASE}/api/v5/public/open-interest",
            {"instType": "SWAP", "instId": self._sym(base)},
        )
        if not data or data.get("code") not in ("0", 0):
            logger.info("okx oi %s: %s", base, err)
            return None
        rows = data.get("data") or []
        if not rows:
            return None
        row = rows[0]
        oi = float(row.get("oiCcy") or row.get("oi") or 0)
        oi_usd = float(row.get("oiUsd") or 0) or None
        mark = None
        if oi_usd and oi:
            mark = oi_usd / oi
        return {
            "exchange": self.name,
            "symbol": base,
            "open_interest": oi,
            "open_interest_usd": oi_usd,
            "mark_price": mark,
            "collected_at": _now_iso(),
        }

    def fetch_long_short(self, base: str) -> Optional[Dict[str, Any]]:
        # OKX returns [ts, ratio] where ratio is long/short account ratio
        ccy = base  # BTC / ETH
        data, err = _get(
            f"{self.BASE}/api/v5/rubik/stat/contracts/long-short-account-ratio",
            {"ccy": ccy, "period": "5m"},
        )
        if not data or data.get("code") not in ("0", 0):
            logger.info("okx ls %s: %s", base, err)
            return None
        rows = data.get("data") or []
        if not rows:
            return None
        # Newest first typically
        row = rows[0]
        try:
            ratio = float(row[1])
        except Exception:
            return None
        # ratio = long/short → long = r/(1+r), short = 1/(1+r) if ratio is long/short
        long_r = ratio / (1 + ratio) if ratio is not None else None
        short_r = 1 / (1 + ratio) if ratio is not None else None
        return {
            "exchange": self.name,
            "symbol": base,
            "long_ratio": long_r,
            "short_ratio": short_r,
            "long_short_ratio": ratio,
            "ratio_type": "accounts",
            "collected_at": _now_iso(),
        }

    def fetch_orderbook(self, base: str, depth: int = 20) -> Optional[Dict[str, Any]]:
        data, err = _get(
            f"{self.BASE}/api/v5/market/books",
            {"instId": self._sym(base), "sz": str(min(depth, 400))},
        )
        if not data or data.get("code") not in ("0", 0):
            logger.info("okx book %s: %s", base, err)
            return None
        rows = data.get("data") or []
        if not rows:
            return None
        book = rows[0]
        bids = book.get("bids") or []
        asks = book.get("asks") or []
        # OKX levels are [px, sz, liquidated_orders, num_orders]
        mid = None
        try:
            if bids and asks:
                mid = (float(bids[0][0]) + float(asks[0][0])) / 2
        except Exception:
            pass
        summary = _summarise_book(bids, asks, mid)
        return {
            "exchange": self.name,
            "symbol": base,
            **summary,
            "collected_at": _now_iso(),
        }

    def fetch_liquidations(self, base: str, limit: int = 20) -> List[Dict[str, Any]]:
        uly = f"{base}-USDT"
        data, err = _get(
            f"{self.BASE}/api/v5/public/liquidation-orders",
            {"instType": "SWAP", "uly": uly, "state": "filled", "limit": str(limit)},
        )
        if not data or data.get("code") not in ("0", 0):
            logger.info("okx liq %s: %s", base, err)
            return []
        out = []
        for block in data.get("data") or []:
            for d in block.get("details") or []:
                try:
                    px = float(d.get("bkPx") or 0)
                    sz = float(d.get("sz") or 0)
                    side = (d.get("posSide") or d.get("side") or "").lower()
                    # posSide short/long indicates the liquidated position
                    if side in ("short", "sell"):
                        side_norm = "short"
                    elif side in ("long", "buy"):
                        side_norm = "long"
                    else:
                        side_norm = side or "unknown"
                    out.append({
                        "exchange": self.name,
                        "symbol": base,
                        "side": side_norm,
                        "price": px,
                        "quantity": sz,
                        "notional_usd": px * sz if px and sz else None,
                        "event_time": _ms_to_iso(d.get("ts") or d.get("time")),
                        "collected_at": _now_iso(),
                    })
                except Exception:
                    continue
        return out

    def fetch_funding_history(self, base: str, limit: int = 20) -> List[Dict[str, Any]]:
        data, err = _get(
            f"{self.BASE}/api/v5/public/funding-rate-history",
            {"instId": self._sym(base), "limit": str(limit)},
        )
        if not data or data.get("code") not in ("0", 0):
            return []
        out = []
        for row in data.get("data") or []:
            out.append({
                "exchange": self.name,
                "symbol": base,
                "funding_rate": float(row.get("fundingRate") or row.get("realizedRate") or 0),
                "mark_price": None,
                "next_funding_ts": _ms_to_iso(row.get("fundingTime")),
                "collected_at": _ms_to_iso(row.get("fundingTime")) or _now_iso(),
            })
        return out


# Registry — add new exchanges here without touching the page
EXCHANGES: Dict[str, ExchangeClient] = {
    "binance": BinanceClient(),
    "bitget": BitgetClient(),
    "bybit": BybitClient(),
    "okx": OKXClient(),
}


def collect_all(
    bases: Optional[List[str]] = None,
    exchange_names: Optional[List[str]] = None,
    include_liquidations: bool = True,
) -> Dict[str, Any]:
    """
    Fetch live metrics from registered exchanges.
    Returns structured results and per-exchange status (never invents zeros).
    """
    bases = bases or ["BTC", "ETH"]
    names = exchange_names or list(EXCHANGES.keys())
    result = {
        "funding": [],
        "open_interest": [],
        "long_short": [],
        "orderbook": [],
        "liquidations": [],
        "status": {},  # exchange -> {ok: bool, metrics: {...}, errors: []}
        "collected_at": _now_iso(),
    }

    for name in names:
        client = EXCHANGES.get(name)
        if not client:
            continue
        status = {"ok": False, "metrics": {}, "errors": []}
        for base in bases:
            # Funding
            try:
                row = client.fetch_funding(base)
                if row:
                    result["funding"].append(row)
                    status["metrics"][f"funding_{base}"] = "ok"
                else:
                    status["metrics"][f"funding_{base}"] = "unavailable"
            except Exception as e:
                status["errors"].append(f"funding_{base}: {e}")
                status["metrics"][f"funding_{base}"] = "error"

            # OI
            try:
                row = client.fetch_open_interest(base)
                if row:
                    result["open_interest"].append(row)
                    status["metrics"][f"oi_{base}"] = "ok"
                else:
                    status["metrics"][f"oi_{base}"] = "unavailable"
            except Exception as e:
                status["errors"].append(f"oi_{base}: {e}")
                status["metrics"][f"oi_{base}"] = "error"

            # Long/short
            try:
                row = client.fetch_long_short(base)
                if row:
                    result["long_short"].append(row)
                    status["metrics"][f"ls_{base}"] = "ok"
                else:
                    status["metrics"][f"ls_{base}"] = "unavailable"
            except Exception as e:
                status["errors"].append(f"ls_{base}: {e}")
                status["metrics"][f"ls_{base}"] = "error"

            # Order book
            try:
                row = client.fetch_orderbook(base)
                if row:
                    result["orderbook"].append(row)
                    status["metrics"][f"book_{base}"] = "ok"
                else:
                    status["metrics"][f"book_{base}"] = "unavailable"
            except Exception as e:
                status["errors"].append(f"book_{base}: {e}")
                status["metrics"][f"book_{base}"] = "error"

            if include_liquidations:
                try:
                    rows = client.fetch_liquidations(base)
                    result["liquidations"].extend(rows)
                    status["metrics"][f"liq_{base}"] = "ok" if rows else "unavailable"
                except Exception as e:
                    status["errors"].append(f"liq_{base}: {e}")
                    status["metrics"][f"liq_{base}"] = "error"

            time.sleep(0.15)  # light pacing

        status["ok"] = any(v == "ok" for v in status["metrics"].values())
        result["status"][name] = status

    return result
