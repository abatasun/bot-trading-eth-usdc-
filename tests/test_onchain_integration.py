"""Integration test: on-chain data sources + policy evaluate."""

import sys
sys.path.insert(0, ".")

from src.data.onchain_context import OnchainContext
from src.data.onchain_price import OnchainPriceSnapshot
from src.data.whale_detector import WhaleContext
from src.data.liquidity_monitor import LiquidityContext
from src.accumulator_swing.policy import (
    SwingAction,
    SwingPolicyConfig,
    SwingPolicyState,
    evaluate,
)
from src.models import Candle
import numpy as np


def _make_candles(n: int, base_price: float = 2500.0, tf_seconds: int = 3600):
    """Generate synthetic candles for testing."""
    candles = []
    for i in range(n):
        noise = np.random.uniform(-0.02, 0.02)
        p = base_price * (1 + noise)
        candles.append(Candle(
            ts=1700000000 + i * tf_seconds,
            open=p * 0.999,
            high=p * 1.005,
            low=p * 0.995,
            close=p,
            volume=1_000_000 + np.random.uniform(0, 500_000),
        ))
    return candles


def test_evaluate_without_onchain():
    """Policy works fine without on-chain context (backward compat)."""
    candles_1h = _make_candles(220)
    candles_4h = _make_candles(220, tf_seconds=14400)
    state = SwingPolicyState()
    cfg = SwingPolicyConfig()

    decision = evaluate(
        candles_1h, candles_4h, state, cfg,
        eth_balance=5.0, usdc_balance=5000.0, equity_usd=17500.0,
        onchain_context=None,
    )
    assert decision.action in (SwingAction.HOLD, SwingAction.BUY, SwingAction.SELL)
    print(f"  Without on-chain: {decision.action.value} | {decision.reason[:60]}")


def test_evaluate_with_thin_liquidity_blocks():
    """On-chain thin liquidity blocks all trades."""
    candles_1h = _make_candles(220)
    candles_4h = _make_candles(220, tf_seconds=14400)
    state = SwingPolicyState()
    cfg = SwingPolicyConfig()

    # Create on-chain context with thin liquidity
    onchain = OnchainContext(
        whale=WhaleContext(fetch_ok=True, whale_sentiment=0.0),
        price=OnchainPriceSnapshot(fetch_ok=True, deviation_pct=0.1),
        liquidity=LiquidityContext(fetch_ok=True, is_thin_liquidity=True),
        execution_safe=False,
        sources_ok=3,
    )

    decision = evaluate(
        candles_1h, candles_4h, state, cfg,
        eth_balance=5.0, usdc_balance=5000.0, equity_usd=17500.0,
        onchain_context=onchain,
    )
    assert decision.action == SwingAction.HOLD
    assert "thin liquidity" in decision.reason
    print(f"  Thin liquidity block: {decision.reason[:60]}")


def test_evaluate_with_price_deviation_blocks():
    """Large price deviation blocks all trades."""
    candles_1h = _make_candles(220)
    candles_4h = _make_candles(220, tf_seconds=14400)
    state = SwingPolicyState()
    cfg = SwingPolicyConfig()

    # Create on-chain context with large price deviation
    onchain = OnchainContext(
        whale=WhaleContext(fetch_ok=True, whale_sentiment=0.0),
        price=OnchainPriceSnapshot(fetch_ok=True, deviation_pct=2.5),
        liquidity=LiquidityContext(fetch_ok=True, is_thin_liquidity=False),
        execution_safe=True,
        sources_ok=3,
    )

    decision = evaluate(
        candles_1h, candles_4h, state, cfg,
        eth_balance=5.0, usdc_balance=5000.0, equity_usd=17500.0,
        onchain_context=onchain,
    )
    assert decision.action == SwingAction.HOLD
    assert "price deviation" in decision.reason
    print(f"  Price deviation block: {decision.reason[:60]}")


def test_onchain_context_features():
    """OnchainContext.to_features() returns correct dict."""
    onchain = OnchainContext(
        whale=WhaleContext(
            fetch_ok=True,
            whale_sentiment=0.5,
            weth_net_flow_to_pool=2.0,
            usdc_net_flow_to_pool=5000.0,
            large_sell_count=1,
            large_buy_count=3,
            total_whale_volume_usd=50000.0,
            largest_transfer_usd=20000.0,
        ),
        price=OnchainPriceSnapshot(fetch_ok=True, deviation_pct=-0.3),
        liquidity=LiquidityContext(
            fetch_ok=True,
            liquidity_score=0.7,
            liquidity_change_pct=5.0,
            is_thin_liquidity=False,
            mint_count=3,
            burn_count=1,
            net_liquidity_change=100000,
        ),
        execution_safe=True,
        onchain_bullish_score=0.4,
        sources_ok=3,
    )

    features = onchain.to_features()
    assert "whale_sentiment" in features
    assert "liq_score" in features
    assert "onchain_bullish_score" in features
    assert "onchain_execution_safe" in features
    assert features["whale_sentiment"] == 0.5
    assert features["liq_score"] == 0.7
    assert features["onchain_bullish_score"] == 0.4
    assert features["onchain_execution_safe"] == 1.0
    print(f"  Features: {len(features)} keys | bullish={features['onchain_bullish_score']}")


def test_onchain_disabled_config():
    """When onchain_enabled=False, on-chain data is ignored."""
    candles_1h = _make_candles(220)
    candles_4h = _make_candles(220, tf_seconds=14400)
    state = SwingPolicyState()
    cfg = SwingPolicyConfig(onchain_enabled=False)

    # Even with thin liquidity, should NOT block
    onchain = OnchainContext(
        whale=WhaleContext(fetch_ok=True),
        price=OnchainPriceSnapshot(fetch_ok=True, deviation_pct=5.0),
        liquidity=LiquidityContext(fetch_ok=True, is_thin_liquidity=True),
        execution_safe=False,
        sources_ok=3,
    )

    decision = evaluate(
        candles_1h, candles_4h, state, cfg,
        eth_balance=5.0, usdc_balance=5000.0, equity_usd=17500.0,
        onchain_context=onchain,
    )
    # Should NOT be blocked by on-chain (disabled)
    assert "onchain_block" not in decision.reason
    print(f"  Disabled config: {decision.action.value} | {decision.reason[:60]}")


if __name__ == "__main__":
    print("Running on-chain integration tests...")
    np.random.seed(42)
    test_evaluate_without_onchain()
    test_evaluate_with_thin_liquidity_blocks()
    test_evaluate_with_price_deviation_blocks()
    test_onchain_context_features()
    test_onchain_disabled_config()
    print("\nAll tests passed! ✓")
