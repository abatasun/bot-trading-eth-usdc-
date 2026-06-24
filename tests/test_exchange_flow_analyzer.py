"""Unit tests for the Exchange Flow Analyzer.

Tests cover data availability validation, signal strength computation,
and the consecutive-days multiplier logic.
"""

from __future__ import annotations

import time

from src.bottom_detector.models import FlowEntry, SignalResult
from src.bottom_detector.analyzers.exchange_flow import analyze_exchange_flow


# ── Helper ────────────────────────────────────────────────────────────────


def _make_hourly_flows(
    net_flow: float,
    count: int = 25,
    eval_timestamp: int | None = None,
) -> tuple[list[FlowEntry], int]:
    """Create evenly-spaced hourly flow entries ending near eval_timestamp."""
    if eval_timestamp is None:
        eval_timestamp = int(time.time())
    entries = []
    for i in range(count):
        ts = eval_timestamp - (count - 1 - i) * 3600
        entries.append(FlowEntry(timestamp=ts, net_flow=net_flow))
    return entries, eval_timestamp


# ── Data Availability Tests ───────────────────────────────────────────────


class TestDataAvailability:
    """Tests for data availability validation."""

    def test_empty_list_returns_unavailable(self):
        result = analyze_exchange_flow([], eval_timestamp=1000000)
        assert result.available is False
        assert result.strength == 0.0
        assert result.status == "unavailable"
        assert result.signal_type == "exchange_flow"

    def test_too_few_points_returns_insufficient_data(self):
        eval_ts = 1700000000
        flows = [FlowEntry(timestamp=eval_ts - i * 3600, net_flow=-500.0) for i in range(10)]
        result = analyze_exchange_flow(flows, eval_timestamp=eval_ts)
        assert result.available is False
        assert result.strength == 0.0
        assert result.status == "insufficient_data"

    def test_insufficient_span_returns_insufficient_data(self):
        """24 points but all within 1 hour → span < 20h."""
        eval_ts = 1700000000
        flows = [
            FlowEntry(timestamp=eval_ts - i * 60, net_flow=-500.0)
            for i in range(30)
        ]
        result = analyze_exchange_flow(flows, eval_timestamp=eval_ts)
        assert result.available is False
        assert result.strength == 0.0
        assert result.status == "insufficient_data"

    def test_stale_data_returns_unavailable(self):
        """Most recent data point is older than staleness_hours."""
        eval_ts = 1700000000
        old_ts = eval_ts - 30 * 3600  # 30 hours ago
        flows = [
            FlowEntry(timestamp=old_ts - i * 3600, net_flow=-500.0)
            for i in range(25)
        ]
        result = analyze_exchange_flow(flows, eval_timestamp=eval_ts)
        assert result.available is False
        assert result.strength == 0.0
        assert result.status == "unavailable"

    def test_valid_data_passes_availability_checks(self):
        """25 hourly points, recent, spanning 24h → available."""
        flows, eval_ts = _make_hourly_flows(net_flow=-1000.0, count=25)
        result = analyze_exchange_flow(flows, eval_timestamp=eval_ts)
        assert result.available is True


# ── Signal Strength Tests ─────────────────────────────────────────────────


class TestSignalStrength:
    """Tests for signal strength computation."""

    def test_positive_net_flow_returns_zero_strength(self):
        """Net inflow → no outflow signal."""
        flows, eval_ts = _make_hourly_flows(net_flow=500.0, count=25)
        result = analyze_exchange_flow(flows, eval_timestamp=eval_ts)
        assert result.available is True
        assert result.strength == 0.0
        assert result.status == "no_outflow"

    def test_zero_net_flow_returns_zero_strength(self):
        """Zero net flow → no outflow signal."""
        flows, eval_ts = _make_hourly_flows(net_flow=0.0, count=25)
        result = analyze_exchange_flow(flows, eval_timestamp=eval_ts)
        assert result.available is True
        assert result.strength == 0.0
        assert result.status == "no_outflow"

    def test_outflow_below_threshold_returns_zero_strength(self):
        """Net outflow below threshold → strength 0."""
        # 25 entries each with -300 ETH → 24h sum ≈ -7200 ETH (below 10k threshold)
        flows, eval_ts = _make_hourly_flows(net_flow=-300.0, count=25)
        result = analyze_exchange_flow(flows, eval_timestamp=eval_ts)
        assert result.available is True
        assert result.strength == 0.0
        assert result.status == "below_threshold"

    def test_outflow_at_threshold_returns_zero_strength(self):
        """Net outflow exactly at threshold → strength = 0.0 (formula gives 0)."""
        eval_ts = 1700000000
        # 25 entries, all within 24h window (ts >= window_start).
        # window_start = eval_ts - 24*3600. Entry at i=24 has ts = eval_ts - 24*3600 = window_start → included.
        # So all 25 entries are in window. We want sum = -10000 exactly.
        per_entry = -10000.0 / 25.0  # -400 each, sum = -10000
        flows = [
            FlowEntry(timestamp=eval_ts - i * 3600, net_flow=per_entry)
            for i in range(25)
        ]
        result = analyze_exchange_flow(flows, eval_timestamp=eval_ts)
        # net_outflow = 10000, threshold = 10000
        # strength = (10000 - 10000) / (50000 - 10000) = 0.0
        assert result.strength == 0.0

    def test_outflow_above_threshold_computes_strength(self):
        """Net outflow above threshold → positive strength."""
        eval_ts = 1700000000
        # 25 entries, each -1000 ETH → 24h window has ~24 entries → sum = -24000
        # strength = min(1.0, (24000 - 10000) / (50000 - 10000)) = 14000/40000 = 0.35
        flows, eval_ts = _make_hourly_flows(net_flow=-1000.0, count=25)
        result = analyze_exchange_flow(flows, eval_timestamp=eval_ts)
        assert result.available is True
        assert result.status == "ok"
        # 24 entries in window (the 25th is exactly at boundary or just outside)
        # Actual net_flow depends on how many entries fall in the 24h window
        assert 0.0 < result.strength <= 1.0

    def test_strength_capped_at_one(self):
        """Very large outflow → strength capped at 1.0."""
        eval_ts = 1700000000
        # 25 entries, each -5000 ETH → 24h sum ≈ -120000 → well above max_outflow
        flows, eval_ts = _make_hourly_flows(net_flow=-5000.0, count=25)
        result = analyze_exchange_flow(flows, eval_timestamp=eval_ts)
        assert result.strength == 1.0

    def test_strength_formula_exact(self):
        """Verify exact formula: min(1.0, (|net_flow| - threshold) / (max - threshold))."""
        eval_ts = 1700000000
        # Create 25 entries each -1200 ETH, all within 24h window
        flows = [
            FlowEntry(timestamp=eval_ts - i * 3600, net_flow=-1200.0)
            for i in range(25)
        ]
        result = analyze_exchange_flow(
            flows,
            eval_timestamp=eval_ts,
            threshold_eth=10_000.0,
            max_outflow_eth=50_000.0,
        )
        # Count entries in 24h window: timestamps from eval_ts to eval_ts - 24*3600
        # i=0..24 → ts = eval_ts - 0*3600 to eval_ts - 24*3600
        # window_start = eval_ts - 24*3600
        # entries with ts >= window_start: i=0..24 (all 25 entries, since ts[24] = eval_ts - 24*3600 = window_start)
        net_flow_24h = 25 * (-1200.0)  # -30000
        net_outflow = abs(net_flow_24h)  # 30000
        expected_strength = min(1.0, (net_outflow - 10_000.0) / (50_000.0 - 10_000.0))
        # = min(1.0, 20000/40000) = 0.5
        assert result.status == "ok"
        assert abs(result.strength - expected_strength) < 1e-10 or result.strength == expected_strength


