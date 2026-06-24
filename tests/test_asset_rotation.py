"""Tests for asset rotation bot."""

from __future__ import annotations

import pytest
import numpy as np

from src.asset_rotation.analyzer import analyze_all
from src.asset_rotation.config import ARConfig
from src.asset_rotation.executor import execute
from src.asset_rotation.models import AssetStrength, PortfolioState, RotationDecision
from src.asset_rotation.policy import evaluate


def _default_config() -> ARConfig:
    """Create a test config with explicit values, bypassing env."""
    return ARConfig(
        rotation_threshold=0.60,
        exit_threshold=0.30,
        tranche_pct=0.25,
        assets="ETH,BTC,SOL,XRP,DOGE,XLM,AVAX,NEAR,SUI,LTC,TRX",
        interval="4h",
        lookback_bars=200,
        rsi_period=14,
        ema_period=50,
        atr_period=14,
        nday_lookback=48,
        cooldown_minutes=60.0,
        min_move_pct=0.5,
        estimated_cost_pct=0.10,
        initial_cash=6000.0,
        min_trade_usd=30.0,
        emergency_dd_pct=10.0,
        max_trades_per_day=4,
    )


def _make_candles(n: int = 200, trend: float = 0.005, base_price: float = 100.0) -> list[dict]:
    """Create synthetic candle data for testing.

    Parameters
    ----------
    n : int
        Number of candles to generate.
    trend : float
        Upward drift per candle (0.005 = 0.5% per candle).
    base_price : float
        Starting price.
    """
    rng = np.random.default_rng(42)  # Deterministic for tests
    candles = []
    price = base_price
    for i in range(n):
        open_price = price
        change = price * trend * (1 + rng.standard_normal() * 0.3)
        close_price = price + change
        high_price = max(open_price, close_price) * (1 + abs(rng.standard_normal()) * 0.005)
        low_price = min(open_price, close_price) * (1 - abs(rng.standard_normal()) * 0.005)
        volume = 1000.0 * (1 + abs(rng.standard_normal()))

        candles.append({
            "timestamp": 1600000000 + i * 14400,  # 4H intervals
            "open": float(open_price),
            "high": float(high_price),
            "low": float(low_price),
            "close": float(close_price),
            "volume": float(volume),
        })
        price = close_price

    return candles


# ── Analyzer Tests ────────────────────────────────────────────────────────


def test_analyzer_range():
    """All scores should be in [0, 1]."""
    config = _default_config()
    candles = {
        "ETH": _make_candles(200, trend=0.005, base_price=2000.0),
        "BTC": _make_candles(200, trend=0.003, base_price=40000.0),
        "SOL": _make_candles(200, trend=0.007, base_price=100.0),
    }
    scores = analyze_all(candles, config)
    assert len(scores) == 3
    for sym, s in scores.items():
        assert 0.0 <= s.composite_score <= 1.0, f"{sym} score {s.composite_score} out of range"
        for key, val in s.signals.items():
            assert 0.0 <= val <= 1.0, f"{sym}.{key} = {val} out of range"


def test_analyzer_top_ranked():
    """Asset with strongest trend should be rank #1."""
    config = _default_config()
    candles = {
        "ETH": _make_candles(200, trend=0.005, base_price=2000.0),  # Strongest
        "BTC": _make_candles(200, trend=0.002, base_price=40000.0),
        "SOL": _make_candles(200, trend=0.001, base_price=100.0),  # Weakest
    }
    scores = analyze_all(candles, config)
    top = min(scores.values(), key=lambda s: s.rank)
    assert top.symbol == "ETH", f"Expected ETH rank 1, got {top.symbol}"


# ── Policy Tests ──────────────────────────────────────────────────────────


def test_policy_tranche_25_percent():
    """Tranche should be exactly 0.25 * equity."""
    config = _default_config()
    config.tranche_pct = 0.25
    state = PortfolioState(cash_usd=6000.0, holdings={})
    now_ts = 1600000000

    scores = {
        "ETH": AssetStrength(symbol="ETH", composite_score=0.75, rank=1,
                             signals={"rsi": 0.5, "ema_slope": 0.5, "nday_return": 0.5, "vol_adj": 0.5},
                             price=2000.0, timestamp=now_ts),
        "BTC": AssetStrength(symbol="BTC", composite_score=0.50, rank=2,
                             signals={}, price=40000.0, timestamp=now_ts),
    }

    decision = evaluate(scores, state, config, now_ts)
    equity = 6000.0
    expected_tranche = equity * 0.25
    assert decision.tranche_amount_usd == pytest.approx(expected_tranche, rel=1e-6)
    assert decision.action == "ROTATE_IN"


