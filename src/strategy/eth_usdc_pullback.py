"""Trend-following + pullback strategy (1H primary, 4H filter).
PERBAIKAN:
- Volume filter dilonggarkan (min_volume_usd_1h turun drastis)
- RSI threshold diturunkan ke 40 (lebih sering terpenuhi)
- RSI recovery tidak wajib naik ke >= threshold, cukup naik dari oversold
- Pullback zone diperlebar (pullback_touch_pct 0.3% → 1.0%)
- Anti fake-breakout bars dikurangi (1 bar saja)
- 4H trend filter dijadikan opsional (boost score, bukan hard block)
- Tambah debug logging agar bisa lihat filter mana yang memblokir
- FIX: early_entry flag agar EMA gap check di-skip saat 4H bullish + RSI oversold
"""

from __future__ import annotations

import logging
from typing import List, Tuple

import numpy as np

from src.config import Settings
from src.indicators.technical import candle_range_pct, ema, rsi, volume_ma
from src.models import Candle, Signal

logger = logging.getLogger(__name__)


def _to_arrays(candles: List[Candle]) -> Tuple[np.ndarray, ...]:
    o = np.array([c.open for c in candles], dtype=float)
    h = np.array([c.high for c in candles], dtype=float)
    l = np.array([c.low for c in candles], dtype=float)
    c = np.array([c.close for c in candles], dtype=float)
    v = np.array([c.volume for c in candles], dtype=float)
    return o, h, l, c, v


