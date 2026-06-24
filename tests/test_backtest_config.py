"""Unit tests for BacktestSettings configuration class."""

import os

import pytest
from pydantic import ValidationError

from src.backtest.backtest_config import BacktestSettings


class TestBacktestSettingsDefaults:
    """Test default values are correct."""

    def test_default_lookforward_hours(self) -> None:
        s = BacktestSettings()
        assert s.lookforward_hours == 24

    def test_default_accuracy_threshold_pct(self) -> None:
        s = BacktestSettings()
        assert s.accuracy_threshold_pct == 2.0

    def test_default_max_concurrent_downloads(self) -> None:
        s = BacktestSettings()
        assert s.max_concurrent_downloads == 3

    def test_default_sweep_workers(self) -> None:
        s = BacktestSettings()
        assert s.sweep_workers == -1


class TestBacktestSettingsLookforwardCandles:
    """Test lookforward_candles derived property."""

    def test_default_lookforward_candles(self) -> None:
        s = BacktestSettings()
        assert s.lookforward_candles == 6  # 24 // 4

    def test_lookforward_candles_48h(self) -> None:
        s = BacktestSettings(lookforward_hours=48)
        assert s.lookforward_candles == 12

    def test_lookforward_candles_minimum(self) -> None:
        s = BacktestSettings(lookforward_hours=4)
        assert s.lookforward_candles == 1

    def test_lookforward_candles_maximum(self) -> None:
        s = BacktestSettings(lookforward_hours=120)
        assert s.lookforward_candles == 30


class TestBacktestSettingsValidation:
    """Test validation rejects invalid configurations."""

    def test_reject_lookforward_hours_below_minimum(self) -> None:
        with pytest.raises(ValidationError):
            BacktestSettings(lookforward_hours=3)

    def test_reject_lookforward_hours_above_maximum(self) -> None:
        with pytest.raises(ValidationError):
            BacktestSettings(lookforward_hours=121)

    def test_reject_accuracy_threshold_zero(self) -> None:
        with pytest.raises(ValidationError):
            BacktestSettings(accuracy_threshold_pct=0.0)

    def test_reject_accuracy_threshold_negative(self) -> None:
        with pytest.raises(ValidationError):
            BacktestSettings(accuracy_threshold_pct=-1.0)

    def test_reject_accuracy_threshold_above_maximum(self) -> None:
        with pytest.raises(ValidationError):
            BacktestSettings(accuracy_threshold_pct=20.1)

    def test_reject_max_concurrent_downloads_zero(self) -> None:
        with pytest.raises(ValidationError):
            BacktestSettings(max_concurrent_downloads=0)

    def test_reject_max_concurrent_downloads_above_maximum(self) -> None:
        with pytest.raises(ValidationError):
            BacktestSettings(max_concurrent_downloads=11)

    def test_reject_sweep_workers_zero(self) -> None:
        with pytest.raises(ValidationError):
            BacktestSettings(sweep_workers=0)

    def test_reject_sweep_workers_above_32(self) -> None:
        with pytest.raises(ValidationError):
            BacktestSettings(sweep_workers=33)

    def test_accept_sweep_workers_auto(self) -> None:
        s = BacktestSettings(sweep_workers=-1)
        assert s.sweep_workers == -1

    def test_accept_sweep_workers_valid(self) -> None:
        s = BacktestSettings(sweep_workers=4)
        assert s.sweep_workers == 4


class TestBacktestSettingsEnvVars:
    """Test environment variable loading."""

    def test_env_prefix_lookforward_hours(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("BACKTEST_LOOKFORWARD_HOURS", "36")
        s = BacktestSettings()
        assert s.lookforward_hours == 36

    def test_env_prefix_accuracy_threshold(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("BACKTEST_ACCURACY_THRESHOLD_PCT", "5.0")
        s = BacktestSettings()
        assert s.accuracy_threshold_pct == 5.0

    def test_env_prefix_max_concurrent_downloads(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("BACKTEST_MAX_CONCURRENT_DOWNLOADS", "5")
        s = BacktestSettings()
        assert s.max_concurrent_downloads == 5

    def test_env_prefix_sweep_workers(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("BACKTEST_SWEEP_WORKERS", "8")
        s = BacktestSettings()
        assert s.sweep_workers == 8


class TestBacktestSettingsEffectiveWorkers:
    """Test get_effective_sweep_workers method."""

    def test_auto_workers_returns_cpu_minus_one(self) -> None:
        s = BacktestSettings(sweep_workers=-1)
        expected = max(1, (os.cpu_count() or 1) - 1)
        assert s.get_effective_sweep_workers() == expected

    def test_explicit_workers_returned_as_is(self) -> None:
        s = BacktestSettings(sweep_workers=4)
        assert s.get_effective_sweep_workers() == 4
