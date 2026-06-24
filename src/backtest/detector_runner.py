"""Sliding Window Detector Runner for Backtesting.

Core backtest execution engine that runs Top Detector or Bottom Detector
analyzers on historical candle data via a sliding window approach.

This module directly imports and invokes existing analyzer pure functions
from src/top_detector/ and src/bottom_detector/ — no logic duplication.
The output is deterministic: identical inputs always produce identical results.
"""

from __future__ import annotations

import bisect
import logging
from typing import Any

from src.backtest.data_models import AlertEvent, CandleData, FundingData
from src.bottom_detector.models import FundingRateEntry, SignalResult

logger = logging.getLogger(__name__)

# ── Top Detector Analyzers ────────────────────────────────────────────────
from src.top_detector.analyzers.rsi_overbought import analyze_rsi_overbought
from src.top_detector.analyzers.ema_overextension import analyze_ema_overextension
from src.top_detector.analyzers.funding_positive import analyze_funding_rate_positive
from src.top_detector.analyzers.bearish_divergence import analyze_bearish_divergence
from src.top_detector.analyzers.bollinger_band import analyze_bollinger_band
from src.top_detector.models import TopScorerConfig
from src.top_detector.scorer import compute_top_confluence

# ── Bottom Detector Analyzers ─────────────────────────────────────────────
from src.bottom_detector.analyzers.volume import analyze_volume
from src.bottom_detector.analyzers.mtf_rsi import analyze_mtf_rsi
from src.bottom_detector.analyzers.funding import analyze_funding_rate
from src.bottom_detector.analyzers.exchange_flow import analyze_exchange_flow
from src.bottom_detector.models import ScorerConfig
from src.bottom_detector.scorer import compute_confluence


# ── Signal weight field mappings ──────────────────────────────────────────

TOP_SIGNAL_TYPES = [
    "rsi_overbought",
    "ema_overextension",
    "funding_rate",
    "bearish_divergence",
    "bollinger_band",
]

BOTTOM_SIGNAL_TYPES = [
    "volume",
    "mtf_rsi",
    "funding_rate",
    "exchange_flow",
]


