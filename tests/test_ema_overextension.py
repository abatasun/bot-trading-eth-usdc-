"""Unit tests for the EMA Overextension Analyzer.

Tests cover acceptance criteria from Requirement 3:
- Insufficient data handling (3.5)
- Close below EMA50 → strength 0.0 (3.6)
- Overextension below min_threshold → strength 0.0 (3.2)
- Linear scaling between min and max thresholds (3.3)
- Strength capped at 1.0 (3.3)
- EMA computation correctness (3.1)
- Pure function behavior (3.4)
"""

from __future__ import annotations

import pytest

from src.top_detector.analyzers.ema_overextension import (
    _compute_ema,
    analyze_ema_overextension,
)


# ── Helpers ───────────────────────────────────────────────────────────────


def _make_candles(
    n: int = 100,
    close: float = 100.0,
    ts_step: int = 14400,
) -> list[dict]:
    """Create uniform candle array with constant close price."""
    return [
        {"close": close, "open": close, "high": close * 1.01, "low": close * 0.99, "volume": 1000.0, "timestamp": i * ts_step}
        for i in range(n)
    ]


def _make_rising_candles(
    n: int = 100,
    start_close: float = 100.0,
    end_close: float = 200.0,
    ts_step: int = 14400,
) -> list[dict]:
    """Create candles with linearly rising close prices."""
    step = (end_close - start_close) / (n - 1) if n > 1 else 0
    return [
        {"close": start_close + i * step, "open": start_close + i * step, "high": (start_close + i * step) * 1.01, "low": (start_close + i * step) * 0.99, "volume": 1000.0, "timestamp": i * ts_step}
        for i in range(n)
    ]


# ── EMA Computation Tests ─────────────────────────────────────────────────


class TestComputeEma:
    def test_single_value(self):
        result = _compute_ema([100.0], 50)
        assert result == [100.0]

    def test_constant_prices(self):
        """EMA of constant prices should equal that constant."""
        closes = [50.0] * 100
        ema = _compute_ema(closes, 50)
        assert all(abs(v - 50.0) < 1e-10 for v in ema)

    def test_ema_length_matches_input(self):
        closes = [float(i) for i in range(1, 101)]
        ema = _compute_ema(closes, 50)
        assert len(ema) == 100

    def test_empty_input(self):
        assert _compute_ema([], 50) == []

    def test_ema_lags_rising_prices(self):
        """EMA should lag behind rising prices."""
        closes = [float(i) for i in range(1, 101)]
        ema = _compute_ema(closes, 50)
        # Latest EMA should be below latest close for rising prices
        assert ema[-1] < closes[-1]


# ── Insufficient Data Tests ───────────────────────────────────────────────


class TestInsufficientData:
    def test_fewer_than_min_bars(self):
        candles = _make_candles(n=59)
        result = analyze_ema_overextension(candles)
        assert result.strength == 0.0
        assert result.status == "insufficient_data"
        assert result.available is False

    def test_empty_candles(self):
        result = analyze_ema_overextension([])
        assert result.strength == 0.0
        assert result.status == "insufficient_data"
        assert result.available is False

    def test_exactly_min_bars(self):
        """60 bars should be sufficient (not insufficient)."""
        candles = _make_candles(n=60)
        result = analyze_ema_overextension(candles)
        assert result.available is True
        assert result.status != "insufficient_data"


# ── Price Below EMA Tests ─────────────────────────────────────────────────


class TestBelowEma:
    def test_falling_prices_below_ema(self):
        """When price drops sharply, close should be below EMA → strength 0.0."""
        # Start high, end low — EMA will lag above
        candles = _make_rising_candles(n=80, start_close=200.0, end_close=100.0)
        result = analyze_ema_overextension(candles)
        assert result.strength == 0.0
        assert result.status == "below_ema"

    def test_constant_price_at_ema(self):
        """Constant price means close == EMA → overextension_pct = 0 → strength 0.0."""
        candles = _make_candles(n=100, close=100.0)
        result = analyze_ema_overextension(candles)
        assert result.strength == 0.0


# ── Below Min Threshold Tests ─────────────────────────────────────────────


class TestBelowMinThreshold:
    def test_slight_overextension_below_threshold(self):
        """Small overextension below 8% should give strength 0.0."""
        # Create candles where price is slightly above EMA but < 8%
        # Use constant price then a small jump at the end
        candles = _make_candles(n=100, close=100.0)
        # Replace last candle with slightly higher close (EMA will be ~100, close ~103)
        candles[-1] = {**candles[-1], "close": 103.0}
        result = analyze_ema_overextension(candles)
        # 3% overextension is below 8% threshold
        assert result.strength == 0.0
        assert result.available is True


