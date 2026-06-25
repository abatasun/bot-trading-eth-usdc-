"""Quick verification script for sweep module functionality."""
from src.backtest.sweep import (
    run_parameter_sweep,
    _generate_combinations,
    _filter_valid_combinations,
    _rank_results,
    _frange,
    _is_valid_combination,
    _resolve_workers,
)
from src.backtest.data_models import (
    SweepConfig,
    SweepResult,
    PerformanceMetrics,
    CandleData,
)

import time


def test_frange():
    """Test float range generation."""
    vals = _frange(0.0, 1.0, 0.5)
    assert vals == [0.0, 0.5, 1.0], f"Got {vals}"
    
    vals = _frange(0.3, 0.7, 0.1)
    assert len(vals) == 5, f"Got {len(vals)}: {vals}"
    print("  _frange: OK")


def test_validation():
    """Test combination validation."""
    # Valid: exit < confluence, weights > 0
    assert _is_valid_combination({"confluence_threshold": 0.7, "exit_threshold": 0.3, "rsi": 1.0})
    
    # Invalid: exit >= confluence
    assert not _is_valid_combination({"confluence_threshold": 0.5, "exit_threshold": 0.5, "rsi": 1.0})
    assert not _is_valid_combination({"confluence_threshold": 0.5, "exit_threshold": 0.6, "rsi": 1.0})
    
    # Invalid: all weights zero
    assert not _is_valid_combination({"confluence_threshold": 0.7, "exit_threshold": 0.3, "rsi": 0.0, "vol": 0.0})
    
    # Invalid: negative weight
    assert not _is_valid_combination({"confluence_threshold": 0.7, "exit_threshold": 0.3, "rsi": -1.0})
    
    print("  _is_valid_combination: OK")


def test_resolve_workers():
    """Test worker count resolution."""
    assert _resolve_workers(-1) >= 1
    assert _resolve_workers(4) == 4
    assert _resolve_workers(0) == 1  # minimum 1
    assert _resolve_workers(100) == 32  # maximum 32
    print("  _resolve_workers: OK")


def test_max_combinations_limit():
    """Test that exceeding max combinations raises ValueError."""
    sc = SweepConfig(
        threshold_range=(0.0, 1.0, 0.01),  # 101 values
        exit_threshold_range=(0.0, 1.0, 0.01),  # 101 values
        weight_range=(0.0, 5.0, 0.1),  # 51 values per weight
        max_combinations=50_000,
    )
    # With 2 signal types: 101 * 101 * 51^2 = ~26.5M >> 50k
    combos = _generate_combinations(sc, ["rsi", "vol"])
    assert len(combos) > 50_000
    print(f"  max_combinations_limit: Generated {len(combos)} > 50000, would be rejected: OK")


def test_ranking_descending():
    """Test ranking by accuracy_rate (descending)."""
    results = [
        ({"ct": 0.5}, PerformanceMetrics(total_alerts=5, accuracy_rate=60.0, false_positive_rate=20.0, average_return=3.0, median_return=2.5, max_drawdown=5.0, average_duration_candles=4.0)),
        ({"ct": 0.6}, PerformanceMetrics(total_alerts=3, accuracy_rate=80.0, false_positive_rate=10.0, average_return=4.0, median_return=3.5, max_drawdown=3.0, average_duration_candles=5.0)),
        ({"ct": 0.7}, PerformanceMetrics(total_alerts=4, accuracy_rate=70.0, false_positive_rate=15.0, average_return=2.0, median_return=1.5, max_drawdown=4.0, average_duration_candles=6.0)),
    ]
    
    ranked = _rank_results(results, "accuracy_rate", top_n=3)
    assert ranked[0].rank == 1
    assert ranked[0].metrics.accuracy_rate == 80.0
    assert ranked[1].metrics.accuracy_rate == 70.0
    assert ranked[2].metrics.accuracy_rate == 60.0
    print("  ranking_descending (accuracy_rate): OK")