def run_sliding_window(
    candles: list[CandleData],
    funding_rates: list[FundingData] | None,
    detector_type: str,
    confluence_threshold: float,
    exit_threshold: float,
    weights: dict[str, float],
    warmup_bars: int,
) -> list[AlertEvent]:
    """Run detector over historical candle data using a sliding window.

    Pure function — deterministic output for identical inputs.

    Parameters
    ----------
    candles : list[CandleData]
        Historical 4H candle data (timestamps in Unix milliseconds).
    funding_rates : list[FundingData] | None
        Historical funding rate data, or None if unavailable.
    detector_type : str
        "top" or "bottom" — which detector to run.
    confluence_threshold : float
        Score threshold to trigger an alert (entry).
    exit_threshold : float
        Score threshold to close an active alert (exit).
    weights : dict[str, float]
        Signal weights keyed by signal type name.
    warmup_bars : int
        Number of initial bars to skip before starting evaluation.

    Returns
    -------
    list[AlertEvent]
        List of alert events detected during the sliding window run.
    """
    if not candles:
        return []

    if warmup_bars >= len(candles):
        logger.warning(
            "warmup_bars (%d) >= total candles (%d), no evaluation possible.",
            warmup_bars,
            len(candles),
        )
        return []

    alerts: list[AlertEvent] = []
    active_alert: AlertEvent | None = None
    prev_score: float = 0.0

    # Pre-convert ALL candles to dict format ONCE (avoid O(n²) re-conversion)
    all_candle_dicts = _candles_to_dicts(candles)

    # Maximum window size for analyzers — they only need recent history
    # RSI needs ~14 bars, EMA needs ~60, Bollinger ~30. Use 200 as safe max.
    _MAX_ANALYZER_WINDOW = 200

    # Pre-convert funding rates to FundingRateEntry format (Unix seconds)
    funding_entries: list[FundingRateEntry] | None = None
    _funding_timestamps: list[int] = []
    if funding_rates is not None and len(funding_rates) > 0:
        funding_entries = [
            FundingRateEntry(
                timestamp=fr.timestamp // 1000,  # ms -> seconds
                rate=fr.funding_rate,
            )
            for fr in funding_rates
        ]
        # Sort by timestamp for binary search
        funding_entries.sort(key=lambda x: x.timestamp)
        # Pre-compute timestamp list for binary search
        _funding_timestamps = [fr.timestamp for fr in funding_entries]

    for i in range(warmup_bars, len(candles)):
        # Use pre-converted candle dicts — only pass last _MAX_ANALYZER_WINDOW candles
        # Analyzers only need recent history for indicator calculation
        window_start = max(0, i + 1 - _MAX_ANALYZER_WINDOW)
        candle_dicts = all_candle_dicts[window_start: i + 1]

        # Current candle timestamp in seconds (for eval_timestamp)
        eval_timestamp = candles[i].timestamp // 1000

        # Get relevant funding rate entries up to current timestamp
        # Use binary search instead of linear scan
        funding_window: list[FundingRateEntry] | None = None
        if funding_entries is not None:
            # Binary search for the rightmost entry <= eval_timestamp
            idx = bisect.bisect_right(_funding_timestamps, eval_timestamp)
            if idx > 0:
                # Only pass last 100 funding entries (analyzers don't need full history)
                start_idx = max(0, idx - 100)
                funding_window = funding_entries[start_idx:idx]
            else:
                funding_window = None

        # Compute confluence score
        score, signal_strengths = _compute_score(
            detector_type=detector_type,
            candle_dicts=candle_dicts,
            funding_window=funding_window,
            eval_timestamp=eval_timestamp,
            weights=weights,
        )

        # Alert trigger logic: score crosses above confluence_threshold
        # from previous score at or below threshold
        if (
            active_alert is None
            and score > confluence_threshold
            and prev_score <= confluence_threshold
        ):
            active_alert = AlertEvent(
                timestamp=candles[i].timestamp,
                asset="",  # Asset is set by the caller
                direction=detector_type,
                confluence_score=score,
                signal_strengths=signal_strengths,
                entry_price=candles[i].close,
            )

        # Alert exit logic: score drops below exit_threshold after alert is active
        elif active_alert is not None and score < exit_threshold:
            active_alert.exit_timestamp = candles[i].timestamp
            active_alert.exit_price = candles[i].close
            alerts.append(active_alert)
            active_alert = None

        prev_score = score

    # If there's still an active alert at the end, record it without exit
    if active_alert is not None:
        alerts.append(active_alert)

    return alerts


def _candles_to_dicts(candles: list[CandleData]) -> list[dict[str, Any]]:
    """Convert CandleData list to list of dicts in analyzer-expected format.

    Analyzers expect timestamps in Unix seconds. CandleData stores
    timestamps in Unix milliseconds, so we convert here.
    """
    return [
        {
            "timestamp": c.timestamp // 1000,  # ms -> seconds
            "open": c.open,
            "high": c.high,
            "low": c.low,
            "close": c.close,
            "volume": c.volume,
        }
        for c in candles
    ]


def _compute_score(
    detector_type: str,
    candle_dicts: list[dict[str, Any]],
    funding_window: list[FundingRateEntry] | None,
    eval_timestamp: int,
    weights: dict[str, float],
) -> tuple[float, dict[str, float]]:
    """Compute confluence score using the appropriate detector's analyzers and scorer.

    Returns
    -------
    tuple[float, dict[str, float]]
        (confluence_score, signal_strengths_dict)
    """
    if detector_type == "top":
        return _compute_top_score(candle_dicts, funding_window, eval_timestamp, weights)
    elif detector_type == "bottom":
        return _compute_bottom_score(candle_dicts, funding_window, eval_timestamp, weights)
    else:
        raise ValueError(f"Invalid detector_type: {detector_type!r}. Must be 'top' or 'bottom'.")