# ── Linear Scaling Tests ──────────────────────────────────────────────────


class TestLinearScaling:
    def test_at_min_threshold_strength_zero(self):
        """At exactly min_threshold, strength should be 0.0."""
        # With constant EMA at 100, close at 108 gives exactly 8% overextension
        candles = _make_candles(n=100, close=100.0)
        candles[-1] = {**candles[-1], "close": 108.0}
        result = analyze_ema_overextension(candles)
        # EMA is ~100 (constant prices), overextension ~8%
        # At exactly min_threshold: (8 - 8) / (20 - 8) = 0.0
        assert result.strength == pytest.approx(0.0, abs=0.01)

    def test_midpoint_strength(self):
        """At midpoint between min and max threshold, strength should be ~0.5."""
        # 14% overextension: (14 - 8) / (20 - 8) = 6/12 = 0.5
        candles = _make_candles(n=100, close=100.0)
        candles[-1] = {**candles[-1], "close": 114.0}
        result = analyze_ema_overextension(candles)
        assert result.strength == pytest.approx(0.5, abs=0.01)

    def test_at_max_threshold_strength_one(self):
        """At max_threshold, strength should be 1.0."""
        # 20% overextension: (20 - 8) / (20 - 8) = 1.0
        candles = _make_candles(n=100, close=100.0)
        candles[-1] = {**candles[-1], "close": 120.0}
        result = analyze_ema_overextension(candles)
        assert result.strength == pytest.approx(1.0, abs=0.01)

    def test_above_max_threshold_capped_at_one(self):
        """Above max_threshold, strength should be capped at 1.0."""
        # 30% overextension: (30 - 8) / (20 - 8) = 22/12 > 1.0 → capped at 1.0
        candles = _make_candles(n=100, close=100.0)
        candles[-1] = {**candles[-1], "close": 130.0}
        result = analyze_ema_overextension(candles)
        assert result.strength == 1.0


# ── Custom Parameters Tests ───────────────────────────────────────────────


class TestCustomParameters:
    def test_custom_thresholds(self):
        """Custom min/max thresholds should be respected."""
        candles = _make_candles(n=100, close=100.0)
        # 5% overextension with min=3%, max=10%: (5-3)/(10-3) ≈ 0.286
        candles[-1] = {**candles[-1], "close": 105.0}
        result = analyze_ema_overextension(
            candles, min_threshold_pct=3.0, max_threshold_pct=10.0
        )
        assert result.strength == pytest.approx(2.0 / 7.0, abs=0.01)

    def test_custom_min_bars(self):
        """Custom min_bars should be respected."""
        candles = _make_candles(n=40)
        result = analyze_ema_overextension(candles, min_bars=30)
        assert result.available is True
        assert result.status != "insufficient_data"


# ── Invalid Data Tests ────────────────────────────────────────────────────


class TestInvalidData:
    def test_zero_price(self):
        candles = _make_candles(n=60, close=100.0)
        candles[30] = {**candles[30], "close": 0.0}
        result = analyze_ema_overextension(candles)
        assert result.strength == 0.0
        assert result.status == "invalid_data"
        assert result.available is False

    def test_negative_price(self):
        candles = _make_candles(n=60, close=100.0)
        candles[30] = {**candles[30], "close": -5.0}
        result = analyze_ema_overextension(candles)
        assert result.strength == 0.0
        assert result.status == "invalid_data"
        assert result.available is False


# ── Signal Result Structure Tests ─────────────────────────────────────────


class TestSignalResultStructure:
    def test_signal_type(self):
        candles = _make_candles(n=100)
        result = analyze_ema_overextension(candles)
        assert result.signal_type == "ema_overextension"

    def test_metadata_contains_values(self):
        candles = _make_candles(n=100, close=100.0)
        candles[-1] = {**candles[-1], "close": 115.0}
        result = analyze_ema_overextension(candles)
        assert "close" in result.metadata
        assert "ema50" in result.metadata
        assert "overextension_pct" in result.metadata

    def test_determinism(self):
        """Same input should produce same output (pure function)."""
        candles = _make_candles(n=100, close=100.0)
        candles[-1] = {**candles[-1], "close": 115.0}
        r1 = analyze_ema_overextension(candles)
        r2 = analyze_ema_overextension(candles)
        assert r1.strength == r2.strength
        assert r1.status == r2.status
        assert r1.available == r2.available
