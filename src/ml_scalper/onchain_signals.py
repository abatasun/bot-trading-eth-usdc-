"""On-chain & derivatives signals for ML Scalper (FREE, no API key needed).

Data sources (all from Binance Futures public API):
1. Open Interest — total outstanding futures contracts
2. Funding Rate — periodic payment between longs/shorts
3. Long/Short Ratio — proportion of accounts long vs short
4. Taker Buy/Sell Volume — aggressive buying vs selling

These signals provide "smart money" insight without paying for Nansen:
- Rising OI + positive funding = leveraged longs piling in (potential squeeze)
- Falling OI + negative funding = shorts dominating (potential bounce)
- Extreme long/short ratio = contrarian signal (crowd usually wrong)
- Taker buy volume spike = aggressive buying (momentum confirmation)

Usage:
    from src.ml_scalper.onchain_signals import OnchainSignals, DerivativesContext
    
    signals = OnchainSignals()
    ctx = await signals.fetch()  # DerivativesContext with all metrics
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import aiohttp
import numpy as np

logger = logging.getLogger("ml_scalper.onchain")

# Binance Futures public endpoints (no API key required)
FAPI_BASE = "https://fapi.binance.com"
SYMBOL = "ETHUSDT"


@dataclass
class DerivativesContext:
    """Derivatives market context for ML Scalper policy enhancement.
    
    All values are normalized/relative for easy consumption by the model.
    """
    # Open Interest
    open_interest_usd: float = 0.0          # current OI in USD
    oi_change_1h_pct: float = 0.0           # OI change over last 1 hour (%)
    oi_change_4h_pct: float = 0.0           # OI change over last 4 hours (%)
    
    # Funding Rate
    funding_rate: float = 0.0               # current funding rate (e.g., 0.0001 = 0.01%)
    funding_rate_annualized: float = 0.0    # annualized (funding × 3 × 365)
    funding_sentiment: float = 0.0          # -1 (extreme short) to +1 (extreme long)
    
    # Long/Short Ratio
    long_short_ratio: float = 1.0           # >1 = more longs, <1 = more shorts
    ls_ratio_change_1h: float = 0.0         # change in ratio over 1h
    
    # Taker Buy/Sell
    taker_buy_ratio: float = 0.5            # buy_vol / total_vol (0.5 = neutral)
    taker_imbalance: float = 0.0            # (buy - sell) / total, range -1 to +1
    
    # Composite signals
    leverage_sentiment: float = 0.0         # combined: funding + OI direction (-1 to +1)
    contrarian_signal: float = 0.0          # extreme crowd positioning → contrarian
    
    # Metadata
    timestamp: int = 0
    fetch_ok: bool = False
    error: str = ""

    def to_features(self) -> Dict[str, float]:
        """Convert to feature dict for ML model input."""
        return {
            "deriv_oi_change_1h": self.oi_change_1h_pct,
            "deriv_oi_change_4h": self.oi_change_4h_pct,
            "deriv_funding_rate": self.funding_rate * 10000,  # scale to basis points
            "deriv_funding_sentiment": self.funding_sentiment,
            "deriv_ls_ratio": self.long_short_ratio,
            "deriv_ls_change_1h": self.ls_ratio_change_1h,
            "deriv_taker_buy_ratio": self.taker_buy_ratio,
            "deriv_taker_imbalance": self.taker_imbalance,
            "deriv_leverage_sentiment": self.leverage_sentiment,
            "deriv_contrarian_signal": self.contrarian_signal,
        }


class OnchainSignals:
    """Fetch free derivatives data from Binance Futures API.
    
    All endpoints are public (no API key needed).
    Rate limit: 2400 requests/minute (very generous).
    """

    def __init__(self, symbol: str = SYMBOL, cache_ttl_seconds: float = 60.0):
        self.symbol = symbol
        self.cache_ttl = cache_ttl_seconds
        self._cache: Optional[DerivativesContext] = None
        self._cache_ts: float = 0.0

    async def fetch(self) -> DerivativesContext:
        """Fetch all derivatives signals. Returns cached if fresh enough."""
        now = time.time()
        if self._cache and (now - self._cache_ts) < self.cache_ttl:
            return self._cache

        ctx = DerivativesContext(timestamp=int(now))

        try:
            async with aiohttp.ClientSession() as session:
                # Fetch all data concurrently
                results = await asyncio.gather(
                    self._fetch_open_interest(session),
                    self._fetch_oi_history(session),
                    self._fetch_funding_rate(session),
                    self._fetch_long_short_ratio(session),
                    self._fetch_taker_volume(session),
                    return_exceptions=True,
                )

                # Parse results
                oi_current, oi_history, funding, ls_ratio, taker = results

                # Open Interest
                if isinstance(oi_current, dict):
                    ctx.open_interest_usd = float(oi_current.get("openInterest", 0)) * float(oi_current.get("markPrice", 0)) if "markPrice" in oi_current else float(oi_current.get("openInterest", 0))

                if isinstance(oi_history, list) and len(oi_history) >= 2:
                    current_oi = float(oi_history[-1].get("sumOpenInterestValue", 0))
                    # 1h change (12 × 5min bars ago)
                    idx_1h = max(0, len(oi_history) - 13)
                    oi_1h_ago = float(oi_history[idx_1h].get("sumOpenInterestValue", 0))
                    if oi_1h_ago > 0:
                        ctx.oi_change_1h_pct = (current_oi - oi_1h_ago) / oi_1h_ago * 100.0
                    # 4h change (48 × 5min bars ago)
                    idx_4h = max(0, len(oi_history) - 49)
                    oi_4h_ago = float(oi_history[idx_4h].get("sumOpenInterestValue", 0))
                    if oi_4h_ago > 0:
                        ctx.oi_change_4h_pct = (current_oi - oi_4h_ago) / oi_4h_ago * 100.0
                    ctx.open_interest_usd = current_oi

                # Funding Rate
                if isinstance(funding, list) and funding:
                    latest_funding = float(funding[-1].get("fundingRate", 0))
                    ctx.funding_rate = latest_funding
                    ctx.funding_rate_annualized = latest_funding * 3 * 365 * 100  # annualized %
                    # Sentiment: normalize funding to -1..+1 range
                    # Typical range: -0.001 to +0.001 (extreme: ±0.003)
                    ctx.funding_sentiment = np.clip(latest_funding / 0.001, -1.0, 1.0)

                # Long/Short Ratio
                if isinstance(ls_ratio, list) and len(ls_ratio) >= 2:
                    current_ls = float(ls_ratio[-1].get("longShortRatio", 1.0))
                    ctx.long_short_ratio = current_ls
                    # 1h change
                    idx_1h_ls = max(0, len(ls_ratio) - 13)
                    ls_1h_ago = float(ls_ratio[idx_1h_ls].get("longShortRatio", 1.0))
                    ctx.ls_ratio_change_1h = current_ls - ls_1h_ago

                # Taker Buy/Sell Volume
                if isinstance(taker, list) and taker:
                    # Sum last 12 bars (1 hour)
                    recent = taker[-12:] if len(taker) >= 12 else taker
                    total_buy = sum(float(t.get("buyVol", 0)) for t in recent)
                    total_sell = sum(float(t.get("sellVol", 0)) for t in recent)
                    total = total_buy + total_sell
                    if total > 0:
                        ctx.taker_buy_ratio = total_buy / total
                        ctx.taker_imbalance = (total_buy - total_sell) / total

                # Composite signals
                ctx.leverage_sentiment = np.clip(
                    ctx.funding_sentiment * 0.5 + np.sign(ctx.oi_change_1h_pct) * 0.5,
                    -1.0, 1.0
                )

                # Contrarian: extreme L/S ratio → opposite signal
                # ETH L/S ratio typical range: 1.5 – 4.0 (longs usually dominate)
                # Neutral zone: 1.8 – 2.5 → no signal
                # Extreme long (>3.5): bearish contrarian (crowd too long)
                # Extreme short (<1.2): bullish contrarian (crowd too short)
                ls = ctx.long_short_ratio
                if ls > 3.5:
                    # Normalize: 3.5→0, 5.0→-1.0
                    ctx.contrarian_signal = -min(1.0, (ls - 3.5) / 1.5)
                elif ls > 2.5:
                    # Mild bearish: 2.5→0, 3.5→-0.5
                    ctx.contrarian_signal = -min(0.5, (ls - 2.5) / 2.0)
                elif ls < 1.2:
                    # Extreme short: 1.2→0, 0.5→+1.0
                    ctx.contrarian_signal = min(1.0, (1.2 - ls) / 0.7)
                elif ls < 1.8:
                    # Mild bullish: 1.8→0, 1.2→+0.5
                    ctx.contrarian_signal = min(0.5, (1.8 - ls) / 1.2)
                else:
                    ctx.contrarian_signal = 0.0
                ctx.contrarian_signal = float(np.clip(ctx.contrarian_signal, -1.0, 1.0))

                ctx.fetch_ok = True

        except Exception as e:
            ctx.error = str(e)
            logger.warning("Failed to fetch derivatives signals: %s", e)

        self._cache = ctx
        self._cache_ts = now
        return ctx

    async def _fetch_open_interest(self, session: aiohttp.ClientSession) -> dict:
        """GET /fapi/v1/openInterest"""
        url = f"{FAPI_BASE}/fapi/v1/openInterest?symbol={self.symbol}"
        async with session.get(url) as resp:
            if resp.status == 200:
                return await resp.json()
            return {}

    async def _fetch_oi_history(self, session: aiohttp.ClientSession) -> list:
        """GET /futures/data/openInterestHist — 5min periods, last 4h."""
        url = (
            f"{FAPI_BASE}/futures/data/openInterestHist"
            f"?symbol={self.symbol}&period=5m&limit=50"
        )
        async with session.get(url) as resp:
            if resp.status == 200:
                return await resp.json()
            return []

    async def _fetch_funding_rate(self, session: aiohttp.ClientSession) -> list:
        """GET /fapi/v1/fundingRate — last few funding rates."""
        url = f"{FAPI_BASE}/fapi/v1/fundingRate?symbol={self.symbol}&limit=10"
        async with session.get(url) as resp:
            if resp.status == 200:
                return await resp.json()
            return []

    async def _fetch_long_short_ratio(self, session: aiohttp.ClientSession) -> list:
        """GET /futures/data/globalLongShortAccountRatio — 5min periods."""
        url = (
            f"{FAPI_BASE}/futures/data/globalLongShortAccountRatio"
            f"?symbol={self.symbol}&period=5m&limit=50"
        )
        async with session.get(url) as resp:
            if resp.status == 200:
                return await resp.json()
            return []

    async def _fetch_taker_volume(self, session: aiohttp.ClientSession) -> list:
        """GET /futures/data/takerlongshortRatio — taker buy/sell volume."""
        url = (
            f"{FAPI_BASE}/futures/data/takerlongshortRatio"
            f"?symbol={self.symbol}&period=5m&limit=50"
        )
        async with session.get(url) as resp:
            if resp.status == 200:
                return await resp.json()
            return []


def fetch_derivatives_sync() -> DerivativesContext:
    """Synchronous wrapper for use in non-async code."""
    return asyncio.run(OnchainSignals().fetch())
