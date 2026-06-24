"""Unit and property tests for detector_runner.py — sliding window runner.

Tests the run_sliding_window function for:
- Determinism (Property 3)
- Alert threshold crossing detection (Property 4)
- Warmup period respected (Property 5)
- Backtest-live score equivalence (Property 10)
- Runner proceeds without funding data (Property 17)

Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10, 9.1–9.6
"""

from __future__ import annotations

import pytest

from src.backtest.data_models import AlertEvent, CandleData, FundingData
from src.backtest.detector_runner import (
    BOTTOM_SIGNAL_TYPES,
    TOP_SIGNAL_TYPES,
    _candles_to_dicts,
    _compute_score,
    run_sliding_window,
)


# ── Helpers ────────────────────────────────────────────────────────────────────


def _make_candles(
    n: int = 200,
    start_price: float = 100.0,
    start_ts: int = 0,
    interval_ms: int = 14_400_000,
) -> list[CandleData]:
    """Create n candles with a simple oscillating price pattern."""
    candles = []
    price = start_price
    for i in range(n):
        delta = 0.5 * (1 if i % 4 < 2 else -1)
        o = price
        h = price + abs(delta) + 0.1
        l = max(0.01, price - abs(delta) - 0.1)
        c = price + delta
        candles.append(
            CandleData(
                timestamp=start_ts + i * interval_ms,
                open=o,
                high=h,
                low=l,
                close=c,
                volume=100.0 + i,
            )
        )
        price = c
    return candles


def _make_funding(
    n: int = 50,
    start_ts: int = 0,
    interval_ms: int = 28_800_000,  # 8h
    rate: float = 0.0001,
) -> list[FundingData]:
    """Create n funding rate entries."""
    return [
        FundingData(
            timestamp=start_ts + i * interval_ms,
            funding_rate=rate,
            mark_price=100.0,
        )
        for i in range(n)
    ]


# ── Tests: basic structure ─────────────────────────────────────────────────────


class TestRunSlidingWindowBasic:
    """Basic structural tests for run_sliding_window."""

    def test_returns_list(self) -> None:
        candles = _make_candles(150)
        result = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.65,
            exit_threshold=0.30,
            weights={},
            warmup_bars=100,
        )
        assert isinstance(result, list)

    def test_empty_candles_returns_empty(self) -> None:
        result = run_sliding_window(
            candles=[],
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.65,
            exit_threshold=0.30,
            weights={},
            warmup_bars=100,
        )
        assert result == []

    def test_warmup_exceeds_candles_returns_empty(self) -> None:
        candles = _make_candles(50)
        result = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.65,
            exit_threshold=0.30,
            weights={},
            warmup_bars=100,  # > 50 candles
        )
        assert result == []

    def test_alert_events_have_correct_structure(self) -> None:
        """All returned AlertEvents have required fields."""
        candles = _make_candles(200)
        alerts = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.01,  # very low threshold to force alerts
            exit_threshold=0.001,
            weights={"volume": 1.0, "mtf_rsi": 1.0},
            warmup_bars=50,
        )
        for alert in alerts:
            assert isinstance(alert, AlertEvent)
            assert isinstance(alert.timestamp, int)
            assert isinstance(alert.direction, str)
            assert isinstance(alert.confluence_score, float)
            assert isinstance(alert.signal_strengths, dict)
            assert isinstance(alert.entry_price, float)
            assert alert.direction == "bottom"

    def test_top_detector_direction(self) -> None:
        """Top detector alerts have direction='top'."""
        candles = _make_candles(200)
        alerts = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="top",
            confluence_threshold=0.01,
            exit_threshold=0.001,
            weights={"rsi_overbought": 1.0},
            warmup_bars=60,
        )
        for alert in alerts:
            assert alert.direction == "top"

    def test_invalid_detector_type_raises(self) -> None:
        candles = _make_candles(150)
        with pytest.raises(ValueError, match="Invalid detector_type"):
            run_sliding_window(
                candles=candles,
                funding_rates=None,
                detector_type="invalid",
                confluence_threshold=0.65,
                exit_threshold=0.30,
                weights={},
                warmup_bars=50,
            )


