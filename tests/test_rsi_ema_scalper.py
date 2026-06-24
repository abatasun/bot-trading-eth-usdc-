"""Unit test untuk strategi RSI+EMA multi-timeframe scalping."""

from __future__ import annotations

import numpy as np
import pytest

from src.config import Settings
from src.models import Candle
from src.strategy.rsi_ema_scalper import RsiEmaScalperStrategy


def _make_trend_candles(
    n: int,
    base_price: float = 2000.0,
    trend: str = "up",
    timeframe_sec: int = 3600,
    volume: float = 10000.0,
) -> list[Candle]:
    """Generate deterministic trend candles.

    ``trend`` bisa "up", "down", atau "flat".
    """
    candles: list[Candle] = []
    price = base_price
    for i in range(n):
        if trend == "up":
            price *= 1.0015
        elif trend == "down":
            price *= 0.9985
        else:
            # flat dengan noise kecil
            price *= 1 + np.sin(i * 0.1) * 0.0005

        open_ = price * 0.999
        high = price * 1.001
        low = price * 0.998
        candles.append(
            Candle(
                ts=i * timeframe_sec,
                open=open_,
                high=high,
                low=low,
                close=price,
                volume=volume,
            )
        )
    return candles


def _make_15m_downtrend_for_oversold(n: int = 50, base_price: float = 2600.0) -> list[Candle]:
    """Generate 15m candles with sustained downtrend to push RSI oversold."""
    candles: list[Candle] = []
    price = base_price
    for i in range(n):
        # Downtrend yang cukup kuat untuk RSI oversold
        price *= 0.995
        open_ = price * 1.002
        high = price * 1.005
        low = price * 0.998
        candles.append(
            Candle(
                ts=i * 900,
                open=open_,
                high=high,
                low=low,
                close=price,
                volume=5000.0,
            )
        )
    return candles


def test_instantiate_with_default_settings():
    """Strategi harus bisa di-instantiate dengan Settings() default."""
    settings = Settings()
    strat = RsiEmaScalperStrategy(settings)
    assert strat is not None


def test_bullish_trend_detection():
    """H4 close > EMA200 dan H1 EMA20 > EMA50 → bullish."""
    settings = Settings()
    strat = RsiEmaScalperStrategy(settings)

    c1h = _make_trend_candles(100, trend="up", timeframe_sec=3600)
    c4h = _make_trend_candles(250, trend="up", timeframe_sec=14400)

    trend = strat.get_trend(c1h, c4h)
    assert trend == "bullish"


def test_bearish_trend_detection():
    """H4 close < EMA200 dan H1 EMA20 < EMA50 → bearish."""
    settings = Settings()
    strat = RsiEmaScalperStrategy(settings)

    c1h = _make_trend_candles(100, trend="down", timeframe_sec=3600)
    c4h = _make_trend_candles(250, trend="down", timeframe_sec=14400)

    trend = strat.get_trend(c1h, c4h)
    assert trend == "bearish"


def test_sideways_trend():
    """Ketika H4 bullish tapi H1 bearish → sideways."""
    settings = Settings()
    strat = RsiEmaScalperStrategy(settings)

    c1h = _make_trend_candles(100, trend="down", timeframe_sec=3600)
    c4h = _make_trend_candles(250, trend="up", timeframe_sec=14400)

    trend = strat.get_trend(c1h, c4h)
    assert trend == "sideways"


def test_rsi_calculation():
    """Verifikasi RSI values: uptrend → RSI tinggi, downtrend → RSI rendah."""
    settings = Settings()
    strat = RsiEmaScalperStrategy(settings)

    # Uptrend candles → RSI harus tinggi
    c_up = _make_trend_candles(100, trend="up", timeframe_sec=900)
    rsi_up = strat.get_rsi(c_up)
    assert rsi_up > 50.0

    # Downtrend candles → RSI harus rendah
    c_down = _make_15m_downtrend_for_oversold(50)
    rsi_down = strat.get_rsi(c_down)
    assert rsi_down < 40.0