def test_policy_hold_in_zone():
    """Score 0.45 (between 0.30-0.60 threshold) should result in HOLD."""
    config = _default_config()
    config.rotation_threshold = 0.60
    config.exit_threshold = 0.30
    state = PortfolioState(cash_usd=6000.0, holdings={})
    now_ts = 1600000000

    scores = {
        "ETH": AssetStrength(symbol="ETH", composite_score=0.45, rank=2,
                             signals={"rsi": 0.45, "ema_slope": 0.45, "nday_return": 0.45, "vol_adj": 0.45},
                             price=2000.0, timestamp=now_ts),
        "BTC": AssetStrength(symbol="BTC", composite_score=0.40, rank=3,
                             signals={}, price=40000.0, timestamp=now_ts),
    }

    decision = evaluate(scores, state, config, now_ts)
    assert decision.action == "HOLD"


def test_policy_rotate_in():
    """Top score 0.75 with no holdings should trigger ROTATE_IN."""
    config = _default_config()
    config.rotation_threshold = 0.60
    state = PortfolioState(cash_usd=6000.0, holdings={})
    now_ts = 1600000000

    scores = {
        "ETH": AssetStrength(symbol="ETH", composite_score=0.75, rank=1,
                             signals={"rsi": 0.7, "ema_slope": 0.7, "nday_return": 0.7, "vol_adj": 0.7},
                             price=2000.0, timestamp=now_ts),
        "BTC": AssetStrength(symbol="BTC", composite_score=0.40, rank=2,
                             signals={}, price=40000.0, timestamp=now_ts),
    }

    decision = evaluate(scores, state, config, now_ts)
    assert decision.action == "ROTATE_IN"
    assert decision.to_symbol == "ETH"


def test_policy_rotate_out():
    """Held asset drops to score 0.01 should trigger ROTATE_OUT."""
    config = _default_config()
    config.rotation_threshold = 0.60
    config.exit_threshold = 0.30
    config.tranche_pct = 0.25
    state = PortfolioState(
        cash_usd=6000.0,
        holdings={"SOL": 1.0},
        last_eval_timestamp=None,  # first run, no cooldown
    )
    now_ts = 1600000000

    scores = {
        # Top asset score below rotation_threshold so ROTATE_OUT check runs
        "ETH": AssetStrength(symbol="ETH", composite_score=0.50, rank=1,
                             signals={"rsi": 0.5, "ema_slope": 0.5, "nday_return": 0.5, "vol_adj": 0.5},
                             price=2000.0, timestamp=now_ts),
        # SOL is held, score 0.01, rank 5 -> triggers ROTATE_OUT
        "SOL": AssetStrength(symbol="SOL", composite_score=0.01, rank=5,
                             signals={"rsi": 0.01, "ema_slope": 0.01, "nday_return": 0.01, "vol_adj": 0.01},
                             price=100.0, timestamp=now_ts),
    }

    decision = evaluate(scores, state, config, now_ts)
    assert decision.action == "ROTATE_OUT"
    assert decision.from_symbol == "SOL"


def test_policy_overweight_hold():
    """Already holding 30% of top asset should HOLD."""
    config = _default_config()
    config.rotation_threshold = 0.60
    state = PortfolioState(
        cash_usd=4000.0,
        holdings={"ETH": 1.0},  # 1 ETH @ 2000 = $2000, equity = $6000, weight = 33%
        last_eval_timestamp=1600000000 - 120,
    )
    now_ts = 1600000000

    scores = {
        "ETH": AssetStrength(symbol="ETH", composite_score=0.75, rank=1,
                             signals={"rsi": 0.7, "ema_slope": 0.7, "nday_return": 0.7, "vol_adj": 0.7},
                             price=2000.0, timestamp=now_ts),
        "BTC": AssetStrength(symbol="BTC", composite_score=0.40, rank=2,
                             signals={}, price=40000.0, timestamp=now_ts),
    }

    decision = evaluate(scores, state, config, now_ts)
    assert decision.action == "HOLD"


