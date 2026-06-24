"""Smoke test for ML Scalper pipeline: features → model → policy."""

import numpy as np
import pytest

from src.ml_scalper.features import FeatureEngine, FEATURE_NAMES, NUM_FEATURES
from src.ml_scalper.model import MLScalperModel, LABELS
from src.ml_scalper.policy import (
    MLScalpAction,
    MLScalpPolicy,
    MLScalpPolicyConfig,
    MLScalpPolicyState,
)
from src.models import Candle


def _make_candles(n: int = 500, base_price: float = 2500.0, seed: int = 42) -> list:
    """Generate synthetic 5m candles with realistic price movement."""
    rng = np.random.default_rng(seed)
    candles = []
    price = base_price
    ts = 1700000000  # arbitrary start

    for i in range(n):
        # Random walk with slight drift
        ret = rng.normal(0.0001, 0.003)  # ~0.3% per bar std
        price *= (1 + ret)
        high = price * (1 + abs(rng.normal(0, 0.002)))
        low = price * (1 - abs(rng.normal(0, 0.002)))
        open_ = price * (1 + rng.normal(0, 0.001))
        vol = rng.uniform(100, 5000)

        candles.append(Candle(
            ts=ts + i * 300,  # 5 min intervals
            open=open_,
            high=max(high, open_, price),
            low=min(low, open_, price),
            close=price,
            volume=vol,
        ))
    return candles


class TestFeatureEngine:
    def test_compute_returns_features(self):
        candles = _make_candles(300)
        engine = FeatureEngine()
        rows = engine.compute(candles)

        assert len(rows) > 0
        assert rows[0].values.shape == (NUM_FEATURES,)
        # No NaN in output
        for row in rows:
            assert not np.any(np.isnan(row.values)), f"NaN found at ts={row.timestamp}"

    def test_compute_latest(self):
        candles = _make_candles(300)
        engine = FeatureEngine()
        row = engine.compute_latest(candles)

        assert row is not None
        assert row.values.shape == (NUM_FEATURES,)
        assert row.timestamp == candles[-1].ts
        assert row.close == candles[-1].close

    def test_insufficient_data(self):
        candles = _make_candles(50)
        engine = FeatureEngine()
        rows = engine.compute(candles)
        assert len(rows) == 0

    def test_to_matrix(self):
        candles = _make_candles(300)
        engine = FeatureEngine()
        rows = engine.compute(candles)
        X = engine.to_matrix(rows)

        assert X.shape == (len(rows), NUM_FEATURES)
        assert X.dtype == np.float64


class TestMLScalperModel:
    def test_train_and_predict(self):
        """Train on synthetic data and verify prediction output format."""
        candles = _make_candles(3000, seed=123)
        engine = FeatureEngine()
        model = MLScalperModel(
            model_path=None,  # don't save
            feature_engine=engine,
        )
        # Prevent file save
        model.model_path = None

        result = model.train(candles, lookahead_bars=6, min_move_pct=0.3, n_folds=3)

        # Training should succeed (synthetic data may not be great but shouldn't error)
        assert result.error == "", f"Training error: {result.error}"
        assert result.accuracy > 0
        assert model.is_trained()

        # Predict on latest
        row = engine.compute_latest(candles)
        assert row is not None
        pred = model.predict(row)
        assert pred is not None
        assert pred.signal in LABELS
        assert 0.0 <= pred.confidence <= 1.0
        assert set(pred.probabilities.keys()) == set(LABELS)
        assert abs(sum(pred.probabilities.values()) - 1.0) < 0.01

    def test_predict_batch(self):
        candles = _make_candles(3000, seed=456)
        engine = FeatureEngine()
        model = MLScalperModel(model_path=None, feature_engine=engine)
        model.model_path = None
        model.train(candles, lookahead_bars=6, min_move_pct=0.3, n_folds=3)

        rows = engine.compute(candles[-200:])
        preds = model.predict_batch(rows)
        assert len(preds) == len(rows)
        for p in preds:
            assert p.signal in LABELS


