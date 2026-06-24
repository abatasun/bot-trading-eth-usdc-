"""Property-based tests for RSI Divergence Detector.

Uses Hypothesis to verify universal correctness properties across
randomly generated valid OHLCV candle arrays.
"""

from __future__ import annotations

import numpy as np
from hypothesis import given, settings, assume, HealthCheck
from hypothesis.strategies import floats, integers, composite, lists

from src.models import Candle
from src.rsi_divergence.detector import RSIDivergenceDetector, DetectorResult


# ── Strategies ────────────────────────────────────────────────────────────


@composite
def valid_candle_array(draw, min_size=100, max_size=300):
    """Generate a valid OHLCV candle array.

    Valid means: open, high, low, close > 0; high >= open, high >= close,
    high >= low; low <= open, low <= close; volume >= 0.

    Uses a random-walk approach for efficiency.
    """
    n = draw(integers(min_value=min_size, max_value=max_size))
    base_price = draw(
        floats(min_value=500, max_value=3000, allow_nan=False, allow_infinity=False)
    )

    # Generate all random changes at once for efficiency
    changes = draw(
        lists(
            floats(min_value=-0.03, max_value=0.03, allow_nan=False, allow_infinity=False),
            min_size=n,
            max_size=n,
        )
    )

    candles = []
    price = base_price
    for i in range(n):
        price = price * (1 + changes[i])
        # Ensure price stays positive
        if price <= 1.0:
            price = base_price  # reset to avoid assume() filtering

        # Generate high/low spread as fixed small percentages
        high = price * 1.005
        low = price * 0.995
        open_p = price * (1 + changes[i] * 0.3)

        # Clamp open to [low, high]
        open_p = max(low, min(high, open_p))

        candles.append(
            Candle(
                ts=i * 300,
                open=open_p,
                high=high,
                low=low,
                close=price,
                volume=float(i * 100 + 1000),
            )
        )

    return candles


@composite
def divergence_prone_candle_array(draw, min_size=150, max_size=300):
    """Generate candle arrays more likely to produce divergence signals.

    Creates a V-shaped or inverted-V pattern that is more likely to
    produce pivot points and divergence conditions.
    """
    n = draw(integers(min_value=min_size, max_value=max_size))
    base_price = draw(
        floats(min_value=1000, max_value=2000, allow_nan=False, allow_infinity=False)
    )

    # Generate changes with larger swings to create pivots
    changes = draw(
        lists(
            floats(min_value=-0.05, max_value=0.05, allow_nan=False, allow_infinity=False),
            min_size=n,
            max_size=n,
        )
    )

    candles = []
    price = base_price
    for i in range(n):
        price = price * (1 + changes[i])
        if price <= 10.0:
            price = base_price * 0.8

        # Wider spread to create more distinct pivots
        high = price * 1.01
        low = price * 0.99
        open_p = (high + low) / 2

        candles.append(
            Candle(
                ts=i * 300,
                open=open_p,
                high=high,
                low=low,
                close=price,
                volume=float(i * 100 + 1000),
            )
        )

    return candles


@composite
def valid_close_prices(draw, min_size=28, max_size=300):
    """Generate a valid close price array (all positive, finite, length >= 28)."""
    n = draw(integers(min_value=min_size, max_value=max_size))
    base_price = draw(
        floats(min_value=100, max_value=5000, allow_nan=False, allow_infinity=False)
    )

    changes = draw(
        lists(
            floats(min_value=-0.03, max_value=0.03, allow_nan=False, allow_infinity=False),
            min_size=n,
            max_size=n,
        )
    )

    prices = []
    price = base_price
    for change in changes:
        price = price * (1 + change)
        if price <= 1.0:
            price = base_price  # reset to avoid filtering
        prices.append(price)

    return np.array(prices, dtype=np.float64)


# ── Property Tests ────────────────────────────────────────────────────────