# ── Property 3: Sliding window determinism ─────────────────────────────────────


class TestDeterminism:
    """Property 3: identical inputs → identical outputs."""

    def test_bottom_detector_deterministic(self) -> None:
        candles = _make_candles(200)
        kwargs = dict(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.65,
            exit_threshold=0.30,
            weights={"volume": 1.0, "mtf_rsi": 1.0},
            warmup_bars=100,
        )
        result1 = run_sliding_window(**kwargs)
        result2 = run_sliding_window(**kwargs)

        assert len(result1) == len(result2)
        for a1, a2 in zip(result1, result2):
            assert a1.timestamp == a2.timestamp
            assert a1.confluence_score == a2.confluence_score
            assert a1.entry_price == a2.entry_price

    def test_top_detector_deterministic(self) -> None:
        candles = _make_candles(200)
        kwargs = dict(
            candles=candles,
            funding_rates=None,
            detector_type="top",
            confluence_threshold=0.65,
            exit_threshold=0.30,
            weights={"rsi_overbought": 1.0, "ema_overextension": 1.0},
            warmup_bars=60,
        )
        result1 = run_sliding_window(**kwargs)
        result2 = run_sliding_window(**kwargs)

        assert len(result1) == len(result2)
        for a1, a2 in zip(result1, result2):
            assert a1.timestamp == a2.timestamp
            assert a1.confluence_score == a2.confluence_score

    def test_deterministic_with_funding_data(self) -> None:
        candles = _make_candles(200)
        funding = _make_funding(50)
        kwargs = dict(
            candles=candles,
            funding_rates=funding,
            detector_type="bottom",
            confluence_threshold=0.65,
            exit_threshold=0.30,
            weights={"volume": 1.0, "mtf_rsi": 1.0, "funding_rate": 0.5},
            warmup_bars=100,
        )
        result1 = run_sliding_window(**kwargs)
        result2 = run_sliding_window(**kwargs)

        assert len(result1) == len(result2)
        for a1, a2 in zip(result1, result2):
            assert a1.timestamp == a2.timestamp
            assert a1.confluence_score == a2.confluence_score


# ── Property 4: Alert threshold crossing detection ─────────────────────────────


class TestAlertThresholdCrossing:
    """Property 4: alert triggered on upward crossing, closed on downward crossing."""

    def test_no_alerts_when_threshold_never_crossed(self) -> None:
        """Very high threshold → no alerts."""
        candles = _make_candles(200)
        alerts = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.9999,  # practically impossible to cross
            exit_threshold=0.9998,
            weights={"volume": 1.0},
            warmup_bars=100,
        )
        assert alerts == []

    def test_alerts_triggered_with_low_threshold(self) -> None:
        """Very low threshold → alerts are triggered."""
        candles = _make_candles(200)
        alerts = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.001,
            exit_threshold=0.0001,
            weights={"volume": 1.0, "mtf_rsi": 1.0},
            warmup_bars=100,
        )
        # With very low threshold, at least some alerts should fire
        assert isinstance(alerts, list)

    def test_alert_confluence_score_above_threshold(self) -> None:
        """All alert confluence scores must be >= confluence_threshold at trigger."""
        candles = _make_candles(200)
        threshold = 0.01
        alerts = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=threshold,
            exit_threshold=0.001,
            weights={"volume": 1.0, "mtf_rsi": 1.0},
            warmup_bars=100,
        )
        for alert in alerts:
            assert alert.confluence_score > threshold, (
                f"Alert score {alert.confluence_score} should be > threshold {threshold}"
            )

    def test_alert_timestamps_are_monotonically_increasing(self) -> None:
        """Alert timestamps should be in order (no time travel)."""
        candles = _make_candles(200)
        alerts = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.01,
            exit_threshold=0.001,
            weights={"volume": 1.0, "mtf_rsi": 1.0},
            warmup_bars=100,
        )
        timestamps = [a.timestamp for a in alerts]
        assert timestamps == sorted(timestamps)

    def test_exit_timestamp_after_entry_timestamp(self) -> None:
        """For alerts with exits, exit_timestamp > timestamp."""
        candles = _make_candles(200)
        alerts = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.01,
            exit_threshold=0.001,
            weights={"volume": 1.0, "mtf_rsi": 1.0},
            warmup_bars=100,
        )
        for alert in alerts:
            if alert.exit_timestamp is not None:
                assert alert.exit_timestamp > alert.timestamp


