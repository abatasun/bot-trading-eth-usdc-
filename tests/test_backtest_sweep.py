"""Unit tests for sweep.py — parameter sweep module.

Tests the parameter sweep functionality including combination generation,
validation, ranking, and execution.

Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 5.10, 5.11
"""

from __future__ import annotations

import pytest

from src.backtest.data_models import (
    CandleData,
    FundingData,
    PerformanceMetrics,
    SweepConfig,
    SweepResult,
)
from src.backtest.sweep import (
    _filter_valid_combinations,
    _frange,
    _generate_combinations,
    _is_valid_combination,
    _rank_results,
    _resolve_workers,
    run_parameter_sweep,
)


# --- Helpers ---


def _make_candles(
    n: int = 200, start_price: float = 100.0, start_ts: int = 0
) -> list[CandleData]:
    """Create a list of n candles with slight price variation.

    Timestamps are spaced 4h apart (14_400_000 ms).
    """
    interval_ms = 14_400_000
    candles = []
    price = start_price
    for i in range(n):
        # Simple oscillating price pattern
        delta = 0.5 * (1 if i % 4 < 2 else -1)
        o = price
        h = price + abs(delta) + 0.1
        l = price - abs(delta) - 0.1
        c = price + delta
        candles.append(
            CandleData(
                timestamp=start_ts + i * interval_ms,
                open=o,
                high=h,
                low=l,
                close=c,
                volume=100.0,
            )
        )
        price = c
    return candles


# --- Test _frange ---


class TestFrange:
    def test_basic_range(self):
        result = _frange(0.0, 1.0, 0.5)
        assert result == [0.0, 0.5, 1.0]

    def test_single_value(self):
        result = _frange(0.5, 0.5, 0.1)
        assert result == [0.5]

    def test_step_larger_than_range(self):
        result = _frange(0.0, 0.3, 0.5)
        assert result == [0.0]

    def test_decimal_precision(self):
        result = _frange(0.0, 0.3, 0.1)
        assert len(result) == 4
        assert result == [0.0, 0.1, 0.2, 0.3]

    def test_invalid_step_zero(self):
        with pytest.raises(ValueError):
            _frange(0.0, 1.0, 0.0)

    def test_invalid_step_negative(self):
        with pytest.raises(ValueError):
            _frange(0.0, 1.0, -0.1)


# --- Test _is_valid_combination ---


class TestIsValidCombination:
    def test_valid_combination(self):
        combo = {
            "confluence_threshold": 0.7,
            "exit_threshold": 0.3,
            "rsi_overbought": 1.0,
            "ema_overextension": 0.5,
        }
        assert _is_valid_combination(combo) is True

    def test_exit_equals_confluence(self):
        combo = {
            "confluence_threshold": 0.5,
            "exit_threshold": 0.5,
            "volume": 1.0,
        }
        assert _is_valid_combination(combo) is False

    def test_exit_greater_than_confluence(self):
        combo = {
            "confluence_threshold": 0.3,
            "exit_threshold": 0.7,
            "volume": 1.0,
        }
        assert _is_valid_combination(combo) is False

    def test_negative_weight(self):
        combo = {
            "confluence_threshold": 0.7,
            "exit_threshold": 0.3,
            "volume": -0.1,
            "mtf_rsi": 1.0,
        }
        assert _is_valid_combination(combo) is False

    def test_all_weights_zero(self):
        combo = {
            "confluence_threshold": 0.7,
            "exit_threshold": 0.3,
            "volume": 0.0,
            "mtf_rsi": 0.0,
        }
        assert _is_valid_combination(combo) is False

    def test_one_weight_positive_rest_zero(self):
        combo = {
            "confluence_threshold": 0.7,
            "exit_threshold": 0.3,
            "volume": 0.0,
            "mtf_rsi": 1.0,
        }
        assert _is_valid_combination(combo) is True


# --- Test _filter_valid_combinations ---