def test_cooldown_blocks():
    """Rotation within 60s cooldown should result in HOLD."""
    config = _default_config()
    config.cooldown_minutes = 60.0
    state = PortfolioState(
        cash_usd=6000.0,
        holdings={},
        last_eval_timestamp=1600000000 - 30,  # 30 seconds ago
    )
    now_ts = 1600000000

    scores = {
        "ETH": AssetStrength(symbol="ETH", composite_score=0.75, rank=1,
                             signals={"rsi": 0.7, "ema_slope": 0.7, "nday_return": 0.7, "vol_adj": 0.7},
                             price=2000.0, timestamp=now_ts),
        "BTC": AssetStrength(symbol="BTC", composite_score=0.40, rank=2,
                             signals={}, price=40000.0, timestamp=now_ts),
    }

    decision = evaluate(scores, state, config, now_ts)
    assert decision.action == "HOLD"
    assert "Cooldown" in decision.reason


# ── Executor Tests ────────────────────────────────────────────────────────


def test_executor_buy():
    """ROTATE_IN: cash decreases, holding increases by tranche."""
    config = _default_config()
    config.tranche_pct = 0.25
    config.estimated_cost_pct = 0.10

    state = PortfolioState(cash_usd=6000.0, holdings={})
    prices = {"ETH": 2000.0, "BTC": 40000.0}
    equity = 6000.0
    tranche = equity * 0.25  # 1500

    decision = RotationDecision(
        action="ROTATE_IN",
        from_symbol="USDC",
        to_symbol="ETH",
        tranche_amount_usd=tranche,
        reason="Test",
        scores={},
    )

    new_state = execute(decision, state, prices, config)

    # Cash decreased by cost (tranche * (1 - cost_pct) = 1500 * 0.9 = 1350)
    expected_cost = tranche * (1 - config.estimated_cost_pct / 100)
    assert new_state.cash_usd == pytest.approx(state.cash_usd - expected_cost, rel=1e-6)
    # ETH holding increased
    expected_amount = expected_cost / prices["ETH"]
    assert new_state.holdings.get("ETH", 0.0) == pytest.approx(expected_amount, rel=1e-6)


def test_executor_sell():
    """ROTATE_OUT: holding decreases, cash increases."""
    config = _default_config()
    config.tranche_pct = 0.25
    config.estimated_cost_pct = 0.10

    state = PortfolioState(cash_usd=4000.0, holdings={"ETH": 1.0})
    prices = {"ETH": 2000.0}
    holding_value = 1.0 * 2000.0
    expected_sell_tranche_value = holding_value * config.tranche_pct  # 500

    decision = RotationDecision(
        action="ROTATE_OUT",
        from_symbol="ETH",
        to_symbol="USDC",
        tranche_amount_usd=expected_sell_tranche_value,
        reason="Test",
        scores={},
    )

    new_state = execute(decision, state, prices, config)

    # ETH holding decreased by 25%
    assert new_state.holdings.get("ETH", 0.0) == pytest.approx(0.75, rel=1e-6)
    # Cash increased by proceeds
    expected_proceeds = 0.25 * prices["ETH"] * (1 - config.estimated_cost_pct / 100)
    assert new_state.cash_usd == pytest.approx(state.cash_usd + expected_proceeds, rel=1e-6)


# ── State Roundtrip Tests ─────────────────────────────────────────────────


def test_state_roundtrip():
    """Save/load preserves holdings dict."""
    state = PortfolioState(
        version=1,
        cash_usd=5000.0,
        holdings={"ETH": 1.5, "BTC": 0.025},
        equity_peak_usd=7000.0,
        last_eval_timestamp=1600000000,
        updated_at="2024-01-01T00:00:00+00:00",
    )

    d = state.to_dict()
    restored = PortfolioState.from_dict(d)

    assert restored.cash_usd == state.cash_usd
    assert restored.holdings == state.holdings
    assert restored.equity_peak_usd == state.equity_peak_usd
    assert restored.last_eval_timestamp == state.last_eval_timestamp


# ── AssetStrength Tests ───────────────────────────────────────────────────


def test_asset_strength_roundtrip():
    """AssetStrength to_dict/from_dict preserves data."""
    strength = AssetStrength(
        symbol="ETH",
        composite_score=0.75,
        rank=1,
        signals={"rsi": 0.7, "ema_slope": 0.8, "nday_return": 0.75, "vol_adj": 0.72},
        price=2000.0,
        timestamp=1600000000,
    )

    d = strength.to_dict()
    restored = AssetStrength.from_dict(d)

    assert restored.symbol == strength.symbol
    assert restored.composite_score == strength.composite_score
    assert restored.rank == strength.rank
    assert restored.signals == strength.signals
    assert restored.price == strength.price
    assert restored.timestamp == strength.timestamp