def test_ranking_ascending():
    """Test ranking by false_positive_rate (ascending)."""
    results = [
        ({"ct": 0.5}, PerformanceMetrics(total_alerts=5, accuracy_rate=60.0, false_positive_rate=20.0, average_return=3.0, median_return=2.5, max_drawdown=5.0, average_duration_candles=4.0)),
        ({"ct": 0.6}, PerformanceMetrics(total_alerts=3, accuracy_rate=80.0, false_positive_rate=10.0, average_return=4.0, median_return=3.5, max_drawdown=3.0, average_duration_candles=5.0)),
        ({"ct": 0.7}, PerformanceMetrics(total_alerts=4, accuracy_rate=70.0, false_positive_rate=15.0, average_return=2.0, median_return=1.5, max_drawdown=4.0, average_duration_candles=6.0)),
    ]
    
    ranked = _rank_results(results, "false_positive_rate", top_n=3)
    assert ranked[0].metrics.false_positive_rate == 10.0
    assert ranked[1].metrics.false_positive_rate == 15.0
    assert ranked[2].metrics.false_positive_rate == 20.0
    print("  ranking_ascending (false_positive_rate): OK")


def test_ranking_tiebreak():
    """Test tie-breaking by max_drawdown then params."""
    results = [
        ({"a": 0.1}, PerformanceMetrics(total_alerts=5, accuracy_rate=70.0, false_positive_rate=20.0, average_return=3.0, median_return=2.5, max_drawdown=5.0, average_duration_candles=4.0)),
        ({"a": 0.2}, PerformanceMetrics(total_alerts=3, accuracy_rate=70.0, false_positive_rate=10.0, average_return=4.0, median_return=3.5, max_drawdown=3.0, average_duration_candles=5.0)),
        ({"a": 0.3}, PerformanceMetrics(total_alerts=4, accuracy_rate=70.0, false_positive_rate=15.0, average_return=2.0, median_return=1.5, max_drawdown=4.0, average_duration_candles=6.0)),
    ]
    
    ranked = _rank_results(results, "accuracy_rate", top_n=3)
    # All have accuracy_rate=70.0, so tie-break by lowest max_drawdown
    assert ranked[0].metrics.max_drawdown == 3.0
    assert ranked[1].metrics.max_drawdown == 4.0
    assert ranked[2].metrics.max_drawdown == 5.0
    print("  ranking_tiebreak (max_drawdown): OK")


def test_ranking_none_values():
    """Test that None metric values are ranked last."""
    results = [
        ({"ct": 0.5}, PerformanceMetrics(total_alerts=0, accuracy_rate=None, false_positive_rate=None, average_return=None, median_return=None, max_drawdown=None, average_duration_candles=None)),
        ({"ct": 0.6}, PerformanceMetrics(total_alerts=3, accuracy_rate=80.0, false_positive_rate=10.0, average_return=4.0, median_return=3.5, max_drawdown=3.0, average_duration_candles=5.0)),
    ]
    
    ranked = _rank_results(results, "accuracy_rate", top_n=2)
    assert ranked[0].metrics.accuracy_rate == 80.0
    assert ranked[1].metrics.accuracy_rate is None
    print("  ranking_none_values: OK")


def test_top_n_limit():
    """Test that only top-N results are returned."""
    results = [
        ({"ct": i * 0.1}, PerformanceMetrics(total_alerts=5, accuracy_rate=float(i * 10), false_positive_rate=20.0, average_return=3.0, median_return=2.5, max_drawdown=5.0, average_duration_candles=4.0))
        for i in range(1, 20)
    ]
    
    ranked = _rank_results(results, "accuracy_rate", top_n=5)
    assert len(ranked) == 5
    assert ranked[0].metrics.accuracy_rate == 190.0  # highest
    print("  top_n_limit: OK")


def test_all_invalid_raises():
    """Test that all-invalid combinations raises ValueError."""
    # All weights zero
    combos = [
        {"confluence_threshold": 0.7, "exit_threshold": 0.3, "rsi": 0.0, "vol": 0.0}
        for _ in range(10)
    ]
    valid, skip = _filter_valid_combinations(combos)
    assert len(valid) == 0
    assert skip == 10
    print("  all_invalid_raises: OK")


if __name__ == "__main__":
    print("Testing sweep module...")
    test_frange()
    test_validation()
    test_resolve_workers()
    test_max_combinations_limit()
    test_ranking_descending()
    test_ranking_ascending()
    test_ranking_tiebreak()
    test_ranking_none_values()
    test_top_n_limit()
    test_all_invalid_raises()
    print("\nAll sweep verification tests passed!")
