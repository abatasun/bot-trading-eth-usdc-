"""Feature engineering pipeline for ML Scalper.

Menghasilkan 25+ fitur dari 5m OHLCV candles untuk input ke model.
Semua fitur di-normalize/scale agar model tidak bias ke magnitude.

Fitur categories:
1. Momentum (RSI, momentum %, rate of change)
2. Trend (EMA cross, slope, distance from MA)
3. Volatility (ATR ratio, Bollinger width, range)
4. Volume (spike ratio, trend, accumulation)
5. Microstructure (body ratio, wick ratio, consecutive bars)
6. Mean reversion (distance from VWAP, z-score)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import numpy as np

from src.indicators.technical import (
    atr,
    bollinger,
    ema,
    momentum_pct,
    rolling_vwap,
    rsi,
    volume_ma,
    volume_spike_ratio,
)
from src.models import Candle


# Feature names in order — must match what model was trained on
FEATURE_NAMES = [
    # Momentum (6)
    "rsi_7",
    "rsi_14",
    "rsi_7_slope",          # RSI(7) change over 3 bars
    "momentum_5",
    "momentum_10",
    "roc_3",                # rate of change 3 bars
    # Trend (5)
    "ema_cross",            # (EMA9 - EMA21) / close * 100
    "ema_cross_slope",      # change in ema_cross over 3 bars
    "price_vs_ema21_pct",   # distance from EMA21
    "price_vs_ema50_pct",   # distance from EMA50
    "trend_strength",       # abs(EMA9 - EMA21) / ATR
    # Volatility (5)
    "atr_ratio",            # ATR / close * 100
    "atr_expansion",        # current ATR / ATR(5 bars ago)
    "bb_width",             # Bollinger bandwidth %
    "bb_position",          # where price is within bands (0-1)
    "range_pct",            # (high-low)/close of last bar
    # Volume (4)
    "volume_spike",         # volume / MA20
    "volume_trend",         # MA5(vol) / MA20(vol)
    "volume_price_confirm", # volume spike × price direction alignment
    "obv_slope",            # OBV slope over 5 bars (normalized)
    # Microstructure (4)
    "body_ratio",           # |close-open| / (high-low)
    "upper_wick_ratio",     # upper wick / range
    "lower_wick_ratio",     # lower wick / range
    "consecutive_dir",      # consecutive same-direction bars (-5 to +5)
    # Mean reversion (3)
    "vwap_distance_pct",    # (close - VWAP) / close * 100
    "price_zscore",         # z-score of close vs rolling 50-bar
    "mean_reversion_signal",  # combined: far from mean + reversal candle
]

NUM_FEATURES = len(FEATURE_NAMES)


@dataclass
class FeatureRow:
    """Single row of features for one candle."""
    values: np.ndarray  # shape (NUM_FEATURES,)
    timestamp: int
    close: float


class FeatureEngine:
    """Compute features from OHLCV candles.

    Usage:
        engine = FeatureEngine()
        features = engine.compute(candles)  # List[FeatureRow]
        X = engine.to_matrix(features)      # np.ndarray shape (N, NUM_FEATURES)
    """

    def __init__(
        self,
        rsi_short: int = 7,
        rsi_long: int = 14,
        ema_fast: int = 9,
        ema_slow: int = 21,
        ema_ref: int = 50,
        vwap_period: int = 20,
        mom_fast: int = 5,
        mom_slow: int = 10,
        atr_period: int = 14,
        vol_ma_period: int = 20,
    ):
        self.rsi_short = rsi_short
        self.rsi_long = rsi_long
        self.ema_fast = ema_fast
        self.ema_slow = ema_slow
        self.ema_ref = ema_ref
        self.vwap_period = vwap_period
        self.mom_fast = mom_fast
        self.mom_slow = mom_slow
        self.atr_period = atr_period
        self.vol_ma_period = vol_ma_period

    def compute(self, candles: List[Candle], start_idx: int = 0) -> List[FeatureRow]:
        """Compute features for all valid bars starting from start_idx.

        Returns list of FeatureRow. Bars with NaN features are skipped.
        start_idx: first bar index to output (default 0 = output all valid).
        """
        n = len(candles)
        if n < 100:
            return []

        # Extract arrays
        opens = np.array([c.open for c in candles], dtype=float)
        highs = np.array([c.high for c in candles], dtype=float)
        lows = np.array([c.low for c in candles], dtype=float)
        closes = np.array([c.close for c in candles], dtype=float)
        volumes = np.array([c.volume for c in candles], dtype=float)
        timestamps = np.array([c.ts for c in candles], dtype=int)

        # Pre-compute all indicators
        rsi_short_arr = rsi(closes, self.rsi_short)
        rsi_long_arr = rsi(closes, self.rsi_long)
        ema_fast_arr = ema(closes, self.ema_fast)
        ema_slow_arr = ema(closes, self.ema_slow)
        ema_ref_arr = ema(closes, self.ema_ref)
        mom_fast_arr = momentum_pct(closes, self.mom_fast)
        mom_slow_arr = momentum_pct(closes, self.mom_slow)
        atr_arr = atr(highs, lows, closes, self.atr_period)
        vwap_arr = rolling_vwap(highs, lows, closes, volumes, self.vwap_period)
        vol_spike_arr = volume_spike_ratio(volumes, self.vol_ma_period)
        bb_lower, bb_mid, bb_upper = bollinger(closes, 20, 2.0)

        # Volume MA short for volume trend
        vol_ma5 = volume_ma(volumes, 5)
        vol_ma20 = volume_ma(volumes, self.vol_ma_period)

        # OBV (On Balance Volume)
        obv = self._compute_obv(closes, volumes)

        # Determine valid start (need enough warmup)
        warmup = max(self.ema_ref, self.atr_period * 2, 50) + 10
        actual_start = max(warmup, start_idx)

        results: List[FeatureRow] = []

        for i in range(actual_start, n):
            row = self._compute_single(
                i, closes, opens, highs, lows, volumes, timestamps,
                rsi_short_arr, rsi_long_arr,
                ema_fast_arr, ema_slow_arr, ema_ref_arr,
                mom_fast_arr, mom_slow_arr,
                atr_arr, vwap_arr, vol_spike_arr,
                bb_lower, bb_mid, bb_upper,
                vol_ma5, vol_ma20, obv,
            )
            if row is not None:
                results.append(row)

        return results

    def compute_latest(self, candles: List[Candle]) -> Optional[FeatureRow]:
        """Compute features for the last bar only. Efficient for live use."""
        rows = self.compute(candles, start_idx=len(candles) - 1)
        return rows[0] if rows else None

    def to_matrix(self, rows: List[FeatureRow]) -> np.ndarray:
        """Convert list of FeatureRow to numpy matrix (N, NUM_FEATURES)."""
        if not rows:
            return np.empty((0, NUM_FEATURES), dtype=float)
        return np.array([r.values for r in rows], dtype=float)

    def _compute_single(
        self, i: int,
        closes, opens, highs, lows, volumes, timestamps,
        rsi_short_arr, rsi_long_arr,
        ema_fast_arr, ema_slow_arr, ema_ref_arr,
        mom_fast_arr, mom_slow_arr,
        atr_arr, vwap_arr, vol_spike_arr,
        bb_lower, bb_mid, bb_upper,
        vol_ma5, vol_ma20, obv,
    ) -> Optional[FeatureRow]:
        """Compute all features for bar at index i."""
        c = closes[i]
        if c <= 0:
            return None

        # Check critical indicators are valid
        if (np.isnan(rsi_short_arr[i]) or np.isnan(ema_slow_arr[i])
                or np.isnan(atr_arr[i]) or atr_arr[i] <= 0):
            return None

        features = np.empty(NUM_FEATURES, dtype=float)

        # ── Momentum (6) ──────────────────────────────────────────
        features[0] = rsi_short_arr[i]
        features[1] = rsi_long_arr[i] if not np.isnan(rsi_long_arr[i]) else 50.0
        # RSI slope (change over 3 bars)
        if i >= 3 and not np.isnan(rsi_short_arr[i - 3]):
            features[2] = rsi_short_arr[i] - rsi_short_arr[i - 3]
        else:
            features[2] = 0.0
        features[3] = mom_fast_arr[i] if not np.isnan(mom_fast_arr[i]) else 0.0
        features[4] = mom_slow_arr[i] if not np.isnan(mom_slow_arr[i]) else 0.0
        # Rate of change 3 bars
        if i >= 3 and closes[i - 3] > 0:
            features[5] = (c - closes[i - 3]) / closes[i - 3] * 100.0
        else:
            features[5] = 0.0

        # ── Trend (5) ─────────────────────────────────────────────
        ema_f = ema_fast_arr[i]
        ema_s = ema_slow_arr[i]
        features[6] = (ema_f - ema_s) / c * 100.0 if not np.isnan(ema_f) else 0.0
        # EMA cross slope
        if i >= 3 and not np.isnan(ema_fast_arr[i - 3]) and not np.isnan(ema_slow_arr[i - 3]):
            prev_cross = (ema_fast_arr[i - 3] - ema_slow_arr[i - 3]) / closes[i - 3] * 100.0
            features[7] = features[6] - prev_cross
        else:
            features[7] = 0.0
        # Price vs EMA21
        features[8] = (c - ema_s) / c * 100.0
        # Price vs EMA50
        if not np.isnan(ema_ref_arr[i]):
            features[9] = (c - ema_ref_arr[i]) / c * 100.0
        else:
            features[9] = 0.0
        # Trend strength: |EMA cross| / ATR
        features[10] = abs(ema_f - ema_s) / atr_arr[i] if atr_arr[i] > 0 else 0.0

        # ── Volatility (5) ────────────────────────────────────────
        features[11] = atr_arr[i] / c * 100.0
        # ATR expansion
        if i >= 5 and not np.isnan(atr_arr[i - 5]) and atr_arr[i - 5] > 0:
            features[12] = atr_arr[i] / atr_arr[i - 5]
        else:
            features[12] = 1.0
        # Bollinger width
        if not np.isnan(bb_upper[i]) and not np.isnan(bb_lower[i]) and bb_mid[i] > 0:
            features[13] = (bb_upper[i] - bb_lower[i]) / bb_mid[i] * 100.0
        else:
            features[13] = 0.0
        # Bollinger position (0=lower, 1=upper)
        if not np.isnan(bb_upper[i]) and not np.isnan(bb_lower[i]):
            bb_range = bb_upper[i] - bb_lower[i]
            if bb_range > 0:
                features[14] = (c - bb_lower[i]) / bb_range
            else:
                features[14] = 0.5
        else:
            features[14] = 0.5
        # Range %
        rng = highs[i] - lows[i]
        features[15] = rng / c * 100.0 if c > 0 else 0.0  # Corrected: was index 14

        # Wait — index 15 is range_pct. Let me recount.
        # Actually features[14] = bb_position, features[15] = range_pct. Correct.

        # ── Volume (4) ────────────────────────────────────────────
        features[16] = vol_spike_arr[i] if not np.isnan(vol_spike_arr[i]) else 1.0
        # Volume trend: MA5 / MA20
        if (not np.isnan(vol_ma5[i]) and not np.isnan(vol_ma20[i])
                and vol_ma20[i] > 0):
            features[17] = vol_ma5[i] / vol_ma20[i]
        else:
            features[17] = 1.0
        # Volume-price confirmation: spike × direction
        price_dir = 1.0 if c > opens[i] else (-1.0 if c < opens[i] else 0.0)
        features[18] = features[16] * price_dir
        # OBV slope (normalized by volume MA)
        if i >= 5:
            obv_change = obv[i] - obv[i - 5]
            vol_norm = vol_ma20[i] if (not np.isnan(vol_ma20[i]) and vol_ma20[i] > 0) else 1.0
            features[19] = obv_change / (vol_norm * 5) if vol_norm > 0 else 0.0
        else:
            features[19] = 0.0

        # ── Microstructure (4) ────────────────────────────────────
        body = abs(c - opens[i])
        if rng > 0:
            features[20] = body / rng
            upper_wick = highs[i] - max(c, opens[i])
            lower_wick = min(c, opens[i]) - lows[i]
            features[21] = upper_wick / rng
            features[22] = lower_wick / rng
        else:
            features[20] = 0.0
            features[21] = 0.0
            features[22] = 0.0
        # Consecutive direction
        features[23] = self._consecutive_direction(closes, i)

        # ── Mean reversion (3) ────────────────────────────────────
        # VWAP distance
        if not np.isnan(vwap_arr[i]) and vwap_arr[i] > 0:
            features[24] = (c - vwap_arr[i]) / c * 100.0
        else:
            features[24] = 0.0
        # Z-score (50-bar rolling)
        if i >= 50:
            window = closes[i - 49:i + 1]
            mean = np.mean(window)
            std = np.std(window)
            features[25] = (c - mean) / std if std > 0 else 0.0
        else:
            features[25] = 0.0
        # Mean reversion signal: far from mean + reversal pattern
        # Combine z-score magnitude with wick ratio
        features[26] = -features[25] * features[22]  # negative z × lower wick = bullish reversion
        # Flip sign for bearish: positive z × upper wick
        if features[25] > 0:
            features[26] = -features[25] * features[21]

        # Sanity: replace any remaining NaN with 0
        features = np.nan_to_num(features, nan=0.0, posinf=0.0, neginf=0.0)

        return FeatureRow(
            values=features,
            timestamp=int(timestamps[i]),
            close=float(c),
        )

    @staticmethod
    def _consecutive_direction(closes: np.ndarray, idx: int) -> float:
        """Count consecutive same-direction bars ending at idx.

        Returns positive for up-bars, negative for down-bars.
        Capped at ±10.
        """
        if idx < 1:
            return 0.0
        current_dir = 1 if closes[idx] > closes[idx - 1] else -1
        count = 1
        for j in range(idx - 1, max(idx - 10, 0), -1):
            if j < 1:
                break
            bar_dir = 1 if closes[j] > closes[j - 1] else -1
            if bar_dir == current_dir:
                count += 1
            else:
                break
        return float(count * current_dir)

    @staticmethod
    def _compute_obv(closes: np.ndarray, volumes: np.ndarray) -> np.ndarray:
        """On Balance Volume — cumulative."""
        n = len(closes)
        obv = np.zeros(n, dtype=float)
        for i in range(1, n):
            if closes[i] > closes[i - 1]:
                obv[i] = obv[i - 1] + volumes[i]
            elif closes[i] < closes[i - 1]:
                obv[i] = obv[i - 1] - volumes[i]
            else:
                obv[i] = obv[i - 1]
        return obv
