"""Regime detector: classify market state from price/ADX/EMA.

Premis: hasil empiris menunjukkan strategi long-only (pullback & breakout)
hanya bekerja saat pasar sedang trending naik. Saat range/choppy/down,
keduanya merugi. Daripada terus tweak parameter strategi, kita kasih
*gate* di luar strategi: hanya boleh entry kalau regime tepat.

Empat regime:

- ``TREND_UP``  : ADX >= adx_min, EMA50 slope > 0, harga >= EMA50.
- ``TREND_DOWN``: ADX >= adx_min, EMA50 slope < 0, harga < EMA50.
- ``RANGE``     : ADX < adx_low_max (pasar tanpa arah).
- ``UNCERTAIN`` : selain di atas — transisi atau ambigu.

Smoothing: regime baru "valid" hanya jika sudah bertahan N bar
berturut-turut. Tujuannya menghindari flip-flop rapid yang akan
mengaktifkan/mematikan strategi dalam satu jam.

Modul ini deteksi murni — TIDAK mengubah strategi yang ada. Strategi
tetap independent; gating dilakukan oleh ``regime_gated`` wrapper.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import List

import numpy as np

from src.config import Settings
from src.indicators.technical import adx, ema
from src.models import Candle


class Regime(str, Enum):
    TREND_UP = "trend_up"
    TREND_DOWN = "trend_down"
    RANGE = "range"
    UNCERTAIN = "uncertain"


@dataclass
class RegimeReading:
    regime: Regime
    adx: float
    ema_slope_pct: float    # % perubahan EMA50 selama lookback bars
    price_vs_ema_pct: float # (harga − EMA50) / EMA50 × 100
    is_smoothed: bool       # True jika sudah konsisten N bar berturut


class RegimeDetector:
    def __init__(self, settings: Settings):
        self.s = settings

    def _classify_one(
        self,
        adx_v: float,
        ema_slope_pct: float,
        price_vs_ema_pct: float,
    ) -> Regime:
        if np.isnan(adx_v) or np.isnan(ema_slope_pct):
            return Regime.UNCERTAIN
        if adx_v >= self.s.regime_adx_min:
            if ema_slope_pct > 0 and price_vs_ema_pct > 0:
                return Regime.TREND_UP
            if ema_slope_pct < 0 and price_vs_ema_pct < 0:
                return Regime.TREND_DOWN
            return Regime.UNCERTAIN
        if adx_v < self.s.regime_adx_low_max:
            return Regime.RANGE
        return Regime.UNCERTAIN

    def read(self, candles_1h: List[Candle]) -> RegimeReading:
        """Klasifikasi regime berdasarkan bar terakhir (yang sudah ditutup)."""
        if len(candles_1h) < self.s.ema_slow + self.s.regime_lookback_bars + 5:
            return RegimeReading(Regime.UNCERTAIN, np.nan, np.nan, np.nan, False)

        # Buang bar in-flight terakhir (sama pola dengan strategi lain).
        c = candles_1h[:-1] if len(candles_1h) > 2 else candles_1h
        highs = np.array([x.high for x in c], dtype=float)
        lows = np.array([x.low for x in c], dtype=float)
        closes = np.array([x.close for x in c], dtype=float)

        ax = adx(highs, lows, closes, self.s.rsi_period)  # gunakan period yg sama
        e50 = ema(closes, self.s.ema_slow)

        i = len(closes) - 1
        if np.isnan(ax[i]) or np.isnan(e50[i]):
            return RegimeReading(Regime.UNCERTAIN, np.nan, np.nan, np.nan, False)

        lookback = self.s.regime_lookback_bars
        j = i - lookback
        if j < 0 or np.isnan(e50[j]) or e50[j] == 0:
            return RegimeReading(
                Regime.UNCERTAIN, float(ax[i]), np.nan,
                float((closes[i] - e50[i]) / e50[i] * 100), False,
            )

        ema_slope_pct = float((e50[i] - e50[j]) / e50[j] * 100)
        price_vs_ema_pct = float((closes[i] - e50[i]) / e50[i] * 100)
        current = self._classify_one(float(ax[i]), ema_slope_pct, price_vs_ema_pct)

        # Smoothing: regime butuh konsisten N bar terakhir.
        smoothed = True
        n_consec = max(1, self.s.regime_min_consecutive)
        for k in range(1, n_consec):
            ki = i - k
            kj = ki - lookback
            if ki <= 0 or kj < 0 or np.isnan(ax[ki]) or np.isnan(e50[ki]) or np.isnan(e50[kj]) or e50[kj] == 0:
                smoothed = False
                break
            slope_k = float((e50[ki] - e50[kj]) / e50[kj] * 100)
            pve_k = float((closes[ki] - e50[ki]) / e50[ki] * 100)
            if self._classify_one(float(ax[ki]), slope_k, pve_k) != current:
                smoothed = False
                break

        return RegimeReading(
            regime=current,
            adx=float(ax[i]),
            ema_slope_pct=ema_slope_pct,
            price_vs_ema_pct=price_vs_ema_pct,
            is_smoothed=smoothed,
        )
