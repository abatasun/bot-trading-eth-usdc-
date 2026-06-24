"""Funding trend signal analyzer.

Computes the average funding rate over the most recent 30 days.
Sustained negative funding rates indicate prolonged bearish sentiment
that often precedes macro bottoms.
"""

from __future__ import annotations

from src.macro_bottom_detector.models import MacroSignalResult

_SIGNAL_TYPE = "funding_trend"
_SECONDS_PER_DAY = 86_400


def analyze_funding_trend(
    funding_rates: list,
    *,
    threshold: float = -0.0001,
    extreme: float = -0.001,
    min_days: int = 30,
) -> MacroSignalResult:
    """Compute the long-term funding trend signal strength.

    Parameters
    ----------
    funding_rates : list
        Funding rate entries with 'timestamp' (int) and 'rate' (float)
        attributes or dict keys. Expected: 90+ entries covering 30 days
        of 8-hourly data.
    threshold : float
        Average rate below which signal activates (default -0.0001).
    extreme : float
        Average rate at which signal reaches full strength (default -0.001).
    min_days : int
        Minimum days of data span required (default 30).

    Returns
    -------
    MacroSignalResult
        available=False if data spans fewer than min_days days.
        strength=0.0 if avg_rate >= threshold.
        strength=min(1.0, (threshold - avg_rate) / (threshold - extreme))
        if avg_rate < threshold.
    """
    if not funding_rates:
        return MacroSignalResult(
            signal_type=_SIGNAL_TYPE,
            strength=0.0,
            available=False,
            metadata={"reason": "no_data"},
        )

    # Extract timestamps and rates, supporting both dict and object access
    entries = _extract_entries(funding_rates)
    if not entries:
        return MacroSignalResult(
            signal_type=_SIGNAL_TYPE,
            strength=0.0,
            available=False,
            metadata={"reason": "no_valid_entries"},
        )

    # Sort by timestamp ascending
    entries.sort(key=lambda e: e[0])

    # Check if data spans at least min_days
    earliest_ts = entries[0][0]
    latest_ts = entries[-1][0]
    span_days = (latest_ts - earliest_ts) / _SECONDS_PER_DAY

    if span_days < min_days:
        return MacroSignalResult(
            signal_type=_SIGNAL_TYPE,
            strength=0.0,
            available=False,
            metadata={
                "reason": "insufficient_span",
                "span_days": span_days,
                "min_days": min_days,
            },
        )

    # Compute average funding rate over the most recent 30 days
    cutoff_ts = latest_ts - (30 * _SECONDS_PER_DAY)
    recent_rates = [rate for ts, rate in entries if ts >= cutoff_ts]

    if not recent_rates:
        return MacroSignalResult(
            signal_type=_SIGNAL_TYPE,
            strength=0.0,
            available=False,
            metadata={"reason": "no_recent_entries"},
        )

    avg_rate = sum(recent_rates) / len(recent_rates)

    # Compute signal strength
    if avg_rate >= threshold:
        strength = 0.0
    else:
        strength = min(1.0, (threshold - avg_rate) / (threshold - extreme))

    return MacroSignalResult(
        signal_type=_SIGNAL_TYPE,
        strength=strength,
        available=True,
        metadata={
            "avg_rate": avg_rate,
            "recent_entries": len(recent_rates),
            "span_days": span_days,
        },
    )


def _extract_entries(funding_rates: list) -> list[tuple[int, float]]:
    """Extract (timestamp, rate) tuples from funding rate data.

    Supports both dict-like access and attribute access (dataclass/object).
    """
    entries: list[tuple[int, float]] = []
    for item in funding_rates:
        try:
            if isinstance(item, dict):
                ts = item["timestamp"]
                rate = item["rate"]
            else:
                ts = item.timestamp
                rate = item.rate
            entries.append((int(ts), float(rate)))
        except (KeyError, AttributeError, TypeError, ValueError):
            continue
    return entries
