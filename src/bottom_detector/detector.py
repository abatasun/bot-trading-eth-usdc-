"""Bottom Detector orchestrator.

Coordinates signal evaluation across all analyzers, computes the confluence
score, and implements hysteresis-based buy logic. Data fetching is separated
from analysis — fetched data is passed as arguments to evaluate().

The detector NEVER emits sell actions (buy-only). When emergency_stopped is
set, should_buy() always returns False regardless of confluence score.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from src.bottom_detector.analyzers.exchange_flow import analyze_exchange_flow
from src.bottom_detector.analyzers.funding import analyze_funding_rate
from src.bottom_detector.analyzers.mtf_rsi import analyze_mtf_rsi
from src.bottom_detector.analyzers.volume import analyze_volume
from src.bottom_detector.config import BottomDetectorSettings
from src.bottom_detector.models import (
    ConfluenceResult,
    DetectorState,
    FlowEntry,
    FundingRateEntry,
    ScorerConfig,
    SignalResult,
)
from src.bottom_detector.scorer import compute_confluence

logger = logging.getLogger(__name__)


class BottomDetector:
    """Orchestrates signal evaluation and confluence scoring.

    Accepts pre-fetched data (candles, funding rates, exchange flows) and
    runs all analyzers, computes the confluence score, and provides
    hysteresis-based buy/no-buy decisions.

    Parameters
    ----------
    config : BottomDetectorSettings
        Full configuration including thresholds, weights, and analyzer params.
    state : DetectorState
        Current persisted state (loaded from disk or fresh).
    """

    def __init__(self, config: BottomDetectorSettings, state: DetectorState) -> None:
        self._config = config
        self._state = state

    @property
    def config(self) -> BottomDetectorSettings:
        """Access the detector configuration."""
        return self._config

    @property
    def state(self) -> DetectorState:
        """Access the current detector state."""
        return self._state

    def evaluate(
        self,
        candles_4h: list[dict],
        funding_rates: list[FundingRateEntry] | None,
        exchange_flows: list[FlowEntry] | None,
        eval_timestamp: int,
    ) -> ConfluenceResult:
        """Run all analyzers with provided data and compute confluence score.

        Data fetching is separated from analysis — this method accepts
        pre-fetched data and performs pure computation only.

        Parameters
        ----------
        candles_4h : list[dict]
            4-hour OHLCV candles for volume and MTF RSI analysis.
        funding_rates : list[FundingRateEntry] | None
            Funding rate entries, or None if unavailable.
        exchange_flows : list[FlowEntry] | None
            Exchange flow entries, or None if unavailable.
        eval_timestamp : int
            Unix timestamp of the evaluation moment.

        Returns
        -------
        ConfluenceResult
            The computed confluence score with signal details.
        """
        cfg = self._config

        # --- Run Volume Analyzer ---
        volume_result = analyze_volume(
            candles_4h,
            volume_ma_period=cfg.vol_ma_period,
            price_range_period=cfg.vol_range_period,
            volume_threshold=cfg.vol_threshold,
            volume_max_ratio=cfg.vol_max_ratio,
            price_percentile_max=cfg.vol_price_percentile_max,
        )

        # --- Run MTF RSI Analyzer ---
        mtf_rsi_result = analyze_mtf_rsi(
            candles_4h,
            alignment_window_days=cfg.mtf_alignment_window_days,
            eval_timestamp=eval_timestamp,
        )

        # --- Run Funding Rate Analyzer ---
        if funding_rates is not None:
            funding_result = analyze_funding_rate(
                funding_rates,
                eval_timestamp=eval_timestamp,
                threshold=cfg.fund_threshold,
                extreme_rate=cfg.fund_extreme_rate,
                staleness_hours=cfg.fund_staleness_hours,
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

        # --- Run Exchange Flow Analyzer ---
        if exchange_flows is not None:
            flow_result = analyze_exchange_flow(
                exchange_flows,
                eval_timestamp=eval_timestamp,
                threshold_eth=cfg.flow_threshold_eth,
                max_outflow_eth=cfg.flow_max_outflow_eth,
                staleness_hours=cfg.flow_staleness_hours,
            )
        else:
            flow_result = SignalResult(
                signal_type="exchange_flow",
                strength=0.0,
                available=False,
                status="unavailable",
                timestamp=eval_timestamp,
                metadata={"reason": "no_data_provided"},
            )

        # --- Compute Confluence Score ---
        signals: dict[str, SignalResult] = {
            "volume": volume_result,
            "mtf_rsi": mtf_rsi_result,
            "funding_rate": funding_result,
            "exchange_flow": flow_result,
        }

        scorer_config = ScorerConfig(
            weight_volume=cfg.weight_volume,
            weight_mtf_rsi=cfg.weight_mtf_rsi,
            weight_funding_rate=cfg.weight_funding_rate,
            weight_exchange_flow=cfg.weight_exchange_flow,
        )

        result = compute_confluence(signals, scorer_config)
        # Override timestamp with the evaluation timestamp
        result.timestamp = eval_timestamp

        # --- Update state ---
        self._state.last_eval_timestamp = eval_timestamp
        self._state.confluence_score = result.score
        self._state.signal_active = {
            signal_type: sig.available and sig.strength > 0.0
            for signal_type, sig in signals.items()
        }

        # Update hysteresis state
        self._update_buy_active(result)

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

        # --- Log evaluation summary at INFO level ---
        available_count = sum(1 for sig in signals.values() if sig.available)
        total_count = len(signals)
        buy_emitted = self.should_buy(result)
        eval_utc = datetime.fromtimestamp(eval_timestamp, tz=timezone.utc).isoformat()

        logger.info(
            "Evaluation complete: timestamp=%s confluence_score=%.3f "
            "signal_strengths=[volume=%.3f mtf_rsi=%.3f funding_rate=%.3f exchange_flow=%.3f] "
            "available=%d/%d buy_recommendation=%s",
            eval_utc,
            result.score,
            result.signal_strengths.get("volume", 0.0),
            result.signal_strengths.get("mtf_rsi", 0.0),
            result.signal_strengths.get("funding_rate", 0.0),
            result.signal_strengths.get("exchange_flow", 0.0),
            available_count,
            total_count,
            buy_emitted,
        )

        return result

    def should_buy(self, result: ConfluenceResult) -> bool:
        """Determine whether a buy recommendation should be emitted.

        Implements hysteresis logic:
        - Buy becomes active when score crosses ABOVE entry_threshold.
        - Buy remains active until score drops BELOW exit_threshold.
        - While score is between exit_threshold and entry_threshold,
          the buy-active state remains unchanged from its previous value.

        If emergency_stopped flag is set, always returns False.

        Parameters
        ----------
        result : ConfluenceResult
            The most recent confluence evaluation result.

        Returns
        -------
        bool
            True if a buy recommendation should be emitted.
        """
        # Emergency stop suppresses all buy recommendations
        if self._is_emergency_stopped():
            return False

        return self._state.is_buy_active

    def compute_tranche_size(
        self,
        usdc_balance: float,
        min_trade_usd: float,
    ) -> float:
        """Compute the dollar amount to buy based on confluence score.

        Formula: shallow_tranche_pct × confluence_score × usdc_balance,
        subject to min_trade_usd minimum.

        Parameters
        ----------
        usdc_balance : float
            Current USDC balance available for trading.
        min_trade_usd : float
            Minimum trade size in USD. If the computed tranche is below
            this value, returns 0.0 (trade too small to execute).

        Returns
        -------
        float
            Dollar amount to buy, or 0.0 if below min_trade_usd.
        """
        score = self._state.confluence_score
        tranche = self._config.shallow_tranche_pct * score * usdc_balance

        if tranche < min_trade_usd:
            return 0.0

        return tranche

    # ── Private helpers ───────────────────────────────────────────────

    def _update_buy_active(self, result: ConfluenceResult) -> None:
        """Update the hysteresis buy-active state based on the new score.

        Transition rules:
        - If score > entry_threshold → buy becomes active
        - If score < exit_threshold → buy becomes inactive
        - If score is between thresholds → state unchanged
        """
        score = result.score
        entry = self._config.confluence_threshold
        exit_ = self._config.exit_threshold

        if score > entry:
            self._state.is_buy_active = True
        elif score < exit_:
            self._state.is_buy_active = False
        # else: score is between exit and entry — state unchanged

    def _is_emergency_stopped(self) -> bool:
        """Check if the detector is in emergency stop mode.

        Checks the detector state for an emergency_stopped flag.
        This can be set externally (e.g., by the swing policy bridge).
        """
        # Check if state has emergency_stopped attribute (duck typing for
        # compatibility with extended state objects)
        return getattr(self._state, "emergency_stopped", False)