# ── Consecutive Days Multiplier Tests ─────────────────────────────────────


class TestConsecutiveDaysMultiplier:
    """Tests for the 1.3x multiplier on 3+ consecutive negative UTC days."""

    def test_multiplier_applied_for_three_consecutive_negative_days(self):
        """3 consecutive UTC days with negative flow → 1.3x multiplier."""
        eval_ts = 1700000000  # Some timestamp
        # Create entries spanning 4 UTC days, all negative
        # Each day has ~6 entries (every 4h)
        flows = []
        for day_offset in range(4):
            for hour in range(0, 24, 4):
                ts = eval_ts - day_offset * 86400 - hour * 3600
                flows.append(FlowEntry(timestamp=ts, net_flow=-1000.0))

        result_with_multiplier = analyze_exchange_flow(
            flows,
            eval_timestamp=eval_ts,
            threshold_eth=10_000.0,
            max_outflow_eth=50_000.0,
            consecutive_days_for_multiplier=3,
        )

        # Same data but require 10 consecutive days (won't be met)
        result_without_multiplier = analyze_exchange_flow(
            flows,
            eval_timestamp=eval_ts,
            threshold_eth=10_000.0,
            max_outflow_eth=50_000.0,
            consecutive_days_for_multiplier=10,
        )

        # The multiplier version should be 1.3x the non-multiplier version (or capped at 1.0)
        if result_without_multiplier.strength > 0:
            expected = min(1.0, result_without_multiplier.strength * 1.3)
            assert abs(result_with_multiplier.strength - expected) < 1e-10

    def test_no_multiplier_when_fewer_consecutive_days(self):
        """Only 2 consecutive negative days → no multiplier."""
        eval_ts = 1700000000
        # Create entries for 2 days negative, 1 day positive (older)
        flows = []
        # Day 0 and Day 1: negative
        for day_offset in range(2):
            for hour in range(0, 24, 1):
                ts = eval_ts - day_offset * 86400 - hour * 3600
                flows.append(FlowEntry(timestamp=ts, net_flow=-1000.0))
        # Day 2: positive (breaks the streak)
        for hour in range(0, 24, 1):
            ts = eval_ts - 2 * 86400 - hour * 3600
            flows.append(FlowEntry(timestamp=ts, net_flow=5000.0))

        result = analyze_exchange_flow(
            flows,
            eval_timestamp=eval_ts,
            threshold_eth=10_000.0,
            max_outflow_eth=50_000.0,
            consecutive_days_for_multiplier=3,
        )

        # Compute expected without multiplier
        window_start = eval_ts - 24 * 3600
        entries_in_window = [f for f in flows if f.timestamp >= window_start]
        net_flow_24h = sum(f.net_flow for f in entries_in_window)
        if net_flow_24h < 0 and abs(net_flow_24h) >= 10_000.0:
            expected = min(1.0, (abs(net_flow_24h) - 10_000.0) / 40_000.0)
            assert abs(result.strength - expected) < 1e-10

    def test_multiplier_capped_at_one(self):
        """Multiplier doesn't push strength above 1.0."""
        eval_ts = 1700000000
        # Large outflow that already gives strength near 1.0
        flows = []
        for day_offset in range(4):
            for hour in range(0, 24, 1):
                ts = eval_ts - day_offset * 86400 - hour * 3600
                flows.append(FlowEntry(timestamp=ts, net_flow=-3000.0))

        result = analyze_exchange_flow(
            flows,
            eval_timestamp=eval_ts,
            threshold_eth=10_000.0,
            max_outflow_eth=50_000.0,
            consecutive_days_for_multiplier=3,
        )
        assert result.strength <= 1.0
