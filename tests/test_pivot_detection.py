"""Unit tests for RSIDivergenceDetector.find_pivot_highs() and find_pivot_lows().

Tests cover:
- Basic pivot detection with clear peaks/valleys
- Inclusive comparison (>= for highs, <= for lows)
- Edge discarding (candidates without full context on both sides)
- Configurable pivot_bars parameter
- Empty/short arrays
- Flat arrays (all same value)
"""

from __future__ import annotations

import numpy as np
import pytest

from src.rsi_divergence.detector import RSIDivergenceDetector


class TestFindPivotHighs:
    """Tests for find_pivot_highs()."""

    def test_single_clear_peak(self):
        """A single obvious peak in the middle should be detected."""
        # Index:  0  1  2  3  4  5  6  7  8  9  10
        values = np.array([1, 2, 3, 4, 5, 10, 5, 4, 3, 2, 1], dtype=float)
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_highs(values)
        assert result == [5]

    def test_multiple_peaks(self):
        """Multiple separated peaks should all be detected."""
        # Two peaks at index 5 and 15
        values = np.array(
            [1, 2, 3, 4, 5, 10, 5, 4, 3, 2, 1, 2, 3, 4, 5, 9, 5, 4, 3, 2, 1],
            dtype=float,
        )
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_highs(values)
        assert result == [5, 15]

    def test_inclusive_comparison_equal_neighbours(self):
        """A value equal to its neighbours should still be a pivot high (>= comparison)."""
        # Index:  0  1  2  3  4  5  6  7  8  9  10
        values = np.array([1, 2, 3, 5, 5, 5, 5, 5, 3, 2, 1], dtype=float)
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_highs(values)
        # Index 5 has left=[1,2,3,5,5] and right=[5,5,3,2,1]
        # values[5]=5 >= all left and >= all right → pivot high
        assert 5 in result

    def test_edges_discarded(self):
        """Candidates at edges without full context should not be detected."""
        # Peak at index 2 with pivot_bars=5 → needs indices -3 to 7
        # Index 2 doesn't have 5 bars on the left
        values = np.array([1, 2, 10, 2, 1, 0, 0, 0, 0, 0, 0], dtype=float)
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_highs(values)
        # Index 2 is excluded (only 2 bars on left, needs 5)
        assert 2 not in result

    def test_configurable_pivot_bars(self):
        """pivot_bars=2 should use 2-bar left/right comparison."""
        # Index:  0  1  2  3  4
        values = np.array([1, 3, 5, 3, 1], dtype=float)
        detector = RSIDivergenceDetector(pivot_bars=2)
        result = detector.find_pivot_highs(values)
        assert result == [2]

    def test_empty_array(self):
        """Empty array should return empty list."""
        values = np.array([], dtype=float)
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_highs(values)
        assert result == []

    def test_array_too_short(self):
        """Array shorter than 2*pivot_bars+1 should return empty list."""
        values = np.array([1, 2, 3, 4, 5], dtype=float)
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_highs(values)
        assert result == []

    def test_flat_array_all_pivots(self):
        """All-same values: every candidate is a pivot high (>= comparison)."""
        values = np.full(20, 5.0)
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_highs(values)
        # Candidates from index 5 to 14 (inclusive)
        expected = list(range(5, 15))
        assert result == expected

    def test_returns_indices_not_values(self):
        """Result should be indices into the array, not the values themselves."""
        values = np.array([0, 1, 2, 3, 4, 100, 4, 3, 2, 1, 0], dtype=float)
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_highs(values)
        assert result == [5]
        assert values[result[0]] == 100.0


class TestFindPivotLows:
    """Tests for find_pivot_lows()."""

    def test_single_clear_valley(self):
        """A single obvious valley in the middle should be detected."""
        # Index:  0  1  2  3  4  5  6  7  8  9  10
        values = np.array([10, 9, 8, 7, 6, 1, 6, 7, 8, 9, 10], dtype=float)
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_lows(values)
        assert result == [5]

    def test_multiple_valleys(self):
        """Multiple separated valleys should all be detected."""
        values = np.array(
            [10, 9, 8, 7, 6, 1, 6, 7, 8, 9, 10, 9, 8, 7, 6, 2, 6, 7, 8, 9, 10],
            dtype=float,
        )
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_lows(values)
        assert result == [5, 15]

    def test_inclusive_comparison_equal_neighbours(self):
        """A value equal to its neighbours should still be a pivot low (<= comparison)."""
        # Index:  0  1  2  3  4  5  6  7  8  9  10
        values = np.array([10, 9, 8, 5, 5, 5, 5, 5, 8, 9, 10], dtype=float)
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_lows(values)
        # Index 5 has left=[10,9,8,5,5] and right=[5,5,8,9,10]
        # values[5]=5 <= all left and <= all right → pivot low
        assert 5 in result

    def test_edges_discarded(self):
        """Candidates at edges without full context should not be detected."""
        values = np.array([10, 9, 1, 9, 10, 10, 10, 10, 10, 10, 10], dtype=float)
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_lows(values)
        # Index 2 is excluded (only 2 bars on left, needs 5)
        assert 2 not in result

    def test_configurable_pivot_bars(self):
        """pivot_bars=2 should use 2-bar left/right comparison."""
        values = np.array([5, 3, 1, 3, 5], dtype=float)
        detector = RSIDivergenceDetector(pivot_bars=2)
        result = detector.find_pivot_lows(values)
        assert result == [2]

    def test_empty_array(self):
        """Empty array should return empty list."""
        values = np.array([], dtype=float)
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_lows(values)
        assert result == []

    def test_array_too_short(self):
        """Array shorter than 2*pivot_bars+1 should return empty list."""
        values = np.array([5, 4, 3, 4, 5], dtype=float)
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_lows(values)
        assert result == []

    def test_flat_array_all_pivots(self):
        """All-same values: every candidate is a pivot low (<= comparison)."""
        values = np.full(20, 5.0)
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_lows(values)
        # Candidates from index 5 to 14 (inclusive)
        expected = list(range(5, 15))
        assert result == expected

    def test_returns_indices_not_values(self):
        """Result should be indices into the array, not the values themselves."""
        values = np.array([10, 9, 8, 7, 6, 0, 6, 7, 8, 9, 10], dtype=float)
        detector = RSIDivergenceDetector(pivot_bars=5)
        result = detector.find_pivot_lows(values)
        assert result == [5]
        assert values[result[0]] == 0.0
