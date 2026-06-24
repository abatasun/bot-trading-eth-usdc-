"""Whale detector: monitor large WETH & USDC transfers on Base.

Mendeteksi transfer besar (whale) yang bisa menjadi leading indicator
untuk pergerakan harga:
- Whale deposit USDC ke DEX → potensi buy pressure
- Whale deposit WETH ke DEX → potensi sell pressure
- Whale transfer besar antar wallet → repositioning

Data source: Transfer event logs dari WETH & USDC contract di Base
via eth_getLogs (gratis, tanpa API key tambahan).

Strategi:
- Poll setiap N blok (default 50 blok ≈ 100 detik di Base)
- Track net flow: WETH masuk pool vs keluar pool
- Detect single large transfers (> threshold)
- Hitung whale sentiment score (-1 bearish to +1 bullish)
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import List, Optional

from web3 import AsyncWeb3

from src.constants import DEFAULT_WETH_USDC_POOL, USDC_BASE, WETH_BASE

logger = logging.getLogger("data.whale_detector")

# Transfer(address indexed from, address indexed to, uint256 value)
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


@dataclass
class WhaleTransfer:
    """Single whale transfer event."""
    token: str  # "WETH" or "USDC"
    from_addr: str
    to_addr: str
    amount: float  # in human-readable units
    amount_usd: float
    block_number: int
    tx_hash: str
    direction: str  # "to_pool", "from_pool", "other"


@dataclass
class WhaleContext:
    """Aggregated whale activity context for policy decisions."""

    # Net flow ke pool dalam window terakhir
    weth_net_flow_to_pool: float = 0.0  # positif = WETH masuk pool (sell pressure)
    usdc_net_flow_to_pool: float = 0.0  # positif = USDC masuk pool (buy pressure)

    # Jumlah whale transfers
    whale_transfers_count: int = 0
    large_sell_count: int = 0  # WETH → pool
    large_buy_count: int = 0   # USDC → pool

    # Whale sentiment: -1 (bearish/selling) to +1 (bullish/buying)
    whale_sentiment: float = 0.0

    # Largest single transfer
    largest_transfer_usd: float = 0.0
    largest_transfer_direction: str = ""  # "buy" or "sell"

    # Total volume whale (USD)
    total_whale_volume_usd: float = 0.0

    # Metadata
    blocks_scanned: int = 0
    from_block: int = 0
    to_block: int = 0
    timestamp: float = 0.0
    fetch_ok: bool = False
    error: str = ""

    # Recent transfers (untuk logging/dashboard)
    recent_transfers: List[WhaleTransfer] = field(default_factory=list)

    def to_features(self) -> dict:
        """Convert ke feature dict untuk policy/ML."""
        return {
            "whale_sentiment": self.whale_sentiment,
            "whale_weth_net_flow": self.weth_net_flow_to_pool,
            "whale_usdc_net_flow": self.usdc_net_flow_to_pool,
            "whale_large_sell_count": self.large_sell_count,
            "whale_large_buy_count": self.large_buy_count,
            "whale_total_volume_usd": self.total_whale_volume_usd,
            "whale_largest_usd": self.largest_transfer_usd,
        }


class WhaleDetector:
    """Monitor whale transfers on Base chain.

    Scan Transfer events dari WETH dan USDC contracts,
    filter yang >= threshold, dan hitung net flow ke/dari pool.

    Args:
        w3: AsyncWeb3 instance (connected to Base)
        pool_address: Uniswap V3 pool to monitor flow
        weth_threshold: minimum WETH transfer to count as whale (default 5 ETH)
        usdc_threshold: minimum USDC transfer to count as whale (default $10,000)
        lookback_blocks: berapa blok ke belakang untuk scan (default 300 ≈ 10 menit)
        cache_ttl: cache duration in seconds (default 30s)
    """

    def __init__(
        self,
        w3: AsyncWeb3,
        pool_address: str = DEFAULT_WETH_USDC_POOL,
        weth_threshold: float = 5.0,
        usdc_threshold: float = 10_000.0,
        lookback_blocks: int = 300,
        cache_ttl: float = 30.0,
    ):
        self.w3 = w3
        self.pool_address = pool_address.lower()
        self.weth_address = WETH_BASE.lower()
        self.usdc_address = USDC_BASE.lower()
        self.weth_threshold = weth_threshold
        self.usdc_threshold = usdc_threshold
        self.lookback_blocks = lookback_blocks
        self.cache_ttl = cache_ttl
        self._cache: Optional[WhaleContext] = None
        self._cache_ts: float = 0.0

    async def fetch(self, eth_price_usd: float = 2500.0) -> WhaleContext:
        """Fetch whale activity. Return cached jika masih fresh.

        Args:
            eth_price_usd: current ETH price untuk konversi WETH → USD
        """
        now = time.time()
        if self._cache and (now - self._cache_ts) < self.cache_ttl:
            return self._cache

        ctx = WhaleContext(timestamp=now)

        try:
            latest_block = await self.w3.eth.block_number
            from_block = max(0, latest_block - self.lookback_blocks)
            ctx.from_block = from_block
            ctx.to_block = latest_block
            ctx.blocks_scanned = latest_block - from_block

            # Fetch WETH transfers
            weth_transfers = await self._fetch_transfers(
                self.weth_address, from_block, latest_block, eth_price_usd
            )

            # Fetch USDC transfers
            usdc_transfers = await self._fetch_transfers(
                self.usdc_address, from_block, latest_block, eth_price_usd
            )

            # Filter whale-sized transfers
            all_whale: List[WhaleTransfer] = []

            for t in weth_transfers:
                if t.amount >= self.weth_threshold:
                    t.token = "WETH"
                    t.amount_usd = t.amount * eth_price_usd
                    all_whale.append(t)

            for t in usdc_transfers:
                if t.amount >= self.usdc_threshold:
                    t.token = "USDC"
                    t.amount_usd = t.amount
                    all_whale.append(t)

            # Analyze flow
            for t in all_whale:
                ctx.whale_transfers_count += 1
                ctx.total_whale_volume_usd += t.amount_usd

                if t.amount_usd > ctx.largest_transfer_usd:
                    ctx.largest_transfer_usd = t.amount_usd

                if t.direction == "to_pool":
                    if t.token == "WETH":
                        ctx.weth_net_flow_to_pool += t.amount
                        ctx.large_sell_count += 1
                        if t.amount_usd > ctx.largest_transfer_usd:
                            ctx.largest_transfer_direction = "sell"
                    else:
                        ctx.usdc_net_flow_to_pool += t.amount
                        ctx.large_buy_count += 1
                        if t.amount_usd > ctx.largest_transfer_usd:
                            ctx.largest_transfer_direction = "buy"
                elif t.direction == "from_pool":
                    if t.token == "WETH":
                        ctx.weth_net_flow_to_pool -= t.amount
                        ctx.large_buy_count += 1  # WETH keluar pool = someone bought
                    else:
                        ctx.usdc_net_flow_to_pool -= t.amount
                        ctx.large_sell_count += 1  # USDC keluar pool = someone sold

            # Calculate whale sentiment
            buy_pressure = ctx.usdc_net_flow_to_pool + (
                -ctx.weth_net_flow_to_pool * eth_price_usd
                if ctx.weth_net_flow_to_pool < 0 else 0
            )
            sell_pressure = (
                ctx.weth_net_flow_to_pool * eth_price_usd
                if ctx.weth_net_flow_to_pool > 0 else 0
            ) + (-ctx.usdc_net_flow_to_pool if ctx.usdc_net_flow_to_pool < 0 else 0)

            total_pressure = buy_pressure + sell_pressure
            if total_pressure > 0:
                ctx.whale_sentiment = (buy_pressure - sell_pressure) / total_pressure
            else:
                ctx.whale_sentiment = 0.0

            # Clamp to [-1, 1]
            ctx.whale_sentiment = max(-1.0, min(1.0, ctx.whale_sentiment))

            ctx.recent_transfers = sorted(
                all_whale, key=lambda x: x.amount_usd, reverse=True
            )[:10]
            ctx.fetch_ok = True

            logger.debug(
                "Whale scan: %d transfers | sentiment=%.2f | "
                "WETH flow=%.2f | USDC flow=$%.0f | blocks %d-%d",
                ctx.whale_transfers_count, ctx.whale_sentiment,
                ctx.weth_net_flow_to_pool, ctx.usdc_net_flow_to_pool,
                from_block, latest_block,
            )

        except Exception as e:
            ctx.error = str(e)
            ctx.fetch_ok = False
            logger.warning("Whale detection failed: %s", e)

        self._cache = ctx
        self._cache_ts = now
        return ctx

    async def _fetch_transfers(
        self,
        token_address: str,
        from_block: int,
        to_block: int,
        eth_price_usd: float,
    ) -> List[WhaleTransfer]:
        """Fetch Transfer events untuk satu token.

        Chunks requests into small ranges to support RPC providers
        with block range limits (e.g., Alchemy free tier = 10 blocks).
        """
        transfers: List[WhaleTransfer] = []
        chunk_size = 50  # conservative chunk size

        try:
            decimals = 18 if token_address == self.weth_address else 6

            for chunk_start in range(from_block, to_block + 1, chunk_size):
                chunk_end = min(chunk_start + chunk_size - 1, to_block)
                try:
                    logs = await self.w3.eth.get_logs({
                        "address": AsyncWeb3.to_checksum_address(token_address),
                        "topics": [TRANSFER_TOPIC],
                        "fromBlock": chunk_start,
                        "toBlock": chunk_end,
                    })
                except Exception:
                    # If chunked request fails, try even smaller chunks
                    for mini_start in range(chunk_start, chunk_end + 1, 10):
                        mini_end = min(mini_start + 9, chunk_end)
                        try:
                            logs = await self.w3.eth.get_logs({
                                "address": AsyncWeb3.to_checksum_address(token_address),
                                "topics": [TRANSFER_TOPIC],
                                "fromBlock": mini_start,
                                "toBlock": mini_end,
                            })
                        except Exception:
                            continue
                        for log in logs:
                            self._parse_transfer_log(log, token_address, decimals, transfers)
                    continue

                for log in logs:
                    self._parse_transfer_log(log, token_address, decimals, transfers)

        except Exception as e:
            logger.warning("Failed to fetch transfers for %s: %s", token_address[:10], e)

        return transfers

    def _parse_transfer_log(
        self, log, token_address: str, decimals: int, transfers: List[WhaleTransfer]
    ) -> None:
        """Parse a single Transfer event log into a WhaleTransfer."""
        if len(log["topics"]) < 3:
            return

        from_addr = "0x" + log["topics"][1].hex()[-40:]
        to_addr = "0x" + log["topics"][2].hex()[-40:]
        raw_amount = int(log["data"].hex(), 16) if log["data"] else 0
        amount = raw_amount / (10 ** decimals)

        # Determine direction relative to pool
        direction = "other"
        if to_addr.lower() == self.pool_address:
            direction = "to_pool"
        elif from_addr.lower() == self.pool_address:
            direction = "from_pool"

        transfers.append(WhaleTransfer(
            token="WETH" if token_address == self.weth_address else "USDC",
            from_addr=from_addr,
            to_addr=to_addr,
            amount=amount,
            amount_usd=0.0,
            block_number=log["blockNumber"],
            tx_hash=log["transactionHash"].hex() if hasattr(log["transactionHash"], "hex") else str(log["transactionHash"]),
            direction=direction,
        ))
