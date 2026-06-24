"""Performance metrics for detector backtesting.

Pure function module — no I/O, deterministic output.
Computes accuracy, false positive rate, returns, drawdown, and duration
from alert events and historical candle data.

Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9, 4.10
"""

from __future__ import annotations

import bisect
from statistics import median
from typing import List

from src.backtest.data_models import AlertEvent, CandleData, PerformanceMetrics


def compute_performance_metrics(
    alerts: list[AlertEvent],
    candles: list[CandleData],
    detector_type: str,
    lookforward_candles: int,
    accuracy_threshold_pct: float,
) -> PerformanceMetrics:
    """Compute all performance metrics from alerts and price data.

    Pure function: no I/O, deterministic.

    Parameters
    ----------
    alerts : list[AlertEvent]
        Alert events from the sliding window runner.
    candles : list[CandleData]
        Full candle dataset used in the backtest.
    detector_type : str
        "top" or "bottom" — determines direction of accuracy/return calculations.
    lookforward_candles : int
        Number of candles to look forward after alert trigger for metric calculation.
    accuracy_threshold_pct : float
        Minimum percentage move in predicted direction to count as accurate.

    Returns
    -------
    PerformanceMetrics
        Computed metrics. All rate/return fields are None when total_alerts is 0
        or all alerts are excluded.
    """
    if not alerts:
        return PerformanceMetrics(
            total_alerts=0,
            accuracy_rate=None,
            false_positive_rate=None,
            average_return=None,
            median_return=None,
            max_drawdown=None,
            average_duration_candles=None,
            excluded_alerts=0,
        )

    # Build timestamp -> index mapping for fast lookups
    ts_to_index = _build_timestamp_index(candles)

    # Separate alerts into included and excluded based on lookforward availability
    included_alerts: list[AlertEvent] = []
    excluded_count = 0

    for alert in alerts:
        alert_idx = ts_to_index.get(alert.timestamp)
        if alert_idx is None:
            # Alert timestamp not found in candles — try nearest
            alert_idx = _find_nearest_index(candles, alert.timestamp)

        if alert_idx is None:
            excluded_count += 1
            continue

        remaining_candles = len(candles) - 1 - alert_idx
        if remaining_candles < lookforward_candles:
            excluded_count += 1
        else:
            included_alerts.append(alert)

    total_alerts = len(alerts)

    if not included_alerts:
        return PerformanceMetrics(
            total_alerts=total_alerts,
            accuracy_rate=None,
            false_positive_rate=None,
            average_return=None,
            median_return=None,
            max_drawdown=None,
            average_duration_candles=None,
            excluded_alerts=excluded_count,
        )

    # Compute metrics for included alerts
    accurate_count = 0
    false_positive_count = 0
    returns: list[float] = []
    max_drawdowns: list[float] = []
    durations: list[float] = []

    for alert in included_alerts:
        alert_idx = ts_to_index.get(alert.timestamp)
        if alert_idx is None:
            alert_idx = _find_nearest_index(candles, alert.timestamp)
        assert alert_idx is not None  # guaranteed by inclusion filter above

        trigger_price = alert.entry_price
        end_idx = alert_idx + lookforward_candles
        end_price = candles[end_idx].close

        # Compute return based on detector type
        if detector_type == "bottom":
            return_pct = ((end_price - trigger_price) / trigger_price) * 100
        else:  # "top"
            return_pct = ((trigger_price - end_price) / trigger_price) * 100

        returns.append(return_pct)

        # Accuracy: price moved in predicted direction by at least threshold
        if detector_type == "bottom":
            # For bottom detector: price should rise
            max_favorable = _max_price_rise_pct(candles, alert_idx, lookforward_candles, trigger_price)
            max_adverse = _max_price_drop_pct(candles, alert_idx, lookforward_candles, trigger_price)
        else:  # "top"
            # For top detector: price should fall
            max_favorable = _max_price_drop_pct(candles, alert_idx, lookforward_candles, trigger_price)
            max_adverse = _max_price_rise_pct(candles, alert_idx, lookforward_candles, trigger_price)

        if max_favorable >= accuracy_threshold_pct:
            accurate_count += 1

        # False positive: price moved against prediction by more than threshold
        if max_adverse > accuracy_threshold_pct:
            false_positive_count += 1

        # Max drawdown for this alert (maximum adverse movement)
        max_drawdowns.append(max_adverse)

        # Duration: candles from entry to exit (if exit exists)
        if alert.exit_timestamp is not None:
            exit_idx = ts_to_index.get(alert.exit_timestamp)
            if exit_idx is None:
                exit_idx = _find_nearest_index(candles, alert.exit_timestamp)
            if exit_idx is not None:
                durations.append(float(exit_idx - alert_idx))
            else:
                durations.append(float(lookforward_candles))
        else:
            durations.append(float(lookforward_candles))

    n = len(included_alerts)
    accuracy_rate = (accurate_count / n) * 100
    false_positive_rate = (false_positive_count / n) * 100
    average_return = sum(returns) / n
    median_return_val = float(median(returns))
    max_drawdown = max(max_drawdowns) if max_drawdowns else 0.0
    average_duration = sum(durations) / n if durations else None

    return PerformanceMetrics(
        total_alerts=total_alerts,
        accuracy_rate=accuracy_rate,
        false_positive_rate=false_positive_rate,
        average_return=average_return,
        median_return=median_return_val,
        max_drawdown=max_drawdown,
        average_duration_candles=average_duration,
        excluded_alerts=excluded_count,
    )


def _build_timestamp_index(candles: list[CandleData]) -> dict[int, int]:
    """Build a mapping from timestamp to candle index for O(1) lookups."""
    return {c.timestamp: i for i, c in enumerate(candles)}


def _find_nearest_index(candles: list[CandleData], timestamp: int) -> int | None:
    """Find the index of the candle with the closest timestamp <= given timestamp."""
    if not candles:
        return None

    timestamps = [c.timestamp for c in candles]
    idx = bisect.bisect_right(timestamps, timestamp) - 1

    if idx < 0:
        return None
    return idx


def _max_price_rise_pct(
    candles: list[CandleData],
    start_idx: int,
    lookforward: int,
    trigger_price: float,
) -> float:
    """Compute maximum price rise (%) from trigger_price in the lookforward window.

    Looks at the high of each candle in the window.
    """
    if trigger_price <= 0:
        return 0.0

    max_rise = 0.0
    end_idx = min(start_idx + lookforward, len(candles) - 1)

    for i in range(start_idx + 1, end_idx + 1):
        rise_pct = ((candles[i].high - trigger_price) / trigger_price) * 100
        if rise_pct > max_rise:
            max_rise = rise_pct

    return max_rise


def _max_price_drop_pct(
    candles: list[CandleData],
    start_idx: int,
    lookforward: int,
    trigger_price: float,
) -> float:
    """Compute maximum price drop (%) from trigger_price in the lookforward window.

    Looks at the low of each candle in the window.
    """
    if trigger_price <= 0:
        return 0.0

    max_drop = 0.0
    end_idx = min(start_idx + lookforward, len(candles) - 1)

    for i in range(start_idx + 1, end_idx + 1):
        drop_pct = ((trigger_price - candles[i].low) / trigger_price) * 100
        if drop_pct > max_drop:
            max_drop = drop_pct

    return max_drop
