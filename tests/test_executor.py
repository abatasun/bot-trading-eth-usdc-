"""Unit tests for src/rsi_divergence/executor.py.

Tests cover:
- DivergenceSwapExecutor: gas check, retry logic, swap delegation
- PaperSwapExecutor: simulated fills with 80 bps effective slippage
- SwapResult dataclass
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.execution.paper_broker import PaperBroker
from src.rsi_divergence.config import RsiDivSettings
from src.rsi_divergence.executor import (
    DivergenceSwapExecutor,
    PaperSwapExecutor,
    SwapResult,
    _PAPER_EFFECTIVE_SLIPPAGE_BPS,
    _RETRY_DELAYS,
)


# --- Fixtures ---


@pytest.fixture
def mock_settings():
    """Create RsiDivSettings with defaults for testing."""
    return RsiDivSettings(
        gas_limit_eth=0.0005,
        min_eth_for_gas=0.005,
        slippage_bps=50,
    )


@pytest.fixture
def mock_uniswap():
    """Create a mock UniswapV3Executor."""
    uniswap = MagicMock()
    # Mock w3 for gas estimation
    uniswap.w3 = MagicMock()
    uniswap.w3.eth = MagicMock()
    # Make gas_price an awaitable (AsyncMock returns awaitable when called or accessed)
    uniswap.w3.eth.gas_price = 100_000_000  # 0.1 gwei
    uniswap.w3.from_wei = MagicMock(side_effect=lambda val, unit: val / 1e18 if unit == "ether" else val)
    # Mock swap methods
    uniswap.swap_usdc_to_eth = AsyncMock(return_value="0xabc123")
    uniswap.swap_eth_to_usdc = AsyncMock(return_value="0xdef456")
    return uniswap


@pytest.fixture
def executor(mock_uniswap, mock_settings):
    """Create DivergenceSwapExecutor with mocked dependencies."""
    return DivergenceSwapExecutor(mock_uniswap, mock_settings)


@pytest.fixture
def paper_broker():
    """Create a PaperBroker with test balances."""
    settings = MagicMock()
    return PaperBroker(settings, start_eth=1.0, start_usdc=5000.0)


@pytest.fixture
def paper_executor(paper_broker):
    """Create PaperSwapExecutor with test broker."""
    return PaperSwapExecutor(paper_broker)


# --- SwapResult tests ---


class TestSwapResult:
    def test_default_values(self):
        r = SwapResult(success=True)
        assert r.success is True
        assert r.tx_hash == ""
        assert r.amount_in == 0.0
        assert r.amount_out == 0.0
        assert r.price == 0.0
        assert r.gas_cost_eth == 0.0
        assert r.error == ""

    def test_failure_with_error(self):
        r = SwapResult(success=False, error="gas too high: 0.001 ETH")
        assert r.success is False
        assert "gas too high" in r.error


# --- DivergenceSwapExecutor tests ---


class TestDivergenceSwapExecutor:
    @pytest.mark.asyncio
    async def test_swap_usdc_to_eth_success(self, executor, mock_uniswap):
        executor._estimate_gas_cost = AsyncMock(return_value=0.0001)
        result = await executor.swap_all_usdc_to_eth(1000.0, 2500.0)
        assert result.success is True
        assert result.tx_hash == "0xabc123"
        assert result.amount_in == 1000.0
        assert result.amount_out == pytest.approx(0.4, rel=0.01)
        assert result.price == 2500.0
        mock_uniswap.swap_usdc_to_eth.assert_called_once_with(1000.0, 2500.0)

    @pytest.mark.asyncio
    async def test_swap_eth_to_usdc_success(self, executor, mock_uniswap):
        executor._estimate_gas_cost = AsyncMock(return_value=0.0001)
        result = await executor.swap_all_eth_to_usdc(1.0, 0.005, 2500.0)
        assert result.success is True
        assert result.tx_hash == "0xdef456"
        assert result.amount_in == pytest.approx(0.995)
        assert result.amount_out == pytest.approx(0.995 * 2500.0)
        assert result.price == 2500.0
        mock_uniswap.swap_eth_to_usdc.assert_called_once_with(0.995, 2500.0)

    @pytest.mark.asyncio
    async def test_swap_usdc_zero_balance(self, executor):
        result = await executor.swap_all_usdc_to_eth(0.0, 2500.0)
        assert result.success is False
        assert "no USDC balance" in result.error

    @pytest.mark.asyncio
    async def test_swap_eth_insufficient_for_reserve(self, executor):
        result = await executor.swap_all_eth_to_usdc(0.004, 0.005, 2500.0)
        assert result.success is False
        assert "insufficient ETH" in result.error

    @pytest.mark.asyncio
    async def test_gas_too_high_skips_swap(self, executor, mock_uniswap):
        # Patch _estimate_gas_cost to return a value above the limit
        executor._estimate_gas_cost = AsyncMock(return_value=0.001)
        result = await executor.swap_all_usdc_to_eth(1000.0, 2500.0)
        assert result.success is False
        assert "gas too high" in result.error
        # Should NOT have called the actual swap
        mock_uniswap.swap_usdc_to_eth.assert_not_called()

    @pytest.mark.asyncio
    async def test_gas_too_high_no_retry(self, executor, mock_uniswap):
        """Gas too high should not trigger retry logic."""
        executor._estimate_gas_cost = AsyncMock(return_value=0.001)
        result = await executor.swap_all_eth_to_usdc(1.0, 0.005, 2500.0)
        assert result.success is False
        assert "gas too high" in result.error
        # _estimate_gas_cost called only once (no retries for gas)
        assert executor._estimate_gas_cost.call_count == 1

    @pytest.mark.asyncio
    async def test_retry_on_swap_failure(self, executor, mock_uniswap):
        """Swap failure triggers retry with backoff."""
        executor._estimate_gas_cost = AsyncMock(return_value=0.0001)
        mock_uniswap.swap_usdc_to_eth = AsyncMock(
            side_effect=[RuntimeError("tx reverted"), "0xsuccess"]
        )
        with patch("src.rsi_divergence.executor.asyncio.sleep", new_callable=AsyncMock):
            result = await executor.swap_all_usdc_to_eth(1000.0, 2500.0)
        assert result.success is True
        assert result.tx_hash == "0xsuccess"
        assert mock_uniswap.swap_usdc_to_eth.call_count == 2

    @pytest.mark.asyncio
    async def test_retry_exhausted(self, executor, mock_uniswap):
        """All retries fail → returns failure result."""
        executor._estimate_gas_cost = AsyncMock(return_value=0.0001)
        mock_uniswap.swap_usdc_to_eth = AsyncMock(
            side_effect=RuntimeError("persistent error")
        )
        with patch("src.rsi_divergence.executor.asyncio.sleep", new_callable=AsyncMock):
            result = await executor.swap_all_usdc_to_eth(1000.0, 2500.0)
        assert result.success is False
        assert "3 attempts" in result.error
        assert "persistent error" in result.error
        assert mock_uniswap.swap_usdc_to_eth.call_count == 3


# --- PaperSwapExecutor tests ---


class TestPaperSwapExecutor:
    @pytest.mark.asyncio
    async def test_buy_eth_success(self, paper_executor, paper_broker):
        result = await paper_executor.swap_all_usdc_to_eth(1000.0, 2500.0)
        assert result.success is True
        assert result.amount_in == 1000.0
        assert result.amount_out > 0
        # With 80 bps slippage: effective price = 2500 * (1 + 80/10000) = 2520
        # eth_out = 1000 / 2520 ≈ 0.3968
        expected_eth = 1000.0 / (2500.0 * (1 + 80 / 10_000))
        assert result.amount_out == pytest.approx(expected_eth, rel=1e-6)
        assert result.gas_cost_eth == 0.0
        assert "paper_" in result.tx_hash

    @pytest.mark.asyncio
    async def test_sell_eth_success(self, paper_executor, paper_broker):
        result = await paper_executor.swap_all_eth_to_usdc(1.0, 0.005, 2500.0)
        assert result.success is True
        assert result.amount_in == pytest.approx(0.995)
        assert result.amount_out > 0
        # With 80 bps slippage: effective price = 2500 * (1 - 80/10000) = 2480
        # usdc_out = 0.995 * 2480 ≈ 2467.6
        expected_usdc = 0.995 * 2500.0 * (1 - 80 / 10_000)
        assert result.amount_out == pytest.approx(expected_usdc, rel=1e-6)
        assert result.gas_cost_eth == 0.0

    @pytest.mark.asyncio
    async def test_buy_eth_zero_balance(self, paper_executor):
        result = await paper_executor.swap_all_usdc_to_eth(0.0, 2500.0)
        assert result.success is False
        assert "no USDC balance" in result.error

    @pytest.mark.asyncio
    async def test_sell_eth_insufficient(self, paper_executor):
        result = await paper_executor.swap_all_eth_to_usdc(0.003, 0.005, 2500.0)
        assert result.success is False
        assert "insufficient ETH" in result.error

    @pytest.mark.asyncio
    async def test_effective_slippage_is_80_bps(self):
        """Verify the combined 0.3% fee + 0.5% slippage = 80 bps."""
        assert _PAPER_EFFECTIVE_SLIPPAGE_BPS == 80

    @pytest.mark.asyncio
    async def test_buy_insufficient_broker_balance(self):
        """PaperBroker returns 0 if broker has insufficient USDC."""
        settings = MagicMock()
        broker = PaperBroker(settings, start_eth=1.0, start_usdc=100.0)
        executor = PaperSwapExecutor(broker)
        # Try to buy with more USDC than broker has
        result = await executor.swap_all_usdc_to_eth(5000.0, 2500.0)
        assert result.success is False
        assert "zero ETH output" in result.error
