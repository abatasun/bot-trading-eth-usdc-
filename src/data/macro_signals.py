"""Macro signals: Fear & Greed, ETH/BTC ratio, Futures basis.

All data sources are free and require no API key.

1. Fear & Greed Index — alternative.me API
2. ETH/BTC ratio — Binance ETHBTC klines
3. Futures basis — Binance mark price vs index price

Usage:
    from src.data.macro_signals import MacroSignals
    signals = MacroSignals()
    ctx = await signals.fetch()
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Optional

import aiohttp
import numpy as np

logger = logging.getLogger("data.macro_signals")


@dataclass
class MacroContext:
    """Macro market signals for enhanced trading decisions."""

    # Fear & Greed Index (0-100)
    fear_greed_value: int = 50
    fear_greed_label: str = "Neutral"  # Extreme Fear/Fear/Neutral/Greed/Extreme Greed
    fear_greed_signal: float = 0.0  # -1 (extreme greed=sell) to +1 (extreme fear=buy)

    # ETH/BTC ratio
    eth_btc_price: float = 0.0
    eth_btc_ema20: float = 0.0
    eth_btc_deviation_pct: float = 0.0  # negative = ETH underperforming (buy signal)
    eth_btc_signal: float = 0.0  # -1 to +1 (positive = ETH undervalued vs BTC)

    # Futures basis (mark - index)
    futures_basis_pct: float = 0.0  # positive = contango, negative = backwardation
    futures_basis_signal: float = 0.0  # -1 (extreme contango=sell) to +1 (backwardation=buy)

    # Composite
    macro_bullish_score: float = 0.0  # -1 to +1

    # Metadata
    timestamp: float = 0.0
    sources_ok: int = 0
    fetch_ok: bool = False
    error: str = ""


class MacroSignals:
    """Fetch macro market signals from free APIs.

    All endpoints are public, no API key needed.
    Cache TTL default 300s (5 min) — macro data changes slowly.
    """

    def __init__(self, cache_ttl: float = 300.0):
        self.cache_ttl = cache_ttl
        self._cache: Optional[MacroContext] = None
        self._cache_ts: float = 0.0

    async def fetch(self) -> MacroContext:
        """Fetch all macro signals. Returns cached if fresh."""
        now = time.time()
        if self._cache and (now - self._cache_ts) < self.cache_ttl:
            return self._cache

        ctx = MacroContext(timestamp=now)

        async with aiohttp.ClientSession() as session:
            # Fetch all concurrently
            import asyncio
            results = await asyncio.gather(
                self._fetch_fear_greed(session),
                self._fetch_eth_btc(session),
                self._fetch_futures_basis(session),
                return_exceptions=True,
            )

            fg_result, ethbtc_result, basis_result = results

            # Fear & Greed
            if isinstance(fg_result, dict) and fg_result:
                ctx.fear_greed_value = fg_result.get("value", 50)
                ctx.fear_greed_label = fg_result.get("label", "Neutral")
                # Signal: fear=buy (+1), greed=sell (-1)
                # 0-25=extreme fear, 25-45=fear, 45-55=neutral, 55-75=greed, 75-100=extreme greed
                v = ctx.fear_greed_value
                if v <= 25:
                    ctx.fear_greed_signal = 1.0  # extreme fear = strong buy
                elif v <= 40:
                    ctx.fear_greed_signal = 0.5  # fear = moderate buy
                elif v <= 60:
                    ctx.fear_greed_signal = 0.0  # neutral
                elif v <= 75:
                    ctx.fear_greed_signal = -0.5  # greed = moderate sell
                else:
                    ctx.fear_greed_signal = -1.0  # extreme greed = strong sell
                ctx.sources_ok += 1

            # ETH/BTC
            if isinstance(ethbtc_result, dict) and ethbtc_result:
                ctx.eth_btc_price = ethbtc_result.get("price", 0)
                ctx.eth_btc_ema20 = ethbtc_result.get("ema20", 0)
                if ctx.eth_btc_ema20 > 0:
                    ctx.eth_btc_deviation_pct = (
                        (ctx.eth_btc_price - ctx.eth_btc_ema20) / ctx.eth_btc_ema20 * 100
                    )
                # Signal: ETH underperforming BTC (negative deviation) = buy ETH
                # Deviation < -5% = strong buy, > +5% = sell
                dev = ctx.eth_btc_deviation_pct
                ctx.eth_btc_signal = float(np.clip(-dev / 5.0, -1.0, 1.0))
                ctx.sources_ok += 1

            # Futures basis
            if isinstance(basis_result, dict) and basis_result:
                ctx.futures_basis_pct = basis_result.get("basis_pct", 0)
                # Signal: backwardation (negative basis) = bearish extreme = buy
                # contango > 1% = bullish/overleveraged = potential sell
                basis = ctx.futures_basis_pct
                if basis < -0.5:
                    ctx.futures_basis_signal = 1.0  # backwardation = buy
                elif basis < 0:
                    ctx.futures_basis_signal = 0.5
                elif basis < 0.5:
                    ctx.futures_basis_signal = 0.0  # normal contango
                elif basis < 1.0:
                    ctx.futures_basis_signal = -0.3
                else:
                    ctx.futures_basis_signal = -0.7  # high contango = overleveraged
                ctx.sources_ok += 1

        # Composite macro score
        signals = [ctx.fear_greed_signal, ctx.eth_btc_signal, ctx.futures_basis_signal]
        weights = [0.4, 0.35, 0.25]
        ctx.macro_bullish_score = float(np.clip(
            sum(s * w for s, w in zip(signals, weights)), -1.0, 1.0
        ))

        ctx.fetch_ok = ctx.sources_ok > 0

        logger.info(
            "Macro: F&G=%d(%s) ETH/BTC=%.5f(dev=%+.1f%%) basis=%+.3f%% | "
            "bullish=%.2f sources=%d/3",
            ctx.fear_greed_value, ctx.fear_greed_label,
            ctx.eth_btc_price, ctx.eth_btc_deviation_pct,
            ctx.futures_basis_pct, ctx.macro_bullish_score, ctx.sources_ok,
        )

        self._cache = ctx
        self._cache_ts = now
        return ctx

    async def _fetch_fear_greed(self, session: aiohttp.ClientSession) -> dict:
        """Fetch Fear & Greed Index from alternative.me."""
        try:
            url = "https://api.alternative.me/fng/?limit=1"
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    items = data.get("data", [])
                    if items:
                        return {
                            "value": int(items[0].get("value", 50)),
                            "label": items[0].get("value_classification", "Neutral"),
                        }
        except Exception as e:
            logger.debug("Fear & Greed fetch failed: %s", e)
        return {}

    async def _fetch_eth_btc(self, session: aiohttp.ClientSession) -> dict:
        """Fetch ETH/BTC price and compute EMA20."""
        try:
            url = "https://api.binance.com/api/v3/klines?symbol=ETHBTC&interval=4h&limit=25"
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if data and len(data) >= 20:
                        closes = [float(k[4]) for k in data]
                        # Simple EMA20
                        arr = np.array(closes, dtype=float)
                        k = 2.0 / 21.0
                        ema_val = float(arr[0])
                        for v in arr[1:]:
                            ema_val = v * k + ema_val * (1 - k)
                        return {
                            "price": closes[-1],
                            "ema20": ema_val,
                        }
        except Exception as e:
            logger.debug("ETH/BTC fetch failed: %s", e)
        return {}

    async def _fetch_futures_basis(self, session: aiohttp.ClientSession) -> dict:
        """Fetch futures basis (mark price vs index price)."""
        try:
            url = "https://fapi.binance.com/fapi/v1/premiumIndex?symbol=ETHUSDT"
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    mark = float(data.get("markPrice", 0))
                    index = float(data.get("indexPrice", 0))
                    if index > 0:
                        basis_pct = (mark - index) / index * 100
                        return {"basis_pct": basis_pct}
        except Exception as e:
            logger.debug("Futures basis fetch failed: %s", e)
        return {}
