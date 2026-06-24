"""Unit tests for bottom detector scheduling helpers.

Tests the 4H UTC boundary alignment, should_evaluate logic, and
seconds_until_next_boundary computation.
"""

from __future__ import annotations

from src.bottom_detector.scheduler import (
    next_4h_boundary,
    seconds_until_next_boundary,
    should_evaluate,
)


class TestNext4hBoundary:
    """Tests for next_4h_boundary()."""

    def test_just_after_midnight(self):
        """1 second after midnight → next boundary is 04:00."""
        # 2024-01-15 00:00:01 UTC
        ts = 1705276801
        result = next_4h_boundary(ts)
        # Next boundary: 2024-01-15 04:00:00 UTC = 1705276800 + 14400
        assert result == 1705276800 + 14400

    def test_exactly_on_boundary(self):
        """Exactly on a boundary → next boundary is 4h later."""
        # 2024-01-15 00:00:00 UTC = 1705276800
        ts = 1705276800
        result = next_4h_boundary(ts)
        # Should return the NEXT boundary (04:00)
        assert result == ts + 14400

    def test_mid_interval(self):
        """2 hours into an interval → next boundary is 2h away."""
        # 2024-01-15 02:00:00 UTC = 1705276800 + 7200
        ts = 1705276800 + 7200
        result = next_4h_boundary(ts)
        # Next boundary: 04:00 = 1705276800 + 14400
        assert result == 1705276800 + 14400

    def test_one_second_before_boundary(self):
        """1 second before a boundary → that boundary is next."""
        # 2024-01-15 03:59:59 UTC = 1705276800 + 14400 - 1
        ts = 1705276800 + 14400 - 1
        result = next_4h_boundary(ts)
        # Next boundary: 04:00 = 1705276800 + 14400
        assert result == 1705276800 + 14400

    def test_boundary_at_20_00(self):
        """At 19:30 → next boundary is 20:00."""
        # 2024-01-15 19:30:00 UTC = 1705276800 + 19.5*3600
        ts = 1705276800 + 19 * 3600 + 1800
        result = next_4h_boundary(ts)
        # Next boundary: 20:00 = 1705276800 + 20*3600
        assert result == 1705276800 + 20 * 3600

    def test_boundary_wraps_to_next_day(self):
        """At 22:00 → next boundary is next day 00:00."""
        # 2024-01-15 22:00:00 UTC = 1705276800 + 22*3600
        ts = 1705276800 + 22 * 3600
        result = next_4h_boundary(ts)
        # Next boundary: 2024-01-16 00:00:00 = 1705276800 + 24*3600
        assert result == 1705276800 + 24 * 3600

    def test_result_is_always_multiple_of_14400(self):
        """The returned boundary is always a multiple of 14400."""
        test_timestamps = [0, 1, 14399, 14400, 14401, 1705276800, 1705290000]
        for ts in test_timestamps:
            result = next_4h_boundary(ts)
            assert result % 14400 == 0, f"Failed for ts={ts}, got {result}"

    def test_result_is_always_greater_than_input(self):
        """The returned boundary is always strictly after the input."""
        test_timestamps = [0, 1, 14399, 14400, 14401, 1705276800]
        for ts in test_timestamps:
            result = next_4h_boundary(ts)
            assert result > ts, f"Failed for ts={ts}, got {result}"


class TestShouldEvaluate:
    """Tests for should_evaluate()."""

    def test_no_previous_eval(self):
        """No previous evaluation → should evaluate."""
        assert should_evaluate(None, 1705276800) is True

    def test_eval_exactly_4h_ago(self):
        """Last eval exactly 4h ago → should evaluate."""
        now = 1705276800
        last = now - 14400
        assert should_evaluate(last, now) is True

    def test_eval_more_than_4h_ago(self):
        """Last eval more than 4h ago → should evaluate."""
        now = 1705276800
        last = now - 14401
        assert should_evaluate(last, now) is True

    def test_eval_less_than_4h_ago(self):
        """Last eval less than 4h ago → should NOT evaluate."""
        now = 1705276800
        last = now - 14399
        assert should_evaluate(last, now) is False

    def test_eval_just_happened(self):
        """Last eval just happened (same timestamp) → should NOT evaluate."""
        now = 1705276800
        assert should_evaluate(now, now) is False

    def test_eval_1_second_ago(self):
        """Last eval 1 second ago → should NOT evaluate."""
        now = 1705276800
        assert should_evaluate(now - 1, now) is False

    def test_eval_3h59m_ago(self):
        """Last eval 3h59m ago → should NOT evaluate (< 4h)."""
        now = 1705276800
        last = now - (3 * 3600 + 59 * 60)
        assert should_evaluate(last, now) is False


class TestSecondsUntilNextBoundary:
    """Tests for seconds_until_next_boundary()."""

    def test_just_after_boundary(self):
        """1 second after boundary → ~14399 seconds until next."""
        # Exactly on boundary + 1
        ts = 14400 + 1
        result = seconds_until_next_boundary(ts)
        assert result == 14399.0

    def test_exactly_on_boundary(self):
        """Exactly on boundary → 14400 seconds (full interval)."""
        ts = 14400
        result = seconds_until_next_boundary(ts)
        assert result == 14400.0

    def test_one_second_before_boundary(self):
        """1 second before boundary → 1 second until next."""
        ts = 14400 - 1
        result = seconds_until_next_boundary(ts)
        assert result == 1.0

    def test_mid_interval(self):
        """Halfway through interval → 7200 seconds."""
        ts = 14400 + 7200  # 2h into the 04:00-08:00 slot
        result = seconds_until_next_boundary(ts)
        assert result == 7200.0

    def test_returns_float(self):
        """Result is always a float."""
        result = seconds_until_next_boundary(1705276800)
        assert isinstance(result, float)

    def test_result_always_positive(self):
        """Result is always > 0."""
        test_timestamps = [0, 1, 14399, 14400, 14401, 1705276800]
        for ts in test_timestamps:
            result = seconds_until_next_boundary(ts)
            assert result > 0, f"Failed for ts={ts}, got {result}"

    def test_result_at_most_14400(self):
        """Result is always <= 14400."""
        test_timestamps = [0, 1, 14399, 14400, 14401, 1705276800]
        for ts in test_timestamps:
            result = seconds_until_next_boundary(ts)
            assert result <= 14400.0, f"Failed for ts={ts}, got {result}"

    def test_within_30_seconds_of_boundary(self):
        """15 seconds after boundary → 14385 seconds until next.
        
        This validates the 'begin evaluation within 30 seconds after
        boundary time' requirement — the scheduler should wake up
        close to the boundary.
        """
        boundary = 1705276800  # 00:00 UTC
        ts = boundary + 15  # 15 seconds after
        result = seconds_until_next_boundary(ts)
        assert result == 14385.0
