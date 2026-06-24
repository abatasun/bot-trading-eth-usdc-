"""On-chain price reader: langsung dari Uniswap V3 pool di Base.

Membaca sqrtPriceX96 dari slot0() pool contract untuk mendapatkan
harga ETH/USDC yang paling akurat (tanpa delay API pihak ketiga).

Keuntungan vs API:
- Zero latency (langsung dari state on-chain)
- Tidak kena rate limit
- Bisa detect deviasi harga on-chain vs CEX (arbitrage signal)
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Optional

from web3 import AsyncWeb3

from src.constants import DEFAULT_WETH_USDC_POOL, USDC_BASE, WETH_BASE

logger = logging.getLogger("data.onchain_price")

# Minimal ABI untuk Uniswap V3 Pool
POOL_ABI = [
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
    {
        "inputs": [],
        "name": "liquidity",
        "outputs": [{"internalType": "uint128", "name": "", "type": "uint128"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "token0",
        "outputs": [{"internalType": "address", "name": "", "type": "address"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [],
        "name": "token1",
        "outputs": [{"internalType": "address", "name": "", "type": "address"}],
        "stateMutability": "view",
        "type": "function",
    },
]


@dataclass
class OnchainPriceSnapshot:
    """Snapshot harga on-chain dari Uniswap V3 pool."""

    eth_price_usd: float = 0.0
    sqrt_price_x96: int = 0
    tick: int = 0
    pool_liquidity: int = 0  # in-range liquidity (L)
    timestamp: float = 0.0
    fetch_ok: bool = False
    error: str = ""

    # Deviasi dari harga referensi (CEX/API)
    deviation_pct: float = 0.0  # positif = on-chain lebih mahal


class OnchainPriceReader:
    """Baca harga ETH/USDC langsung dari Uniswap V3 pool on-chain.

    Cache TTL default 10 detik — cukup fresh untuk swing trading
    tanpa spam RPC.
    """

    def __init__(
        self,
        w3: AsyncWeb3,
        pool_address: str = DEFAULT_WETH_USDC_POOL,
        cache_ttl: float = 10.0,
    ):
        self.w3 = w3
        self.pool_address = AsyncWeb3.to_checksum_address(pool_address)
        self.pool = w3.eth.contract(address=self.pool_address, abi=POOL_ABI)
        self.cache_ttl = cache_ttl
        self._cache: Optional[OnchainPriceSnapshot] = None
        self._cache_ts: float = 0.0
        self._token0_is_weth: Optional[bool] = None

    async def _detect_token_order(self) -> bool:
        """Detect apakah token0 = WETH atau USDC."""
        if self._token0_is_weth is not None:
            return self._token0_is_weth
        try:
            token0 = await self.pool.functions.token0().call()
            self._token0_is_weth = token0.lower() == WETH_BASE.lower()
        except Exception:
            # Default: WETH biasanya token0 di Base pools (address lebih kecil)
            self._token0_is_weth = True
        return self._token0_is_weth

    def _sqrt_price_to_eth_usd(self, sqrt_price_x96: int, token0_is_weth: bool) -> float:
        """Convert sqrtPriceX96 ke harga ETH dalam USD.

        sqrtPriceX96 = sqrt(price) * 2^96
        price = token1/token0 (dalam unit terkecil)

        Untuk WETH/USDC pool:
        - Jika token0=WETH: price = USDC_per_WETH * 10^(18-6) / 10^0
          → ETH price = price * 10^(-12)
        - Jika token0=USDC: price = WETH_per_USDC * 10^(6-18) / 10^0
          → ETH price = 1/price * 10^12
        """
        price_ratio = (sqrt_price_x96 ** 2) / (2 ** 192)

        if token0_is_weth:
            # price = USDC/WETH in smallest units
            # USDC has 6 decimals, WETH has 18 decimals
            # Real price = price_ratio * 10^(18-6) = price_ratio * 10^12
            # Wait — actually sqrtPriceX96 encodes token1/token0
            # If token0=WETH, token1=USDC: price = USDC_raw / WETH_raw
            # ETH_USD = price_ratio * 10^(18-6) = price_ratio * 10^12
            eth_price = price_ratio * (10 ** 12)
        else:
            # token0=USDC, token1=WETH: price = WETH_raw / USDC_raw
            # ETH_USD = 1 / (price_ratio * 10^(6-18)) = 1 / (price_ratio * 10^-12)
            #         = 10^12 / price_ratio
            if price_ratio > 0:
                eth_price = (10 ** 12) / price_ratio
            else:
                eth_price = 0.0

        return eth_price

    async def fetch(self, reference_price: float = 0.0) -> OnchainPriceSnapshot:
        """Fetch harga on-chain. Return cached jika masih fresh.

        Args:
            reference_price: harga dari CEX/API untuk hitung deviasi.
        """
        now = time.time()
        if self._cache and (now - self._cache_ts) < self.cache_ttl:
            # Update deviasi jika reference berubah
            if reference_price > 0 and self._cache.eth_price_usd > 0:
                self._cache.deviation_pct = (
                    (self._cache.eth_price_usd - reference_price) / reference_price * 100.0
                )
            return self._cache

        snap = OnchainPriceSnapshot(timestamp=now)

        try:
            token0_is_weth = await self._detect_token_order()
            slot0 = await self.pool.functions.slot0().call()
            sqrt_price_x96 = int(slot0[0])
            tick = int(slot0[1])

            liq = await self.pool.functions.liquidity().call()

            eth_price = self._sqrt_price_to_eth_usd(sqrt_price_x96, token0_is_weth)

            snap.eth_price_usd = eth_price
            snap.sqrt_price_x96 = sqrt_price_x96
            snap.tick = tick
            snap.pool_liquidity = int(liq)
            snap.fetch_ok = True

            if reference_price > 0 and eth_price > 0:
                snap.deviation_pct = (eth_price - reference_price) / reference_price * 100.0

            logger.debug(
                "On-chain price: $%.2f | tick=%d | liq=%d | dev=%.3f%%",
                eth_price, tick, liq, snap.deviation_pct,
            )

        except Exception as e:
            snap.error = str(e)
            snap.fetch_ok = False
            logger.warning("On-chain price fetch failed: %s", e)

        self._cache = snap
        self._cache_ts = now
        return snap
