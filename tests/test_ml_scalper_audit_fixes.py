"""Tests for ML Scalper audit fixes.

Covers:
1. async OnchainSignals fetch (no asyncio.run in running loop)
2. async Telegram notifications (aiohttp instead of requests)
3. Loss brake activation (record_loss / record_win called)
4. Partial sell preserves last_buy_price when ETH still held
5. min_hold_bars uses 300s intervals (5m bars) not hours
6. Duplicate timestamps raise ValueError in model label building
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.ml_scalper.policy import (
    MLScalpAction,
    MLScalpDecision,
    MLScalpPolicy,
    MLScalpPolicyConfig,
    MLScalpPolicyState,
    MLPrediction,
    commit,
)


class TestMinHoldBars:
    """min_hold_bars should mean 5m bars (300s), not hours."""

    def test_min_hold_bars_is_5m_intervals_not_hours(self):
        """If last_buy was 5 min ago (1 bar), should block with min_hold_bars=2."""
        policy = MLScalpPolicy(MLScalpPolicyConfig(
            confidence_threshold=0.50,
            min_hold_bars=2,
            cooldown_minutes=0,
        ))
        state = MLScalpPolicyState()
        state.last_buy_ts = 1700000000
        state.last_buy_bar_ts = 1700000000

        pred = MLPrediction(
            signal="SHORT",
            confidence=0.80,
            probabilities={"long": 0.05, "short": 0.80, "neutral": 0.15},
            timestamp=1700000300,  # exactly 5 min later (1 bar)
            close=2500.0,
        )
        decision = policy.evaluate(
            prediction=pred,
            state=state,
            eth_balance=1.0,
            usdc_balance=1000.0,
            equity_usd=3500.0,
            now_ts=1700000300,
        )
        assert decision.action == MLScalpAction.HOLD
        assert "hold_period" in decision.reason
        assert "bars" in decision.reason  # should mention bars, not hours

    def test_min_hold_bars_allows_after_enough_bars(self):
        """After 10 min (2 bars), should allow sell even with min_hold_bars=2."""
        policy = MLScalpPolicy(MLScalpPolicyConfig(
            confidence_threshold=0.50,
            min_hold_bars=2,
            cooldown_minutes=0,
        ))
        state = MLScalpPolicyState()
        state.last_buy_bar_ts = 1700000000

        pred = MLPrediction(
            signal="SHORT",
            confidence=0.80,
            probabilities={"long": 0.05, "short": 0.80, "neutral": 0.15},
            timestamp=1700000600,  # 10 min later (2 bars)
            close=2500.0,
        )
        decision = policy.evaluate(
            prediction=pred,
            state=state,
            eth_balance=1.0,
            usdc_balance=1000.0,
            equity_usd=3500.0,
            now_ts=1700000600,
        )
        # Should pass hold_period check (2 bars elapsed)
        # But may still be blocked by other filters
        assert "hold_period" not in decision.reason


class TestPartialSellPreservesEntry:
    """Partial sell should NOT clear last_buy_price if ETH remains."""

    def test_full_sell_clears_last_buy_price(self):
        state = MLScalpPolicyState()
        state.last_buy_price = 2000.0
        state.last_buy_bar_ts = 1700000000

        decision = MLScalpDecision(
            action=MLScalpAction.SELL,
            meta={"ts": 1700000600, "close": 2100.0},
        )
        commit(decision, state, eth_balance=0.0, min_trade_eth=0.003)
        assert state.last_buy_price is None
        assert state.last_buy_bar_ts is None

    def test_partial_sell_keeps_last_buy_price(self):
        state = MLScalpPolicyState()
        state.last_buy_price = 2000.0
        state.last_buy_bar_ts = 1700000000

        decision = MLScalpDecision(
            action=MLScalpAction.SELL,
            meta={"ts": 1700000600, "close": 2100.0},
        )
        commit(decision, state, eth_balance=0.5, min_trade_eth=0.003)
        assert state.last_buy_price == 2000.0
        assert state.last_buy_bar_ts == 1700000000


class TestLossBrake:
    """Loss brake should activate after consecutive losses."""

    def test_record_loss_increments(self):
        state = MLScalpPolicyState()
        assert state.consecutive_losses == 0
        state.record_loss()
        assert state.consecutive_losses == 1
        state.record_loss()
        assert state.consecutive_losses == 2

    def test_record_win_resets(self):
        state = MLScalpPolicyState()
        state.record_loss()
        state.record_loss()
        assert state.consecutive_losses == 2
        state.record_win()
        assert state.consecutive_losses == 0

    def test_loss_brake_blocks_after_max_losses(self):
        policy = MLScalpPolicy(MLScalpPolicyConfig(
            confidence_threshold=0.50,
            max_consecutive_losses=2,
            loss_brake_cooldown_minutes=60.0,
            cooldown_minutes=0,
        ))
        state = MLScalpPolicyState()
        state.consecutive_losses = 2
        state.last_buy_ts = 1700000000
        state.last_sell_ts = 1700000000

        pred = MLPrediction(
            signal="LONG",
            confidence=0.80,
            probabilities={"long": 0.80, "short": 0.05, "neutral": 0.15},
            timestamp=1700000600,
        )
        decision = policy.evaluate(
            prediction=pred,
            state=state,
            eth_balance=0.5,
            usdc_balance=2000.0,
            equity_usd=3250.0,
            now_ts=1700000300,  # 5 min later — still within cooldown
        )
        assert decision.action == MLScalpAction.HOLD
        assert "loss_brake" in decision.reason


class TestDuplicateTimestamps:
    """model._build_labels should raise on duplicate candle timestamps."""

    def test_duplicate_timestamps_raise(self):
        from src.ml_scalper.model import MLScalperModel
        from src.ml_scalper.features import FeatureEngine
        from src.models import Candle

        engine = FeatureEngine()
        model = MLScalperModel(model_path=None, feature_engine=engine)

        # Create candles with duplicate timestamps
        candles = [
            Candle(ts=1000, open=100, high=101, low=99, close=100, volume=1000),
            Candle(ts=1000, open=101, high=102, low=100, close=101, volume=1100),  # duplicate!
            Candle(ts=1300, open=102, high=103, low=101, close=102, volume=1200),
            Candle(ts=1600, open=103, high=104, low=102, close=103, volume=1300),
            Candle(ts=1900, open=104, high=105, low=103, close=104, volume=1400),
        ]

        with pytest.raises(ValueError, match="Duplicate timestamps"):
            model._build_labels(candles, [], lookahead=1, min_move_pct=0.1)

    def test_unique_timestamps_ok(self):
        from src.ml_scalper.model import MLScalperModel
        from src.ml_scalper.features import FeatureEngine
        from src.models import Candle

        engine = FeatureEngine()
        model = MLScalperModel(model_path=None, feature_engine=engine)

        candles = [
            Candle(ts=1000 + i*300, open=100+i, high=101+i, low=99+i, close=100+i, volume=1000+i*100)
            for i in range(10)
        ]

        # This should not raise
        labels = model._build_labels(candles, [], lookahead=1, min_move_pct=0.1)
        # Labels will be mostly -1 since feature rows is empty, but no error


class TestAsyncTelegram:
    """Telegram notification methods should be async."""

    @pytest.mark.asyncio
    async def test_notify_tick_is_async(self):
        from src.ml_scalper.runner import MLScalperRunner
        from src.ml_scalper.config import MLScalpSettings

        settings = MLScalpSettings(
            trading_mode="paper",
            telegram_bot_token="test_token",
            telegram_chat_id="test_chat",
        )
        runner = MLScalperRunner(settings)
        pred = MLPrediction(
            signal="LONG",
            confidence=0.6,
            probabilities={"long": 0.6, "short": 0.1, "neutral": 0.3},
        )
        decision = MLScalpDecision(action=MLScalpAction.HOLD, reason="test")

        # Should be awaitable (async method)
        assert asyncio.iscoroutinefunction(runner._notify_tick)
        assert asyncio.iscoroutinefunction(runner._notify_trade)