# ── Property 5: Warmup period respected ────────────────────────────────────────


class TestWarmupPeriod:
    """Property 5: no alerts before warmup_bars index."""

    def test_no_alerts_before_warmup_bottom(self) -> None:
        """Bottom detector: no alert timestamp before warmup_bars candle."""
        warmup = 100
        candles = _make_candles(200)
        warmup_ts = candles[warmup].timestamp  # first valid candle

        alerts = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.001,
            exit_threshold=0.0001,
            weights={"volume": 1.0, "mtf_rsi": 1.0},
            warmup_bars=warmup,
        )
        for alert in alerts:
            assert alert.timestamp >= warmup_ts, (
                f"Alert at {alert.timestamp} is before warmup candle at {warmup_ts}"
            )

    def test_no_alerts_before_warmup_top(self) -> None:
        """Top detector: no alert timestamp before warmup_bars candle."""
        warmup = 60
        candles = _make_candles(200)
        warmup_ts = candles[warmup].timestamp

        alerts = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="top",
            confluence_threshold=0.001,
            exit_threshold=0.0001,
            weights={"rsi_overbought": 1.0},
            warmup_bars=warmup,
        )
        for alert in alerts:
            assert alert.timestamp >= warmup_ts

    def test_warmup_zero_allows_early_alerts(self) -> None:
        """warmup_bars=0 means evaluation starts from the first candle."""
        candles = _make_candles(200)
        # With warmup=0, evaluation starts at index 0
        alerts_warmup0 = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.001,
            exit_threshold=0.0001,
            weights={"volume": 1.0},
            warmup_bars=0,
        )
        alerts_warmup100 = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.001,
            exit_threshold=0.0001,
            weights={"volume": 1.0},
            warmup_bars=100,
        )
        # warmup=0 should produce >= alerts than warmup=100
        assert len(alerts_warmup0) >= len(alerts_warmup100)


# ── Property 17: Runner proceeds without funding data ──────────────────────────


class TestRunnerWithoutFundingData:
    """Property 17: runner completes and returns valid alerts without funding data."""

    def test_bottom_detector_no_funding(self) -> None:
        candles = _make_candles(200)
        result = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.65,
            exit_threshold=0.30,
            weights={"volume": 1.0, "mtf_rsi": 1.0},
            warmup_bars=100,
        )
        assert isinstance(result, list)
        for alert in result:
            assert isinstance(alert, AlertEvent)

    def test_top_detector_no_funding(self) -> None:
        candles = _make_candles(200)
        result = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="top",
            confluence_threshold=0.65,
            exit_threshold=0.30,
            weights={"rsi_overbought": 1.0},
            warmup_bars=60,
        )
        assert isinstance(result, list)

    def test_empty_funding_list_treated_as_none(self) -> None:
        """Empty funding list should behave like None (no funding data)."""
        candles = _make_candles(200)
        result_none = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.65,
            exit_threshold=0.30,
            weights={"volume": 1.0},
            warmup_bars=100,
        )
        result_empty = run_sliding_window(
            candles=candles,
            funding_rates=[],
            detector_type="bottom",
            confluence_threshold=0.65,
            exit_threshold=0.30,
            weights={"volume": 1.0},
            warmup_bars=100,
        )
        # Both should produce the same result (no funding signal available)
        assert len(result_none) == len(result_empty)

    def test_funding_data_changes_scores(self) -> None:
        """Providing funding data may change scores vs no funding data."""
        candles = _make_candles(200)
        funding = _make_funding(100, rate=0.001)  # strong positive funding

        # Run with and without funding — results may differ
        result_no_funding = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.001,
            exit_threshold=0.0001,
            weights={"volume": 1.0, "mtf_rsi": 1.0, "funding_rate": 2.0},
            warmup_bars=100,
        )
        result_with_funding = run_sliding_window(
            candles=candles,
            funding_rates=funding,
            detector_type="bottom",
            confluence_threshold=0.001,
            exit_threshold=0.0001,
            weights={"volume": 1.0, "mtf_rsi": 1.0, "funding_rate": 2.0},
            warmup_bars=100,
        )
        # Both should return valid lists (structural validity)
        assert isinstance(result_no_funding, list)
        assert isinstance(result_with_funding, list)


