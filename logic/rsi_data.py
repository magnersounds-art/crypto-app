"""
rsi_data.py — 14-period RSI and RSI SMA(14) from Binance daily klines.

Uses GET https://api.binance.com/api/v3/klines?interval=1d&limit=50
Does not block the Home page on failure; returns partial/empty results safely.
"""
from __future__ import annotations

import logging
import time
from typing import Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

BINANCE = "https://api.binance.com/api/v3/klines"
TIMEOUT = 12
RSI_PERIOD = 14
SMA_PERIOD = 14
LIMIT = 50

# CoinGecko id → Binance USDT pair (only pairs that normally exist on Binance spot)
BINANCE_SYMBOLS: Dict[str, str] = {
    "fetch-ai": "FETUSDT",
    "render-token": "RENDERUSDT",
    "bittensor": "TAOUSDT",
    "akash-network": "AKTUSDT",
    # grass may not list — skip if missing
    "ondo-finance": "ONDOUSDT",
    "mantra": "OMUSDT",
    "pendle": "PENDLEUSDT",
    "centrifuge": "CFGUSDT",
    # clearpool often absent
    "solana": "SOLUSDT",
    "avalanche-2": "AVAXUSDT",
    "sui": "SUIUSDT",
    "aptos": "APTUSDT",
    "near": "NEARUSDT",
    "cosmos": "ATOMUSDT",
    "the-open-network": "TONUSDT",
    "immutable-x": "IMXUSDT",
    "gala": "GALAUSDT",
    "axie-infinity": "AXSUSDT",
    "beam-2": "BEAMUSDT",
    "pixels": "PIXELUSDT",
    "gods-unchained": "GODSUSDT",
    "ripple": "XRPUSDT",
    "stellar": "XLMUSDT",
    "algorand": "ALGOUSDT",
    "quant-network": "QNTUSDT",
    "hedera-hashgraph": "HBARUSDT",
    "iota": "IOTAUSDT",
    "monero": "XMRUSDT",
    "zcash": "ZECUSDT",
    "secret": "SCRTUSDT",
    # pirate-chain often absent
    "dash": "DASHUSDT",
    "dogecoin": "DOGEUSDT",
    "shiba-inu": "SHIBUSDT",
    "pepe": "PEPEUSDT",
    "dogwifcoin": "WIFUSDT",
    "bonk": "BONKUSDT",
    "floki": "FLOKIUSDT",
    # brett may be BRETTUSDT
    "brett": "BRETTUSDT",
    "helium": "HNTUSDT",
    "iotex": "IOTXUSDT",
    # hivemapper / dimo may be absent
    "uniswap": "UNIUSDT",
    "aave": "AAVEUSDT",
    "curve-dao-token": "CRVUSDT",
    "jupiter-exchange-solana": "JUPUSDT",
    # hyperliquid / sky may vary
    "lido-dao": "LDOUSDT",
}


def calc_rsi(closes: List[float], period: int = RSI_PERIOD) -> List[Optional[float]]:
    """Wilder RSI on closing prices. Returns list aligned with closes (None until seeded)."""
    n = len(closes)
    out: List[Optional[float]] = [None] * n
    if n < period + 1:
        return out
    gains = []
    losses = []
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        out[period] = 100.0
    else:
        rs = avg_gain / avg_loss
        out[period] = 100.0 - (100.0 / (1.0 + rs))
    for i in range(period + 1, n):
        d = closes[i] - closes[i - 1]
        gain = max(d, 0.0)
        loss = max(-d, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        if avg_loss == 0:
            out[i] = 100.0
        else:
            rs = avg_gain / avg_loss
            out[i] = 100.0 - (100.0 / (1.0 + rs))
    return out


def calc_sma(series: List[Optional[float]], period: int = SMA_PERIOD) -> List[Optional[float]]:
    """SMA of RSI values (skips None). SMA is of the RSI series, not of price."""
    out: List[Optional[float]] = [None] * len(series)
    buf: List[float] = []
    for i, v in enumerate(series):
        if v is None:
            buf = []
            continue
        buf.append(float(v))
        if len(buf) > period:
            buf.pop(0)
        if len(buf) == period:
            out[i] = sum(buf) / period
    return out


def _fetch_closes(symbol: str) -> Optional[List[float]]:
    try:
        r = requests.get(
            BINANCE,
            params={"symbol": symbol, "interval": "1d", "limit": LIMIT},
            timeout=TIMEOUT,
        )
        if r.status_code != 200:
            return None
        rows = r.json()
        if not isinstance(rows, list) or len(rows) < RSI_PERIOD + 2:
            return None
        closes = [float(row[4]) for row in rows]  # close index
        return closes
    except Exception as e:
        logger.debug("Binance klines %s failed: %s", symbol, e)
        return None


def interpret_rsi(rsi: Optional[float], sma: Optional[float]) -> str:
    if rsi is None:
        return "insufficient data"
    if sma is None:
        if rsi >= 70:
            return "elevated RSI"
        if rsi <= 30:
            return "depressed RSI"
        return "RSI mid-range"
    if rsi > sma:
        return "RSI above its SMA"
    if rsi < sma:
        return "RSI below its SMA"
    return "RSI at its SMA"


def fetch_rsi_table(coin_ids: List[str], pause_s: float = 0.05) -> List[dict]:
    """
    For each CoinGecko id, compute RSI(14) and RSI SMA(14) from Binance daily closes.
    Missing symbols / API failures → row with None values (not fabricated).
    """
    rows = []
    for cid in coin_ids:
        sym = BINANCE_SYMBOLS.get(cid)
        entry = {
            "id": cid,
            "symbol": sym.replace("USDT", "") if sym else cid,
            "rsi": None,
            "rsi_sma": None,
            "interpretation": "no Binance pair" if not sym else "unavailable",
        }
        if not sym:
            rows.append(entry)
            continue
        closes = _fetch_closes(sym)
        if not closes:
            entry["interpretation"] = "unavailable"
            rows.append(entry)
            if pause_s:
                time.sleep(pause_s)
            continue
        rsi_series = calc_rsi(closes)
        sma_series = calc_sma(rsi_series)
        rsi = rsi_series[-1]
        sma = sma_series[-1]
        entry["rsi"] = round(rsi, 1) if rsi is not None else None
        entry["rsi_sma"] = round(sma, 1) if sma is not None else None
        entry["interpretation"] = interpret_rsi(entry["rsi"], entry["rsi_sma"])
        rows.append(entry)
        if pause_s:
            time.sleep(pause_s)
    return rows