class TestFilterValidCombinations:
    def test_all_valid(self):
        combos = [
            {"confluence_threshold": 0.7, "exit_threshold": 0.3, "volume": 1.0},
            {"confluence_threshold": 0.8, "exit_threshold": 0.4, "mtf_rsi": 2.0},
        ]
        valid, skip_count = _filter_valid_combinations(combos)
        assert len(valid) == 2
        assert skip_count == 0

    def test_some_invalid(self):
        combos = [
            {"confluence_threshold": 0.7, "exit_threshold": 0.3, "volume": 1.0},
            {"confluence_threshold": 0.5, "exit_threshold": 0.5, "volume": 1.0},  # invalid
            {"confluence_threshold": 0.8, "exit_threshold": 0.2, "volume": 0.0},  # invalid: all weights 0
        ]
        valid, skip_count = _filter_valid_combinations(combos)
        assert len(valid) == 1
        assert skip_count == 2

    def test_all_invalid(self):
        combos = [
            {"confluence_threshold": 0.3, "exit_threshold": 0.7, "volume": 1.0},
            {"confluence_threshold": 0.5, "exit_threshold": 0.5, "volume": 1.0},
        ]
        valid, skip_count = _filter_valid_combinations(combos)
        assert len(valid) == 0
        assert skip_count == 2


# --- Test _generate_combinations ---


class TestGenerateCombinations:
    def test_basic_generation(self):
        config = SweepConfig(
            threshold_range=(0.6, 0.7, 0.1),
            exit_threshold_range=(0.2, 0.3, 0.1),
            weight_range=(1.0, 1.0, 1.0),  # single weight value
        )
        signal_types = ["volume", "mtf_rsi"]
        combos = _generate_combinations(config, signal_types)

        # threshold: [0.6, 0.7] = 2 values
        # exit_threshold: [0.2, 0.3] = 2 values
        # weights: [1.0] per signal, 2 signals = 1^2 = 1 combo
        # Total: 2 * 2 * 1 = 4
        assert len(combos) == 4

    def test_combination_structure(self):
        config = SweepConfig(
            threshold_range=(0.7, 0.7, 0.1),
            exit_threshold_range=(0.3, 0.3, 0.1),
            weight_range=(1.0, 1.0, 1.0),
        )
        signal_types = ["volume"]
        combos = _generate_combinations(config, signal_types)

        assert len(combos) == 1
        assert combos[0] == {
            "confluence_threshold": 0.7,
            "exit_threshold": 0.3,
            "volume": 1.0,
        }

    def test_uses_threshold_range_as_exit_default(self):
        """When exit_threshold_range is None, uses threshold_range."""
        config = SweepConfig(
            threshold_range=(0.5, 0.6, 0.1),
            exit_threshold_range=None,
            weight_range=(1.0, 1.0, 1.0),
        )
        signal_types = ["volume"]
        combos = _generate_combinations(config, signal_types)

        # threshold: [0.5, 0.6] = 2
        # exit (same range): [0.5, 0.6] = 2
        # weights: 1 combo
        # Total: 2 * 2 * 1 = 4
        assert len(combos) == 4


# --- Test _rank_results ---