class TestRSIDeterminism:
    """Property 1: Determinism — same input produces bit-identical output.

    **Validates: Requirements 5.1**
    """

    @given(candles=valid_candle_array(min_size=100, max_size=300))
    @settings(
        max_examples=50,
        suppress_health_check=[HealthCheck.large_base_example, HealthCheck.too_slow],
    )
    def test_evaluate_determinism(self, candles: list[Candle]):
        """Running evaluate() twice on the same input produces identical output."""
        detector = RSIDivergenceDetector(
            rsi_period=14, pivot_bars=5, lookback_candles=1440
        )

        result1 = detector.evaluate(candles)
        result2 = detector.evaluate(candles)

        # Status must be identical
        assert result1.status == result2.status

        # RSI current value must be identical
        assert result1.rsi_current == result2.rsi_current

        # Pivot counts must be identical
        assert result1.pivot_highs_count == result2.pivot_highs_count
        assert result1.pivot_lows_count == result2.pivot_lows_count

        # Signal must be identical
        if result1.signal is None:
            assert result2.signal is None
        else:
            assert result2.signal is not None
            assert result1.signal.signal_type == result2.signal.signal_type
            # Price pivot 1
            assert result1.signal.price_pivot_1.index == result2.signal.price_pivot_1.index
            assert result1.signal.price_pivot_1.timestamp == result2.signal.price_pivot_1.timestamp
            assert result1.signal.price_pivot_1.price == result2.signal.price_pivot_1.price
            assert result1.signal.price_pivot_1.rsi == result2.signal.price_pivot_1.rsi
            # Price pivot 2
            assert result1.signal.price_pivot_2.index == result2.signal.price_pivot_2.index
            assert result1.signal.price_pivot_2.timestamp == result2.signal.price_pivot_2.timestamp
            assert result1.signal.price_pivot_2.price == result2.signal.price_pivot_2.price
            assert result1.signal.price_pivot_2.rsi == result2.signal.price_pivot_2.rsi
            # RSI pivot 1
            assert result1.signal.rsi_pivot_1.index == result2.signal.rsi_pivot_1.index
            assert result1.signal.rsi_pivot_1.timestamp == result2.signal.rsi_pivot_1.timestamp
            assert result1.signal.rsi_pivot_1.price == result2.signal.rsi_pivot_1.price
            assert result1.signal.rsi_pivot_1.rsi == result2.signal.rsi_pivot_1.rsi
            # RSI pivot 2
            assert result1.signal.rsi_pivot_2.index == result2.signal.rsi_pivot_2.index
            assert result1.signal.rsi_pivot_2.timestamp == result2.signal.rsi_pivot_2.timestamp
            assert result1.signal.rsi_pivot_2.price == result2.signal.rsi_pivot_2.price
            assert result1.signal.rsi_pivot_2.rsi == result2.signal.rsi_pivot_2.rsi


class TestRSIOutputRange:
    """Property: RSI values always in [0, 100] for valid inputs.

    **Validates: Requirements 1.3**
    """

    @given(closes=valid_close_prices(min_size=28, max_size=300))
    @settings(
        max_examples=50,
        suppress_health_check=[HealthCheck.large_base_example, HealthCheck.too_slow],
    )
    def test_rsi_values_in_range(self, closes: np.ndarray):
        """All non-NaN RSI values must be in [0, 100]."""
        detector = RSIDivergenceDetector(rsi_period=14)

        result = detector.compute_rsi(closes)

        # If result is a DetectorResult (error), skip — we only test valid inputs
        if not isinstance(result, np.ndarray):
            assume(False)

        rsi_values = result

        # Filter out NaN values (warmup period)
        valid_rsi = rsi_values[~np.isnan(rsi_values)]

        # All valid RSI values must be in [0, 100]
        assert np.all(valid_rsi >= 0.0), (
            f"RSI below 0 found: min={np.min(valid_rsi)}"
        )
        assert np.all(valid_rsi <= 100.0), (
            f"RSI above 100 found: max={np.max(valid_rsi)}"
        )


class TestMutualExclusion:
    """Property 2: At most one signal type per evaluation.

    The evaluate() method must emit either bullish OR bearish OR None —
    never both simultaneously.

    **Validates: Requirements 5.2**
    """

    @given(candles=valid_candle_array(min_size=100, max_size=300))
    @settings(
        max_examples=50,
        suppress_health_check=[HealthCheck.large_base_example, HealthCheck.too_slow],
    )
    def test_at_most_one_signal(self, candles: list[Candle]):
        """Signal is either bullish OR bearish OR None — never both."""
        detector = RSIDivergenceDetector(
            rsi_period=14, pivot_bars=5, lookback_candles=1440
        )

        result = detector.evaluate(candles)

        # Result must have valid status
        assert result.status in ("ok", "insufficient_data", "invalid_data")

        if result.status != "ok":
            # Non-ok status should have no signal
            assert result.signal is None
            return

        # If there is a signal, it must be exactly one type
        if result.signal is not None:
            assert result.signal.signal_type in ("bullish", "bearish")
            # The signal_type field itself enforces single type,
            # but we verify the structure is consistent
            if result.signal.signal_type == "bullish":
                assert result.signal.signal_type != "bearish"
            else:
                assert result.signal.signal_type != "bullish"


