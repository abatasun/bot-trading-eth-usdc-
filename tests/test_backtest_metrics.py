"""Unit tests for detector_metrics.py — performance metrics computation.

Tests the pure function compute_performance_metrics against various scenarios
including zero alerts, lookforward exclusion, accuracy/false positive rates,
return calculations, max drawdown, and duration metrics.

Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9, 4.10
"""

from __future__ import annotations

import pytest

from src.backtest.data_models import AlertEvent, CandleData, PerformanceMetrics
from src.backtest.detector_metrics import compute_performance_metrics


# --- Helpers ---

def _make_candles(prices: list[tuple[float, float, float, float]], start_ts: int = 0) -> list[CandleData]:
    """Create candle list from (open, high, low, close) tuples.

    Timestamps are spaced 4h apart (14_400_000 ms).
    Volume defaults to 100.0.
    """
    interval_ms = 14_400_000  # 4 hours
    return [
        CandleData(
            timestamp=start_ts + i * interval_ms,
            open=o, high=h, low=l, close=c, volume=100.0,
        )
        for i, (o, h, l, c) in enumerate(prices)
    ]


def _make_alert(
    timestamp: int,
    asset: str = "ETH",
    direction: str = "bottom",
    entry_price: float = 100.0,
    confluence_score: float = 0.7,
    exit_timestamp: int | None = None,
    exit_price: float | None = None,
) -> AlertEvent:
    """Create an AlertEvent with sensible defaults."""
    return AlertEvent(
        timestamp=timestamp,
        asset=asset,
        direction=direction,
        confluence_score=confluence_score,
        signal_strengths={"rsi": 0.8, "volume": 0.6},
        entry_price=entry_price,
        exit_timestamp=exit_timestamp,
        exit_price=exit_price,
    )


# --- Test Classes ---

class TestZeroAlerts:
    """Requirement 4.8: zero alerts returns PerformanceMetrics with total_alerts=0."""

    def test_empty_alerts_list(self) -> None:
        candles = _make_candles([(100, 105, 95, 100)] * 10)
        result = compute_performance_metrics([], candles, "bottom", 6, 2.0)

        assert result.total_alerts == 0
        assert result.accuracy_rate is None
        assert result.false_positive_rate is None
        assert result.average_return is None
        assert result.median_return is None
        assert result.max_drawdown is None
        assert result.average_duration_candles is None
        assert result.excluded_alerts == 0


class TestLookforwardExclusion:
    """Requirement 4.9: exclude alerts with fewer than lookforward_candles remaining."""

    def test_all_alerts_excluded(self) -> None:
        """All alerts too close to end of data → None metrics."""
        candles = _make_candles([(100, 105, 95, 100)] * 5)
        # Alert at index 3, only 1 candle remaining, lookforward=6
        alert = _make_alert(timestamp=3 * 14_400_000)
        result = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)

        assert result.total_alerts == 1
        assert result.excluded_alerts == 1
        assert result.accuracy_rate is None
        assert result.average_return is None

    def test_partial_exclusion(self) -> None:
        """Some alerts excluded, some included."""
        # 12 candles total
        prices = [(100, 105, 95, 100)] * 12
        candles = _make_candles(prices)
        lookforward = 6

        # Alert at index 2 → 9 remaining → included
        alert_included = _make_alert(timestamp=2 * 14_400_000, entry_price=100.0)
        # Alert at index 10 → 1 remaining → excluded
        alert_excluded = _make_alert(timestamp=10 * 14_400_000, entry_price=100.0)

        result = compute_performance_metrics(
            [alert_included, alert_excluded], candles, "bottom", lookforward, 2.0
        )

        assert result.total_alerts == 2
        assert result.excluded_alerts == 1

    def test_alert_exactly_at_boundary(self) -> None:
        """Alert at exactly lookforward_candles from end → excluded."""
        # 10 candles (indices 0-9), lookforward=6
        candles = _make_candles([(100, 105, 95, 100)] * 10)
        # Alert at index 4 → remaining = 9-4 = 5 < 6 → excluded
        alert = _make_alert(timestamp=4 * 14_400_000)
        result = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)

        assert result.excluded_alerts == 1


