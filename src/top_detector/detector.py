"""TopDetector — single-asset orchestrator for the Altcoin Top Detector.

Runs all 5 signal analyzers (RSI overbought, EMA overextension, funding rate
positive, bearish divergence, Bollinger Band) on pre-fetched data and computes
the confluence score. Implements hysteresis-based alert logic.

This module is the top-detector equivalent of ``src/bottom_detector/detector.py``.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from src.bottom_detector.models import FundingRateEntry, SignalResult
from src.top_detector.config import TopDetectorSettings
from src.top_detector.models import ConfluenceResult, TopDetectorState, TopScorerConfig
from src.top_detector.scorer import compute_top_confluence

logger = logging.getLogger(__name__)


class TopDetector:
    """Orchestrates signal evaluation and confluence scoring for top detection.

    Accepts pre-fetched data (candles, funding rates) and runs all analyzers,
    computes the confluence score, and provides hysteresis-based alert decisions.

    Parameters
    ----------
    config : TopDetectorSettings
        Full configuration including thresholds, weights, and analyzer params.
    state : TopDetectorState
        Current persisted state (loaded from disk or fresh).
    """

    def __init__(self, config: TopDetectorSettings, state: TopDetectorState) -> None:
        self._config = config
        self._state = state

    @property
    def config(self) -> TopDetectorSettings:
        """Access the detector configuration."""
        return self._config

    @property
    def state(self) -> TopDetectorState:
        """Access the current detector state."""
        return self._state

    def evaluate(
        self,
        candles_4h: list[dict],
        funding_rates: list[FundingRateEntry] | None,
        eval_timestamp: int,
    ) -> ConfluenceResult:
        """Run all 5 analyzers with provided data and compute confluence score.

        Data fetching is separated from analysis — this method accepts
        pre-fetched data and performs pure computation only.

        Parameters
        ----------
        candles_4h : list[dict]
            4-hour OHLCV candles for RSI, EMA, divergence, and Bollinger analysis.
        funding_rates : list[FundingRateEntry] | None
            Funding rate entries, or None if unavailable.
        eval_timestamp : int
            Unix timestamp of the evaluation moment.

        Returns
        -------
        ConfluenceResult
            The computed confluence score with signal details.
        """
        cfg = self._config

        # --- Run RSI Overbought Analyzer ---
        rsi_result = self._run_rsi_overbought(candles_4h, eval_timestamp)

        # --- Run EMA Overextension Analyzer ---
        ema_result = self._run_ema_overextension(candles_4h, eval_timestamp)

        # --- Run Funding Rate Positive Analyzer ---
        funding_result = self._run_funding_rate(funding_rates, eval_timestamp)

        # --- Run Bearish Divergence Analyzer ---
        divergence_result = self._run_bearish_divergence(candles_4h, eval_timestamp)

        # --- Run Bollinger Band Analyzer ---
        bollinger_result = self._run_bollinger_band(candles_4h, eval_timestamp)

        # --- Compute Confluence Score ---
        signals: dict[str, SignalResult] = {
            "rsi_overbought": rsi_result,
            "ema_overextension": ema_result,
            "funding_rate": funding_result,
            "bearish_divergence": divergence_result,
            "bollinger_band": bollinger_result,
        }

        scorer_config = TopScorerConfig(
            weight_rsi_overbought=cfg.weight_rsi_overbought,
            weight_ema_overextension=cfg.weight_ema_overextension,
            weight_funding_rate=cfg.weight_funding_rate,
            weight_bearish_divergence=cfg.weight_bearish_divergence,
            weight_bollinger_band=cfg.weight_bollinger_band,
        )

        result = compute_top_confluence(signals, scorer_config)

        # --- Update state ---
        self._state.last_eval_timestamp = eval_timestamp
        self._state.confluence_score = result.score
        self._state.signal_active = {
            signal_type: sig.available and sig.strength > 0.0
            for signal_type, sig in signals.items()
        }

        # Update hysteresis state
        self._update_alert_active(result)

        # --- Log unavailable signals at WARNING level ---
        for signal_type, sig in signals.items():
            if not sig.available:
                reason = sig.metadata.get("reason", sig.status) if sig.metadata else sig.status
                reason_str = str(reason)[:200]
                logger.warning(
                    "Signal unavailable: %s — %s",
                    signal_type,
                    reason_str,
                )

        # --- Log per-signal breakdown at DEBUG level ---
        logger.debug(
            "Signal breakdown: rsi=%.3f ema=%.3f funding=%.3f div=%.3f bb=%.3f → score=%.3f",
            rsi_result.strength,
            ema_result.strength,
            funding_result.strength if funding_result.available else float("nan"),
            divergence_result.strength,
            bollinger_result.strength,
            result.score,
        )

        # --- Log evaluation summary at INFO level ---
        available_count = sum(1 for sig in signals.values() if sig.available)
        total_count = len(signals)
        eval_utc = datetime.fromtimestamp(eval_timestamp, tz=timezone.utc).isoformat()

        logger.info(
            "Top evaluation complete: timestamp=%s confluence_score=%.3f "
            "available=%d/%d alert_active=%s",
            eval_utc,
            result.score,
            available_count,
            total_count,
            self._state.is_alert_active,
        )

        return result

    def is_alert_triggered(self, result: ConfluenceResult) -> bool:
        """Determine whether an alert should be triggered.

        Implements hysteresis logic:
        - Alert becomes active when score crosses ABOVE confluence_threshold.
        - Alert remains active until score drops BELOW exit_threshold.
        - While score is between exit_threshold and confluence_threshold,
          the alert-active state remains unchanged from its previous value.

        Parameters
        ----------
        result : ConfluenceResult
            The most recent confluence evaluation result.

        Returns
        -------
        bool
            True if the alert is currently active.
        """
        return self._state.is_alert_active

    # ── Private helpers ───────────────────────────────────────────────

    def _update_alert_active(self, result: ConfluenceResult) -> None:
        """Update the hysteresis alert-active state based on the new score.

        Transition rules:
        - If score > confluence_threshold → alert becomes active
        - If score < exit_threshold → alert becomes inactive
        - If score is between thresholds → state unchanged
        """
        score = result.score
        entry = self._config.confluence_threshold
        exit_ = self._config.exit_threshold

        if score > entry:
            self._state.is_alert_active = True
        elif score < exit_:
            self._state.is_alert_active = False
        # else: score is between exit and entry — state unchanged

    def _run_rsi_overbought(
        self, candles_4h: list[dict], eval_timestamp: int
    ) -> SignalResult:
        """Run the RSI overbought analyzer, handling import errors gracefully."""
        try:
            from src.top_detector.analyzers.rsi_overbought import analyze_rsi_overbought

            return analyze_rsi_overbought(
                candles_4h,
                rsi_period=14,
                threshold_4h=self._config.rsi_threshold_4h,
                threshold_daily=self._config.rsi_threshold_daily,
                threshold_weekly=self._config.rsi_threshold_weekly,
                min_bars_4h=50,
            )
        except ImportError:
            return SignalResult(
                signal_type="rsi_overbought",
                strength=0.0,
                available=False,
                status="unavailable",
                timestamp=eval_timestamp,
                metadata={"reason": "analyzer_not_implemented"},
            )

    def _run_ema_overextension(
        self, candles_4h: list[dict], eval_timestamp: int
    ) -> SignalResult:
        """Run the EMA overextension analyzer, handling import errors gracefully."""
        try:
            from src.top_detector.analyzers.ema_overextension import (
                analyze_ema_overextension,
            )

            return analyze_ema_overextension(
                candles_4h,
                ema_period=50,
                min_threshold_pct=self._config.ema_min_threshold_pct,
                max_threshold_pct=self._config.ema_max_threshold_pct,
                min_bars=60,
            )
        except ImportError:
            return SignalResult(
                signal_type="ema_overextension",
                strength=0.0,
                available=False,
                status="unavailable",
                timestamp=eval_timestamp,
                metadata={"reason": "analyzer_not_implemented"},
            )

    def _run_funding_rate(
        self, funding_rates: list[FundingRateEntry] | None, eval_timestamp: int
    ) -> SignalResult:
        """Run the funding rate positive analyzer, handling import errors gracefully."""
        if funding_rates is None:
            return SignalResult(
                signal_type="funding_rate",
                strength=0.0,
                available=False,
                status="unavailable",
                timestamp=eval_timestamp,
                metadata={"reason": "no_data_provided"},
            )

        try:
            from src.top_detector.analyzers.funding_positive import (
                analyze_funding_rate_positive,
            )

            return analyze_funding_rate_positive(
                funding_rates,
                eval_timestamp=eval_timestamp,
                threshold=self._config.fund_threshold,
                extreme_rate=self._config.fund_extreme_rate,
                staleness_hours=self._config.fund_staleness_hours,
            )
        except ImportError:
            return SignalResult(
                signal_type="funding_rate",
                strength=0.0,
                available=False,
                status="unavailable",
                timestamp=eval_timestamp,
                metadata={"reason": "analyzer_not_implemented"},
            )

    def _run_bearish_divergence(
        self, candles_4h: list[dict], eval_timestamp: int
    ) -> SignalResult:
        """Run the bearish divergence analyzer, handling import errors gracefully."""
        try:
            from src.top_detector.analyzers.bearish_divergence import (
                analyze_bearish_divergence,
            )

            return analyze_bearish_divergence(
                candles_4h,
                rsi_period=14,
                pivot_lookback=self._config.divergence_pivot_lookback,
                divergence_window=self._config.divergence_window,
                max_rsi_decline=self._config.divergence_max_rsi_decline,
                min_bars=50,
            )
        except ImportError:
            return SignalResult(
                signal_type="bearish_divergence",
                strength=0.0,
                available=False,
                status="unavailable",
                timestamp=eval_timestamp,
                metadata={"reason": "analyzer_not_implemented"},
            )

    def _run_bollinger_band(
        self, candles_4h: list[dict], eval_timestamp: int
    ) -> SignalResult:
        """Run the Bollinger Band analyzer, handling import errors gracefully."""
        try:
            from src.top_detector.analyzers.bollinger_band import (
                analyze_bollinger_band,
            )

            return analyze_bollinger_band(
                candles_4h,
                period=self._config.bb_period,
                std_multiplier=self._config.bb_std_multiplier,
                breach_scale=self._config.bb_breach_scale,
                min_bars=30,
            )
        except ImportError:
            return SignalResult(
                signal_type="bollinger_band",
                strength=0.0,
                available=False,
                status="unavailable",
                timestamp=eval_timestamp,
                metadata={"reason": "analyzer_not_implemented"},
            )