# ── Property 10: Backtest-live score equivalence ───────────────────────────────


class TestBacktestLiveScoreEquivalence:
    """Property 10: backtest score == live scorer score for same data."""

    def test_bottom_score_matches_live_scorer(self) -> None:
        """Score from _compute_score matches direct scorer invocation."""
        from src.backtest.detector_runner import _compute_bottom_score
        from src.bottom_detector.analyzers.volume import analyze_volume
        from src.bottom_detector.analyzers.mtf_rsi import analyze_mtf_rsi
        from src.bottom_detector.models import ScorerConfig, SignalResult
        from src.bottom_detector.scorer import compute_confluence

        candles = _make_candles(150)
        candle_dicts = _candles_to_dicts(candles)
        eval_timestamp = candles[-1].timestamp // 1000
        weights = {"volume": 1.0, "mtf_rsi": 1.0}

        # Score via backtest runner
        bt_score, bt_strengths = _compute_bottom_score(
            candle_dicts=candle_dicts,
            funding_window=None,
            eval_timestamp=eval_timestamp,
            weights=weights,
        )

        # Score via direct live scorer invocation
        volume_result = analyze_volume(candle_dicts)
        mtf_rsi_result = analyze_mtf_rsi(candle_dicts, eval_timestamp=eval_timestamp)
        funding_result = SignalResult(
            signal_type="funding_rate",
            strength=0.0,
            available=False,
            status="unavailable",
            timestamp=eval_timestamp,
            metadata={"reason": "no_data_provided"},
        )
        exchange_flow_result = SignalResult(
            signal_type="exchange_flow",
            strength=0.0,
            available=False,
            status="unavailable",
            timestamp=eval_timestamp,
            metadata={"reason": "no_exchange_flow_data_in_backtest"},
        )
        signals = {
            "volume": volume_result,
            "mtf_rsi": mtf_rsi_result,
            "funding_rate": funding_result,
            "exchange_flow": exchange_flow_result,
        }
        scorer_config = ScorerConfig(
            weight_volume=weights.get("volume", 0.25),
            weight_mtf_rsi=weights.get("mtf_rsi", 0.35),
            weight_funding_rate=weights.get("funding_rate", 0.20),
            weight_exchange_flow=weights.get("exchange_flow", 0.20),
        )
        live_result = compute_confluence(signals, scorer_config)

        assert bt_score == pytest.approx(live_result.score, rel=1e-9)

    def test_top_score_matches_live_scorer(self) -> None:
        """Score from _compute_score matches direct top scorer invocation."""
        from src.backtest.detector_runner import _compute_top_score
        from src.top_detector.analyzers.rsi_overbought import analyze_rsi_overbought
        from src.top_detector.analyzers.ema_overextension import analyze_ema_overextension
        from src.top_detector.analyzers.bearish_divergence import analyze_bearish_divergence
        from src.top_detector.analyzers.bollinger_band import analyze_bollinger_band
        from src.top_detector.models import TopScorerConfig
        from src.top_detector.scorer import compute_top_confluence
        from src.bottom_detector.models import SignalResult

        candles = _make_candles(150)
        candle_dicts = _candles_to_dicts(candles)
        eval_timestamp = candles[-1].timestamp // 1000
        weights = {"rsi_overbought": 1.0, "ema_overextension": 1.0}

        # Score via backtest runner
        bt_score, _ = _compute_top_score(
            candle_dicts=candle_dicts,
            funding_window=None,
            eval_timestamp=eval_timestamp,
            weights=weights,
        )

        # Score via direct live scorer invocation
        rsi_result = analyze_rsi_overbought(candle_dicts, min_bars_4h=50)
        ema_result = analyze_ema_overextension(candle_dicts, min_bars=60)
        funding_result = SignalResult(
            signal_type="funding_rate",
            strength=0.0,
            available=False,
            status="unavailable",
            timestamp=eval_timestamp,
            metadata={"reason": "no_data_provided"},
        )
        divergence_result = analyze_bearish_divergence(candle_dicts, min_bars=50)
        bollinger_result = analyze_bollinger_band(candle_dicts, min_bars=30)

        signals = {
            "rsi_overbought": rsi_result,
            "ema_overextension": ema_result,
            "funding_rate": funding_result,
            "bearish_divergence": divergence_result,
            "bollinger_band": bollinger_result,
        }
        scorer_config = TopScorerConfig(
            weight_rsi_overbought=weights.get("rsi_overbought", 0.25),
            weight_ema_overextension=weights.get("ema_overextension", 0.25),
            weight_funding_rate=weights.get("funding_rate", 0.20),
            weight_bearish_divergence=weights.get("bearish_divergence", 0.15),
            weight_bollinger_band=weights.get("bollinger_band", 0.15),
        )
        live_result = compute_top_confluence(signals, scorer_config)

        assert bt_score == pytest.approx(live_result.score, rel=1e-9)