class TestAccuracyRateBottom:
    """Requirement 4.3: Bottom detector accuracy — price rises by at least threshold."""

    def test_all_accurate(self) -> None:
        """All alerts have price rising above threshold → 100% accuracy."""
        # Price rises from 100 to 110 in lookforward window
        prices = [(100, 100, 100, 100)]  # trigger candle
        prices += [(105, 112, 104, 110)] * 6  # lookforward: high=112 → 12% rise
        prices += [(110, 115, 108, 112)] * 3  # padding
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)

        assert result.accuracy_rate == 100.0

    def test_none_accurate(self) -> None:
        """Price stays flat — no rise above threshold → 0% accuracy."""
        # Price stays at 100, high never exceeds 101 (1% < 2% threshold)
        prices = [(100, 101, 99, 100)] * 10
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)

        assert result.accuracy_rate == 0.0

    def test_mixed_accuracy(self) -> None:
        """Two alerts: one accurate, one not → 50% accuracy."""
        # 20 candles to fit both alerts with lookforward
        prices = [(100, 103, 97, 100)] * 20
        candles = _make_candles(prices)

        # Alert 1 at index 0: high=103 → 3% rise > 2% threshold → accurate
        alert1 = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        # Alert 2 at index 7: entry_price=103, high=103 → 0% rise → not accurate
        alert2 = _make_alert(timestamp=7 * 14_400_000, direction="bottom", entry_price=103.0)

        result = compute_performance_metrics([alert1, alert2], candles, "bottom", 6, 2.0)

        assert result.accuracy_rate == 50.0


class TestAccuracyRateTop:
    """Requirement 4.2: Top detector accuracy — price drops by at least threshold."""

    def test_all_accurate_top(self) -> None:
        """Price drops significantly → 100% accuracy for top detector."""
        # Price drops from 100 to 90 in lookforward window
        prices = [(100, 100, 100, 100)]  # trigger candle
        prices += [(95, 96, 88, 90)] * 6  # lookforward: low=88 → 12% drop
        prices += [(90, 92, 88, 90)] * 3  # padding
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="top", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "top", 6, 2.0)

        assert result.accuracy_rate == 100.0

    def test_none_accurate_top(self) -> None:
        """Price stays flat — no drop above threshold → 0% accuracy for top."""
        prices = [(100, 101, 99, 100)] * 10
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="top", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "top", 6, 2.0)

        assert result.accuracy_rate == 0.0


class TestFalsePositiveRate:
    """Requirement 4.7: false positive rate — price moves against prediction."""

    def test_false_positive_bottom(self) -> None:
        """Bottom alert but price drops > threshold → false positive."""
        # Price drops from 100, low goes to 95 → 5% drop > 2% threshold
        prices = [(100, 100, 100, 100)]  # trigger
        prices += [(98, 99, 95, 96)] * 6  # lookforward: low=95 → 5% drop
        prices += [(96, 97, 95, 96)] * 3  # padding
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)

        assert result.false_positive_rate == 100.0

    def test_false_positive_top(self) -> None:
        """Top alert but price rises > threshold → false positive."""
        # Price rises from 100, high goes to 105 → 5% rise > 2% threshold
        prices = [(100, 100, 100, 100)]  # trigger
        prices += [(102, 105, 101, 104)] * 6  # lookforward: high=105 → 5% rise
        prices += [(104, 106, 103, 105)] * 3  # padding
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="top", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "top", 6, 2.0)

        assert result.false_positive_rate == 100.0

    def test_no_false_positive(self) -> None:
        """Price moves in predicted direction → 0% false positive."""
        # Bottom alert, price rises (no adverse movement > threshold)
        prices = [(100, 100, 100, 100)]  # trigger
        prices += [(102, 105, 100, 104)] * 6  # lookforward: low=100 → 0% drop
        prices += [(104, 106, 103, 105)] * 3  # padding
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)

        assert result.false_positive_rate == 0.0


