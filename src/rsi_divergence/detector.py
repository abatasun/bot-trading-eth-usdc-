"""RSI Divergence Detector — pure, stateless computation module.

Takes OHLCV candle arrays and produces divergence signals. Uses Wilder
smoothing (alpha = 1/period) for RSI calculation, which differs from
standard EMA (alpha = 2/(period+1)).

Key design decisions:
- RSI warmup requires 2×period candles (first 2×period values are NaN).
- Pivot detection uses >= for highs, <= for lows (inclusive comparison).
- Price pivots use candle high/low; RSI pivots use RSI at close.
- Divergence compares the two most recent pivots of each type independently.
- 20-candle minimum separation between pivot pairs prevents noise.
- 50-candle maximum temporal gap between price and RSI pivots ensures relevance.
- At most one signal per evaluation (bullish XOR bearish XOR none).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import List, Literal, Optional, Tuple

import numpy as np

from src.indicators.technical import ema
from src.models import Candle

logger = logging.getLogger(__name__)


# ── Data Classes ──────────────────────────────────────────────────────────


@dataclass
class PivotPoint:
    """A local high or low in price or RSI."""

    index: int  # position in candle array
    timestamp: int  # UTC epoch seconds
    price: float  # high (for pivot high) or low (for pivot low)
    rsi: float  # RSI value at this candle


@dataclass
class DivergenceSignal:
    """Emitted when a bullish or bearish divergence is detected."""

    signal_type: Literal["bullish", "bearish"]
    price_pivot_1: PivotPoint  # older pivot
    price_pivot_2: PivotPoint  # newer pivot
    rsi_pivot_1: PivotPoint  # older RSI pivot
    rsi_pivot_2: PivotPoint  # newer RSI pivot


@dataclass
class DetectorResult:
    """Result of a single evaluation cycle."""

    status: Literal["ok", "insufficient_data", "invalid_data"]
    signal: Optional[DivergenceSignal] = None
    rsi_current: Optional[float] = None
    pivot_highs_count: int = 0
    pivot_lows_count: int = 0
    error_message: str = ""


# ── Detector Class ────────────────────────────────────────────────────────


class RSIDivergenceDetector:
    """Pure computation: RSI, pivot detection, divergence signal emission.

    Parameters
    ----------
    rsi_period : int
        RSI calculation period (default 14). Wilder smoothing uses
        alpha = 1/period.
    pivot_bars : int
        Number of bars on each side for pivot detection (default 5).
    lookback_candles : int
        Maximum number of candles to consider for divergence detection
        (default 1440 = 5 days of 5-minute candles).
    """

    def __init__(
        self,
        rsi_period: int = 14,
        pivot_bars: int = 5,
        lookback_candles: int = 1440,
        pivot_min_separation: int = 20,
        pivot_max_temporal_gap: int = 50,
        trend_filter_enabled: bool = False,
        trend_ema_fast: int = 50,
        trend_ema_slow: int = 200,
        volume_filter_enabled: bool = False,
        volume_spike_min: float = 1.5,
    ) -> None:
        self.rsi_period = rsi_period
        self.pivot_bars = pivot_bars
        self.lookback_candles = lookback_candles
        self.pivot_min_separation = pivot_min_separation
        self.pivot_max_temporal_gap = pivot_max_temporal_gap
        self.trend_filter_enabled = trend_filter_enabled
        self.trend_ema_fast = trend_ema_fast
        self.trend_ema_slow = trend_ema_slow
        self.volume_filter_enabled = volume_filter_enabled
        self.volume_spike_min = volume_spike_min

    # ── Trend Filter ──────────────────────────────────────────────────

    def _check_trend_filter(self, closes: np.ndarray) -> str:
        """Determine trend direction using dual-EMA crossover.

        Parameters
        ----------
        closes : np.ndarray
            Array of close prices.

        Returns
        -------
        str
            "uptrend" if EMA fast > EMA slow,
            "downtrend" if EMA fast < EMA slow,
            "neutral" otherwise.
        """
        ema_fast = ema(closes, self.trend_ema_fast)
        ema_slow = ema(closes, self.trend_ema_slow)

        # Use the most recent valid values
        if np.isnan(ema_fast[-1]) or np.isnan(ema_slow[-1]):
            return "neutral"

        if ema_fast[-1] > ema_slow[-1]:
            return "uptrend"
        elif ema_fast[-1] < ema_slow[-1]:
            return "downtrend"
        else:
            return "neutral"

    # ── Volume Filter ─────────────────────────────────────────────────

    def _check_volume_filter(self, volumes: np.ndarray) -> bool:
        """Check if current volume meets the spike threshold.

        Parameters
        ----------
        volumes : np.ndarray
            Array of volume values.

        Returns
        -------
        bool
            True if volume passes the filter (signal allowed),
            False if volume is too low (signal should be suppressed).
        """
        if len(volumes) < 20:
            return True  # Not enough data, allow signal

        vol_ma_20 = float(np.mean(volumes[-20:]))
        if vol_ma_20 <= 0:
            return True

        current_vol = volumes[-1]
        return current_vol >= self.volume_spike_min * vol_ma_20

    # ── RSI Calculation ───────────────────────────────────────────────

    def compute_rsi(self, closes: np.ndarray) -> np.ndarray | DetectorResult:
        """Compute RSI using Wilder smoothing on close prices.

        Parameters
        ----------
        closes : np.ndarray
            Array of close prices. Must contain at least 2×rsi_period
            values, all positive and finite.

        Returns
        -------
        np.ndarray
            Array of RSI values (same length as input). The first
            2×period values are NaN (warmup period). Subsequent values
            are in [0, 100].

        DetectorResult
            If input validation fails, returns a DetectorResult with
            status "insufficient_data" or "invalid_data".
        """
        period = self.rsi_period
        n = len(closes)
        min_candles = 2 * period

        # ── Input validation ──────────────────────────────────────────

        # Check minimum length
        if n < min_candles:
            return DetectorResult(
                status="insufficient_data",
                error_message=(
                    f"Need at least {min_candles} candles, got {n}"
                ),
            )

        # Check for invalid values: zero, negative, NaN, Infinity
        if np.any(closes <= 0):
            return DetectorResult(
                status="invalid_data",
                error_message="Close prices must be positive (> 0)",
            )
        if np.any(~np.isfinite(closes)):
            return DetectorResult(
                status="invalid_data",
                error_message="Close prices must be finite (no NaN/Infinity)",
            )

        # ── Wilder smoothing RSI ──────────────────────────────────────

        # Price changes (deltas)
        deltas = np.diff(closes)  # length n-1

        gains = np.maximum(deltas, 0.0)
        losses = np.maximum(-deltas, 0.0)

        # Output array — NaN for warmup period (first 2×period candles)
        rsi_out = np.full(n, np.nan, dtype=np.float64)

        # First average gain/loss: simple average of first `period` changes
        # deltas[0:period] corresponds to changes from candle 0→1 through
        # candle (period-1)→period
        avg_gain = float(np.sum(gains[:period])) / period
        avg_loss = float(np.sum(losses[:period])) / period

        # First RSI value at index = period (but we mark warmup as 2×period)
        # We still compute intermediate values but only expose after warmup.
        # Compute RSI at index `period` (internally)
        if avg_loss == 0.0:
            rsi_val = 100.0
        else:
            rs = avg_gain / avg_loss
            rsi_val = 100.0 - (100.0 / (1.0 + rs))

        # Store if past warmup
        if period >= min_candles:
            rsi_out[period] = rsi_val

        # Wilder smoothing for subsequent values
        # Formula: avg_gain = (prev_avg_gain * (period-1) + current_gain) / period
        pm1 = period - 1
        for i in range(period, n - 1):
            avg_gain = (avg_gain * pm1 + gains[i]) / period
            avg_loss = (avg_loss * pm1 + losses[i]) / period

            candle_idx = i + 1  # RSI at candle index i+1

            if avg_loss == 0.0:
                rsi_val = 100.0
            else:
                rs = avg_gain / avg_loss
                rsi_val = 100.0 - (100.0 / (1.0 + rs))

            # Only output values after warmup period (2×period)
            if candle_idx >= min_candles:
                rsi_out[candle_idx] = rsi_val

        return rsi_out

    # ── Pivot Detection (stubs — implemented in task 2.4) ─────────────

    def find_pivot_highs(self, values: np.ndarray) -> List[int]:
        """Find indices of pivot highs using pivot_bars left/right comparison.

        A value is a pivot high when it is >= the `pivot_bars` values
        immediately before and after it.

        Parameters
        ----------
        values : np.ndarray
            Array of values to scan (e.g., candle highs or RSI values).

        Returns
        -------
        List[int]
            Indices of pivot highs.
        """
        pb = self.pivot_bars
        n = len(values)
        pivots: List[int] = []

        # Only consider candidates with full context on both sides
        for i in range(pb, n - pb):
            left = values[i - pb : i]
            right = values[i + 1 : i + pb + 1]

            # Pivot high: value[i] >= all left neighbours AND >= all right neighbours
            if np.all(values[i] >= left) and np.all(values[i] >= right):
                pivots.append(i)

        return pivots

    def find_pivot_lows(self, values: np.ndarray) -> List[int]:
        """Find indices of pivot lows using pivot_bars left/right comparison.

        A value is a pivot low when it is <= the `pivot_bars` values
        immediately before and after it.

        Parameters
        ----------
        values : np.ndarray
            Array of values to scan (e.g., candle lows or RSI values).

        Returns
        -------
        List[int]
            Indices of pivot lows.
        """
        pb = self.pivot_bars
        n = len(values)
        pivots: List[int] = []

        # Only consider candidates with full context on both sides
        for i in range(pb, n - pb):
            left = values[i - pb : i]
            right = values[i + 1 : i + pb + 1]

            # Pivot low: value[i] <= all left neighbours AND <= all right neighbours
            if np.all(values[i] <= left) and np.all(values[i] <= right):
                pivots.append(i)

        return pivots

    # ── Divergence Evaluation ─────────────────────────────────────────

    def evaluate(
        self,
        candles: List[Candle],
        last_signal_pivots: Optional[Tuple[int, int, int, int]] = None,
    ) -> DetectorResult:
        """Main entry point: evaluate candles for divergence signals.

        Parameters
        ----------
        candles : List[Candle]
            OHLCV candle data (must contain at least 2×rsi_period candles).
        last_signal_pivots : Optional[Tuple[int, int, int, int]]
            Tuple of (price_pivot_1_ts, price_pivot_2_ts, rsi_pivot_1_ts,
            rsi_pivot_2_ts) from the last emitted signal, used for
            deduplication. Pass None if no prior signal.

        Returns
        -------
        DetectorResult
            Result with status, optional signal, and metadata.
        """
        # ── Step 1: Extract price arrays from candles ─────────────────
        closes = np.array([c.close for c in candles], dtype=np.float64)
        highs = np.array([c.high for c in candles], dtype=np.float64)
        lows = np.array([c.low for c in candles], dtype=np.float64)

        # ── Step 2: Compute RSI ───────────────────────────────────────
        rsi_result = self.compute_rsi(closes)
        if isinstance(rsi_result, DetectorResult):
            return rsi_result
        rsi_full: np.ndarray = rsi_result

        # ── Step 3: Trim to lookback window ───────────────────────────
        n = len(candles)
        lookback_start = max(0, n - self.lookback_candles)

        highs_window = highs[lookback_start:]
        lows_window = lows[lookback_start:]
        rsi_window = rsi_full[lookback_start:]

        # For RSI pivots, only consider the non-NaN portion
        # Find first valid (non-NaN) RSI index within the window
        valid_mask = ~np.isnan(rsi_window)
        if not np.any(valid_mask):
            return DetectorResult(
                status="insufficient_data",
                error_message="No valid RSI values in lookback window",
            )

        first_valid_idx = int(np.argmax(valid_mask))
        rsi_valid = rsi_window[first_valid_idx:]

        # ── Step 4 & 5: Find price pivot highs and lows ───────────────
        price_pivot_high_indices = self.find_pivot_highs(highs_window)
        price_pivot_low_indices = self.find_pivot_lows(lows_window)

        # ── Step 6 & 7: Find RSI pivot highs and lows ─────────────────
        rsi_pivot_high_indices_local = self.find_pivot_highs(rsi_valid)
        rsi_pivot_low_indices_local = self.find_pivot_lows(rsi_valid)

        # Convert RSI pivot indices back to window-relative indices
        rsi_pivot_high_indices = [
            i + first_valid_idx for i in rsi_pivot_high_indices_local
        ]
        rsi_pivot_low_indices = [
            i + first_valid_idx for i in rsi_pivot_low_indices_local
        ]

        # Total pivot counts (for metadata)
        pivot_highs_count = len(price_pivot_high_indices)
        pivot_lows_count = len(price_pivot_low_indices)

        # Get current RSI value (last valid)
        valid_rsi_indices = np.where(~np.isnan(rsi_full))[0]
        rsi_current = float(rsi_full[valid_rsi_indices[-1]]) if len(valid_rsi_indices) > 0 else None

        # ── Step 8: Check bullish divergence ──────────────────────────
        bullish_signal: Optional[DivergenceSignal] = None

        if len(price_pivot_low_indices) >= 2 and len(rsi_pivot_low_indices) >= 2:
            # Two most recent price pivot lows
            pp_low_2_idx = price_pivot_low_indices[-1]  # most recent
            pp_low_1_idx = price_pivot_low_indices[-2]  # second most recent

            # Two most recent RSI pivot lows
            rp_low_2_idx = rsi_pivot_low_indices[-1]  # most recent
            rp_low_1_idx = rsi_pivot_low_indices[-2]  # second most recent

            # Check lower-low in price (second < first)
            price_lower_low = lows_window[pp_low_2_idx] < lows_window[pp_low_1_idx]

            # Check higher-low in RSI (second > first)
            rsi_higher_low = rsi_window[rp_low_2_idx] > rsi_window[rp_low_1_idx]

            # Enforce minimum separation between price pivot lows
            separation_ok = (pp_low_2_idx - pp_low_1_idx) >= self.pivot_min_separation

            # Enforce max temporal gap between most recent price pivot low
            # and most recent RSI pivot low
            temporal_gap = abs(pp_low_2_idx - rp_low_2_idx)
            temporal_gap_ok = temporal_gap <= self.pivot_max_temporal_gap

            if price_lower_low and rsi_higher_low and separation_ok and temporal_gap_ok:
                # Map window indices back to original candle indices
                pp1_candle_idx = lookback_start + pp_low_1_idx
                pp2_candle_idx = lookback_start + pp_low_2_idx
                rp1_candle_idx = lookback_start + rp_low_1_idx
                rp2_candle_idx = lookback_start + rp_low_2_idx

                bullish_signal = DivergenceSignal(
                    signal_type="bullish",
                    price_pivot_1=PivotPoint(
                        index=pp1_candle_idx,
                        timestamp=candles[pp1_candle_idx].ts,
                        price=candles[pp1_candle_idx].low,
                        rsi=float(rsi_full[pp1_candle_idx]),
                    ),
                    price_pivot_2=PivotPoint(
                        index=pp2_candle_idx,
                        timestamp=candles[pp2_candle_idx].ts,
                        price=candles[pp2_candle_idx].low,
                        rsi=float(rsi_full[pp2_candle_idx]),
                    ),
                    rsi_pivot_1=PivotPoint(
                        index=rp1_candle_idx,
                        timestamp=candles[rp1_candle_idx].ts,
                        price=candles[rp1_candle_idx].low,
                        rsi=float(rsi_full[rp1_candle_idx]),
                    ),
                    rsi_pivot_2=PivotPoint(
                        index=rp2_candle_idx,
                        timestamp=candles[rp2_candle_idx].ts,
                        price=candles[rp2_candle_idx].low,
                        rsi=float(rsi_full[rp2_candle_idx]),
                    ),
                )

        # ── Step 9: Check bearish divergence ──────────────────────────
        bearish_signal: Optional[DivergenceSignal] = None

        if len(price_pivot_high_indices) >= 2 and len(rsi_pivot_high_indices) >= 2:
            # Two most recent price pivot highs
            pp_high_2_idx = price_pivot_high_indices[-1]  # most recent
            pp_high_1_idx = price_pivot_high_indices[-2]  # second most recent

            # Two most recent RSI pivot highs
            rp_high_2_idx = rsi_pivot_high_indices[-1]  # most recent
            rp_high_1_idx = rsi_pivot_high_indices[-2]  # second most recent

            # Check higher-high in price (second > first)
            price_higher_high = highs_window[pp_high_2_idx] > highs_window[pp_high_1_idx]

            # Check lower-high in RSI (second < first)
            rsi_lower_high = rsi_window[rp_high_2_idx] < rsi_window[rp_high_1_idx]

            # Enforce minimum separation between price pivot highs
            separation_ok = (pp_high_2_idx - pp_high_1_idx) >= self.pivot_min_separation

            # Enforce max temporal gap between most recent price pivot high
            # and most recent RSI pivot high
            temporal_gap = abs(pp_high_2_idx - rp_high_2_idx)
            temporal_gap_ok = temporal_gap <= self.pivot_max_temporal_gap

            if price_higher_high and rsi_lower_high and separation_ok and temporal_gap_ok:
                # Map window indices back to original candle indices
                pp1_candle_idx = lookback_start + pp_high_1_idx
                pp2_candle_idx = lookback_start + pp_high_2_idx
                rp1_candle_idx = lookback_start + rp_high_1_idx
                rp2_candle_idx = lookback_start + rp_high_2_idx

                bearish_signal = DivergenceSignal(
                    signal_type="bearish",
                    price_pivot_1=PivotPoint(
                        index=pp1_candle_idx,
                        timestamp=candles[pp1_candle_idx].ts,
                        price=candles[pp1_candle_idx].high,
                        rsi=float(rsi_full[pp1_candle_idx]),
                    ),
                    price_pivot_2=PivotPoint(
                        index=pp2_candle_idx,
                        timestamp=candles[pp2_candle_idx].ts,
                        price=candles[pp2_candle_idx].high,
                        rsi=float(rsi_full[pp2_candle_idx]),
                    ),
                    rsi_pivot_1=PivotPoint(
                        index=rp1_candle_idx,
                        timestamp=candles[rp1_candle_idx].ts,
                        price=candles[rp1_candle_idx].high,
                        rsi=float(rsi_full[rp1_candle_idx]),
                    ),
                    rsi_pivot_2=PivotPoint(
                        index=rp2_candle_idx,
                        timestamp=candles[rp2_candle_idx].ts,
                        price=candles[rp2_candle_idx].high,
                        rsi=float(rsi_full[rp2_candle_idx]),
                    ),
                )

        # ── Step 11: At most one signal ───────────────────────────────
        # If both detected, emit only the one with the more recent
        # confirming (most recent) pivot.
        chosen_signal: Optional[DivergenceSignal] = None

        if bullish_signal and bearish_signal:
            # Compare the most recent confirming pivot timestamps
            bullish_recent_ts = bullish_signal.price_pivot_2.index
            bearish_recent_ts = bearish_signal.price_pivot_2.index
            if bearish_recent_ts >= bullish_recent_ts:
                chosen_signal = bearish_signal
            else:
                chosen_signal = bullish_signal
        elif bullish_signal:
            chosen_signal = bullish_signal
        elif bearish_signal:
            chosen_signal = bearish_signal

        # ── Step 10: Signal deduplication ─────────────────────────────
        if chosen_signal is not None and last_signal_pivots is not None:
            current_pivots = (
                chosen_signal.price_pivot_1.timestamp,
                chosen_signal.price_pivot_2.timestamp,
                chosen_signal.rsi_pivot_1.timestamp,
                chosen_signal.rsi_pivot_2.timestamp,
            )
            if current_pivots == last_signal_pivots:
                chosen_signal = None  # suppress duplicate

        # ── Step 12a: Apply trend filter ──────────────────────────────
        if chosen_signal is not None and self.trend_filter_enabled:
            trend = self._check_trend_filter(closes)
            if chosen_signal.signal_type == "bullish" and trend == "downtrend":
                logger.debug(
                    "Trend filter suppressed bullish signal (trend=%s)", trend
                )
                chosen_signal = None
            elif chosen_signal.signal_type == "bearish" and trend == "uptrend":
                logger.debug(
                    "Trend filter suppressed bearish signal (trend=%s)", trend
                )
                chosen_signal = None

        # ── Step 12b: Apply volume filter ─────────────────────────────
        if chosen_signal is not None and self.volume_filter_enabled:
            volumes = np.array([c.volume for c in candles], dtype=np.float64)
            if not self._check_volume_filter(volumes):
                logger.debug(
                    "Volume filter suppressed %s signal (volume too low)",
                    chosen_signal.signal_type,
                )
                chosen_signal = None

        # ── Step 13: Build and return DetectorResult ───────────────────
        return DetectorResult(
            status="ok",
            signal=chosen_signal,
            rsi_current=rsi_current,
            pivot_highs_count=pivot_highs_count,
            pivot_lows_count=pivot_lows_count,
        )
