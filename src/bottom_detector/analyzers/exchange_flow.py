"""Exchange Flow Analyzer — pure function, no I/O.

Detects significant net outflows of ETH from exchanges as an accumulation
signal. Large sustained outflows indicate long-term holders moving coins
to cold storage, which is a bullish bottom indicator.
"""

from __future__ import annotations

from datetime import datetime, timezone

from src.bottom_detector.models import FlowEntry, SignalResult


def analyze_exchange_flow(
    flows: list[FlowEntry],
    *,
    eval_timestamp: int,
    threshold_eth: float = 10_000.0,
    max_outflow_eth: float = 50_000.0,
    staleness_hours: float = 25.0,
    min_data_points: int = 24,
    min_span_hours: float = 20.0,
    consecutive_days_for_multiplier: int = 3,
) -> SignalResult:
    """Analyze exchange net flow data for outflow accumulation signals.

    Pure function. No I/O. Accepts pre-fetched flow data and returns a
    SignalResult indicating the strength of the exchange outflow signal.

    Parameters
    ----------
    flows : list[FlowEntry]
        List of exchange net-flow data points. Positive = inflow, negative = outflow.
    eval_timestamp : int
        Unix timestamp of the evaluation moment.
    threshold_eth : float
        Minimum absolute net outflow (ETH) to trigger a signal. Default 10,000.
    max_outflow_eth : float
        Saturation point for signal strength calculation. Default 50,000.
    staleness_hours : float
        Maximum age (hours) of the most recent data point before marking unavailable.
    min_data_points : int
        Minimum number of data points required. Default 24.
    min_span_hours : float
        Minimum time span (hours) the data must cover. Default 20.
    consecutive_days_for_multiplier : int
        Number of consecutive UTC days with negative net flow to trigger the 1.3x multiplier.

    Returns
    -------
    SignalResult
        Signal result with strength in [0.0, 1.0] and appropriate status.
    """
    signal_type = "exchange_flow"

    # --- Data availability checks ---

    # Empty list
    if not flows:
        return SignalResult(
            signal_type=signal_type,
            strength=0.0,
            available=False,
            status="unavailable",
            timestamp=eval_timestamp,
            metadata={"reason": "no_data"},
        )

    # Check minimum data points
    if len(flows) < min_data_points:
        return SignalResult(
            signal_type=signal_type,
            strength=0.0,
            available=False,
            status="insufficient_data",
            timestamp=eval_timestamp,
            metadata={"reason": "too_few_points", "count": len(flows)},
        )

    # Check time span
    timestamps = [f.timestamp for f in flows]
    min_ts = min(timestamps)
    max_ts = max(timestamps)
    span_hours = (max_ts - min_ts) / 3600.0

    if span_hours < min_span_hours:
        return SignalResult(
            signal_type=signal_type,
            strength=0.0,
            available=False,
            status="insufficient_data",
            timestamp=eval_timestamp,
            metadata={"reason": "insufficient_span", "span_hours": span_hours},
        )

    # Check staleness (most recent data point)
    most_recent_ts = max_ts
    staleness_seconds = eval_timestamp - most_recent_ts
    if staleness_seconds > staleness_hours * 3600:
        return SignalResult(
            signal_type=signal_type,
            strength=0.0,
            available=False,
            status="unavailable",
            timestamp=eval_timestamp,
            metadata={"reason": "stale_data", "staleness_hours": staleness_seconds / 3600},
        )

    # --- Compute 24h net flow ---
    window_start = eval_timestamp - 24 * 3600
    entries_in_window = [f for f in flows if f.timestamp >= window_start]
    net_flow_24h = sum(f.net_flow for f in entries_in_window)

    # --- Signal strength calculation ---

    # If net flow >= 0 (inflow or neutral) → no outflow signal
    if net_flow_24h >= 0:
        return SignalResult(
            signal_type=signal_type,
            strength=0.0,
            available=True,
            status="no_outflow",
            timestamp=eval_timestamp,
            metadata={"net_flow_24h": net_flow_24h},
        )

    # Absolute value of net outflow
    net_outflow = abs(net_flow_24h)

    # If outflow below threshold → no signal
    if net_outflow < threshold_eth:
        return SignalResult(
            signal_type=signal_type,
            strength=0.0,
            available=True,
            status="below_threshold",
            timestamp=eval_timestamp,
            metadata={"net_flow_24h": net_flow_24h, "net_outflow": net_outflow},
        )

    # Compute base strength
    if max_outflow_eth <= threshold_eth:
        # Invalid config edge case — avoid division by zero
        strength = 1.0
    else:
        strength = min(1.0, (net_outflow - threshold_eth) / (max_outflow_eth - threshold_eth))

    # --- Check consecutive UTC days multiplier ---
    multiplier_applied = _has_consecutive_negative_days(
        flows, eval_timestamp, consecutive_days_for_multiplier
    )
    base_strength = strength
    if multiplier_applied:
        strength = min(1.0, strength * 1.3)

    return SignalResult(
        signal_type=signal_type,
        strength=strength,
        available=True,
        status="ok",
        timestamp=eval_timestamp,
        metadata={
            "net_flow_24h": net_flow_24h,
            "net_outflow": net_outflow,
            "base_strength": base_strength,
            "consecutive_days_multiplier_applied": multiplier_applied,
        },
    )


def _has_consecutive_negative_days(
    flows: list[FlowEntry],
    eval_timestamp: int,
    required_days: int,
) -> bool:
    """Check if net flow has been negative for N+ consecutive most recent UTC days.

    Groups flow entries by UTC calendar day, computes daily net flow for each day,
    and checks if the most recent `required_days` consecutive days all have negative
    net flow.
    """
    if not flows or required_days <= 0:
        return False

    # Group entries by UTC calendar day
    daily_flows: dict[str, float] = {}
    for entry in flows:
        dt = datetime.fromtimestamp(entry.timestamp, tz=timezone.utc)
        day_key = dt.strftime("%Y-%m-%d")
        daily_flows[day_key] = daily_flows.get(day_key, 0.0) + entry.net_flow

    if not daily_flows:
        return False

    # Sort days in reverse chronological order
    sorted_days = sorted(daily_flows.keys(), reverse=True)

    # Count consecutive negative days from the most recent
    consecutive_count = 0
    for day in sorted_days:
        if daily_flows[day] < 0:
            consecutive_count += 1
        else:
            break

    return consecutive_count >= required_days