class TestAverageReturn:
    """Requirement 4.4: average return computation."""

    def test_average_return_bottom(self) -> None:
        """Bottom detector: ((end_price - trigger_price) / trigger_price) * 100."""
        # Trigger at 100, end price at 110 → return = 10%
        prices = [(100, 100, 100, 100)]  # trigger candle (index 0)
        prices += [(105, 108, 103, 105)] * 5  # candles 1-5
        prices += [(110, 112, 108, 110)]  # candle 6 (end of lookforward)
        prices += [(110, 112, 108, 110)] * 3  # padding
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)

        assert result.average_return == pytest.approx(10.0)

    def test_average_return_top(self) -> None:
        """Top detector: ((trigger_price - end_price) / trigger_price) * 100."""
        # Trigger at 100, end price at 90 → return = 10%
        prices = [(100, 100, 100, 100)]  # trigger candle (index 0)
        prices += [(95, 97, 93, 95)] * 5  # candles 1-5
        prices += [(90, 92, 88, 90)]  # candle 6 (end of lookforward)
        prices += [(90, 92, 88, 90)] * 3  # padding
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="top", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "top", 6, 2.0)

        assert result.average_return == pytest.approx(10.0)

    def test_negative_return_bottom(self) -> None:
        """Bottom detector with price drop → negative return."""
        # Trigger at 100, end price at 95 → return = -5%
        prices = [(100, 100, 100, 100)]  # trigger
        prices += [(97, 98, 96, 97)] * 5
        prices += [(95, 96, 94, 95)]  # end of lookforward
        prices += [(95, 96, 94, 95)] * 3  # padding
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)

        assert result.average_return == pytest.approx(-5.0)

    def test_multiple_alerts_average(self) -> None:
        """Average of multiple alerts' returns."""
        # 20 candles
        prices = [(100, 100, 100, 100)]  # index 0 trigger
        prices += [(105, 108, 103, 105)] * 5
        prices += [(110, 112, 108, 110)]  # index 6: end for alert1 → 10%
        prices += [(110, 112, 108, 110)]  # index 7 trigger for alert2
        prices += [(108, 110, 106, 108)] * 5
        prices += [(105, 107, 103, 105)]  # index 13: end for alert2
        prices += [(105, 107, 103, 105)] * 3  # padding
        candles = _make_candles(prices)

        alert1 = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        # alert2 at index 7, entry_price=110, end_price=105 → (105-110)/110*100 = -4.545%
        alert2 = _make_alert(
            timestamp=7 * 14_400_000, direction="bottom", entry_price=110.0
        )

        result = compute_performance_metrics(
            [alert1, alert2], candles, "bottom", 6, 2.0
        )

        expected_avg = (10.0 + ((105 - 110) / 110) * 100) / 2
        assert result.average_return == pytest.approx(expected_avg, rel=1e-4)


class TestMedianReturn:
    """Requirement 4.4 (median): median return after alert."""

    def test_median_single_alert(self) -> None:
        """Single alert: median equals the single return."""
        prices = [(100, 100, 100, 100)]
        prices += [(105, 108, 103, 105)] * 5
        prices += [(110, 112, 108, 110)]  # end → 10%
        prices += [(110, 112, 108, 110)] * 3
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)

        assert result.median_return == pytest.approx(10.0)

    def test_median_odd_count(self) -> None:
        """Three alerts: median is the middle value."""
        # Need 25+ candles for 3 alerts with lookforward=6
        prices = [(100, 100, 100, 100)] * 25
        candles = _make_candles(prices)

        # All returns will be 0% since prices are flat
        alerts = [
            _make_alert(timestamp=0, entry_price=100.0),
            _make_alert(timestamp=7 * 14_400_000, entry_price=100.0),
            _make_alert(timestamp=14 * 14_400_000, entry_price=100.0),
        ]
        result = compute_performance_metrics(alerts, candles, "bottom", 6, 2.0)

        assert result.median_return == pytest.approx(0.0)


