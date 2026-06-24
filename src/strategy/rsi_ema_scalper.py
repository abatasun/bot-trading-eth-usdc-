"""Strategi scalping RSI+EMA multi-timeframe.

Menggabungkan filter trend H4/H1 dengan sinyal entry di timeframe 15M.
Entry buy saat pullback ke zona oversold dengan reject candle bullish
yang terkonfirmasi oleh volume dan candle strength di dekat EMA20.
"""

from __future__ import annotations

import logging
from typing import List, Optional, Tuple

import numpy as np

from src.config import Settings
from src.indicators.technical import ema, rsi, is_bullish_rejection
from src.models import Candle, Signal

logger = logging.getLogger(__name__)


def _to_arrays(candles: List[Candle]) -> Tuple[np.ndarray, ...]:
    """Konversi list Candle ke array numpy (open, high, low, close, volume)."""
    o = np.array([c.open for c in candles], dtype=float)
    h = np.array([c.high for c in candles], dtype=float)
    l = np.array([c.low for c in candles], dtype=float)
    c = np.array([c.close for c in candles], dtype=float)
    v = np.array([c.volume for c in candles], dtype=float)
    return o, h, l, c, v


class RsiEmaScalperStrategy:
    """Strategi scalping berbasis RSI(14) + EMA multi-timeframe.

    Evaluasi terdiri dari:
    1. Filter trend: H4 EMA200 + H1 EMA20/50 alignment.
    2. Sinyal 15M: RSI oversold/overbought, reject candle, EMA20 proximity,
       volume health, dan candle strength.
    """

    def __init__(self, settings: Settings) -> None:
        self.s = settings

    def _setting(self, name: str, default: float) -> float:
        """Ambil setting dengan fallback default untuk backward-compat."""
        return getattr(self.s, name, default)

    def get_trend(self, candles_1h: List[Candle], candles_4h: List[Candle]) -> str:
        """Bullish / Bearish / Sideways berdasarkan H4 EMA200 + H1 EMA20/50."""
        trend_fast = int(self._setting("ema_trend_fast", 20.0))
        trend_slow = int(self._setting("ema_trend_slow", 50.0))
        trend_200 = int(self._setting("ema_trend_200", 200.0))

        if len(candles_1h) < trend_slow + 2 or len(candles_4h) < trend_200 + 2:
            return "sideways"

        _, _, _, close_1h, _ = _to_arrays(candles_1h)
        _, _, _, close_4h, _ = _to_arrays(candles_4h)

        e20_1h = ema(close_1h, trend_fast)
        e50_1h = ema(close_1h, trend_slow)
        e200_4h = ema(close_4h, trend_200)

        if np.isnan(e20_1h[-1]) or np.isnan(e50_1h[-1]) or np.isnan(e200_4h[-1]):
            return "sideways"

        h4_bullish = close_4h[-1] > e200_4h[-1]
        h4_bearish = close_4h[-1] < e200_4h[-1]
        h1_bullish = e20_1h[-1] > e50_1h[-1]
        h1_bearish = e20_1h[-1] < e50_1h[-1]

        if h4_bullish and h1_bullish:
            return "bullish"
        if h4_bearish and h1_bearish:
            return "bearish"
        return "sideways"

    def get_rsi(self, candles: List[Candle]) -> float:
        """Return nilai RSI(14) terakhir."""
        period = int(getattr(self.s, "rsi_period", 14))
        if len(candles) < period + 2:
            return 50.0
        closes = np.array([c.close for c in candles], dtype=float)
        r = rsi(closes, period)
        if np.isnan(r[-1]):
            return 50.0
        return float(r[-1])

    def is_bullish_rejection(self, candles: List[Candle]) -> bool:
        """Deteksi bullish pin bar / engulfing / hammer pada candle 15m terakhir."""
        if len(candles) < 2:
            return False

        o, h, l, c_arr, _ = _to_arrays(candles)

        # Coba deteksi pin bar / hammer via indikator existing
        rejection_arr = is_bullish_rejection(o, h, l, c_arr)
        if bool(rejection_arr[-1]):
            return True

        # Deteksi bullish engulfing
        prev_open = o[-2]
        prev_close = c_arr[-2]
        curr_open = o[-1]
        curr_close = c_arr[-1]

        prev_red = prev_close < prev_open
        curr_green = curr_close > curr_open
        if not (prev_red and curr_green):
            return False

        prev_body = abs(prev_close - prev_open)
        curr_body = abs(curr_close - curr_open)
        engulfs = curr_body > prev_body and curr_close > prev_open
        return engulfs

    def is_bearish_rejection(self, candles: List[Candle]) -> bool:
        """Deteksi bearish pin bar / engulfing pada candle 15m terakhir."""
        if len(candles) < 2:
            return False

        o, h, l, c_arr, _ = _to_arrays(candles)

        # Deteksi bearish pin bar (small body near low, long upper wick)
        rng = h - l
        body = np.abs(c_arr - o)
        upper_wick = h - np.maximum(o, c_arr)
        is_red = c_arr < o

        safe_rng = np.where(rng > 0, rng, 1.0)
        small_body = (body / safe_rng) <= 0.4
        threshold = np.maximum(body, rng * 0.05) * 1.5
        long_upper = upper_wick >= threshold

        pin_bar = is_red & small_body & long_upper & (rng > 0)
        if bool(pin_bar[-1]):
            return True

        # Deteksi bearish engulfing
        prev_open = o[-2]
        prev_close = c_arr[-2]
        curr_open = o[-1]
        curr_close = c_arr[-1]

        prev_green = prev_close > prev_open
        curr_red = curr_close < curr_open
        if not (prev_green and curr_red):
            return False

        prev_body = abs(prev_close - prev_open)
        curr_body = abs(curr_close - curr_open)
        engulfs = curr_body > prev_body and curr_close < prev_open
        return engulfs

    def is_strong_candle(self, candle: Candle) -> bool:
        """Candle strong jika body > max(upper_wick, lower_wick) * ratio."""
        ratio = float(self._setting("min_candle_body_to_wick_ratio", 1.0))
        body = abs(candle.close - candle.open)
        upper_wick = candle.high - max(candle.open, candle.close)
        lower_wick = min(candle.open, candle.close) - candle.low
        return body > max(upper_wick, lower_wick) * ratio

    def is_volume_healthy(self, candles_15m: List[Candle]) -> bool:
        """Volume terakhir > EMA(volume, 20)."""
        period = int(self._setting("volume_ma_period", 20.0))
        if len(candles_15m) < period + 2:
            return False
        volumes = np.array([c.volume for c in candles_15m], dtype=float)
        vol_ema = ema(volumes, period)
        if np.isnan(vol_ema[-1]):
            return False
        return volumes[-1] > vol_ema[-1]

    def is_ema_flat(self, candles_4h: List[Candle]) -> bool:
        """Deteksi apakah H4 EMA200 flat (market sideways).

        EMA dianggap flat jika perubahan < 0.05% dalam 5 candle terakhir.
        """
        trend_200 = int(self._setting("ema_trend_200", 200.0))
        if len(candles_4h) < trend_200 + 5:
            return True
        _, _, _, close, _ = _to_arrays(candles_4h)
        e200 = ema(close, trend_200)
        if np.isnan(e200[-1]) or np.isnan(e200[-5]):
            return True
        change_pct = abs(e200[-1] - e200[-5]) / e200[-5]
        # Patch 2026-06-22: 0.001 -> 0.0005 (allow slightly trending markets)
        return change_pct < 0.0005

    def _check_buy_conditions(
        self,
        candles_15m: List[Candle],
        candles_1h: List[Candle],
        candles_4h: List[Candle],
    ) -> Signal:
        """Evaluasi kondisi BUY."""
        trend = self.get_trend(candles_1h, candles_4h)
        # Patch 2026-06-22: allow BUY di neutral trend (was blocking 100%)
        # Hanya block kalau downtrend (trend == bearish)
        if trend == "bearish":
            return Signal(reason="Trend bearish (downtrend)", meta={"trend": trend})

        if self.is_ema_flat(candles_4h):
            return Signal(
                reason="EMA200 4H flat (sideways market)",
                meta={"trend": trend},
            )

        rsi_val = self.get_rsi(candles_15m)

        # Step 1: filter sideways zone (independen dari oversold/overbought)
        sideways_low = float(self._setting("rsi_sideways_low", 45.0))
        sideways_high = float(self._setting("rsi_sideways_high", 55.0))
        if sideways_low <= rsi_val <= sideways_high:
            return Signal(
                reason=f"RSI {rsi_val:.2f} di zona sideways",
                meta={"rsi": rsi_val, "trend": trend},
            )

        rsi_buy_thr = float(self._setting("rsi_scalp_buy_threshold", 35.0))
        if rsi_val > rsi_buy_thr:
            return Signal(
                reason=f"RSI {rsi_val:.2f} tidak oversold (>{rsi_buy_thr})",
                meta={"rsi": rsi_val, "trend": trend},
            )

        if not self.is_bullish_rejection(candles_15m):
            return Signal(
                reason="Tidak ada bullish rejection candle",
                meta={"rsi": rsi_val, "trend": trend},
            )

        if len(candles_15m) < 25:
            return Signal(
                reason="Data 15m tidak cukup untuk EMA20",
                meta={"rsi": rsi_val, "trend": trend},
            )
        _, _, _, close_15m, _ = _to_arrays(candles_15m)
        ema20_15m = ema(close_15m, 20)
        if np.isnan(ema20_15m[-1]):
            return Signal(
                reason="EMA20 15m warming up",
                meta={"rsi": rsi_val, "trend": trend},
            )
        proximity = float(self._setting("ema_proximity_pct", 0.005))
        if abs(close_15m[-1] - ema20_15m[-1]) / close_15m[-1] >= proximity:
            return Signal(
                reason="Harga tidak dekat EMA20 15m",
                meta={"rsi": rsi_val, "trend": trend, "ema20_15m": float(ema20_15m[-1])},
            )

        if not self.is_volume_healthy(candles_15m):
            return Signal(
                reason="Volume terlalu rendah",
                meta={"rsi": rsi_val, "trend": trend},
            )

        latest = candles_15m[-1]
        if not self.is_strong_candle(latest):
            return Signal(
                reason="Candle lemah (body <= wick)",
                meta={"rsi": rsi_val, "trend": trend},
            )

        reason = "RSI oversold + bullish rejection near EMA20"
        logger.info(f"[{self.__class__.__name__}] {reason} | trend={trend} rsi={rsi_val:.2f}")
        return Signal(
            should_buy=True,
            reason=reason,
            meta={"rsi": rsi_val, "trend": trend},
        )

    def _check_sell_conditions(
        self,
        candles_15m: List[Candle],
        candles_1h: List[Candle],
        candles_4h: List[Candle],
    ) -> Signal:
        """Evaluasi kondisi SELL."""
        trend = self.get_trend(candles_1h, candles_4h)
        # Patch 2026-06-22: allow SELL di neutral trend (symmetric)
        if trend == "bullish":
            return Signal(reason="Trend bullish (uptrend)", meta={"trend": trend})

        if self.is_ema_flat(candles_4h):
            return Signal(
                reason="EMA200 4H flat (sideways market)",
                meta={"trend": trend},
            )

        rsi_val = self.get_rsi(candles_15m)

        # Step 1: filter sideways zone
        sideways_low = float(self._setting("rsi_sideways_low", 45.0))
        sideways_high = float(self._setting("rsi_sideways_high", 55.0))
        if sideways_low <= rsi_val <= sideways_high:
            return Signal(
                reason=f"RSI {rsi_val:.2f} di zona sideways",
                meta={"rsi": rsi_val, "trend": trend},
            )

        rsi_sell_thr = float(self._setting("rsi_scalp_sell_threshold", 65.0))
        if rsi_val < rsi_sell_thr:
            return Signal(
                reason=f"RSI {rsi_val:.2f} tidak overbought (<{rsi_sell_thr})",
                meta={"rsi": rsi_val, "trend": trend},
            )

        if not self.is_bearish_rejection(candles_15m):
            return Signal(
                reason="Tidak ada bearish rejection candle",
                meta={"rsi": rsi_val, "trend": trend},
            )

        if len(candles_15m) < 25:
            return Signal(
                reason="Data 15m tidak cukup untuk EMA20",
                meta={"rsi": rsi_val, "trend": trend},
            )
        _, _, _, close_15m, _ = _to_arrays(candles_15m)
        ema20_15m = ema(close_15m, 20)
        if np.isnan(ema20_15m[-1]):
            return Signal(
                reason="EMA20 15m warming up",
                meta={"rsi": rsi_val, "trend": trend},
            )
        proximity = float(self._setting("ema_proximity_pct", 0.005))
        if abs(close_15m[-1] - ema20_15m[-1]) / close_15m[-1] >= proximity:
            return Signal(
                reason="Harga tidak dekat EMA20 15m",
                meta={"rsi": rsi_val, "trend": trend, "ema20_15m": float(ema20_15m[-1])},
            )

        if not self.is_volume_healthy(candles_15m):
            return Signal(
                reason="Volume terlalu rendah",
                meta={"rsi": rsi_val, "trend": trend},
            )

        latest = candles_15m[-1]
        if not self.is_strong_candle(latest):
            return Signal(
                reason="Candle lemah (body <= wick)",
                meta={"rsi": rsi_val, "trend": trend},
            )

        reason = "RSI overbought + bearish rejection"
        logger.info(f"[{self.__class__.__name__}] {reason} | trend={trend} rsi={rsi_val:.2f}")
        return Signal(
            should_sell=True,
            reason=reason,
            meta={"rsi": rsi_val, "trend": trend},
        )

    def evaluate(
        self,
        candles_1h: List[Candle],
        candles_4h: List[Candle],
        gas_gwei: float | None,
        candles_15m: Optional[List[Candle]] = None,
    ) -> Signal:
        """StrategyProtocol-compatible evaluate dengan ekstensi candles_15m.

        Parameter ``candles_15m`` opsional untuk backward-compat dengan
        protokol existing, namun strategi ini MEMERLUKAN data 15m.
        Jika None, return HOLD.
        """
        if candles_15m is None:
            return Signal(reason="No 15m data", meta={})

        max_gas = float(getattr(self.s, "max_gas_gwei", 2.0))
        if gas_gwei is not None and gas_gwei > max_gas:
            return Signal(
                reason=f"Gas terlalu tinggi ({gas_gwei:.3f} > {max_gas})",
                meta={},
            )

        # Compute RSI sekali untuk semua jenis sinyal
        rsi_val = self.get_rsi(candles_15m)

        buy_sig = self._check_buy_conditions(candles_15m, candles_1h, candles_4h)
        if buy_sig.should_buy:
            return buy_sig

        sell_sig = self._check_sell_conditions(candles_15m, candles_1h, candles_4h)
        if sell_sig.should_sell:
            return sell_sig

        reason = buy_sig.reason if buy_sig.reason else sell_sig.reason
        if not reason:
            reason = "Tidak ada sinyal entry"
        meta = buy_sig.meta if buy_sig.meta else sell_sig.meta

        # Pastikan RSI selalu ada di meta
        if isinstance(meta, dict) and "rsi" not in meta:
            meta["rsi"] = rsi_val

        return Signal(reason=reason, meta=meta)