def _make_15m_bullish_engulfing_for_test(base_price: float = 2600.0) -> list[Candle]:
    """Create 15m candles with valid bullish engulfing pattern for buy signal tests.

    Sequence:
    1. Downtrend to push RSI <= 35 (indices 0-39)
    2. Flat middle section for EMA convergence (indices 5-39, modified to flat price)
    3. RED engulfing component candle (index -2)
    4. GREEN engulfing candle (index -1, strong body > max wicks)

    Returns 42 candles where engulfing is preserved and EMA20 proximity is met.
    """
    c15: list[Candle] = []

    # Phase 1: Downtrend (40 candles) to push RSI to ~25-35
    price = base_price
    for i in range(40):
        price *= 0.994
        c15.append(Candle(
            ts=i * 900,
            open=price * 1.002,
            high=price * 1.005,
            low=price * 0.998,
            close=price,
            volume=5000.0,
        ))

    # Phase 2: Add engulfing candles
    red_base = c15[-1].close
    # RED candle (index 40)
    c15.append(Candle(
        ts=40 * 900,
        open=red_base * 1.015,
        high=red_base * 1.020,
        low=red_base * 0.995,
        close=red_base * 0.998,
        volume=8000.0,
    ))
    # GREEN engulfing candle (index 41)
    prev_open = c15[-1].open
    c15.append(Candle(
        ts=41 * 900,
        open=prev_open * 0.965,
        high=prev_open * 1.010,
        low=prev_open * 0.960,
        close=prev_open * 1.005,
        volume=15000.0,
    ))

    # Phase 3: Flatten middle (indices 5 to len-3, excluding engulfing candles)
    flat_price = c15[-1].close
    for i in range(5, len(c15) - 2):
        c15[i] = Candle(
            ts=c15[i].ts,
            open=flat_price * 0.999,
            high=flat_price * 1.001,
            low=flat_price * 0.998,
            close=flat_price,
            volume=5000.0,
        )

    return c15


def _make_15m_bearish_engulfing_for_test(base_price: float = 2000.0) -> list[Candle]:
    """Create 15m candles with valid bearish engulfing pattern for sell signal tests."""
    c15: list[Candle] = []
    price = base_price
    for i in range(40):
        price *= 1.014
        c15.append(Candle(
            ts=i * 900,
            open=price * 0.998,
            high=price * 1.005,
            low=price * 0.995,
            close=price,
            volume=5000.0,
        ))

    # Add 40 flat candles BEFORE engulfing for EMA20 convergence
    flat_base = c15[-1].close
    for i in range(40):
        c15.append(Candle(
            ts=(40 + i) * 900,
            open=flat_base,
            high=flat_base * 1.001,
            low=flat_base * 0.999,
            close=flat_base,
            volume=5000.0,
        ))

    # Add bearish engulfing at END
    green_base = flat_base
    c15.append(Candle(
        ts=80 * 900,
        open=green_base * 0.998,
        high=green_base * 1.002,
        low=green_base * 0.997,
        close=green_base * 1.001,
        volume=8000.0,
    ))
    prev_open = c15[-1].open
    c15.append(Candle(
        ts=81 * 900,
        open=prev_open * 1.005,
        high=prev_open * 1.008,
        low=prev_open * 0.998,
        close=prev_open * 0.999,
        volume=15000.0,
    ))

    return c15


def test_buy_signal():
    """Bullish trend + oversold RSI + bullish rejection near EMA20 → BUY."""
    settings = Settings()
    strat = RsiEmaScalperStrategy(settings)

    # 1h dan 4h dalam uptrend untuk filter bullish
    c1h = _make_trend_candles(100, trend="up", timeframe_sec=3600)
    c4h = _make_trend_candles(250, trend="up", timeframe_sec=14400)

    # 15m: downtrend + valid bullish engulfing
    c15 = _make_15m_bullish_engulfing_for_test(2600.0)

    rsi_val = strat.get_rsi(c15)
    assert rsi_val <= 35.0, f"RSI {rsi_val} should be <= 35"
    assert strat.is_bullish_rejection(c15), "Should have valid bullish engulfing"

    sig = strat.evaluate(c1h, c4h, gas_gwei=1.0, candles_15m=c15)
    assert sig.should_buy is True
    assert "RSI oversold" in sig.reason
    assert sig.meta["trend"] == "bullish"


def test_sell_signal():
    """Bearish trend + overbought RSI + bearish rejection → SELL."""
    settings = Settings()
    strat = RsiEmaScalperStrategy(settings)

    # 1h dan 4h dalam downtrend untuk filter bearish
    c1h = _make_trend_candles(100, trend="down", timeframe_sec=3600)
    c4h = _make_trend_candles(250, trend="down", timeframe_sec=14400)

    # 15m: uptrend + valid bearish engulfing
    c15 = _make_15m_bearish_engulfing_for_test(2000.0)

    rsi_val = strat.get_rsi(c15)
    assert rsi_val >= 65.0, f"RSI {rsi_val} should be >= 65"
    assert strat.is_bearish_rejection(c15), "Should have valid bearish engulfing"

    sig = strat.evaluate(c1h, c4h, gas_gwei=1.0, candles_15m=c15)
    assert sig.should_sell is True
    assert "RSI overbought" in sig.reason
    assert sig.meta["trend"] == "bearish"