class TestMaxDrawdown:
    """Requirement 4.5: max drawdown — maximum adverse price movement."""

    def test_max_drawdown_bottom(self) -> None:
        """Bottom detector: max drawdown is largest price drop in lookforward."""
        # Trigger at 100, worst drop to low=90 → 10% drawdown
        prices = [(100, 100, 100, 100)]  # trigger
        prices += [(98, 99, 90, 95)]  # low=90 → 10% drop
        prices += [(95, 96, 93, 95)] * 5  # rest of lookforward
        prices += [(95, 96, 93, 95)] * 3  # padding
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)

        assert result.max_drawdown == pytest.approx(10.0)

    def test_max_drawdown_top(self) -> None:
        """Top detector: max drawdown is largest price rise in lookforward."""
        # Trigger at 100, worst rise to high=110 → 10% adverse rise
        prices = [(100, 100, 100, 100)]  # trigger
        prices += [(102, 110, 101, 105)]  # high=110 → 10% rise
        prices += [(105, 106, 103, 104)] * 5  # rest of lookforward
        prices += [(104, 106, 103, 104)] * 3  # padding
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="top", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "top", 6, 2.0)

        assert result.max_drawdown == pytest.approx(10.0)

    def test_max_drawdown_across_multiple_alerts(self) -> None:
        """Max drawdown is the worst across all alerts."""
        # 20 candles
        prices = [(100, 100, 100, 100)]  # index 0 trigger
        prices += [(98, 99, 92, 95)]  # low=92 → 8% drop
        prices += [(95, 96, 94, 95)] * 5  # rest of lookforward for alert1
        prices += [(100, 100, 100, 100)]  # index 7 trigger
        prices += [(97, 98, 85, 90)]  # low=85 → 15% drop
        prices += [(90, 91, 89, 90)] * 5  # rest of lookforward for alert2
        prices += [(90, 91, 89, 90)] * 3  # padding
        candles = _make_candles(prices)

        alert1 = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        alert2 = _make_alert(timestamp=7 * 14_400_000, direction="bottom", entry_price=100.0)

        result = compute_performance_metrics(
            [alert1, alert2], candles, "bottom", 6, 2.0
        )

        # Max drawdown should be the worst individual alert's adverse movement
        assert result.max_drawdown == pytest.approx(15.0)


class TestAverageDuration:
    """Requirement 4.1: average alert duration in candles."""

    def test_duration_with_exit(self) -> None:
        """Alert with exit_timestamp → duration = exit_idx - alert_idx."""
        prices = [(100, 105, 95, 100)] * 15
        candles = _make_candles(prices)

        # Alert at index 0, exit at index 5 → duration = 5
        alert = _make_alert(
            timestamp=0,
            direction="bottom",
            entry_price=100.0,
            exit_timestamp=5 * 14_400_000,
            exit_price=105.0,
        )
        result = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)

        assert result.average_duration_candles == pytest.approx(5.0)

    def test_duration_without_exit(self) -> None:
        """Alert without exit → duration defaults to lookforward_candles."""
        prices = [(100, 105, 95, 100)] * 15
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)

        assert result.average_duration_candles == pytest.approx(6.0)

    def test_average_duration_multiple(self) -> None:
        """Average of multiple alert durations."""
        prices = [(100, 105, 95, 100)] * 20
        candles = _make_candles(prices)

        # Alert 1: duration 3 candles
        alert1 = _make_alert(
            timestamp=0, direction="bottom", entry_price=100.0,
            exit_timestamp=3 * 14_400_000, exit_price=102.0,
        )
        # Alert 2: duration 8 candles
        alert2 = _make_alert(
            timestamp=7 * 14_400_000, direction="bottom", entry_price=100.0,
            exit_timestamp=15 * 14_400_000, exit_price=103.0,
        )

        result = compute_performance_metrics(
            [alert1, alert2], candles, "bottom", 6, 2.0
        )

        assert result.average_duration_candles == pytest.approx(5.5)


