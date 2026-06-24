"""Unified on-chain context aggregator.

Menggabungkan semua on-chain data sources (whale detector, on-chain price,
liquidity monitor) menjadi satu OnchainContext yang bisa dipakai oleh
policy/runner.

Desain:
- Single entry point: `OnchainAggregator.fetch()` → `OnchainContext`
- Parallel fetch semua sources (asyncio.gather)
- Graceful degradation: jika satu source gagal, yang lain tetap jalan
- Cache per-source (masing-masing punya TTL sendiri)
- Feature dict untuk ML/policy integration
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Dict, Optional

from web3 import AsyncWeb3

from src.constants import DEFAULT_WETH_USDC_POOL
from src.data.liquidity_monitor import LiquidityContext, LiquidityMonitor
from src.data.onchain_price import OnchainPriceReader, OnchainPriceSnapshot
from src.data.whale_detector import WhaleContext, WhaleDetector

logger = logging.getLogger("data.onchain_context")


@dataclass
class OnchainContext:
    """Combined on-chain context from all data sources.

    Dipakai oleh policy.evaluate() sebagai optional parameter untuk
    enhance trading decisions dengan on-chain intelligence.
    """

    # Sub-contexts
    whale: WhaleContext = field(default_factory=WhaleContext)
    price: OnchainPriceSnapshot = field(default_factory=OnchainPriceSnapshot)
    liquidity: LiquidityContext = field(default_factory=LiquidityContext)

    # Composite signals (derived from all sources)
    onchain_bullish_score: float = 0.0  # -1 (bearish) to +1 (bullish)
    execution_safe: bool = True  # False jika liquidity terlalu tipis
    price_deviation_alert: bool = False  # True jika on-chain vs CEX > threshold

    # Metadata
    timestamp: float = 0.0
    sources_ok: int = 0  # berapa source yang berhasil fetch
    total_sources: int = 3

    def to_features(self) -> Dict[str, float]:
        """Gabungkan semua features untuk ML/policy."""
        features: Dict[str, float] = {}
        if self.whale.fetch_ok:
            features.update(self.whale.to_features())
        if self.liquidity.fetch_ok:
            features.update(self.liquidity.to_features())
        features["onchain_bullish_score"] = self.onchain_bullish_score
        features["onchain_execution_safe"] = float(self.execution_safe)
        features["onchain_price_deviation_pct"] = self.price.deviation_pct
        return features

    @property
    def is_available(self) -> bool:
        """True jika minimal 1 source berhasil fetch."""
        return self.sources_ok > 0


class OnchainAggregator:
    """Aggregator untuk semua on-chain data sources.

    Inisialisasi sekali, lalu panggil fetch() setiap tick.
    Masing-masing source punya cache sendiri sehingga tidak
    semua harus re-fetch setiap kali.

    Args:
        w3: AsyncWeb3 instance (connected to Base)
        pool_address: Uniswap V3 pool to monitor
        whale_threshold_eth: minimum ETH transfer for whale detection
        whale_threshold_usdc: minimum USDC transfer for whale detection
        whale_lookback_blocks: blocks to scan for whale transfers
        liq_lookback_blocks: blocks to scan for liquidity events
        thin_liq_threshold: minimum liquidity considered "safe"
        price_deviation_alert_pct: threshold for price deviation alert
    """

    def __init__(
        self,
        w3: AsyncWeb3,
        pool_address: str = DEFAULT_WETH_USDC_POOL,
        *,
        whale_threshold_eth: float = 5.0,
        whale_threshold_usdc: float = 10_000.0,
        whale_lookback_blocks: int = 300,
        liq_lookback_blocks: int = 600,
        thin_liq_threshold: int = 10**15,
        price_deviation_alert_pct: float = 0.5,
    ):
        self.w3 = w3
        self.whale_detector = WhaleDetector(
            w3, pool_address,
            weth_threshold=whale_threshold_eth,
            usdc_threshold=whale_threshold_usdc,
            lookback_blocks=whale_lookback_blocks,
        )
        self.price_reader = OnchainPriceReader(w3, pool_address)
        self.liq_monitor = LiquidityMonitor(
            w3, pool_address,
            lookback_blocks=liq_lookback_blocks,
            thin_liquidity_threshold=thin_liq_threshold,
        )
        self.deviation_alert_pct = price_deviation_alert_pct

        # Patch 2026-06-17: cache untuk elak Alchemy 429
        # On-chain data tidak berubah cepet (whale transfer butuh menit/jam)
        # Cache 5 menit cukup untuk tick 1-menit tanpa spam RPC
        self._cache_ttl = 300  # 5 menit
        self._cached_ctx = None
        self._cached_ts = 0.0

    async def fetch(self, reference_price: float = 0.0) -> OnchainContext:
        """Fetch semua on-chain data secara parallel.

        Args:
            reference_price: harga dari CEX/API candle untuk deviasi check.

        Returns:
            OnchainContext dengan semua sub-contexts populated.
            Graceful: jika satu source gagal, yang lain tetap ada.
        """
        # Patch 2026-06-17: cache check untuk elak Alchemy 429
        import time as _t
        now = _t.time()
        if self._cached_ctx is not None and (now - self._cached_ts) < self._cache_ttl:
            logger.debug("On-chain: pakai cache (age=%.0fs)", now - self._cached_ts)
            return self._cached_ctx

        ctx = OnchainContext(timestamp=now)

        # Parallel fetch semua sources
        results = await asyncio.gather(
            self.price_reader.fetch(reference_price),
            self.whale_detector.fetch(reference_price if reference_price > 0 else 2500.0),
            self.liq_monitor.fetch(),
            return_exceptions=True,
        )

        # Parse results
        price_result, whale_result, liq_result = results

        if isinstance(price_result, OnchainPriceSnapshot):
            ctx.price = price_result
            if price_result.fetch_ok:
                ctx.sources_ok += 1
        elif isinstance(price_result, Exception):
            logger.warning("On-chain price fetch exception: %s", price_result)

        if isinstance(whale_result, WhaleContext):
            ctx.whale = whale_result
            if whale_result.fetch_ok:
                ctx.sources_ok += 1
        elif isinstance(whale_result, Exception):
            logger.warning("Whale detector exception: %s", whale_result)

        if isinstance(liq_result, LiquidityContext):
            ctx.liquidity = liq_result
            if liq_result.fetch_ok:
                ctx.sources_ok += 1
        elif isinstance(liq_result, Exception):
            logger.warning("Liquidity monitor exception: %s", liq_result)

        # Compute composite signals
        ctx.execution_safe = not ctx.liquidity.is_thin_liquidity
        ctx.price_deviation_alert = (
            abs(ctx.price.deviation_pct) > self.deviation_alert_pct
        )

        # Bullish score: weighted combination
        # whale_sentiment (40%) + liquidity_score (30%) + price_deviation (30%)
        whale_w = ctx.whale.whale_sentiment if ctx.whale.fetch_ok else 0.0
        liq_w = ctx.liquidity.liquidity_score if ctx.liquidity.fetch_ok else 0.0
        # Price deviation: negative = on-chain cheaper = bullish (arb buy)
        price_w = -ctx.price.deviation_pct / 2.0 if ctx.price.fetch_ok else 0.0
        price_w = max(-1.0, min(1.0, price_w))

        ctx.onchain_bullish_score = max(-1.0, min(1.0,
            whale_w * 0.4 + liq_w * 0.3 + price_w * 0.3
        ))

        logger.info(
            "OnchainContext: sources=%d/%d | bullish=%.2f | "
            "whale=%.2f | liq=%.2f | price_dev=%.3f%% | exec_safe=%s",
            ctx.sources_ok, ctx.total_sources,
            ctx.onchain_bullish_score,
            whale_w, liq_w, ctx.price.deviation_pct,
            ctx.execution_safe,
        )

        # Patch 2026-06-17: simpan ke cache sebelum return
        self._cached_ctx = ctx
        self._cached_ts = now
        return ctx
