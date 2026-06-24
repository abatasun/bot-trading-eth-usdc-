"""Unit tests for src/rsi_divergence/runner.py tick() logic.

Tests cover:
- Bullish signal + USDC balance → buy executed (action="BUY")
- Bearish signal + ETH balance → sell executed (action="SELL")
- Signal during cooldown → suppressed (action="COOLDOWN")
- Already positioned in ETH + bullish signal → no action (action="POSITIONED")
- Already positioned in USDC + bearish signal → no action (action="POSITIONED")
- OHLCV fetch failure → error (action="ERROR")
- Swap failure → error (action="ERROR")
- No signal → hold (action="HOLD")
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.config import TradingMode
from src.models import Candle
from src.rsi_divergence.config import RsiDivSettings
from src.rsi_divergence.detector import (
    DetectorResult,
    DivergenceSignal,
    PivotPoint,
)
from src.rsi_divergence.executor import SwapResult
from src.rsi_divergence.runner import RunnerOptions, TickResult, tick
from src.rsi_divergence.state_store import RsiDivState, save_state


# ── Helpers ───────────────────────────────────────────────────────────────


def _make_candles(n: int = 100, base_price: float = 2500.0) -> list[Candle]:
    """Create a list of n candles with stable prices."""
    candles = []
    ts = 1700000000
    for i in range(n):
        price = base_price + (i % 10) * 0.5
        candles.append(
            Candle(
                ts=ts + i * 300,
                open=price,
                high=price + 1.0,
                low=price - 1.0,
                close=price,
                volume=100.0,
            )
        )
    return candles


def _make_bullish_signal() -> DivergenceSignal:
    """Create a bullish divergence signal for testing."""
    return DivergenceSignal(
        signal_type="bullish",
        price_pivot_1=PivotPoint(index=50, timestamp=1700015000, price=2480.0, rsi=28.0),
        price_pivot_2=PivotPoint(index=80, timestamp=1700024000, price=2470.0, rsi=32.0),
        rsi_pivot_1=PivotPoint(index=50, timestamp=1700015000, price=2480.0, rsi=28.0),
        rsi_pivot_2=PivotPoint(index=80, timestamp=1700024000, price=2470.0, rsi=32.0),
    )


def _make_bearish_signal() -> DivergenceSignal:
    """Create a bearish divergence signal for testing."""
    return DivergenceSignal(
        signal_type="bearish",
        price_pivot_1=PivotPoint(index=50, timestamp=1700015000, price=2520.0, rsi=72.0),
        price_pivot_2=PivotPoint(index=80, timestamp=1700024000, price=2540.0, rsi=68.0),
        rsi_pivot_1=PivotPoint(index=50, timestamp=1700015000, price=2520.0, rsi=72.0),
        rsi_pivot_2=PivotPoint(index=80, timestamp=1700024000, price=2540.0, rsi=68.0),
    )


def _make_opts(tmp_path: Path) -> RunnerOptions:
    """Create RunnerOptions pointing to tmp_path for state/CSV files."""
    settings = RsiDivSettings(
        rsi_period=14,
        lookback_days=5,
        pivot_bars=5,
        cooldown_minutes=30,
        min_eth_for_gas=0.005,
        paper_initial_eth=0.0,
        paper_initial_usdc=10000.0,
        trading_mode=TradingMode.PAPER,
    )
    return RunnerOptions(
        mode=TradingMode.PAPER,
        settings=settings,
        state_file=tmp_path / "state.json",
        trade_csv=tmp_path / "trades.csv",
        paper_csv=tmp_path / "paper.csv",
    )


# ── Tests ─────────────────────────────────────────────────────────────────


class TestTickBullishBuy:
    """Bullish signal + USDC balance → buy executed (action='BUY')."""

    @pytest.mark.asyncio
    async def test_bullish_signal_triggers_buy(self, tmp_path):
        opts = _make_opts(tmp_path)
        candles = _make_candles(1468)
        session = MagicMock()

        bullish_result = DetectorResult(
            status="ok",
            signal=_make_bullish_signal(),
            rsi_current=32.0,
            pivot_highs_count=3,
            pivot_lows_count=4,
        )

        swap_result = SwapResult(
            success=True,
            tx_hash="paper_123",
            amount_in=10000.0,
            amount_out=4.0,
            price=2500.0,
        )

        with (
            patch("src.rsi_divergence.runner.OHLCVClient") as mock_ohlcv_cls,
            patch("src.rsi_divergence.runner.RSIDivergenceDetector") as mock_det_cls,
            patch("src.rsi_divergence.runner._execute_swap", new_callable=AsyncMock) as mock_swap,
            patch("src.rsi_divergence.runner._get_balances", new_callable=AsyncMock) as mock_bal,
            patch("src.rsi_divergence.runner._send_telegram", new_callable=AsyncMock),
        ):
            # Setup mocks
            mock_client = MagicMock()
            mock_client.get_5m = AsyncMock(return_value=candles)
            mock_ohlcv_cls.return_value = mock_client

            mock_detector = MagicMock()
            mock_detector.evaluate.return_value = bullish_result
            mock_det_cls.return_value = mock_detector

            # First call: before swap (USDC balance > 1 → can buy)
            # Second call: after swap (updated balances)
            mock_bal.side_effect = [(0.0, 10000.0), (4.0, 0.0)]
            mock_swap.return_value = swap_result

            result = await tick(opts, session)

        assert result.action == "BUY"
        assert result.signal_type == "bullish"
        assert result.swap_result is not None
        assert result.swap_result.success is True


class TestTickBearishSell:
    """Bearish signal + ETH balance → sell executed (action='SELL')."""

    @pytest.mark.asyncio
    async def test_bearish_signal_triggers_sell(self, tmp_path):
        opts = _make_opts(tmp_path)
        candles = _make_candles(1468)
        session = MagicMock()

        bearish_result = DetectorResult(
            status="ok",
            signal=_make_bearish_signal(),
            rsi_current=68.0,
            pivot_highs_count=4,
            pivot_lows_count=3,
        )

        swap_result = SwapResult(
            success=True,
            tx_hash="paper_456",
            amount_in=3.995,
            amount_out=9987.5,
            price=2500.0,
        )

        with (
            patch("src.rsi_divergence.runner.OHLCVClient") as mock_ohlcv_cls,
            patch("src.rsi_divergence.runner.RSIDivergenceDetector") as mock_det_cls,
            patch("src.rsi_divergence.runner._execute_swap", new_callable=AsyncMock) as mock_swap,
            patch("src.rsi_divergence.runner._get_balances", new_callable=AsyncMock) as mock_bal,
            patch("src.rsi_divergence.runner._send_telegram", new_callable=AsyncMock),
        ):
            mock_client = MagicMock()
            mock_client.get_5m = AsyncMock(return_value=candles)
            mock_ohlcv_cls.return_value = mock_client

            mock_detector = MagicMock()
            mock_detector.evaluate.return_value = bearish_result
            mock_det_cls.return_value = mock_detector

            # ETH balance > gas_reserve + 0.0001 → can sell
            mock_bal.side_effect = [(4.0, 0.0), (0.005, 9987.5)]
            mock_swap.return_value = swap_result

            result = await tick(opts, session)

        assert result.action == "SELL"
        assert result.signal_type == "bearish"
        assert result.swap_result is not None
        assert result.swap_result.success is True


class TestTickCooldown:
    """Signal during cooldown → suppressed (action='COOLDOWN')."""

    @pytest.mark.asyncio
    async def test_signal_suppressed_during_cooldown(self, tmp_path):
        opts = _make_opts(tmp_path)
        session = MagicMock()

        # Create state file with recent last_swap_ts (within 30-min cooldown)
        state = RsiDivState(
            position="eth",
            last_swap_ts=int(time.time()) - 60,  # 1 minute ago
        )
        save_state(opts.state_file, state)

        result = await tick(opts, session)

        assert result.action == "COOLDOWN"
        assert result.signal_type is None
        assert result.swap_result is None


class TestTickPositionedETH:
    """Already positioned in ETH + bullish signal → no action (action='POSITIONED')."""

    @pytest.mark.asyncio
    async def test_bullish_signal_already_in_eth(self, tmp_path):
        opts = _make_opts(tmp_path)
        candles = _make_candles(1468)
        session = MagicMock()

        bullish_result = DetectorResult(
            status="ok",
            signal=_make_bullish_signal(),
            rsi_current=32.0,
            pivot_highs_count=3,
            pivot_lows_count=4,
        )

        with (
            patch("src.rsi_divergence.runner.OHLCVClient") as mock_ohlcv_cls,
            patch("src.rsi_divergence.runner.RSIDivergenceDetector") as mock_det_cls,
            patch("src.rsi_divergence.runner._get_balances", new_callable=AsyncMock) as mock_bal,
            patch("src.rsi_divergence.runner._send_telegram", new_callable=AsyncMock),
        ):
            mock_client = MagicMock()
            mock_client.get_5m = AsyncMock(return_value=candles)
            mock_ohlcv_cls.return_value = mock_client

            mock_detector = MagicMock()
            mock_detector.evaluate.return_value = bullish_result
            mock_det_cls.return_value = mock_detector

            # USDC balance <= 1.0 → already positioned in ETH
            mock_bal.return_value = (4.0, 0.5)

            result = await tick(opts, session)

        assert result.action == "POSITIONED"
        assert result.signal_type == "bullish"
        assert result.swap_result is None


class TestTickPositionedUSDC:
    """Already positioned in USDC + bearish signal → no action (action='POSITIONED')."""

    @pytest.mark.asyncio
    async def test_bearish_signal_already_in_usdc(self, tmp_path):
        opts = _make_opts(tmp_path)
        candles = _make_candles(1468)
        session = MagicMock()

        bearish_result = DetectorResult(
            status="ok",
            signal=_make_bearish_signal(),
            rsi_current=68.0,
            pivot_highs_count=4,
            pivot_lows_count=3,
        )

        with (
            patch("src.rsi_divergence.runner.OHLCVClient") as mock_ohlcv_cls,
            patch("src.rsi_divergence.runner.RSIDivergenceDetector") as mock_det_cls,
            patch("src.rsi_divergence.runner._get_balances", new_callable=AsyncMock) as mock_bal,
            patch("src.rsi_divergence.runner._send_telegram", new_callable=AsyncMock),
        ):
            mock_client = MagicMock()
            mock_client.get_5m = AsyncMock(return_value=candles)
            mock_ohlcv_cls.return_value = mock_client

            mock_detector = MagicMock()
            mock_detector.evaluate.return_value = bearish_result
            mock_det_cls.return_value = mock_detector

            # ETH available = 0.005 (balance) - 0.005 (gas reserve) = 0.0 <= 0.0001
            mock_bal.return_value = (0.005, 10000.0)

            result = await tick(opts, session)

        assert result.action == "POSITIONED"
        assert result.signal_type == "bearish"
        assert result.swap_result is None


class TestTickOHLCVError:
    """OHLCV fetch failure → error (action='ERROR')."""

    @pytest.mark.asyncio
    async def test_ohlcv_fetch_failure(self, tmp_path):
        opts = _make_opts(tmp_path)
        session = MagicMock()

        with (
            patch("src.rsi_divergence.runner.OHLCVClient") as mock_ohlcv_cls,
            patch("src.rsi_divergence.runner._send_telegram", new_callable=AsyncMock),
        ):
            mock_client = MagicMock()
            mock_client.get_5m = AsyncMock(
                side_effect=RuntimeError("Connection timeout")
            )
            mock_ohlcv_cls.return_value = mock_client

            result = await tick(opts, session)

        assert result.action == "ERROR"
        assert result.error is not None
        assert "OHLCV fetch failed" in result.error


class TestTickSwapError:
    """Swap failure → error (action='ERROR')."""

    @pytest.mark.asyncio
    async def test_swap_failure_returns_error(self, tmp_path):
        opts = _make_opts(tmp_path)
        candles = _make_candles(1468)
        session = MagicMock()

        bullish_result = DetectorResult(
            status="ok",
            signal=_make_bullish_signal(),
            rsi_current=32.0,
            pivot_highs_count=3,
            pivot_lows_count=4,
        )

        failed_swap = SwapResult(
            success=False,
            error="tx reverted: insufficient liquidity",
        )

        with (
            patch("src.rsi_divergence.runner.OHLCVClient") as mock_ohlcv_cls,
            patch("src.rsi_divergence.runner.RSIDivergenceDetector") as mock_det_cls,
            patch("src.rsi_divergence.runner._execute_swap", new_callable=AsyncMock) as mock_swap,
            patch("src.rsi_divergence.runner._get_balances", new_callable=AsyncMock) as mock_bal,
            patch("src.rsi_divergence.runner._send_telegram", new_callable=AsyncMock),
        ):
            mock_client = MagicMock()
            mock_client.get_5m = AsyncMock(return_value=candles)
            mock_ohlcv_cls.return_value = mock_client

            mock_detector = MagicMock()
            mock_detector.evaluate.return_value = bullish_result
            mock_det_cls.return_value = mock_detector

            # Has USDC to buy
            mock_bal.return_value = (0.0, 10000.0)
            mock_swap.return_value = failed_swap

            result = await tick(opts, session)

        assert result.action == "ERROR"
        assert result.error is not None
        assert "Swap failed" in result.error
        assert result.swap_result is not None
        assert result.swap_result.success is False


class TestTickNoSignal:
    """No signal → hold (action='HOLD')."""

    @pytest.mark.asyncio
    async def test_no_divergence_returns_hold(self, tmp_path):
        opts = _make_opts(tmp_path)
        candles = _make_candles(1468)
        session = MagicMock()

        no_signal_result = DetectorResult(
            status="ok",
            signal=None,
            rsi_current=50.0,
            pivot_highs_count=5,
            pivot_lows_count=5,
        )

        with (
            patch("src.rsi_divergence.runner.OHLCVClient") as mock_ohlcv_cls,
            patch("src.rsi_divergence.runner.RSIDivergenceDetector") as mock_det_cls,
            patch("src.rsi_divergence.runner._send_telegram", new_callable=AsyncMock),
        ):
            mock_client = MagicMock()
            mock_client.get_5m = AsyncMock(return_value=candles)
            mock_ohlcv_cls.return_value = mock_client

            mock_detector = MagicMock()
            mock_detector.evaluate.return_value = no_signal_result
            mock_det_cls.return_value = mock_detector

            result = await tick(opts, session)

        assert result.action == "HOLD"
        assert result.signal_type is None
        assert result.rsi_current == 50.0
        assert result.swap_result is None
