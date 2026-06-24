"""Divergence swap executor: wraps UniswapV3Executor for full-balance swaps.

Provides two executor classes:
- ``DivergenceSwapExecutor`` — live mode, wraps UniswapV3Executor with gas
  checks, QuoterV2 fallback, token approvals, and retry logic.
- ``PaperSwapExecutor`` — paper mode, simulates swaps via PaperBroker with
  0.3% fee + 0.5% slippage (effective 80 bps).

Both return a ``SwapResult`` dataclass with success/failure info.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Optional

from src.execution.paper_broker import PaperBroker
from src.execution.uniswap_v3 import UniswapV3Executor
from src.rsi_divergence.config import RsiDivSettings

logger = logging.getLogger(__name__)

# Retry backoff schedule: 5s, 15s, 45s (exponential ×3)
_RETRY_DELAYS = [5, 15, 45]
_MAX_RETRIES = 3

# Combined fee + slippage for paper mode: 0.3% fee + 0.5% slippage = 80 bps
_PAPER_EFFECTIVE_SLIPPAGE_BPS = 80


@dataclass
class SwapResult:
    """Result of a swap attempt (live or paper)."""

    success: bool
    tx_hash: str = ""
    amount_in: float = 0.0
    amount_out: float = 0.0
    price: float = 0.0
    gas_cost_eth: float = 0.0
    error: str = ""


class DivergenceSwapExecutor:
    """Wraps UniswapV3Executor with divergence-specific logic.

    Features:
    - Full balance swaps (100% minus gas reserve for ETH sells)
    - Gas cost check (skip if estimated gas > gas_limit_eth)
    - QuoterV2 for expected output; fallback to spot price if QuoterV2 reverts
    - 50 bps slippage tolerance, 120s deadline
    - Token approval check before swap (approve max uint256 if needed)
    - Retry logic: 3 attempts with exponential backoff (5s, 15s, 45s)
    """

    def __init__(self, uniswap: UniswapV3Executor, settings: RsiDivSettings):
        self.uniswap = uniswap
        self.settings = settings

    async def swap_all_usdc_to_eth(
        self, usdc_balance: float, spot_price: float
    ) -> SwapResult:
        """Swap entire USDC balance to ETH.

        Args:
            usdc_balance: Total USDC available to swap.
            spot_price: Current ETH/USDC spot price (USDC per ETH).

        Returns:
            SwapResult with success/failure details.
        """
        if usdc_balance <= 0:
            return SwapResult(success=False, error="no USDC balance to swap")

        async def _attempt() -> SwapResult:
            # 1. Estimate gas cost
            gas_cost_eth = await self._estimate_gas_cost()
            if gas_cost_eth > self.settings.gas_limit_eth:
                return SwapResult(
                    success=False,
                    error=f"gas too high: {gas_cost_eth:.6f} ETH > limit {self.settings.gas_limit_eth:.6f} ETH",
                )

            # 2. Execute swap via UniswapV3Executor (handles approval + QuoterV2 internally)
            tx_hash = await self.uniswap.swap_usdc_to_eth(usdc_balance, spot_price)

            # 3. Estimate output (for reporting)
            expected_eth_out = usdc_balance / max(spot_price, 1e-9)

            return SwapResult(
                success=True,
                tx_hash=tx_hash,
                amount_in=usdc_balance,
                amount_out=expected_eth_out,
                price=spot_price,
                gas_cost_eth=gas_cost_eth,
            )

        return await self._retry(_attempt)

    async def swap_all_eth_to_usdc(
        self, eth_balance: float, gas_reserve: float, spot_price: float
    ) -> SwapResult:
        """Swap ETH balance (minus gas reserve) to USDC.

        Args:
            eth_balance: Total ETH balance in wallet.
            gas_reserve: ETH to keep for gas (default 0.005 ETH).
            spot_price: Current ETH/USDC spot price (USDC per ETH).

        Returns:
            SwapResult with success/failure details.
        """
        amount_eth = eth_balance - gas_reserve
        if amount_eth <= 0:
            return SwapResult(
                success=False,
                error=f"insufficient ETH: balance {eth_balance:.6f} <= reserve {gas_reserve:.6f}",
            )

        async def _attempt() -> SwapResult:
            # 1. Estimate gas cost
            gas_cost_eth = await self._estimate_gas_cost()
            if gas_cost_eth > self.settings.gas_limit_eth:
                return SwapResult(
                    success=False,
                    error=f"gas too high: {gas_cost_eth:.6f} ETH > limit {self.settings.gas_limit_eth:.6f} ETH",
                )

            # 2. Execute swap via UniswapV3Executor (handles wrap + approval + QuoterV2)
            tx_hash = await self.uniswap.swap_eth_to_usdc(amount_eth, spot_price)

            # 3. Estimate output (for reporting)
            expected_usdc_out = amount_eth * spot_price

            return SwapResult(
                success=True,
                tx_hash=tx_hash,
                amount_in=amount_eth,
                amount_out=expected_usdc_out,
                price=spot_price,
                gas_cost_eth=gas_cost_eth,
            )

        return await self._retry(_attempt)

    async def _estimate_gas_cost(self) -> float:
        """Estimate gas cost in ETH for a typical swap transaction.

        Uses current gas price × estimated gas units (200k for swap).
        """
        try:
            gas_price = await self.uniswap.w3.eth.gas_price
            # Typical Uniswap V3 swap uses ~150k-250k gas; use 200k as estimate
            estimated_gas_units = 200_000
            gas_cost_wei = gas_price * estimated_gas_units
            gas_cost_eth = float(self.uniswap.w3.from_wei(gas_cost_wei, "ether"))
            return gas_cost_eth
        except Exception as e:
            logger.warning("Failed to estimate gas cost: %s", e)
            # Return 0 to allow swap to proceed (UniswapV3Executor has its own gas checks)
            return 0.0

    async def _retry(self, attempt_fn) -> SwapResult:
        """Retry logic: 3 attempts with exponential backoff (5s, 15s, 45s).

        If the attempt returns a SwapResult with success=False due to gas,
        we don't retry (gas is unlikely to change quickly enough).
        """
        last_error: Optional[str] = None

        for i in range(_MAX_RETRIES):
            try:
                result = await attempt_fn()
                # If gas too high, don't retry — it won't change fast enough
                if not result.success and "gas too high" in result.error:
                    return result
                if result.success:
                    return result
                # Non-gas failure — retry
                last_error = result.error
            except Exception as e:
                last_error = str(e)
                logger.warning("Swap attempt %d/%d failed: %s", i + 1, _MAX_RETRIES, e)

            # Wait before retry (except on last attempt)
            if i < _MAX_RETRIES - 1:
                delay = _RETRY_DELAYS[i]
                logger.info("Retrying swap in %ds (attempt %d/%d)", delay, i + 2, _MAX_RETRIES)
                await asyncio.sleep(delay)

        return SwapResult(
            success=False,
            error=f"swap failed after {_MAX_RETRIES} attempts: {last_error}",
        )


class PaperSwapExecutor:
    """Simulates swaps using PaperBroker with 0.3% fee + 0.5% slippage.

    Combined effective slippage = 80 bps passed to PaperBroker methods.
    No on-chain transactions are executed.
    """

    def __init__(self, broker: PaperBroker):
        self.broker = broker

    async def swap_all_usdc_to_eth(
        self, usdc_balance: float, spot_price: float
    ) -> SwapResult:
        """Simulate swapping entire USDC balance to ETH.

        Args:
            usdc_balance: Total USDC available to swap.
            spot_price: Current ETH/USDC spot price (USDC per ETH).

        Returns:
            SwapResult with simulated fill details.
        """
        if usdc_balance <= 0:
            return SwapResult(success=False, error="no USDC balance to swap")

        eth_out = self.broker.apply_buy_eth(
            usdc_spent=usdc_balance,
            price=spot_price,
            slippage_bps=_PAPER_EFFECTIVE_SLIPPAGE_BPS,
        )

        if eth_out <= 0:
            return SwapResult(
                success=False,
                error="paper broker returned zero ETH output",
            )

        effective_price = usdc_balance / eth_out if eth_out > 0 else 0.0

        return SwapResult(
            success=True,
            tx_hash=f"paper_{int(time.time())}",
            amount_in=usdc_balance,
            amount_out=eth_out,
            price=effective_price,
            gas_cost_eth=0.0,
        )

    async def swap_all_eth_to_usdc(
        self, eth_balance: float, gas_reserve: float, spot_price: float
    ) -> SwapResult:
        """Simulate swapping ETH balance (minus gas reserve) to USDC.

        Args:
            eth_balance: Total ETH balance.
            gas_reserve: ETH to keep for gas (default 0.005 ETH).
            spot_price: Current ETH/USDC spot price (USDC per ETH).

        Returns:
            SwapResult with simulated fill details.
        """
        amount_eth = eth_balance - gas_reserve
        if amount_eth <= 0:
            return SwapResult(
                success=False,
                error=f"insufficient ETH: balance {eth_balance:.6f} <= reserve {gas_reserve:.6f}",
            )

        usdc_out = self.broker.apply_sell_eth(
            eth_sold=amount_eth,
            price=spot_price,
            slippage_bps=_PAPER_EFFECTIVE_SLIPPAGE_BPS,
        )

        if usdc_out <= 0:
            return SwapResult(
                success=False,
                error="paper broker returned zero USDC output",
            )

        effective_price = usdc_out / amount_eth if amount_eth > 0 else 0.0

        return SwapResult(
            success=True,
            tx_hash=f"paper_{int(time.time())}",
            amount_in=amount_eth,
            amount_out=usdc_out,
            price=effective_price,
            gas_cost_eth=0.0,
        )