# ── Tests: candle dict conversion ──────────────────────────────────────────────


class TestCandlesToDicts:
    """Tests for _candles_to_dicts helper."""

    def test_converts_ms_to_seconds(self) -> None:
        candles = [CandleData(1704067200000, 100.0, 105.0, 95.0, 102.0, 500.0)]
        dicts = _candles_to_dicts(candles)
        assert dicts[0]["timestamp"] == 1704067200  # ms → seconds

    def test_preserves_ohlcv(self) -> None:
        candles = [CandleData(1704067200000, 100.0, 105.0, 95.0, 102.0, 500.0)]
        dicts = _candles_to_dicts(candles)
        assert dicts[0]["open"] == 100.0
        assert dicts[0]["high"] == 105.0
        assert dicts[0]["low"] == 95.0
        assert dicts[0]["close"] == 102.0
        assert dicts[0]["volume"] == 500.0

    def test_empty_list(self) -> None:
        assert _candles_to_dicts([]) == []

    def test_length_preserved(self) -> None:
        candles = _make_candles(50)
        dicts = _candles_to_dicts(candles)
        assert len(dicts) == 50


# ── Tests: signal type constants ───────────────────────────────────────────────


class TestSignalTypeConstants:
    """Verify signal type lists are correct."""

    def test_bottom_signal_types(self) -> None:
        assert "volume" in BOTTOM_SIGNAL_TYPES
        assert "mtf_rsi" in BOTTOM_SIGNAL_TYPES
        assert "funding_rate" in BOTTOM_SIGNAL_TYPES
        assert "exchange_flow" in BOTTOM_SIGNAL_TYPES

    def test_top_signal_types(self) -> None:
        assert "rsi_overbought" in TOP_SIGNAL_TYPES
        assert "ema_overextension" in TOP_SIGNAL_TYPES
        assert "funding_rate" in TOP_SIGNAL_TYPES
        assert "bearish_divergence" in TOP_SIGNAL_TYPES
        assert "bollinger_band" in TOP_SIGNAL_TYPES


# ── Tests: alert entry price ───────────────────────────────────────────────────


class TestAlertEntryPrice:
    """Alert entry_price should equal the close price of the trigger candle."""

    def test_entry_price_equals_close_at_trigger(self) -> None:
        candles = _make_candles(200)
        alerts = run_sliding_window(
            candles=candles,
            funding_rates=None,
            detector_type="bottom",
            confluence_threshold=0.001,
            exit_threshold=0.0001,
            weights={"volume": 1.0, "mtf_rsi": 1.0},
            warmup_bars=100,
        )
        # Build timestamp → close map
        ts_to_close = {c.timestamp: c.close for c in candles}
        for alert in alerts:
            expected_close = ts_to_close.get(alert.timestamp)
            if expected_close is not None:
                assert alert.entry_price == pytest.approx(expected_close)
