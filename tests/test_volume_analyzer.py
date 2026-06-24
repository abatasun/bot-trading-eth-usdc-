"""Unit tests for the Volume Accumulation Analyzer.

Tests cover all acceptance criteria from Requirement 1:
- Insufficient data handling (1.3)
- Invalid configuration (1.8)
- Invalid input data (1.7)
- Flat market detection (1.5)
- Accumulation detection with correct strength formula (1.1, 1.2)
- Price percentile computation (1.4)
- Timeframe-agnostic behavior (1.6)
- Dict and dataclass candle support
"""

from __future__ import annotations

import pytest

from src.bottom_detector.analyzers.volume import analyze_volume
from src.bottom_detector.models import SignalResult
from src.models import Candle


# ── Helpers ───────────────────────────────────────────────────────────────


def _make_candles(
    n: int = 100,
    close: float = 100.0,
    high: float = 105.0,
    low: float = 95.0,
    volume: float = 1000.0,
    ts_step: int = 3600,
) -> list[Candle]:
    """Create a uniform candle array."""
    return [
        Candle(ts=i * ts_step, open=close, high=high, low=low, close=close, volume=volume)
        for i in range(n)
    ]


def _make_accumulation_candles(
    current_volume: float = 3000.0,
    current_close: float = 52.0,
) -> list[Candle]:
    """Create candles with a price range and high volume at the low end."""
    candles: list[Candle] = []
    for i in range(99):
        if i < 10:
            # High price candles to establish range top
            candles.append(Candle(ts=i * 3600, open=200.0, high=200.0, low=190.0, close=195.0, volume=1000.0))
        elif i < 20:
            # Low price candles to establish range bottom
            candles.append(Candle(ts=i * 3600, open=50.0, high=55.0, low=50.0, close=52.0, volume=1000.0))
        else:
            # Mid-range candles
            candles.append(Candle(ts=i * 3600, open=100.0, high=105.0, low=95.0, close=100.0, volume=1000.0))
    # Current candle: near the low with high volume
    candles.append(Candle(ts=99 * 3600, open=current_close, high=55.0, low=50.0, close=current_close, volume=current_volume))
    return candles


# ── Tests: Input Validation ───────────────────────────────────────────────


class TestInputValidation:
    """Tests for input validation (Requirements 1.3, 1.7, 1.8)."""

    def test_insufficient_data_returns_zero_strength(self):
        """Requirement 1.3: < 100 bars → strength=0.0, status=insufficient_data."""
        candles = _make_candles(n=50)
        result = analyze_volume(candles)
        assert result.signal_type == "volume"
        assert result.strength == 0.0
        assert result.status == "insufficient_data"
        assert result.available is True

    def test_insufficient_data_exactly_99_bars(self):
        """Requirement 1.3: Exactly 99 bars (one short) → insufficient_data."""
        candles = _make_candles(n=99)
        result = analyze_volume(candles)
        assert result.status == "insufficient_data"
        assert result.strength == 0.0

    def test_exactly_100_bars_is_sufficient(self):
        """Requirement 1.3: Exactly 100 bars is sufficient."""
        candles = _make_candles(n=100)
        result = analyze_volume(candles)
        assert result.status != "insufficient_data"

    def test_invalid_config_max_ratio_equals_threshold(self):
        """Requirement 1.8: max_ratio == threshold → invalid_config."""
        candles = _make_candles(n=100)
        result = analyze_volume(candles, volume_threshold=3.0, volume_max_ratio=3.0)
        assert result.status == "invalid_config"
        assert result.strength == 0.0

    def test_invalid_config_max_ratio_less_than_threshold(self):
        """Requirement 1.8: max_ratio < threshold → invalid_config."""
        candles = _make_candles(n=100)
        result = analyze_volume(candles, volume_threshold=5.0, volume_max_ratio=3.0)
        assert result.status == "invalid_config"
        assert result.strength == 0.0

    def test_invalid_data_non_positive_close(self):
        """Requirement 1.7: Non-positive close → invalid_data."""
        candles = _make_candles(n=99)
        candles.append(Candle(ts=99 * 3600, open=100.0, high=105.0, low=95.0, close=0.0, volume=1000.0))
        result = analyze_volume(candles)
        assert result.status == "invalid_data"
        assert result.strength == 0.0

    def test_invalid_data_non_positive_high(self):
        """Requirement 1.7: Non-positive high → invalid_data."""
        candles = _make_candles(n=99)
        candles.append(Candle(ts=99 * 3600, open=100.0, high=0.0, low=95.0, close=100.0, volume=1000.0))
        result = analyze_volume(candles)
        assert result.status == "invalid_data"
        assert result.strength == 0.0

    def test_invalid_data_non_positive_low(self):
        """Requirement 1.7: Non-positive low → invalid_data."""
        candles = _make_candles(n=99)
        candles.append(Candle(ts=99 * 3600, open=100.0, high=105.0, low=-1.0, close=100.0, volume=1000.0))
        result = analyze_volume(candles)
        assert result.status == "invalid_data"
        assert result.strength == 0.0

    def test_invalid_data_negative_volume(self):
        """Requirement 1.7: Negative volume → invalid_data."""
        candles = _make_candles(n=99)
        candles.append(Candle(ts=99 * 3600, open=100.0, high=105.0, low=95.0, close=100.0, volume=-10.0))
        result = analyze_volume(candles)
        assert result.status == "invalid_data"
        assert result.strength == 0.0

    def test_zero_volume_is_valid(self):
        """Zero volume is non-negative and should be accepted."""
        candles = _make_candles(n=100, volume=0.0)
        result = analyze_volume(candles)
        assert result.status != "invalid_data"