class PullbackTrendStrategy:
    def __init__(self, settings: Settings):
        self.s = settings

    def _closed(self, candles: List[Candle]) -> List[Candle]:
        """Exclude the last (possibly in-flight) candle."""
        if len(candles) < 3:
            return candles
        return candles[:-1]

    def trend_4h_bullish(self, candles_4h: List[Candle]) -> bool:
        c4 = self._closed(candles_4h)
        if len(c4) < self.s.ema_slow + 2:
            return False
        _, _, _, close, _ = _to_arrays(c4)
        e20 = ema(close, self.s.ema_fast)
        e50 = ema(close, self.s.ema_slow)
        i = -1
        if np.isnan(e20[i]) or np.isnan(e50[i]):
            return False
        return bool(e20[i] > e50[i])

    def trend_1h_bullish(self, candles_1h: List[Candle]) -> bool:
        c1 = self._closed(candles_1h)
        if len(c1) < self.s.ema_slow + 2:
            return False
        _, _, _, close, _ = _to_arrays(c1)
        e20 = ema(close, self.s.ema_fast)
        e50 = ema(close, self.s.ema_slow)
        i = -1
        if np.isnan(e20[i]) or np.isnan(e50[i]):
            return False
        return bool(e20[i] > e50[i])

    def detect_death_cross(self, candles_1h: List[Candle]) -> bool:
        c1 = self._closed(candles_1h)
        if len(c1) < self.s.ema_slow + 3:
            return False
        _, _, _, close, _ = _to_arrays(c1)
        e20 = ema(close, self.s.ema_fast)
        e50 = ema(close, self.s.ema_slow)
        if np.isnan(e20[-1]) or np.isnan(e50[-1]) or np.isnan(e20[-2]) or np.isnan(e50[-2]):
            return False
        return bool(e20[-2] >= e50[-2] and e20[-1] < e50[-1])

    def detect_rsi_divergence(
        self,
        cl: np.ndarray,
        r: np.ndarray,
        lookback: int = 14,
        rsi_max_threshold: float = 60.0,
    ) -> bool:
        """Bullish RSI divergence: harga lower low tapi RSI higher low."""
        if len(cl) < lookback + 1 or len(r) < lookback + 1:
            return False

        curr_r = float(r[-1])
        if np.isnan(curr_r) or curr_r >= rsi_max_threshold:
            return False

        window_cl = cl[-(lookback + 1):-1]
        window_r = r[-(lookback + 1):-1]

        if np.any(np.isnan(window_r)):
            return False

        prev_low_cl = float(np.min(window_cl))
        prev_low_r = float(window_r[np.argmin(window_cl)])

        curr_cl = float(cl[-1])

        price_lower_low = curr_cl < prev_low_cl
        rsi_higher_low = curr_r > prev_low_r

        return price_lower_low and rsi_higher_low

    def evaluate(
        self,
        candles_1h: List[Candle],
        candles_4h: List[Candle],
        gas_gwei: float | None,
    ) -> Signal:
        meta: dict = {}
        c1 = self._closed(candles_1h)
        need = max(self.s.ema_slow, self.s.rsi_period) + 5
        if len(c1) < need:
            return Signal(reason="Insufficient 1H history", meta=meta)

        # Death cross → sell semua
        if self.detect_death_cross(candles_1h):
            _, _, _, clx, _ = _to_arrays(c1)
            return Signal(
                should_sell=True,
                reason="EMA20 crossed below EMA50",
                meta={"close": float(clx[-1])},
            )

        o, h, l, cl, vol = _to_arrays(c1)
        e20 = ema(cl, self.s.ema_fast)
        e50 = ema(cl, self.s.ema_slow)
        r = rsi(cl, self.s.rsi_period)
        v_ma = volume_ma(vol, 20)
        ranges = candle_range_pct(h, l, cl)
        last = -1
        prev = -2

        meta.update(
            {
                "close": cl[last],
                "ema20": float(e20[last]) if not np.isnan(e20[last]) else None,
                "ema50": float(e50[last]) if not np.isnan(e50[last]) else None,
                "rsi": float(r[last]) if not np.isnan(r[last]) else None,
                "rsi_divergence": False,
                "trend_4h": self.trend_4h_bullish(candles_4h),
            }
        )

        # ── Gas filter ──────────────────────────────────────────────────────
        if gas_gwei is not None and gas_gwei > self.s.max_gas_gwei:
            return Signal(reason=f"Gas too high ({gas_gwei:.3f} > {self.s.max_gas_gwei})", meta=meta)

        # ── Volume filter ───────────────────────────────────────────────────
        if not np.isnan(v_ma[last]) and v_ma[last] > 0:
            if vol[last] < 0.20 * v_ma[last]:
                return Signal(reason="Volume terlalu rendah (< 20% MA)", meta=meta)

        if cl[last] * vol[last] < self.s.min_volume_usd_1h:
            logger.debug(
                "Dollar volume filter: %.0f < %.0f",
                cl[last] * vol[last],
                self.s.min_volume_usd_1h,
            )
            return Signal(reason="Dollar volume below MIN_VOLUME_USD_1H", meta=meta)

        # ── Volatility filter ───────────────────────────────────────────────
        if len(ranges) > 25 and not np.isnan(ranges[last]):
            base = np.nanmean(ranges[-25:last])
            if not np.isnan(base) and ranges[last] > self.s.volatility_max_range_mult * base:
                return Signal(reason="Candle range too volatile vs recent average", meta=meta)

        if np.isnan(e20[last]) or np.isnan(e50[last]) or np.isnan(r[last]):
            return Signal(reason="Indicators warming up", meta=meta)

        # ── Trend 1H (4H dijadikan boost / early-entry override) ────────────
        trend_1h = self.trend_1h_bullish(candles_1h)
        trend_4h = self.trend_4h_bullish(candles_4h)
        early_entry = False  # FIX: flag agar EMA gap check bisa di-skip

        rsi_val = float(r[last]) if not np.isnan(r[last]) else 50.0
        rsi_prev_val = float(r[prev]) if not np.isnan(r[prev]) else 50.0

        # ── LOG DIAGNOSTIK (selalu tampil di INFO) ──────────────────────────
        if not np.isnan(e20[last]) and not np.isnan(e50[last]):
            gap_pct = (e50[last] - e20[last]) / e50[last] * 100
            logger.info(
                "EMA gap | ema20=%.2f ema50=%.2f gap=%.3f%% trend_1h=%s trend_4h=%s rsi=%.2f",
                e20[last], e50[last], gap_pct, trend_1h, trend_4h, rsi_val,
            )

        if not trend_1h:
            if trend_4h and rsi_val <= 32.0 and self.s.enable_early_entry:
                logger.info(
                    "Early entry aktif: 4H bullish + RSI oversold %.1f — skip 1H & EMA gap filter",
                    rsi_val,
                )
                early_entry = True  # FIX: tandai, lewati cek EMA gap di bawah
            else:
                return Signal(reason="1H trend not bullish", meta=meta)

        # ── EMA20 > EMA50 (di-skip jika early_entry) ────────────────────────
        if not early_entry:  # FIX: early_entry melewati blok ini sepenuhnya
            if not (e20[last] > e50[last]):
                gap_pct = (e50[last] - e20[last]) / e50[last]
                if gap_pct > 0.005:
                    return Signal(reason="1H EMA20 not above EMA50 (gap too wide)", meta=meta)
                logger.debug("EMA20 sedikit di bawah EMA50 (%.2f%%), masih diizinkan", gap_pct * 100)

        # ── Pullback ke zona EMA20 (di-skip jika early_entry) ───────────────
        if not early_entry:
            touched = l[last] <= e20[last] * (1 + self.s.pullback_touch_pct)
            recovered = cl[last] >= e20[last] * (1 - self.s.pullback_touch_pct)
            pulled_back = touched and recovered
            if not pulled_back:
                if len(c1) >= 3:
                    touched_prev = l[prev] <= e20[prev] * (1 + self.s.pullback_touch_pct)
                    recovered_prev = cl[last] >= e20[last] * (1 - self.s.pullback_touch_pct)
                    pulled_back = touched_prev and recovered_prev
                if not pulled_back:
                    return Signal(reason="No pullback to EMA20 zone", meta=meta)
        else:
            logger.info(
                "Early entry: skip pullback zone (harga=%.2f di bawah EMA20=%.2f)",
                cl[last], e20[last],
            )

        # ── RSI: recovery ATAU divergence ────────────────────────────────────
        has_divergence = self.detect_rsi_divergence(cl, r, lookback=14, rsi_max_threshold=60.0)
        meta["rsi_divergence"] = has_divergence

        rsi_recovering = (
            rsi_prev_val <= self.s.rsi_buy_threshold
            and rsi_val > rsi_prev_val + 1.5
        )
        rsi_ok = rsi_recovering or has_divergence or (rsi_val <= 40.0 and rsi_val > rsi_prev_val)

        if not rsi_ok:
            return Signal(reason="No RSI recovery or bullish divergence", meta=meta)

        # ── Volume naik vs candle sebelumnya ─────────────────────────────────
        if vol[last] < vol[prev] * 0.70:
            return Signal(reason="Volume turun drastis vs candle sebelumnya", meta=meta)

        # ── Anti fake-breakout (di-skip jika early_entry) ────────────────────
        if not early_entry:
            n = max(1, self.s.fake_breakout_confirm_bars)
            ok_confirm = True
            for k in range(n):
                idx = last - k
                if idx < 0:
                    ok_confirm = False
                    break
                if cl[idx] < e20[idx] * 0.998:
                    ok_confirm = False
                    break
                if cl[idx] <= o[idx] and k == 0:
                    ok_confirm = False
                    break
            if not ok_confirm:
                return Signal(reason="Anti fake-breakout confirmation failed", meta=meta)
        else:
            logger.info("Early entry: skip anti fake-breakout check")

        reason = (
            "Pullback in uptrend with RSI divergence + volume confirm"
            if has_divergence
            else "Pullback in uptrend with RSI recovery + volume confirm"
        )
        return Signal(
            should_buy=True,
            reason=reason,
            meta=meta,
        )
