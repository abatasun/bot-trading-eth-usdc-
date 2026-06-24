"""Donchian breakout dengan filter ADX dan exit ATR-based.

Filosofi yang berbeda dari strategi pullback eksisting:

- Strategi pullback bertaruh pada **mean reversion ke EMA20** dalam uptrend.
  Kalau pasar saw-tooth atau range, banyak fake-bounce yang kena SL.
- Breakout bertaruh pada **kontinuasi trend**: hanya entry saat harga
  menembus high N-bar terakhir DAN ADX menunjukkan trend cukup kuat.
  Saat range, ADX rendah → entry diblokir → tidak ada whipsaw kecil.

Aturan entry (LONG saja, sesuai bot eksisting):

1. Hitung Donchian high (period bar, default 20). Bar saat ini bukan
   bagian dari window (pakai shift) → close > previous N-bar high =
   breakout valid.
2. Filter ADX: butuh `adx >= breakout_adx_min` (default 22).
3. Filter volume: 1.2× rata-rata 20 bar terakhir, untuk hindari breakout
   tipis tanpa partisipasi.
4. Filter gas (sama dengan strategi lain).

Exit:

- Stop loss: entry − (ATR × `breakout_atr_sl_mult`). ATR period 14.
- Take profit: entry + (ATR × `breakout_atr_tp_mult`).
- Trailing: dinonaktifkan supaya R:R nominal terealisasi (sesuai temuan
  bahwa trailing memotong winner di strategi pullback).

Strategi ini juga mengeluarkan signal **should_sell** (close all) saat
close < Donchian low N-bar — sebagai exit defensif kalau breakout gagal
sebelum SL kena.
"""

from __future__ import annotations

import logging
from typing import List

import numpy as np

from src.config import Settings
from src.indicators.technical import (
    adx,
    atr,
    donchian_high,
    donchian_low,
    volume_ma,
)
from src.models import Candle, Signal

logger = logging.getLogger(__name__)


def _arrays(candles: List[Candle]):
    o = np.array([c.open for c in candles], dtype=float)
    h = np.array([c.high for c in candles], dtype=float)
    l = np.array([c.low for c in candles], dtype=float)
    c = np.array([c.close for c in candles], dtype=float)
    v = np.array([c.volume for c in candles], dtype=float)
    return o, h, l, c, v


class DonchianBreakoutATR:
    """Channel breakout (1H) + filter ADX + ATR exits."""

    def __init__(self, settings: Settings):
        self.s = settings

    def _closed(self, candles: List[Candle]) -> List[Candle]:
        if len(candles) < 3:
            return candles
        return candles[:-1]

    def evaluate(
        self,
        candles_1h: List[Candle],
        candles_4h: List[Candle],
        gas_gwei: float | None,
    ) -> Signal:
        meta: dict = {}
        c1 = self._closed(candles_1h)
        period = self.s.breakout_channel_period
        atr_p = self.s.breakout_atr_period

        # Butuh data cukup untuk ADX (~ 2× period).
        need = max(period + 5, atr_p * 2 + 5, 30)
        if len(c1) < need:
            return Signal(reason="Insufficient 1H history", meta=meta)

        o, h, l, cl, v = _arrays(c1)

        dh = donchian_high(h, period)
        dl = donchian_low(l, period)
        a = atr(h, l, cl, atr_p)
        ax = adx(h, l, cl, atr_p)
        vma = volume_ma(v, 20)

        i = -1
        last_close = float(cl[i])
        meta.update(
            {
                "close": last_close,
                "donchian_high": float(dh[i]) if not np.isnan(dh[i]) else None,
                "donchian_low": float(dl[i]) if not np.isnan(dl[i]) else None,
                "atr": float(a[i]) if not np.isnan(a[i]) else None,
                "adx": float(ax[i]) if not np.isnan(ax[i]) else None,
            }
        )

        # ── EXIT defensif: tutup posisi kalau close < Donchian low ─────────
        if not np.isnan(dl[i]) and last_close < dl[i]:
            return Signal(
                should_sell=True,
                reason=f"Close {last_close:.2f} < Donchian low {dl[i]:.2f}",
                meta=meta,
            )

        # ── Gas filter ─────────────────────────────────────────────────────
        if gas_gwei is not None and gas_gwei > self.s.max_gas_gwei:
            return Signal(reason=f"Gas too high ({gas_gwei:.3f} > {self.s.max_gas_gwei})", meta=meta)

        # ── Volume filter (dollar volume) ─────────────────────────────────
        if last_close * v[i] < self.s.min_volume_usd_1h:
            return Signal(reason="Dollar volume below MIN_VOLUME_USD_1H", meta=meta)

        # ── Indikator harus sudah warm-up ──────────────────────────────────
        if (
            np.isnan(dh[i]) or np.isnan(a[i]) or np.isnan(ax[i])
            or np.isnan(vma[i]) or vma[i] <= 0
        ):
            return Signal(reason="Indicators warming up", meta=meta)

        # ── Filter ADX ─────────────────────────────────────────────────────
        if ax[i] < self.s.breakout_adx_min:
            return Signal(reason=f"ADX {ax[i]:.1f} < min {self.s.breakout_adx_min}", meta=meta)

        # ── Filter volume relatif ─────────────────────────────────────────
        if v[i] < 1.2 * vma[i]:
            return Signal(reason="Volume di bawah 1.2x MA20", meta=meta)

        # ── Trigger breakout: close > Donchian high (window N bar terakhir)
        # donchian_high di sini sudah menggunakan window [i-period:i] (tidak
        # termasuk bar saat ini), jadi close[i] > dh[i] = breakout sejati.
        if last_close <= dh[i]:
            return Signal(reason="Belum ada breakout di atas Donchian high", meta=meta)

        # ── Bangun SL/TP eksplisit dari ATR ────────────────────────────────
        sl = last_close - a[i] * self.s.breakout_atr_sl_mult
        tp = last_close + a[i] * self.s.breakout_atr_tp_mult
        if sl >= last_close or tp <= last_close:
            return Signal(reason="ATR menghasilkan SL/TP tidak valid", meta=meta)

        meta["sl"] = float(sl)
        meta["tp"] = float(tp)
        return Signal(
            should_buy=True,
            reason=(
                f"Breakout {period}-bar @ {last_close:.2f} "
                f"(ADX {ax[i]:.1f}, ATR {a[i]:.2f})"
            ),
            meta=meta,
            stop_loss=float(sl),
            take_profit=float(tp),
        )
