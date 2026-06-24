"""Market Data Fetcher: ambil data tambahan untuk AI agent.

Data yang di-fetch (semua gratis, tanpa API key):

1. BTC Dominance     — dari CoinGecko
2. Funding Rate ETH  — dari Binance Futures
3. Open Interest ETH — dari Binance Futures
4. Fear & Greed Index — dari alternative.me
5. Gas Price ETH L1  — dari Etherscan/beaconcha.in

Semua data di-cache 5 menit untuk hindari rate limit.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Optional

import aiohttp

logger = logging.getLogger("ai_agent.market_data")

# Cache sederhana
_cache: dict[str, tuple[float, any]] = {}
_CACHE_TTL = 300  # 5 menit


def _get_cached(key: str):
    if key in _cache:
        ts, val = _cache[key]
        if time.time() - ts < _CACHE_TTL:
            return val
    return None


def _set_cached(key: str, val):
    _cache[key] = (time.time(), val)


@dataclass
class MarketSnapshot:
    """Snapshot data market tambahan untuk AI agent."""
    # BTC Dominance (%)
    btc_dominance: Optional[float] = None

    # ETH Funding Rate (per 8h, dari Binance Futures)
    # Positif = longs bayar shorts (market bullish/overleveraged)
    # Negatif = shorts bayar longs (market bearish)
    eth_funding_rate: Optional[float] = None

    # ETH Open Interest (USD) — total posisi futures terbuka
    eth_open_interest_usd: Optional[float] = None

    # Fear & Greed Index (0-100)
    # 0-25 = Extreme Fear (beli signal)
    # 75-100 = Extreme Greed (jual signal)
    fear_greed_index: Optional[int] = None
    fear_greed_label: Optional[str] = None

    # ETH L1 Gas (Gwei) — proxy untuk on-chain activity
    eth_gas_gwei: Optional[float] = None

    # Timestamp fetch
    fetched_at: Optional[float] = None

    def summary(self) -> str:
        parts = []
        if self.btc_dominance is not None:
            parts.append(f"BTC.D={self.btc_dominance:.1f}%")
        if self.eth_funding_rate is not None:
            parts.append(f"Fund={self.eth_funding_rate*100:.4f}%")
        if self.eth_open_interest_usd is not None:
            oi_m = self.eth_open_interest_usd / 1e6
            parts.append(f"OI=${oi_m:.0f}M")
        if self.fear_greed_index is not None:
            parts.append(f"F&G={self.fear_greed_index}({self.fear_greed_label})")
        if self.eth_gas_gwei is not None:
            parts.append(f"Gas={self.eth_gas_gwei:.0f}gwei")
        return " | ".join(parts) if parts else "no data"


async def fetch_btc_dominance(session: aiohttp.ClientSession) -> Optional[float]:
    """BTC dominance dari CoinGecko global data."""
    cached = _get_cached("btc_dom")
    if cached is not None:
        return cached

    try:
        url = "https://api.coingecko.com/api/v3/global"
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()
            dom = data.get("data", {}).get("market_cap_percentage", {}).get("btc")
            if dom is not None:
                _set_cached("btc_dom", float(dom))
                return float(dom)
    except Exception as e:
        logger.debug("BTC dominance fetch failed: %s", e)
    return None


async def fetch_eth_funding_rate(session: aiohttp.ClientSession) -> Optional[float]:
    """ETH perpetual funding rate dari Binance Futures."""
    cached = _get_cached("eth_funding")
    if cached is not None:
        return cached

    try:
        url = "https://fapi.binance.com/fapi/v1/fundingRate"
        params = {"symbol": "ETHUSDT", "limit": "1"}
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()
            if data and len(data) > 0:
                rate = float(data[0].get("fundingRate", 0))
                _set_cached("eth_funding", rate)
                return rate
    except Exception as e:
        logger.debug("ETH funding rate fetch failed: %s", e)
    return None


async def fetch_eth_open_interest(session: aiohttp.ClientSession) -> Optional[float]:
    """ETH open interest (USD) dari Binance Futures."""
    cached = _get_cached("eth_oi")
    if cached is not None:
        return cached

    try:
        url = "https://fapi.binance.com/fapi/v1/openInterest"
        params = {"symbol": "ETHUSDT"}
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()
            oi_eth = float(data.get("openInterest", 0))
            # Perlu harga untuk convert ke USD
            price_url = "https://fapi.binance.com/fapi/v1/ticker/price"
            async with session.get(price_url, params={"symbol": "ETHUSDT"},
                                   timeout=aiohttp.ClientTimeout(total=5)) as presp:
                pdata = await presp.json()
                price = float(pdata.get("price", 0))
            oi_usd = oi_eth * price
            _set_cached("eth_oi", oi_usd)
            return oi_usd
    except Exception as e:
        logger.debug("ETH OI fetch failed: %s", e)
    return None


async def fetch_fear_greed(session: aiohttp.ClientSession) -> tuple[Optional[int], Optional[str]]:
    """Crypto Fear & Greed Index dari alternative.me."""
    cached = _get_cached("fear_greed")
    if cached is not None:
        return cached

    try:
        url = "https://api.alternative.me/fng/?limit=1"
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None, None
            data = await resp.json()
            items = data.get("data", [])
            if items:
                val = int(items[0].get("value", 0))
                label = items[0].get("value_classification", "")
                result = (val, label)
                _set_cached("fear_greed", result)
                return result
    except Exception as e:
        logger.debug("Fear & Greed fetch failed: %s", e)
    return None, None


async def fetch_eth_gas(session: aiohttp.ClientSession) -> Optional[float]:
    """ETH L1 gas price (Gwei) dari public API."""
    cached = _get_cached("eth_gas")
    if cached is not None:
        return cached

    try:
        # Pakai beaconcha.in API (gratis, no key)
        url = "https://beaconcha.in/api/v1/execution/gasnow"
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()
            # Response: {"data": {"rapid": X, "fast": X, "standard": X, "slow": X}}
            gas_data = data.get("data", {})
            standard = gas_data.get("standard") or gas_data.get("fast")
            if standard:
                gwei = float(standard) / 1e9 if standard > 1e6 else float(standard)
                _set_cached("eth_gas", gwei)
                return gwei
    except Exception as e:
        logger.debug("ETH gas fetch failed: %s", e)
    return None


async def fetch_market_snapshot(session: aiohttp.ClientSession) -> MarketSnapshot:
    """Fetch semua data market sekaligus (parallel)."""
    results = await asyncio.gather(
        fetch_btc_dominance(session),
        fetch_eth_funding_rate(session),
        fetch_eth_open_interest(session),
        fetch_fear_greed(session),
        fetch_eth_gas(session),
        return_exceptions=True,
    )

    btc_dom = results[0] if not isinstance(results[0], Exception) else None
    funding = results[1] if not isinstance(results[1], Exception) else None
    oi = results[2] if not isinstance(results[2], Exception) else None
    fg = results[3] if not isinstance(results[3], Exception) else (None, None)
    gas = results[4] if not isinstance(results[4], Exception) else None

    fg_val, fg_label = fg if isinstance(fg, tuple) else (None, None)

    return MarketSnapshot(
        btc_dominance=btc_dom,
        eth_funding_rate=funding,
        eth_open_interest_usd=oi,
        fear_greed_index=fg_val,
        fear_greed_label=fg_label,
        eth_gas_gwei=gas,
        fetched_at=time.time(),
    )
