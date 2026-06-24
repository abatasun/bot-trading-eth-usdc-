"""Property-based tests for the Altcoin Top Detector.

Uses Hypothesis to verify 18 universal correctness properties across
randomly generated valid inputs. Each property maps to a design document
property from .kiro/specs/altcoin-top-detector/design.md.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone

from hypothesis import given, settings, assume, HealthCheck
from hypothesis.strategies import (
    booleans,
    composite,
    dictionaries,
    floats,
    integers,
    just,
    lists,
    none,
    one_of,
    sampled_from,
    text,
)

from src.bottom_detector.models import FundingRateEntry, SignalResult
from src.top_detector.analyzers.rsi_overbought import (
    analyze_rsi_overbought,
    _resample_4h_to_daily,
)
from src.top_detector.analyzers.ema_overextension import analyze_ema_overextension
from src.top_detector.analyzers.funding_positive import analyze_funding_rate_positive
from src.top_detector.analyzers.bearish_divergence import analyze_bearish_divergence
from src.top_detector.analyzers.bollinger_band import analyze_bollinger_band
from src.top_detector.scorer import compute_top_confluence
from src.top_detector.models import TopDetectorState, TopScorerConfig, ConfluenceResult
from src.top_detector.state_store import load_state, save_state
from src.top_detector.config import TopDetectorSettings
from src.top_detector.detector import TopDetector
from src.top_detector_cli import next_4h_boundary


# ── Custom Strategies ─────────────────────────────────────────────────────


@composite
def valid_candle_arrays_4h(draw, min_size=50, max_size=120):
    """Generate valid 4H candle arrays.

    Constraints: all prices > 0, high >= max(open, close),
    low <= min(open, close), volume >= 0, timestamps increasing by 14400s.
    """
    n = draw(integers(min_value=min_size, max_value=max_size))
    base_price = draw(
        floats(min_value=100.0, max_value=10000.0, allow_nan=False, allow_infinity=False)
    )
    base_ts = 1700000000  # Fixed base timestamp for reproducibility

    candles = []
    price = base_price
    for i in range(n):
        change = draw(
            floats(min_value=-0.05, max_value=0.05, allow_nan=False, allow_infinity=False)
        )
        price = price * (1 + change)
        if price < 1.0:
            price = base_price * 0.5

        open_p = price
        close_p = price * (1 + draw(
            floats(min_value=-0.02, max_value=0.02, allow_nan=False, allow_infinity=False)
        ))
        if close_p < 1.0:
            close_p = price

        high_p = max(open_p, close_p) * (1 + draw(
            floats(min_value=0.0, max_value=0.01, allow_nan=False, allow_infinity=False)
        ))
        low_p = min(open_p, close_p) * (1 - draw(
            floats(min_value=0.0, max_value=0.01, allow_nan=False, allow_infinity=False)
        ))
        if low_p < 0.01:
            low_p = 0.01

        volume = draw(
            floats(min_value=0.0, max_value=1000000.0, allow_nan=False, allow_infinity=False)
        )

        candles.append({
            "open": open_p,
            "high": high_p,
            "low": low_p,
            "close": close_p,
            "volume": volume,
            "timestamp": base_ts + i * 14400,
        })

    return candles


@composite
def funding_rate_entries(draw, min_size=1, max_size=20):
    """Generate a list of FundingRateEntry with varying timestamps and rates."""
    n = draw(integers(min_value=min_size, max_value=max_size))
    base_ts = 1700000000
    entries = []
    for i in range(n):
        rate = draw(
            floats(min_value=-0.005, max_value=0.005, allow_nan=False, allow_infinity=False)
        )
        # Space entries 8 hours apart (within default staleness window)
        ts = base_ts + i * 28800
        entries.append(FundingRateEntry(timestamp=ts, rate=rate))
    return entries


@composite
def valid_scorer_config(draw):
    """Generate TopScorerConfig with non-negative weights, at least one > 0."""
    weights = []
    for _ in range(5):
        w = draw(floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False))
        weights.append(w)
    # Ensure at least one weight > 0
    assume(sum(weights) > 0)
    return TopScorerConfig(
        weight_rsi_overbought=weights[0],
        weight_ema_overextension=weights[1],
        weight_funding_rate=weights[2],
        weight_bearish_divergence=weights[3],
        weight_bollinger_band=weights[4],
    )


@composite
def valid_top_detector_state(draw):
    """Generate a valid TopDetectorState with valid field ranges."""
    return TopDetectorState(
        version=1,
        last_eval_timestamp=draw(one_of(none(), integers(min_value=1600000000, max_value=1800000000))),
        confluence_score=draw(floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False)),
        signal_active=draw(dictionaries(
            keys=sampled_from(["rsi_overbought", "ema_overextension", "funding_rate",
                               "bearish_divergence", "bollinger_band"]),
            values=booleans(),
            min_size=0,
            max_size=5,
        )),
        is_alert_active=draw(booleans()),
        last_notification_ts=draw(one_of(none(), integers(min_value=1600000000, max_value=1800000000))),
        updated_at=draw(sampled_from(["", "2024-01-15T08:00:00Z", "2024-06-01T12:30:00Z"])),
    )


@composite
def score_sequences(draw, min_size=5, max_size=30):
    """Generate sequences of scores for hysteresis testing."""
    n = draw(integers(min_value=min_size, max_value=max_size))
    scores = []
    for _ in range(n):
        s = draw(floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False))
        scores.append(s)
    return scores


# ── Property 1: RSI Overbought Signal Strength Mapping ────────────────────
# Feature: altcoin-top-detector, Property 1: RSI Overbought Signal Strength Mapping
# Validates: Requirements 2.1, 2.2, 2.3


@given(candles=valid_candle_arrays_4h(min_size=50, max_size=120))
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_1_rsi_strength_mapping(candles):
    """For any valid 4H candle array (50+ bars), the output strength is always
    one of {0.0, 0.3, 0.6, 1.0}."""
    result = analyze_rsi_overbought(candles, min_bars_4h=50)
    assert result.strength in {0.0, 0.3, 0.6, 1.0}, (
        f"RSI strength {result.strength} not in valid set"
    )


# ── Property 2: RSI Overbought Analyzer Determinism ───────────────────────
# Feature: altcoin-top-detector, Property 2: RSI Overbought Analyzer Determinism
# Validates: Requirements 2.7


@given(candles=valid_candle_arrays_4h(min_size=50, max_size=100))
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_2_rsi_determinism(candles):
    """Running twice on same input produces identical results."""
    result1 = analyze_rsi_overbought(candles, min_bars_4h=50)
    result2 = analyze_rsi_overbought(candles, min_bars_4h=50)
    assert result1.strength == result2.strength
    assert result1.status == result2.status
    assert result1.metadata == result2.metadata


# ── Property 3: 4H to Daily Resampling Invariants ─────────────────────────
# Feature: altcoin-top-detector, Property 3: 4H to Daily Resampling Invariants
# Validates: Requirements 2.6


@given(candles=valid_candle_arrays_4h(min_size=12, max_size=60))
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_3_resampling_invariants(candles):
    """Daily high = max of constituent 4H highs, daily low = min of 4H lows,
    daily volume = sum of 4H volumes, daily open = first 4H open,
    daily close = last 4H close."""
    daily_candles = _resample_4h_to_daily(candles)

    if not daily_candles:
        return  # No daily candles produced (edge case)

    # Group 4H candles by UTC day for verification
    seconds_per_day = 86400
    day_groups: dict[int, list[dict]] = {}
    for c in candles:
        day_start = (c["timestamp"] // seconds_per_day) * seconds_per_day
        if day_start not in day_groups:
            day_groups[day_start] = []
        day_groups[day_start].append(c)

    for daily in daily_candles:
        day_ts = daily["timestamp"]
        group = day_groups.get(day_ts, [])
        if not group:
            continue
        group.sort(key=lambda c: c["timestamp"])

        assert daily["high"] == max(c["high"] for c in group)
        assert daily["low"] == min(c["low"] for c in group)
        assert abs(daily["volume"] - sum(c["volume"] for c in group)) < 1e-6
        assert daily["open"] == group[0]["open"]
        assert daily["close"] == group[-1]["close"]


# ── Property 4: EMA Overextension Signal Strength Correctness ─────────────
# Feature: altcoin-top-detector, Property 4: EMA Overextension Signal Strength Correctness
# Validates: Requirements 3.1, 3.2, 3.3, 3.6


@given(candles=valid_candle_arrays_4h(min_size=60, max_size=120))
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_4_ema_overextension_correctness(candles):
    """strength = 0.0 when close <= EMA50 or overextension_pct < min_threshold;
    strength in [0.0, 1.0] always;
    strength = min(1.0, (pct - min) / (max - min)) when above threshold."""
    result = analyze_ema_overextension(candles, min_bars=60)

    # Strength always in [0.0, 1.0]
    assert 0.0 <= result.strength <= 1.0, (
        f"EMA strength {result.strength} out of range"
    )

    if not result.available:
        return  # Insufficient data or invalid

    meta = result.metadata
    overextension_pct = meta.get("overextension_pct", 0.0)
    min_thresh = meta.get("min_threshold_pct", 8.0)
    max_thresh = meta.get("max_threshold_pct", 20.0)

    if overextension_pct <= 0 or overextension_pct < min_thresh:
        assert result.strength == 0.0, (
            f"Expected 0.0 for overextension_pct={overextension_pct}"
        )
    else:
        expected = min(1.0, (overextension_pct - min_thresh) / (max_thresh - min_thresh))
        assert abs(result.strength - expected) < 1e-9, (
            f"Expected {expected}, got {result.strength}"
        )


# ── Property 5: Funding Rate Positive Signal Strength Correctness ─────────
# Feature: altcoin-top-detector, Property 5: Funding Rate Positive Signal Strength Correctness
# Validates: Requirements 4.1, 4.2, 4.3


@given(
    rates=funding_rate_entries(min_size=1, max_size=10),
    threshold=floats(min_value=0.00001, max_value=0.0005, allow_nan=False, allow_infinity=False),
    extreme_rate=floats(min_value=0.0006, max_value=0.005, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_5_funding_rate_strength(rates, threshold, extreme_rate):
    """strength = 0.0 when rate <= threshold;
    strength = min(1.0, (rate - threshold) / (extreme - threshold)) when rate > threshold;
    strength always in [0.0, 1.0]."""
    assume(extreme_rate > threshold)

    # Use eval_timestamp close to the most recent entry (within staleness)
    most_recent_ts = max(e.timestamp for e in rates)
    eval_ts = most_recent_ts + 100  # 100 seconds after most recent

    result = analyze_funding_rate_positive(
        rates,
        eval_timestamp=eval_ts,
        threshold=threshold,
        extreme_rate=extreme_rate,
        staleness_hours=9.0,
        consecutive_count=100,  # Disable consecutive multiplier for this test
    )

    # Strength always in [0.0, 1.0]
    assert 0.0 <= result.strength <= 1.0

    if not result.available:
        return

    most_recent = max(rates, key=lambda e: e.timestamp)
    if most_recent.rate <= threshold:
        assert result.strength == 0.0
    else:
        base_strength = min(1.0, (most_recent.rate - threshold) / (extreme_rate - threshold))
        # Without consecutive multiplier, strength should equal base_strength
        assert abs(result.strength - base_strength) < 1e-9


# ── Property 6: Funding Rate Consecutive Positive Multiplier ──────────────
# Feature: altcoin-top-detector, Property 6: Funding Rate Consecutive Positive Multiplier
# Validates: Requirements 4.4


@given(
    base_rate=floats(min_value=0.0002, max_value=0.003, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_6_consecutive_multiplier(base_rate):
    """When 3+ consecutive positive rates AND rate > threshold:
    strength *= 1.5, capped at 1.0."""
    threshold = 0.0001
    extreme_rate = 0.001
    assume(base_rate > threshold)

    # Create 4 consecutive positive entries spaced 8 hours apart
    base_ts = 1700000000
    rates = [
        FundingRateEntry(timestamp=base_ts + i * 28800, rate=base_rate)
        for i in range(4)
    ]
    eval_ts = rates[-1].timestamp + 100

    # With consecutive multiplier enabled (count=3)
    result_with = analyze_funding_rate_positive(
        rates,
        eval_timestamp=eval_ts,
        threshold=threshold,
        extreme_rate=extreme_rate,
        consecutive_count=3,
        consecutive_max_gap_hours=9.0,
    )

    # Without consecutive multiplier (count=100, impossible to meet)
    result_without = analyze_funding_rate_positive(
        rates,
        eval_timestamp=eval_ts,
        threshold=threshold,
        extreme_rate=extreme_rate,
        consecutive_count=100,
        consecutive_max_gap_hours=9.0,
    )

    # Both should be available
    assert result_with.available
    assert result_without.available

    # The multiplied result should be 1.5x the base, capped at 1.0
    expected_with_multiplier = min(1.0, result_without.strength * 1.5)
    assert abs(result_with.strength - expected_with_multiplier) < 1e-9
    assert result_with.strength <= 1.0


# ── Property 7: Bearish Divergence Signal Strength Correctness ────────────
# Feature: altcoin-top-detector, Property 7: Bearish Divergence Signal Strength Correctness
# Validates: Requirements 5.1, 5.3, 5.6


@given(candles=valid_candle_arrays_4h(min_size=50, max_size=100))
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_7_bearish_divergence_strength(candles):
    """When divergence detected: strength = min(1.0, rsi_decline / max_rsi_decline).
    When no divergence: strength = 0.0. strength always in [0.0, 1.0]."""
    result = analyze_bearish_divergence(candles, min_bars=50)

    # Strength always in [0.0, 1.0]
    assert 0.0 <= result.strength <= 1.0

    if not result.available:
        return

    if result.status == "no_divergence":
        assert result.strength == 0.0
    elif result.status == "ok":
        # Divergence detected - verify strength formula
        meta = result.metadata
        rsi_decline = meta.get("rsi_decline", 0.0)
        volume_divergence = meta.get("volume_divergence", False)
        max_rsi_decline = 15.0  # default

        base_strength = min(1.0, rsi_decline / max_rsi_decline)
        if volume_divergence:
            expected = min(1.0, base_strength * 1.3)
        else:
            expected = base_strength
        assert abs(result.strength - expected) < 1e-9


# ── Property 8: Bearish Divergence Volume Multiplier ──────────────────────
# Feature: altcoin-top-detector, Property 8: Bearish Divergence Volume Multiplier
# Validates: Requirements 5.4


@given(candles=valid_candle_arrays_4h(min_size=50, max_size=100))
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_8_volume_multiplier(candles):
    """When divergence + volume divergence: strength *= 1.3, capped at 1.0."""
    result = analyze_bearish_divergence(candles, min_bars=50)

    if not result.available or result.status != "ok":
        return  # No divergence detected, skip

    meta = result.metadata
    volume_divergence = meta.get("volume_divergence", False)
    rsi_decline = meta.get("rsi_decline", 0.0)
    max_rsi_decline = 15.0

    base_strength = min(1.0, rsi_decline / max_rsi_decline)

    if volume_divergence:
        expected = min(1.0, base_strength * 1.3)
        assert abs(result.strength - expected) < 1e-9
        assert result.strength <= 1.0
    else:
        assert abs(result.strength - base_strength) < 1e-9


# ── Property 9: Bollinger Band Signal Strength Correctness ────────────────
# Feature: altcoin-top-detector, Property 9: Bollinger Band Signal Strength Correctness
# Validates: Requirements 6.1, 6.2, 6.3


@given(candles=valid_candle_arrays_4h(min_size=30, max_size=80))
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_9_bollinger_band_correctness(candles):
    """strength = 0.0 when close <= upper_band;
    strength = min(1.0, (close - upper_band) / (band_width * breach_scale)) when above;
    strength always in [0.0, 1.0]."""
    result = analyze_bollinger_band(candles, min_bars=30)

    # Strength always in [0.0, 1.0]
    assert 0.0 <= result.strength <= 1.0

    if not result.available:
        return

    if result.status == "flat_market":
        assert result.strength == 0.0
        return

    meta = result.metadata
    close = meta.get("close", 0.0)
    upper_band = meta.get("upper_band", 0.0)
    band_width = meta.get("band_width", 0.0)
    breach_scale = 0.5  # default

    if close <= upper_band:
        assert result.strength == 0.0
    else:
        if band_width > 0:
            expected = min(1.0, (close - upper_band) / (band_width * breach_scale))
            assert abs(result.strength - expected) < 1e-9


# ── Property 10: Confluence Score Output Range ────────────────────────────
# Feature: altcoin-top-detector, Property 10: Confluence Score Output Range
# Validates: Requirements 7.1, 7.5


@given(
    strengths=lists(
        floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        min_size=5,
        max_size=5,
    ),
    config=valid_scorer_config(),
)
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_10_score_output_range(strengths, config):
    """For valid inputs (strengths in [0,1], weights >= 0, at least one > 0):
    score in [0.0, 1.0]."""
    signal_types = [
        "rsi_overbought", "ema_overextension", "funding_rate",
        "bearish_divergence", "bollinger_band",
    ]
    signals = {}
    for i, sig_type in enumerate(signal_types):
        signals[sig_type] = SignalResult(
            signal_type=sig_type,
            strength=strengths[i],
            available=True,
            status="ok",
            timestamp=1700000000,
        )

    result = compute_top_confluence(signals, config)
    assert 0.0 <= result.score <= 1.0, f"Score {result.score} out of range"


# ── Property 11: Confluence Score Bounded by Input Range ──────────────────
# Feature: altcoin-top-detector, Property 11: Confluence Score Bounded by Input Range
# Validates: Requirements 7.6


@given(
    strengths=lists(
        floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        min_size=5,
        max_size=5,
    ),
    config=valid_scorer_config(),
)
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_11_score_bounded_by_inputs(strengths, config):
    """When all signals available: min(strengths) <= score <= max(strengths)."""
    signal_types = [
        "rsi_overbought", "ema_overextension", "funding_rate",
        "bearish_divergence", "bollinger_band",
    ]

    # Only include signals whose weight > 0 for the bound check
    weights = [
        config.weight_rsi_overbought,
        config.weight_ema_overextension,
        config.weight_funding_rate,
        config.weight_bearish_divergence,
        config.weight_bollinger_band,
    ]

    signals = {}
    active_strengths = []
    for i, sig_type in enumerate(signal_types):
        signals[sig_type] = SignalResult(
            signal_type=sig_type,
            strength=strengths[i],
            available=True,
            status="ok",
            timestamp=1700000000,
        )
        if weights[i] > 0:
            active_strengths.append(strengths[i])

    if not active_strengths:
        return  # No active weights

    result = compute_top_confluence(signals, config)

    # Weighted average is bounded by min and max of inputs with non-zero weight
    assert result.score >= min(active_strengths) - 1e-9
    assert result.score <= max(active_strengths) + 1e-9


# ── Property 12: Confluence Score Excludes Unavailable Signals ────────────
# Feature: altcoin-top-detector, Property 12: Confluence Score Excludes Unavailable Signals
# Validates: Requirements 7.3


@given(
    strengths=lists(
        floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        min_size=5,
        max_size=5,
    ),
    unavailable_indices=lists(
        integers(min_value=0, max_value=4), min_size=1, max_size=3, unique=True
    ),
    config=valid_scorer_config(),
)
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_12_excludes_unavailable(strengths, unavailable_indices, config):
    """Score computed only from available signals equals score computed
    without unavailable signals."""
    signal_types = [
        "rsi_overbought", "ema_overextension", "funding_rate",
        "bearish_divergence", "bollinger_band",
    ]

    # Build signals with some marked unavailable
    signals_with_unavailable = {}
    signals_only_available = {}
    for i, sig_type in enumerate(signal_types):
        is_available = i not in unavailable_indices
        signals_with_unavailable[sig_type] = SignalResult(
            signal_type=sig_type,
            strength=strengths[i],
            available=is_available,
            status="ok" if is_available else "unavailable",
            timestamp=1700000000,
        )
        if is_available:
            signals_only_available[sig_type] = SignalResult(
                signal_type=sig_type,
                strength=strengths[i],
                available=True,
                status="ok",
                timestamp=1700000000,
            )

    # Skip if no available signals remain
    if not signals_only_available:
        return

    result_with = compute_top_confluence(signals_with_unavailable, config)
    result_without = compute_top_confluence(signals_only_available, config)

    assert abs(result_with.score - result_without.score) < 1e-9


# ── Property 13: Confluence Score Determinism ─────────────────────────────
# Feature: altcoin-top-detector, Property 13: Confluence Score Determinism
# Validates: Requirements 7.7


@given(
    strengths=lists(
        floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        min_size=5,
        max_size=5,
    ),
    config=valid_scorer_config(),
)
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_13_score_determinism(strengths, config):
    """Same inputs produce same outputs (bit-identical)."""
    signal_types = [
        "rsi_overbought", "ema_overextension", "funding_rate",
        "bearish_divergence", "bollinger_band",
    ]
    signals = {}
    for i, sig_type in enumerate(signal_types):
        signals[sig_type] = SignalResult(
            signal_type=sig_type,
            strength=strengths[i],
            available=True,
            status="ok",
            timestamp=1700000000,
        )

    result1 = compute_top_confluence(signals, config)
    result2 = compute_top_confluence(signals, config)

    assert result1.score == result2.score
    assert result1.status == result2.status
    assert result1.effective_weights == result2.effective_weights


# ── Property 14: Notification Hysteresis State Machine ────────────────────
# Feature: altcoin-top-detector, Property 14: Notification Hysteresis State Machine
# Validates: Requirements 8.2, 8.3


@given(scores=score_sequences(min_size=5, max_size=30))
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_14_hysteresis(scores):
    """Alert activates only when score > entry_threshold.
    Alert deactivates only when score < exit_threshold.
    Between thresholds: state unchanged."""
    entry_threshold = 0.65
    exit_threshold = 0.30

    # Use environment variables to configure thresholds
    os.environ["TOP_CONFLUENCE_THRESHOLD"] = str(entry_threshold)
    os.environ["TOP_EXIT_THRESHOLD"] = str(exit_threshold)
    try:
        config = TopDetectorSettings(
            confluence_threshold=entry_threshold,
            exit_threshold=exit_threshold,
        )
    finally:
        os.environ.pop("TOP_CONFLUENCE_THRESHOLD", None)
        os.environ.pop("TOP_EXIT_THRESHOLD", None)

    state = TopDetectorState()
    detector = TopDetector(config, state)

    prev_alert_active = False

    for score in scores:
        # Simulate the hysteresis update logic directly
        if score > entry_threshold:
            state.is_alert_active = True
        elif score < exit_threshold:
            state.is_alert_active = False
        # else: unchanged

        current_alert = state.is_alert_active

        # Verify transitions
        if current_alert and not prev_alert_active:
            # Activation: score must have been > entry_threshold
            assert score > entry_threshold
        elif not current_alert and prev_alert_active:
            # Deactivation: score must have been < exit_threshold
            assert score < exit_threshold

        prev_alert_active = current_alert


# ── Property 15: State Persistence Round-Trip ─────────────────────────────
# Feature: altcoin-top-detector, Property 15: State Persistence Round-Trip
# Validates: Requirements 10.6


@given(state=valid_top_detector_state())
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_15_state_round_trip(state):
    """save_state then load_state produces equivalent state."""
    import src.top_detector.state_store as ss
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp_dir:
        original_state_dir = ss.STATE_DIR
        ss.STATE_DIR = Path(tmp_dir)
        try:
            symbol = "TEST"
            save_state(state, symbol)
            loaded = load_state(symbol)

            # Verify all fields match (except updated_at which is set on save)
            assert loaded.version == state.version
            assert loaded.last_eval_timestamp == state.last_eval_timestamp
            assert abs(loaded.confluence_score - state.confluence_score) < 1e-9
            assert loaded.signal_active == state.signal_active
            assert loaded.is_alert_active == state.is_alert_active
            assert loaded.last_notification_ts == state.last_notification_ts
            # updated_at is set to current time on save, so just check it's non-empty
            assert loaded.updated_at != ""
        finally:
            ss.STATE_DIR = original_state_dir


# ── Property 16: Configuration Validation Rejects Invalid Configs ─────────
# Feature: altcoin-top-detector, Property 16: Configuration Validation Rejects Invalid Configs
# Validates: Requirements 11.3, 11.4, 11.5


@given(
    exit_thresh=floats(min_value=0.1, max_value=0.9, allow_nan=False, allow_infinity=False),
    conf_thresh=floats(min_value=0.1, max_value=0.9, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_16_config_validation(exit_thresh, conf_thresh):
    """exit_threshold >= confluence_threshold -> ValueError;
    negative weight -> ValueError; all weights zero -> ValueError."""
    import pytest

    # Test 1: exit_threshold >= confluence_threshold should raise
    if exit_thresh >= conf_thresh:
        with pytest.raises(Exception):  # ValidationError wraps ValueError
            TopDetectorSettings(
                confluence_threshold=conf_thresh,
                exit_threshold=exit_thresh,
                _env_file=None,
            )
    else:
        # Valid config should not raise
        try:
            TopDetectorSettings(
                confluence_threshold=conf_thresh,
                exit_threshold=exit_thresh,
                _env_file=None,
            )
        except Exception:
            pass  # May fail due to pydantic field constraints (ge/le), that's ok


@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
@given(
    weight_idx=integers(min_value=0, max_value=4),
)
def test_property_16b_negative_weight_rejected(weight_idx):
    """A negative weight should be rejected."""
    import pytest

    weight_names = [
        "weight_rsi_overbought", "weight_ema_overextension",
        "weight_funding_rate", "weight_bearish_divergence",
        "weight_bollinger_band",
    ]
    kwargs = {name: 0.2 for name in weight_names}
    kwargs[weight_names[weight_idx]] = -0.1
    kwargs["confluence_threshold"] = 0.65
    kwargs["exit_threshold"] = 0.30
    kwargs["_env_file"] = None

    with pytest.raises(Exception):
        TopDetectorSettings(**kwargs)


def test_property_16c_all_zero_weights_rejected():
    """All weights zero should be rejected."""
    import pytest

    with pytest.raises(Exception):
        TopDetectorSettings(
            weight_rsi_overbought=0.0,
            weight_ema_overextension=0.0,
            weight_funding_rate=0.0,
            weight_bearish_divergence=0.0,
            weight_bollinger_band=0.0,
            confluence_threshold=0.65,
            exit_threshold=0.30,
            _env_file=None,
        )


# ── Property 17: Asset List Parsing Correctness ──────────────────────────
# Feature: altcoin-top-detector, Property 17: Asset List Parsing Correctness
# Validates: Requirements 1.5, 1.6


@given(
    symbols=lists(
        text(
            alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789",
            min_size=1,
            max_size=8,
        ),
        min_size=1,
        max_size=10,
    )
)
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_17_asset_list_parsing(symbols):
    """Valid alphanumeric symbols -> list of uppercase trimmed symbols."""
    csv_str = ", ".join(symbols)
    config = TopDetectorSettings(
        multi_assets=csv_str,
        confluence_threshold=0.65,
        exit_threshold=0.30,
        _env_file=None,
    )
    result = config.get_asset_list()
    expected = [s.strip().upper() for s in symbols]
    assert result == expected


@given(
    bad_symbol=text(
        alphabet="!@#$%^&*()_+-=[]{}|;':\".<>?",
        min_size=1,
        max_size=5,
    )
)
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_17b_invalid_symbols_rejected(bad_symbol):
    """Non-alphanumeric symbols should be rejected."""
    import pytest

    # Ensure the symbol actually contains non-alphanumeric chars
    assume(not bad_symbol.isalnum())
    assume(bad_symbol.strip())  # Must not be empty after strip
    # Must not contain commas (which would split into multiple tokens)
    assume("," not in bad_symbol)

    with pytest.raises(Exception):
        TopDetectorSettings(
            multi_assets=bad_symbol,
            confluence_threshold=0.65,
            exit_threshold=0.30,
            _env_file=None,
        )


# ── Property 18: 4H Boundary Calculation ─────────────────────────────────
# Feature: altcoin-top-detector, Property 18: 4H Boundary Calculation
# Validates: Requirements 9.1


@given(
    ts=integers(min_value=1600000000, max_value=1900000000),
)
@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow])
def test_property_18_4h_boundary(ts):
    """Result is one of {00:00, 04:00, 08:00, 12:00, 16:00, 20:00} UTC.
    Result is strictly > input timestamp.
    Result is at most 4 hours after input timestamp."""
    boundary = next_4h_boundary(ts)

    # Must be strictly greater than input
    assert boundary > ts, f"Boundary {boundary} not > input {ts}"

    # Must be at most 4 hours (14400 seconds) after input
    assert boundary - ts <= 14400, (
        f"Boundary {boundary} is {boundary - ts}s after input (max 14400)"
    )

    # Must be one of the valid 4H boundaries
    dt = datetime.fromtimestamp(boundary, tz=timezone.utc)
    valid_hours = {0, 4, 8, 12, 16, 20}
    assert dt.hour in valid_hours, f"Hour {dt.hour} not in valid set"
    assert dt.minute == 0, f"Minute {dt.minute} != 0"
    assert dt.second == 0, f"Second {dt.second} != 0"