class TestMLScalpPolicy:
    def test_hold_when_low_confidence(self):
        from src.ml_scalper.model import MLPrediction

        policy = MLScalpPolicy(MLScalpPolicyConfig(confidence_threshold=0.7))
        state = MLScalpPolicyState()

        pred = MLPrediction(
            signal="up",
            confidence=0.5,
            probabilities={"up": 0.5, "down": 0.2, "neutral": 0.3},
            timestamp=1700000000,
            close=2500.0,
        )

        decision = policy.evaluate(
            prediction=pred,
            state=state,
            eth_balance=0.5,
            usdc_balance=2000.0,
            equity_usd=3250.0,
            now_ts=1700000000,
        )
        assert decision.action == MLScalpAction.HOLD

    def test_buy_when_high_confidence(self):
        from src.ml_scalper.model import MLPrediction

        policy = MLScalpPolicy(MLScalpPolicyConfig(
            confidence_threshold=0.60,
            min_differential=0.20,
        ))
        state = MLScalpPolicyState()

        pred = MLPrediction(
            signal="up",
            confidence=0.75,
            probabilities={"up": 0.75, "down": 0.10, "neutral": 0.15},
            timestamp=1700000000,
            close=2500.0,
        )

        decision = policy.evaluate(
            prediction=pred,
            state=state,
            eth_balance=0.5,
            usdc_balance=2000.0,
            equity_usd=3250.0,
            now_ts=1700000000,
        )
        assert decision.action == MLScalpAction.BUY
        assert decision.usdc_amount > 0
        assert decision.confidence == 0.75

    def test_sell_when_high_down_confidence(self):
        from src.ml_scalper.model import MLPrediction

        policy = MLScalpPolicy(MLScalpPolicyConfig(
            confidence_threshold=0.60,
            min_differential=0.20,
        ))
        state = MLScalpPolicyState()

        pred = MLPrediction(
            signal="down",
            confidence=0.70,
            probabilities={"up": 0.10, "down": 0.70, "neutral": 0.20},
            timestamp=1700000000,
            close=2500.0,
        )

        decision = policy.evaluate(
            prediction=pred,
            state=state,
            eth_balance=0.5,
            usdc_balance=2000.0,
            equity_usd=3250.0,
            now_ts=1700000000,
        )
        assert decision.action == MLScalpAction.SELL
        assert decision.eth_amount > 0

    def test_cooldown_blocks_trade(self):
        from src.ml_scalper.model import MLPrediction

        policy = MLScalpPolicy(MLScalpPolicyConfig(
            confidence_threshold=0.60,
            cooldown_minutes=30.0,
        ))
        state = MLScalpPolicyState(last_buy_ts=1700000000)

        pred = MLPrediction(
            signal="up",
            confidence=0.80,
            probabilities={"up": 0.80, "down": 0.05, "neutral": 0.15},
            timestamp=1700000600,  # 10 min later
            close=2500.0,
        )

        decision = policy.evaluate(
            prediction=pred,
            state=state,
            eth_balance=0.5,
            usdc_balance=2000.0,
            equity_usd=3250.0,
            now_ts=1700000600,  # 10 min later
        )
        assert decision.action == MLScalpAction.HOLD
        assert "cooldown" in decision.reason

    def test_emergency_stop(self):
        from src.ml_scalper.model import MLPrediction

        policy = MLScalpPolicy(MLScalpPolicyConfig(emergency_dd_pct=10.0))
        state = MLScalpPolicyState(equity_peak_usd=10000.0)

        pred = MLPrediction(
            signal="up",
            confidence=0.90,
            probabilities={"up": 0.90, "down": 0.05, "neutral": 0.05},
            timestamp=1700000000,
            close=2500.0,
        )

        # Equity dropped 15% from peak
        decision = policy.evaluate(
            prediction=pred,
            state=state,
            eth_balance=0.5,
            usdc_balance=2000.0,
            equity_usd=8500.0,  # 15% below peak
            now_ts=1700000000,
        )
        assert decision.action == MLScalpAction.HOLD
        assert "emergency_stop" in decision.reason