# ── Tests: Flat Market ────────────────────────────────────────────────────


class TestFlatMarket:
    """Tests for flat market detection (Requirement 1.5)."""

    def test_flat_market_all_same_price(self):
        """Requirement 1.5: high_100 == low_100 → flat_market."""
        candles = _make_candles(n=100, close=100.0, high=100.0, low=100.0)
        result = analyze_volume(candles)
        assert result.status == "flat_market"
        assert result.strength == 0.0


# ── Tests: Signal Strength Computation ────────────────────────────────────


class TestSignalStrength:
    """Tests for signal strength computation (Requirements 1.1, 1.2, 1.4)."""

    def test_accumulation_detected_correct_strength(self):
        """Requirement 1.1, 1.2: Correct strength formula when conditions met."""
        candles = _make_accumulation_candles(current_volume=3000.0, current_close=52.0)
        result = analyze_volume(candles)

        assert result.status == "accumulation_detected"
        assert result.strength > 0.0
        assert result.strength <= 1.0

        # Verify formula: strength = min(1.0, (ratio - threshold) / (max - threshold))
        volume_ma = (19 * 1000.0 + 3000.0) / 20.0  # Last 20 candles
        volume_ratio = 3000.0 / volume_ma
        expected = min(1.0, (volume_ratio - 2.0) / (5.0 - 2.0))
        assert abs(result.strength - expected) < 1e-10

    def test_strength_capped_at_1(self):
        """Requirement 1.2: Strength capped at 1.0 for extreme volume."""
        candles = _make_accumulation_candles(current_volume=50000.0, current_close=52.0)
        result = analyze_volume(candles)
        assert result.status == "accumulation_detected"
        assert result.strength == 1.0

    def test_strength_zero_when_volume_below_threshold(self):
        """Requirement 1.1: Volume below threshold → strength=0.0."""
        candles = _make_candles(n=100)  # All same volume, ratio = 1.0
        result = analyze_volume(candles)
        assert result.strength == 0.0
        assert result.status == "no_signal"

    def test_strength_zero_when_price_above_percentile(self):
        """Requirement 1.1: Price above percentile max → strength=0.0."""
        candles = _make_accumulation_candles(current_volume=3000.0, current_close=180.0)
        # close=180, range=[50, 200], percentile = (180-50)/(200-50) = 0.867 > 0.25
        result = analyze_volume(candles)
        assert result.strength == 0.0
        assert result.status == "no_signal"

    def test_price_percentile_formula(self):
        """Requirement 1.4: Price percentile = (close - low_100) / (high_100 - low_100)."""
        candles = _make_accumulation_candles(current_volume=3000.0, current_close=52.0)
        result = analyze_volume(candles)
        # high_100 = 200, low_100 = 50, close = 52
        expected_percentile = (52.0 - 50.0) / (200.0 - 50.0)
        assert abs(result.metadata["price_percentile"] - expected_percentile) < 1e-10


# ── Tests: Timeframe Agnostic ─────────────────────────────────────────────


class TestTimeframeAgnostic:
    """Tests for timeframe-agnostic behavior (Requirement 1.6)."""

    def test_same_result_different_timestamp_spacing(self):
        """Requirement 1.6: Identical results regardless of timestamp spacing."""
        # 1H candles
        candles_1h = _make_accumulation_candles(current_volume=3000.0, current_close=52.0)

        # Same data but with 4H timestamps
        candles_4h = []
        for i, c in enumerate(candles_1h):
            candles_4h.append(Candle(ts=i * 14400, open=c.open, high=c.high, low=c.low, close=c.close, volume=c.volume))

        result_1h = analyze_volume(candles_1h)
        result_4h = analyze_volume(candles_4h)

        assert result_1h.strength == result_4h.strength
        assert result_1h.status == result_4h.status


# ── Tests: Dict Candle Support ────────────────────────────────────────────


class TestDictCandles:
    """Tests for dict candle support."""

    def test_dict_candles_work(self):
        """Candles as dicts should produce valid results."""
        candles = [
            {"open": 100.0, "high": 105.0, "low": 95.0, "close": 100.0, "volume": 1000.0}
            for _ in range(100)
        ]
        result = analyze_volume(candles)
        assert isinstance(result, SignalResult)
        assert result.signal_type == "volume"
        assert result.status != "invalid_data"


# ── Tests: Return Type ────────────────────────────────────────────────────


class TestReturnType:
    """Tests for correct return type."""

    def test_returns_signal_result(self):
        """Always returns a SignalResult."""
        candles = _make_candles(n=100)
        result = analyze_volume(candles)
        assert isinstance(result, SignalResult)
        assert result.signal_type == "volume"
        assert isinstance(result.strength, float)
        assert isinstance(result.available, bool)
        assert isinstance(result.status, str)
        assert isinstance(result.timestamp, int)
        assert isinstance(result.metadata, dict)