class TestRankResults:
    def _make_metrics(
        self,
        accuracy_rate: float | None = 50.0,
        average_return: float | None = 2.0,
        max_drawdown: float | None = 3.0,
        false_positive_rate: float | None = 10.0,
    ) -> PerformanceMetrics:
        return PerformanceMetrics(
            total_alerts=5,
            accuracy_rate=accuracy_rate,
            false_positive_rate=false_positive_rate,
            average_return=average_return,
            median_return=1.5,
            max_drawdown=max_drawdown,
            average_duration_candles=4.0,
            excluded_alerts=0,
        )

    def test_rank_by_accuracy_descending(self):
        results = [
            ({"confluence_threshold": 0.6, "exit_threshold": 0.3}, self._make_metrics(accuracy_rate=60.0)),
            ({"confluence_threshold": 0.7, "exit_threshold": 0.3}, self._make_metrics(accuracy_rate=80.0)),
            ({"confluence_threshold": 0.8, "exit_threshold": 0.3}, self._make_metrics(accuracy_rate=70.0)),
        ]
        ranked = _rank_results(results, "accuracy_rate", top_n=3)

        assert len(ranked) == 3
        assert ranked[0].rank == 1
        assert ranked[0].metrics.accuracy_rate == 80.0
        assert ranked[1].metrics.accuracy_rate == 70.0
        assert ranked[2].metrics.accuracy_rate == 60.0

    def test_rank_by_false_positive_ascending(self):
        results = [
            ({"confluence_threshold": 0.6, "exit_threshold": 0.3}, self._make_metrics(false_positive_rate=20.0)),
            ({"confluence_threshold": 0.7, "exit_threshold": 0.3}, self._make_metrics(false_positive_rate=5.0)),
            ({"confluence_threshold": 0.8, "exit_threshold": 0.3}, self._make_metrics(false_positive_rate=15.0)),
        ]
        ranked = _rank_results(results, "false_positive_rate", top_n=3)

        assert ranked[0].metrics.false_positive_rate == 5.0
        assert ranked[1].metrics.false_positive_rate == 15.0
        assert ranked[2].metrics.false_positive_rate == 20.0

    def test_tie_broken_by_max_drawdown(self):
        results = [
            ({"confluence_threshold": 0.6, "exit_threshold": 0.3}, self._make_metrics(accuracy_rate=70.0, max_drawdown=5.0)),
            ({"confluence_threshold": 0.7, "exit_threshold": 0.3}, self._make_metrics(accuracy_rate=70.0, max_drawdown=2.0)),
        ]
        ranked = _rank_results(results, "accuracy_rate", top_n=2)

        # Same accuracy, lower drawdown wins
        assert ranked[0].metrics.max_drawdown == 2.0
        assert ranked[1].metrics.max_drawdown == 5.0

    def test_top_n_limits_output(self):
        results = [
            ({"confluence_threshold": float(i) / 10, "exit_threshold": 0.1}, self._make_metrics(accuracy_rate=float(i)))
            for i in range(20)
        ]
        ranked = _rank_results(results, "accuracy_rate", top_n=5)
        assert len(ranked) == 5

    def test_none_metrics_ranked_last(self):
        results = [
            ({"confluence_threshold": 0.6, "exit_threshold": 0.3}, self._make_metrics(accuracy_rate=None)),
            ({"confluence_threshold": 0.7, "exit_threshold": 0.3}, self._make_metrics(accuracy_rate=50.0)),
        ]
        ranked = _rank_results(results, "accuracy_rate", top_n=2)

        assert ranked[0].metrics.accuracy_rate == 50.0
        assert ranked[1].metrics.accuracy_rate is None

    def test_deterministic_ranking(self):
        """Same input produces same output every time."""
        results = [
            ({"confluence_threshold": 0.7, "exit_threshold": 0.3, "volume": 1.0}, self._make_metrics(accuracy_rate=70.0, max_drawdown=3.0)),
            ({"confluence_threshold": 0.6, "exit_threshold": 0.2, "volume": 2.0}, self._make_metrics(accuracy_rate=70.0, max_drawdown=3.0)),
        ]
        ranked1 = _rank_results(results, "accuracy_rate", top_n=2)
        ranked2 = _rank_results(results, "accuracy_rate", top_n=2)

        assert ranked1[0].params == ranked2[0].params
        assert ranked1[1].params == ranked2[1].params


# --- Test _resolve_workers ---


class TestResolveWorkers:
    def test_minus_one_uses_cpu_count(self):
        workers = _resolve_workers(-1)
        assert workers >= 1

    def test_explicit_value(self):
        assert _resolve_workers(4) == 4

    def test_minimum_one(self):
        assert _resolve_workers(0) == 1

    def test_maximum_32(self):
        assert _resolve_workers(100) == 32


# --- Test run_parameter_sweep ---