def _compute_top_score(
    candle_dicts: list[dict[str, Any]],
    funding_window: list[FundingRateEntry] | None,
    eval_timestamp: int,
    weights: dict[str, float],
) -> tuple[float, dict[str, float]]:
    """Run all top detector analyzers and compute confluence score."""

    # Run RSI Overbought
    rsi_result = analyze_rsi_overbought(candle_dicts, min_bars_4h=50)

    # Run EMA Overextension
    ema_result = analyze_ema_overextension(candle_dicts, min_bars=60)

    # Run Funding Rate Positive
    if funding_window is not None:
        funding_result = analyze_funding_rate_positive(
            funding_window, eval_timestamp=eval_timestamp
        )
    else:
        funding_result = SignalResult(
            signal_type="funding_rate",
            strength=0.0,
            available=False,
            status="unavailable",
            timestamp=eval_timestamp,
            metadata={"reason": "no_data_provided"},
        )

    # Run Bearish Divergence
    divergence_result = analyze_bearish_divergence(candle_dicts, min_bars=50)

    # Run Bollinger Band
    bollinger_result = analyze_bollinger_band(candle_dicts, min_bars=30)

    # Build signals dict
    signals: dict[str, SignalResult] = {
        "rsi_overbought": rsi_result,
        "ema_overextension": ema_result,
        "funding_rate": funding_result,
        "bearish_divergence": divergence_result,
        "bollinger_band": bollinger_result,
    }

    # Build scorer config from weights
    scorer_config = TopScorerConfig(
        weight_rsi_overbought=weights.get("rsi_overbought", 0.25),
        weight_ema_overextension=weights.get("ema_overextension", 0.25),
        weight_funding_rate=weights.get("funding_rate", 0.20),
        weight_bearish_divergence=weights.get("bearish_divergence", 0.15),
        weight_bollinger_band=weights.get("bollinger_band", 0.15),
    )

    # Compute confluence
    result = compute_top_confluence(signals, scorer_config)

    # Extract signal strengths
    signal_strengths: dict[str, float] = {
        signal_type: sig.strength for signal_type, sig in signals.items()
    }

    return result.score, signal_strengths


def _compute_bottom_score(
    candle_dicts: list[dict[str, Any]],
    funding_window: list[FundingRateEntry] | None,
    eval_timestamp: int,
    weights: dict[str, float],
) -> tuple[float, dict[str, float]]:
    """Run all bottom detector analyzers and compute confluence score."""

    # Run Volume Analyzer
    volume_result = analyze_volume(candle_dicts)

    # Run MTF RSI Analyzer
    mtf_rsi_result = analyze_mtf_rsi(candle_dicts, eval_timestamp=eval_timestamp)

    # Run Funding Rate Analyzer
    if funding_window is not None:
        funding_result = analyze_funding_rate(
            funding_window, eval_timestamp=eval_timestamp
        )
    else:
        funding_result = SignalResult(
            signal_type="funding_rate",
            strength=0.0,
            available=False,
            status="unavailable",
            timestamp=eval_timestamp,
            metadata={"reason": "no_data_provided"},
        )

    # Run Exchange Flow Analyzer — not available in backtest (no historical data)
    # Mark as unavailable so scorer redistributes weights
    exchange_flow_result = SignalResult(
        signal_type="exchange_flow",
        strength=0.0,
        available=False,
        status="unavailable",
        timestamp=eval_timestamp,
        metadata={"reason": "no_exchange_flow_data_in_backtest"},
    )

    # Build signals dict
    signals: dict[str, SignalResult] = {
        "volume": volume_result,
        "mtf_rsi": mtf_rsi_result,
        "funding_rate": funding_result,
        "exchange_flow": exchange_flow_result,
    }

    # Build scorer config from weights
    scorer_config = ScorerConfig(
        weight_volume=weights.get("volume", 0.25),
        weight_mtf_rsi=weights.get("mtf_rsi", 0.35),
        weight_funding_rate=weights.get("funding_rate", 0.20),
        weight_exchange_flow=weights.get("exchange_flow", 0.20),
    )

    # Compute confluence
    result = compute_confluence(signals, scorer_config)

    # Extract signal strengths
    signal_strengths: dict[str, float] = {
        signal_type: sig.strength for signal_type, sig in signals.items()
    }

    return result.score, signal_strengths