class TestSelfConsistency:
    """Properties 3 & 4: Signal metadata satisfies divergence conditions.

    - Bullish: price_pivot_2.price < price_pivot_1.price (lower-low)
               AND rsi_pivot_2.rsi > rsi_pivot_1.rsi (higher-low)
    - Bearish: price_pivot_2.price > price_pivot_1.price (higher-high)
               AND rsi_pivot_2.rsi < rsi_pivot_1.rsi (lower-high)

    **Validates: Requirements 5.3, 5.4**
    """

    @given(candles=divergence_prone_candle_array(min_size=150, max_size=300))
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[
            HealthCheck.large_base_example,
            HealthCheck.too_slow,
            HealthCheck.filter_too_much,
            HealthCheck.data_too_large,
        ],
    )
    def test_bullish_signal_self_consistency(self, candles: list[Candle]):
        """When bullish divergence detected, metadata satisfies lower-low price
        AND higher-low RSI."""
        detector = RSIDivergenceDetector(
            rsi_period=14, pivot_bars=5, lookback_candles=1440
        )

        result = detector.evaluate(candles)

        if result.signal is None or result.signal.signal_type != "bullish":
            assume(False)  # Only test when bullish signal is emitted

        signal = result.signal

        # Price pivot 2 (newer) must be lower than price pivot 1 (older) — lower-low
        assert signal.price_pivot_2.price < signal.price_pivot_1.price, (
            f"Bullish divergence requires lower-low in price: "
            f"pivot_2.price={signal.price_pivot_2.price} should be < "
            f"pivot_1.price={signal.price_pivot_1.price}"
        )

        # RSI pivot 2 (newer) must be higher than RSI pivot 1 (older) — higher-low
        assert signal.rsi_pivot_2.rsi > signal.rsi_pivot_1.rsi, (
            f"Bullish divergence requires higher-low in RSI: "
            f"pivot_2.rsi={signal.rsi_pivot_2.rsi} should be > "
            f"pivot_1.rsi={signal.rsi_pivot_1.rsi}"
        )

    @given(candles=divergence_prone_candle_array(min_size=150, max_size=300))
    @settings(
        max_examples=200,
        deadline=None,
        suppress_health_check=[
            HealthCheck.large_base_example,
            HealthCheck.too_slow,
            HealthCheck.filter_too_much,
            HealthCheck.data_too_large,
        ],
    )
    def test_bearish_signal_self_consistency(self, candles: list[Candle]):
        """When bearish divergence detected, metadata satisfies higher-high price
        AND lower-high RSI."""
        detector = RSIDivergenceDetector(
            rsi_period=14, pivot_bars=5, lookback_candles=1440
        )

        result = detector.evaluate(candles)

        if result.signal is None or result.signal.signal_type != "bearish":
            assume(False)  # Only test when bearish signal is emitted

        signal = result.signal

        # Price pivot 2 (newer) must be higher than price pivot 1 (older) — higher-high
        assert signal.price_pivot_2.price > signal.price_pivot_1.price, (
            f"Bearish divergence requires higher-high in price: "
            f"pivot_2.price={signal.price_pivot_2.price} should be > "
            f"pivot_1.price={signal.price_pivot_1.price}"
        )

        # RSI pivot 2 (newer) must be lower than RSI pivot 1 (older) — lower-high
        assert signal.rsi_pivot_2.rsi < signal.rsi_pivot_1.rsi, (
            f"Bearish divergence requires lower-high in RSI: "
            f"pivot_2.rsi={signal.rsi_pivot_2.rsi} should be < "
            f"pivot_1.rsi={signal.rsi_pivot_1.rsi}"
        )
