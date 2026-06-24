"""Liquidity monitor: track pool depth & changes on Uniswap V3 Base.

Monitor likuiditas pool WETH/USDC untuk detect:
- Liquidity removal (whale menarik LP → potensi volatilitas tinggi)
- Liquidity addition (confidence signal)
- Thin liquidity (slippage risk tinggi → skip trade)
- Liquidity concentration (tick range sempit → breakout imminent)

Data source: Uniswap V3 pool contract on Base (liquidity(), slot0())
+ Mint/Burn event logs untuk detect perubahan.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import List, Optional

from web3 import AsyncWeb3

from src.constants import DEFAULT_WETH_USDC_POOL

logger = logging.getLogger("data.liquidity_monitor")

# Event topics
# Mint(address sender, address indexed owner, int24 indexed tickLower,
#      int24 indexed tickUpper, uint128 amount, uint256 amount0, uint256 amount1)
MINT_TOPIC = "0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde"
# Burn(address indexed owner, int24 indexed tickLower,
#      int24 indexed tickUpper, uint128 amount, uint256 amount0, uint256 amount1)
BURN_TOPIC = "0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c"


POOL_LIQUIDITY_ABI = [
    {
        "inputs": [],
        "name": "liquidity",
        "outputs": [{"internalType": "uint128", "name": "", "type": "uint128"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "slot0",
        "outputs": [
            {"internalType": "uint160", "name": "sqrtPriceX96", "type": "uint160"},
            {"internalType": "int24", "name": "tick", "type": "int24"},
            {"internalType": "uint16", "name": "observationIndex", "type": "uint16"},
            {"internalType": "uint16", "name": "observationCardinality", "type": "uint16"},
            {"internalType": "uint16", "name": "observationCardinalityNext", "type": "uint16"},
            {"internalType": "uint8", "name": "feeProtocol", "type": "uint8"},
            {"internalType": "bool", "name": "unlocked", "type": "bool"},
        ],
        "stateMutability": "view",
        "type": "function",
    },
]


@dataclass
class LiquidityEvent:
    """Single Mint or Burn event."""
    event_type: str  # "mint" or "burn"
    tick_lower: int
    tick_upper: int
    liquidity_delta: int  # positif untuk mint, negatif untuk burn
    block_number: int
    tx_hash: str


@dataclass
class LiquidityContext:
    """Aggregated liquidity context for policy decisions."""

    # Current pool state
    current_liquidity: int = 0  # in-range liquidity (L)
    current_tick: int = 0

    # Liquidity changes in lookback window
    net_liquidity_change: int = 0  # positif = net addition
    mint_count: int = 0
    burn_count: int = 0
    total_minted: int = 0
    total_burned: int = 0

    # Derived signals
    liquidity_change_pct: float = 0.0  # % change vs baseline
    is_thin_liquidity: bool = False  # below threshold → risky
    liquidity_trend: str = "stable"  # "increasing", "decreasing", "stable"

    # Liquidity score: -1 (draining/dangerous) to +1 (deep/safe)
    liquidity_score: float = 0.0

    # Metadata
    blocks_scanned: int = 0
    from_block: int = 0
    to_block: int = 0
    timestamp: float = 0.0
    fetch_ok: bool = False
    error: str = ""

    recent_events: List[LiquidityEvent] = field(default_factory=list)

    def to_features(self) -> dict:
        """Convert ke feature dict untuk policy/ML."""
        return {
            "liq_score": self.liquidity_score,
            "liq_change_pct": self.liquidity_change_pct,
            "liq_is_thin": float(self.is_thin_liquidity),
            "liq_mint_count": self.mint_count,
            "liq_burn_count": self.burn_count,
            "liq_net_change": self.net_liquidity_change,
        }


class LiquidityMonitor:
    """Monitor Uniswap V3 pool liquidity on Base.

    Track in-range liquidity dan Mint/Burn events untuk detect
    perubahan signifikan yang bisa impact trading.

    Args:
        w3: AsyncWeb3 instance (connected to Base)
        pool_address: Uniswap V3 pool address
        lookback_blocks: blok ke belakang untuk scan events (default 600 ≈ 20 min)
        thin_liquidity_threshold: minimum L yang dianggap "safe" (default 1e15)
        cache_ttl: cache duration in seconds (default 30s)
    """

    def __init__(
        self,
        w3: AsyncWeb3,
        pool_address: str = DEFAULT_WETH_USDC_POOL,
        lookback_blocks: int = 600,
        thin_liquidity_threshold: int = 10**15,
        cache_ttl: float = 30.0,
    ):
        self.w3 = w3
        self.pool_address = AsyncWeb3.to_checksum_address(pool_address)
        self.pool = w3.eth.contract(
            address=self.pool_address, abi=POOL_LIQUIDITY_ABI
        )
        self.lookback_blocks = lookback_blocks
        self.thin_threshold = thin_liquidity_threshold
        self.cache_ttl = cache_ttl
        self._cache: Optional[LiquidityContext] = None
        self._cache_ts: float = 0.0
        self._baseline_liquidity: Optional[int] = None

    async def fetch(self) -> LiquidityContext:
        """Fetch liquidity state & recent events. Return cached if fresh."""
        now = time.time()
        if self._cache and (now - self._cache_ts) < self.cache_ttl:
            return self._cache

        ctx = LiquidityContext(timestamp=now)

        try:
            # Current pool state
            slot0 = await self.pool.functions.slot0().call()
            current_tick = int(slot0[1])
            current_liq = await self.pool.functions.liquidity().call()
            current_liq = int(current_liq)

            ctx.current_liquidity = current_liq
            ctx.current_tick = current_tick

            # Set baseline on first fetch
            if self._baseline_liquidity is None:
                self._baseline_liquidity = current_liq

            # Fetch Mint/Burn events
            latest_block = await self.w3.eth.block_number
            from_block = max(0, latest_block - self.lookback_blocks)
            ctx.from_block = from_block
            ctx.to_block = latest_block
            ctx.blocks_scanned = latest_block - from_block

            events = await self._fetch_events(from_block, latest_block)
            ctx.recent_events = events[-20:]  # keep last 20

            # Aggregate
            for ev in events:
                if ev.event_type == "mint":
                    ctx.mint_count += 1
                    ctx.total_minted += ev.liquidity_delta
                else:
                    ctx.burn_count += 1
                    ctx.total_burned += abs(ev.liquidity_delta)

            ctx.net_liquidity_change = ctx.total_minted - ctx.total_burned

            # Liquidity change percentage vs baseline
            if self._baseline_liquidity and self._baseline_liquidity > 0:
                ctx.liquidity_change_pct = (
                    (current_liq - self._baseline_liquidity)
                    / self._baseline_liquidity * 100.0
                )

            # Thin liquidity detection
            ctx.is_thin_liquidity = current_liq < self.thin_threshold

            # Trend detection
            if ctx.net_liquidity_change > 0 and ctx.mint_count > ctx.burn_count:
                ctx.liquidity_trend = "increasing"
            elif ctx.net_liquidity_change < 0 and ctx.burn_count > ctx.mint_count:
                ctx.liquidity_trend = "decreasing"
            else:
                ctx.liquidity_trend = "stable"

            # Liquidity score: -1 to +1
            # Based on: current level vs threshold + trend
            level_score = 0.0
            if current_liq >= self.thin_threshold * 3:
                level_score = 1.0  # very deep
            elif current_liq >= self.thin_threshold:
                level_score = 0.5  # adequate
            else:
                level_score = -0.5  # thin

            trend_score = 0.0
            if ctx.liquidity_trend == "increasing":
                trend_score = 0.3
            elif ctx.liquidity_trend == "decreasing":
                trend_score = -0.3

            ctx.liquidity_score = max(-1.0, min(1.0, level_score + trend_score))
            ctx.fetch_ok = True

            # Update baseline (slow EMA)
            self._baseline_liquidity = int(
                self._baseline_liquidity * 0.95 + current_liq * 0.05
            )

            logger.debug(
                "Liquidity: L=%d | tick=%d | change=%.2f%% | "
                "trend=%s | score=%.2f | mints=%d burns=%d",
                current_liq, current_tick, ctx.liquidity_change_pct,
                ctx.liquidity_trend, ctx.liquidity_score,
                ctx.mint_count, ctx.burn_count,
            )

        except Exception as e:
            ctx.error = str(e)
            ctx.fetch_ok = False
            logger.warning("Liquidity monitor failed: %s", e)

        self._cache = ctx
        self._cache_ts = now
        return ctx

    async def _fetch_events(
        self, from_block: int, to_block: int
    ) -> List[LiquidityEvent]:
        """Fetch Mint and Burn events from pool.

        Chunks requests to support RPC providers with block range limits.
        """
        events: List[LiquidityEvent] = []
        chunk_size = 50

        try:
            for chunk_start in range(from_block, to_block + 1, chunk_size):
                chunk_end = min(chunk_start + chunk_size - 1, to_block)

                # Fetch Mint events
                mint_logs = await self._safe_get_logs(MINT_TOPIC, chunk_start, chunk_end)
                for log in mint_logs:
                    try:
                        data_hex = log["data"].hex() if hasattr(log["data"], "hex") else log["data"]
                        if data_hex.startswith("0x"):
                            data_hex = data_hex[2:]
                        if len(data_hex) >= 64:
                            liq_delta = int(data_hex[:32], 16)
                            tick_lower = self._decode_int24(log["topics"][2]) if len(log["topics"]) > 2 else 0
                            tick_upper = self._decode_int24(log["topics"][3]) if len(log["topics"]) > 3 else 0
                            events.append(LiquidityEvent(
                                event_type="mint",
                                tick_lower=tick_lower,
                                tick_upper=tick_upper,
                                liquidity_delta=liq_delta,
                                block_number=log["blockNumber"],
                                tx_hash=log["transactionHash"].hex() if hasattr(log["transactionHash"], "hex") else str(log["transactionHash"]),
                            ))
                    except Exception:
                        continue

                # Fetch Burn events
                burn_logs = await self._safe_get_logs(BURN_TOPIC, chunk_start, chunk_end)
                for log in burn_logs:
                    try:
                        data_hex = log["data"].hex() if hasattr(log["data"], "hex") else log["data"]
                        if data_hex.startswith("0x"):
                            data_hex = data_hex[2:]
                        if len(data_hex) >= 64:
                            liq_delta = int(data_hex[:32], 16)
                            tick_lower = self._decode_int24(log["topics"][1]) if len(log["topics"]) > 1 else 0
                            tick_upper = self._decode_int24(log["topics"][2]) if len(log["topics"]) > 2 else 0
                            events.append(LiquidityEvent(
                                event_type="burn",
                                tick_lower=tick_lower,
                                tick_upper=tick_upper,
                                liquidity_delta=-liq_delta,
                                block_number=log["blockNumber"],
                                tx_hash=log["transactionHash"].hex() if hasattr(log["transactionHash"], "hex") else str(log["transactionHash"]),
                            ))
                    except Exception:
                        continue

        except Exception as e:
            logger.warning("Failed to fetch liquidity events: %s", e)

        return sorted(events, key=lambda x: x.block_number)

    async def _safe_get_logs(self, topic: str, from_block: int, to_block: int) -> list:
        """Get logs with fallback to smaller chunks on failure."""
        try:
            return await self.w3.eth.get_logs({
                "address": self.pool_address,
                "topics": [topic],
                "fromBlock": from_block,
                "toBlock": to_block,
            })
        except Exception:
            # Fallback: 10-block mini chunks
            all_logs = []
            for mini_start in range(from_block, to_block + 1, 10):
                mini_end = min(mini_start + 9, to_block)
                try:
                    logs = await self.w3.eth.get_logs({
                        "address": self.pool_address,
                        "topics": [topic],
                        "fromBlock": mini_start,
                        "toBlock": mini_end,
                    })
                    all_logs.extend(logs)
                except Exception:
                    continue
            return all_logs

    @staticmethod
    def _decode_int24(topic_bytes) -> int:
        """Decode int24 from 32-byte topic."""
        if hasattr(topic_bytes, "hex"):
            raw = int(topic_bytes.hex(), 16)
        else:
            raw = int(topic_bytes, 16) if isinstance(topic_bytes, str) else int(topic_bytes)
        # int24: if bit 23 is set, it's negative
        if raw >= 2**23:
            raw -= 2**24
        return raw