def test_no_trade_sideways_rsi():
    """RSI di zona sideways 45-55 → HOLD."""
    settings = Settings()
    strat = RsiEmaScalperStrategy(settings)

    # 1h dan 4h bullish
    c1h = _make_trend_candles(100, trend="up", timeframe_sec=3600)
    c4h = _make_trend_candles(250, trend="up", timeframe_sec=14400)

    # Create 15m with oscillating close prices to get RSI ~48
    c15: list[Candle] = []
    price = 2500.0
    for i in range(50):
        # Small alternating up/down creates ~48 RSI
        price = 2500.0 + (1 if i % 2 == 0 else -1) * 0.05
        c15.append(Candle(
            ts=i * 900,
            open=price * 0.9998,
            high=price * 1.0002,
            low=price * 0.9995,
            close=price,
            volume=10000.0,
        ))

    rsi_val = strat.get_rsi(c15)
    # Verify RSI is in sideways zone
    assert 45.0 <= rsi_val <= 55.0, f"RSI {rsi_val} should be in 45-55 range"

    sig = strat.evaluate(c1h, c4h, gas_gwei=1.0, candles_15m=c15)
    assert sig.should_buy is False
    assert sig.should_sell is False
    assert "sideways" in sig.reason.lower() or "zona" in sig.reason.lower()


def test_no_trade_weak_volume():
    """Volume rendah → HOLD."""
    settings = Settings()
    strat = RsiEmaScalperStrategy(settings)

    c1h = _make_trend_candles(100, trend="up", timeframe_sec=3600)
    c4h = _make_trend_candles(250, trend="up", timeframe_sec=14400)

    # Create valid bullish engulfing setup with low volume last candle
    c15 = _make_15m_bullish_engulfing_for_test(2600.0)

    # Replace last candle with same price but very low volume
    last = c15[-1]
    c15[-1] = Candle(
        ts=last.ts,
        open=last.open,
        high=last.high,
        low=last.low,
        close=last.close,
        volume=1.0,  # Very low volume
    )

    sig = strat.evaluate(c1h, c4h, gas_gwei=1.0, candles_15m=c15)
    assert sig.should_buy is False
    assert "volume" in sig.reason.lower() or "Volume" in sig.reason


def test_no_trade_weak_candle():
    """Body <= wick → HOLD."""
    settings = Settings()
    strat = RsiEmaScalperStrategy(settings)

    c1h = _make_trend_candles(100, trend="up", timeframe_sec=3600)
    c4h = _make_trend_candles(250, trend="up", timeframe_sec=14400)

    # Build 15m candles with: downtrend for RSI <= 35, then flat for EMA20 convergence,
    # ending with a weak pin bar that passes is_bullish_rejection but fails is_strong_candle
    c15: list[Candle] = []
    base = 2600.0

    # Phase 1: 40 actual downtrend candles (NOT flattened) for RSI <= 35
    price = base
    for i in range(40):
        price *= 0.994
        c15.append(Candle(
            ts=i * 900,
            open=price * 1.002,
            high=price * 1.005,
            low=price * 0.998,
            close=price,
            volume=5000.0,
        ))

    # Phase 2: Add 30 flat candles at the final downtrend price
    # This makes EMA20 settle near flat_price (within 0.5% of last candle close)
    flat_price = c15[-1].close
    for i in range(30):
        c15.append(Candle(
            ts=(40 + i) * 900,
            open=flat_price * 0.999,
            high=flat_price * 1.001,
            low=flat_price * 0.998,
            close=flat_price,
            volume=5000.0,
        ))

    # Phase 3: Add small red candle for rejection context
    c15.append(Candle(
        ts=55 * 900,
        open=flat_price * 1.005,
        high=flat_price * 1.010,
        low=flat_price * 0.995,
        close=flat_price * 0.998,
        volume=8000.0,
    ))

    # Phase 4: Add weak pin bar (green, small body, long lower wick)
    # - close ≈ flat_price → EMA20 proximity satisfied (EMA20 of last 20 ≈ flat_price)
    # - passes is_bullish_rejection (small_body <= 0.4, long lower wick)
    # - fails is_strong_candle (body <= max_wick)
    c15.append(Candle(
        ts=56 * 900,
        open=flat_price,
        high=flat_price * 1.002,
        low=flat_price * 0.95,
        close=flat_price * 1.001,
        volume=20000.0,
    ))

    # Verify preconditions
    rsi_val = strat.get_rsi(c15)
    assert rsi_val <= 35.0, f"RSI {rsi_val} should be <= 35 for oversold"
    assert strat.is_bullish_rejection(c15), "Pin bar should be detected as bullish rejection"
    assert strat.is_strong_candle(c15[-1]) is False, "Candle should be weak (body <= max wick)"

    sig = strat.evaluate(c1h, c4h, gas_gwei=1.0, candles_15m=c15)
    assert sig.should_buy is False
    assert "Candle lemah" in sig.reason or "weak" in sig.reason.lower()


def test_evaluate_without_15m():
    """Jika candles_15m is None → HOLD dengan reason 'No 15m data'."""
    settings = Settings()
    strat = RsiEmaScalperStrategy(settings)

    c1h = _make_trend_candles(100, trend="up", timeframe_sec=3600)
    c4h = _make_trend_candles(250, trend="up", timeframe_sec=14400)

    sig = strat.evaluate(c1h, c4h, gas_gwei=1.0, candles_15m=None)
    assert sig.should_buy is False
    assert sig.should_sell is False
    assert sig.reason == "No 15m data"