class TestConfigurableParameters:
    """Requirement 4.6: configurable lookforward and accuracy threshold."""

    def test_different_lookforward(self) -> None:
        """Different lookforward_candles changes which alerts are excluded."""
        prices = [(100, 105, 95, 100)] * 8
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)

        # lookforward=3 → 7 remaining > 3 → included
        result3 = compute_performance_metrics([alert], candles, "bottom", 3, 2.0)
        assert result3.excluded_alerts == 0

        # lookforward=8 → 7 remaining < 8 → excluded
        result8 = compute_performance_metrics([alert], candles, "bottom", 8, 2.0)
        assert result8.excluded_alerts == 1

    def test_different_accuracy_threshold(self) -> None:
        """Higher threshold makes it harder to be 'accurate'."""
        # Price rises 3% (high=103 from trigger=100)
        prices = [(100, 100, 100, 100)]
        prices += [(102, 103, 101, 102)] * 6
        prices += [(102, 103, 101, 102)] * 3
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)

        # 2% threshold → 3% rise is accurate
        result_low = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)
        assert result_low.accuracy_rate == 100.0

        # 5% threshold → 3% rise is NOT accurate
        result_high = compute_performance_metrics([alert], candles, "bottom", 6, 5.0)
        assert result_high.accuracy_rate == 0.0


class TestPureFunctionBehavior:
    """Requirement 4.10: metrics computation is a pure function."""

    def test_deterministic_output(self) -> None:
        """Same inputs always produce same outputs."""
        prices = [(100, 105, 95, 100)] * 15
        candles = _make_candles(prices)
        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)

        result1 = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)
        result2 = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)

        assert result1.total_alerts == result2.total_alerts
        assert result1.accuracy_rate == result2.accuracy_rate
        assert result1.false_positive_rate == result2.false_positive_rate
        assert result1.average_return == result2.average_return
        assert result1.median_return == result2.median_return
        assert result1.max_drawdown == result2.max_drawdown
        assert result1.average_duration_candles == result2.average_duration_candles
        assert result1.excluded_alerts == result2.excluded_alerts

    def test_no_mutation_of_inputs(self) -> None:
        """Function does not mutate input lists."""
        prices = [(100, 105, 95, 100)] * 15
        candles = _make_candles(prices)
        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        alerts = [alert]

        original_len_candles = len(candles)
        original_len_alerts = len(alerts)

        compute_performance_metrics(alerts, candles, "bottom", 6, 2.0)

        assert len(candles) == original_len_candles
        assert len(alerts) == original_len_alerts


class TestEdgeCases:
    """Edge cases and boundary conditions."""

    def test_single_candle_lookforward(self) -> None:
        """Lookforward of 1 candle."""
        prices = [(100, 100, 100, 100)]  # trigger
        prices += [(110, 115, 108, 110)]  # lookforward end
        prices += [(110, 115, 108, 110)] * 3  # padding
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "bottom", 1, 2.0)

        assert result.average_return == pytest.approx(10.0)
        assert result.excluded_alerts == 0

    def test_alert_timestamp_matches_candle(self) -> None:
        """Alert timestamp exactly matches a candle timestamp."""
        prices = [(100, 100, 100, 100)] * 10
        candles = _make_candles(prices)

        alert = _make_alert(timestamp=0, direction="bottom", entry_price=100.0)
        result = compute_performance_metrics([alert], candles, "bottom", 6, 2.0)

        # Should work without issues
        assert result.total_alerts == 1
        assert result.excluded_alerts == 0
