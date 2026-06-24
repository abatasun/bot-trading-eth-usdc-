"""Funding Rate Positive Extreme Detection Analyzer.

Pure function — no I/O. Detects extremely positive perpetual futures funding
rates as a top signal (overleveraged longs / euphoria conditions where longs
are paying shorts at extreme levels).

Mirror of bottom_detector's funding analyzer but for positive extremes.
"""

from __future__ import annotations

from src.bottom_detector.models import FundingRateEntry, SignalResult


def analyze_funding_rate_positive(
    rates: list[FundingRateEntry],
    *,
    eval_timestamp: int,
    threshold: float = 0.0001,  # +0.01% (trigger level)
    extreme_rate: float = 0.001,  # +0.1% (saturation level)
    staleness_hours: float = 9.0,
    consecutive_count: int = 3,
    consecutive_max_gap_hours: float = 9.0,
) -> SignalResult:
    """Analyze funding rate data for extreme positive values.

    Args:
        rates: List of FundingRateEntry with timestamp and rate fields.
        eval_timestamp: Unix timestamp of the evaluation moment.
        threshold: Funding rate trigger level (default +0.01%).
            Rates above this are considered extreme.
        extreme_rate: Saturation level for maximum signal strength (default +0.1%).
        staleness_hours: Maximum age of most recent entry before marking
            data as unavailable.
        consecutive_count: Number of consecutive positive entries required
            for the multiplier bonus.
        consecutive_max_gap_hours: Maximum time gap between consecutive entries
            for them to count as consecutive.

    Returns:
        SignalResult with signal_type="funding_rate".
    """
    # Handle empty list → unavailable
    if not rates:
        return SignalResult(
            signal_type="funding_rate",
            strength=0.0,
            available=False,
            status="unavailable",
            timestamp=eval_timestamp,
            metadata={"reason": "empty_data"},
        )

    # Find most recent entry by timestamp
    most_recent = max(rates, key=lambda e: e.timestamp)

    # Check staleness
    age_seconds = eval_timestamp - most_recent.timestamp
    staleness_seconds = staleness_hours * 3600
    if age_seconds > staleness_seconds:
        return SignalResult(
            signal_type="funding_rate",
            strength=0.0,
            available=False,
            status="unavailable",
            timestamp=eval_timestamp,
            metadata={
                "reason": "stale_data",
                "age_hours": age_seconds / 3600,
                "staleness_limit_hours": staleness_hours,
            },
        )

    # If rate <= threshold → no extreme detected, strength=0.0
    if most_recent.rate <= threshold:
        return SignalResult(
            signal_type="funding_rate",
            strength=0.0,
            available=True,
            status="no_extreme",
            timestamp=eval_timestamp,
            metadata={"rate": most_recent.rate, "threshold": threshold},
        )

    # Compute base signal strength
    # strength = min(1.0, (rate - threshold) / (extreme_rate - threshold))
    denominator = extreme_rate - threshold
    if denominator == 0:
        # Edge case: threshold equals extreme_rate, avoid division by zero
        strength = 1.0
    else:
        strength = min(1.0, (most_recent.rate - threshold) / denominator)

    # Check for consecutive positive rates multiplier
    has_consecutive = _has_consecutive_positive_rates(
        rates,
        most_recent=most_recent,
        count=consecutive_count,
        max_gap_hours=consecutive_max_gap_hours,
    )

    if has_consecutive:
        strength = min(1.0, strength * 1.5)

    return SignalResult(
        signal_type="funding_rate",
        strength=strength,
        available=True,
        status="ok",
        timestamp=eval_timestamp,
        metadata={
            "rate": most_recent.rate,
            "threshold": threshold,
            "extreme_rate": extreme_rate,
            "consecutive_positive": has_consecutive,
        },
    )


def _has_consecutive_positive_rates(
    rates: list[FundingRateEntry],
    *,
    most_recent: FundingRateEntry,
    count: int,
    max_gap_hours: float,
) -> bool:
    """Check if there are `count`+ consecutive positive rates ending at most_recent.

    Entries must be spaced <= max_gap_hours apart and each must have a positive
    rate value (rate > 0). The chain starts from the most recent entry and goes
    backwards in time.

    Args:
        rates: All funding rate entries.
        most_recent: The most recent entry by timestamp.
        count: Minimum number of consecutive positive entries required.
        max_gap_hours: Maximum gap between consecutive entries in hours.

    Returns:
        True if the consecutive positive condition is met.
    """
    if count <= 0:
        return True

    # Sort entries by timestamp descending (most recent first)
    sorted_rates = sorted(rates, key=lambda e: e.timestamp, reverse=True)

    max_gap_seconds = max_gap_hours * 3600
    consecutive = 0

    for i, entry in enumerate(sorted_rates):
        # Each entry in the chain must have a positive rate
        if entry.rate <= 0:
            break

        # Check gap to previous entry (the one before in time, i.e., next in list)
        if i > 0:
            gap = sorted_rates[i - 1].timestamp - entry.timestamp
            if gap > max_gap_seconds:
                break

        consecutive += 1

        if consecutive >= count:
            return True

    return False