class TestRunParameterSweep:
    def test_exceeds_max_combinations(self):
        """Should raise ValueError when combinations exceed limit."""
        candles = _make_candles(200)
        config = SweepConfig(
            threshold_range=(0.0, 1.0, 0.01),  # 101 values
            exit_threshold_range=(0.0, 1.0, 0.01),  # 101 values
            weight_range=(0.0, 5.0, 0.1),  # 51 values per signal
            max_combinations=100,
        )
        with pytest.raises(ValueError, match="exceeds maximum"):
            run_parameter_sweep(
                candles=candles,
                funding_rates=None,
                detector_type="bottom",
                sweep_config=config,
                lookforward_candles=6,
                accuracy_threshold_pct=2.0,
            )

    def test_all_invalid_combinations(self):
        """Should raise ValueError when all combinations are invalid."""
        candles = _make_candles(200)
        # All exit_threshold >= confluence_threshold
        config = SweepConfig(
            threshold_range=(0.3, 0.3, 0.1),
            exit_threshold_range=(0.5, 0.5, 0.1),
            weight_range=(1.0, 1.0, 1.0),
            max_combinations=50_000,
        )
        with pytest.raises(ValueError, match="Zero valid combinations"):
            run_parameter_sweep(
                candles=candles,
                funding_rates=None,
                detector_type="bottom",
                sweep_config=config,
                lookforward_candles=6,
                accuracy_threshold_pct=2.0,
            )

    def test_small_sweep_returns_results(self):
        """A small sweep should complete and return ranked results."""
        candles = _make_candles(200)
        config = SweepConfig(
            threshold_range=(0.7, 0.7, 0.1),  # 1 value
            exit_threshold_range=(0.3, 0.3, 0.1),  # 1 value
            weight_range=(1.0, 1.0, 1.0),  # 1 value per signal
            max_combinations=50_000,
            workers=1,
            top_n=5,
            optimization_target="accuracy_rate",
        )
        results = run_parameter_sweep(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            sweep_config=config,
            lookforward_candles=6,
            accuracy_threshold_pct=2.0,
        )

        assert isinstance(results, list)
        assert len(results) >= 1
        assert all(isinstance(r, SweepResult) for r in results)
        # Ranks should be sequential starting from 1
        for i, r in enumerate(results, start=1):
            assert r.rank == i

    def test_sweep_determinism(self):
        """Running sweep twice with same inputs produces same results."""
        candles = _make_candles(150)
        config = SweepConfig(
            threshold_range=(0.6, 0.7, 0.1),
            exit_threshold_range=(0.2, 0.3, 0.1),
            weight_range=(1.0, 2.0, 1.0),
            max_combinations=50_000,
            workers=1,
            top_n=5,
            optimization_target="accuracy_rate",
        )
        results1 = run_parameter_sweep(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            sweep_config=config,
            lookforward_candles=6,
            accuracy_threshold_pct=2.0,
        )
        results2 = run_parameter_sweep(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            sweep_config=config,
            lookforward_candles=6,
            accuracy_threshold_pct=2.0,
        )

        assert len(results1) == len(results2)
        for r1, r2 in zip(results1, results2):
            assert r1.params == r2.params
            assert r1.rank == r2.rank
            assert r1.metrics.accuracy_rate == r2.metrics.accuracy_rate

    def test_top_n_respected(self):
        """Should return at most top_n results."""
        candles = _make_candles(200)
        config = SweepConfig(
            threshold_range=(0.6, 0.8, 0.1),  # 3 values
            exit_threshold_range=(0.2, 0.3, 0.1),  # 2 values
            weight_range=(1.0, 2.0, 1.0),  # 2 values per signal
            max_combinations=50_000,
            workers=1,
            top_n=3,
            optimization_target="accuracy_rate",
        )
        results = run_parameter_sweep(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            sweep_config=config,
            lookforward_candles=6,
            accuracy_threshold_pct=2.0,
        )

        assert len(results) <= 3

    def test_skips_invalid_silently(self):
        """Invalid combinations should be skipped without error."""
        candles = _make_candles(200)
        # Mix of valid and invalid: threshold 0.5 with exit 0.5 is invalid
        config = SweepConfig(
            threshold_range=(0.5, 0.5, 0.1),
            exit_threshold_range=(0.3, 0.5, 0.1),  # 0.3, 0.4, 0.5 — only 0.3, 0.4 valid
            weight_range=(1.0, 1.0, 1.0),
            max_combinations=50_000,
            workers=1,
            top_n=10,
        )
        # Should not raise — invalid combos are skipped
        results = run_parameter_sweep(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            sweep_config=config,
            lookforward_candles=6,
            accuracy_threshold_pct=2.0,
        )
        assert isinstance(results, list)
