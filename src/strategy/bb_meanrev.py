"""Bollinger Band mean-reversion (long-only).

Hipotesis berbeda dari strategi sebelumnya:

- Pullback (eksisting): mean-revert TAPI dalam uptrend → butuh trend untuk
  diandalkan, gagal di range.
- Breakout: trend continuation → gagal di range.
- BB mean-rev: oversold-bounce di range. Entry hanya saat:
  1. close <= lower band (overstretched),
  2. RSI < bb_rsi_max (oversold confirmation),
  3. lebar band (upper-lower)/middle >= threshold (volatilitas hidup;
     hindari entry di "death zone" volatilitas mati saat band nyaris rapat).

Exit:
- TP = middle band (kembali ke rata-rata, bukan trailing).
- SL = entry − ATR × bb_atr_sl_mult.

Strategi ini sengaja TIDAK pakai filter trend EMA atau ADX di dalam
dirinya. Filter regime (gate ke RANGE) dilakukan di luar lewat
``RegimeGatedStrategy``. Pemisahan ini menjaga setiap modul fokus.
"""

from __future__ import annotations

import logging
from typing import List

import numpy as np

from src.config import Settings
from src.indicators.technical import atr, bollinger, rsi
from src.models import Candle, Signal

logger = logging.getLogger(__name__)


def _arrays(candles: List[Candle]):
    o = np.array([c.open for c in candles], dtype=float)
    h = np.array([c.high for c in candles], dtype=float)
    l = np.array([c.low for c in candles], dtype=float)
    c = np.array([c.close for c in candles], dtype=float)
    v = np.array([c.volume for c in candles], dtype=float)
    return o, h, l, c, v


class BollingerMeanReversion:
    def __init__(self, settings: Settings):
        self.s = settings

    def _closed(self, candles: List[Candle]) -> List[Candle]:
        return candles[:-1] if len(candles) > 2 else candles

    def evaluate(
        self,
        candles_1h: List[Candle],
        candles_4h: List[Candle],
        gas_gwei: float | None,
    ) -> Signal:
        meta: dict = {}
        c1 = self._closed(candles_1h)
        need = max(self.s.bb_period, self.s.rsi_period, 14) + 5
        if len(c1) < need:
            return Signal(reason="Insufficient 1H history", meta=meta)

        o, h, l, cl, v = _arrays(c1)
        lower, middle, upper = bollinger(cl, self.s.bb_period, self.s.bb_k)
        a = atr(h, l, cl, 14)
        r = rsi(cl, self.s.rsi_period)

        i = -1
        last_close = float(cl[i])
        meta.update({
            "close": last_close,
            "bb_lower": float(lower[i]) if not np.isnan(lower[i]) else None,
            "bb_middle": float(middle[i]) if not np.isnan(middle[i]) else None,
            "bb_upper": float(upper[i]) if not np.isnan(upper[i]) else None,
            "rsi": float(r[i]) if not np.isnan(r[i]) else None,
            "atr": float(a[i]) if not np.isnan(a[i]) else None,
        })

        # ── Exit: tutup posisi jika sudah hit middle (tujuan mean reversion) ──
        # Catatan: TP/SL eksplisit di-handle RiskManager. Tidak ada sinyal
        # sell terpisah dari strategi ini — exit lewat TP/SL sudah cukup.

        # ── Gas filter ─────────────────────────────────────────────────────
        if gas_gwei is not None and gas_gwei > self.s.max_gas_gwei:
            return Signal(reason=f"Gas too high ({gas_gwei:.3f})", meta=meta)

        # ── Volume USD filter ──────────────────────────────────────────────
        if last_close * v[i] < self.s.min_volume_usd_1h:
            return Signal(reason="Dollar volume below MIN_VOLUME_USD_1H", meta=meta)

        if (np.isnan(lower[i]) or np.isnan(middle[i]) or np.isnan(upper[i])
                or np.isnan(r[i]) or np.isnan(a[i])):
            return Signal(reason="Indicators warming up", meta=meta)

        # ── Filter lebar band: jangan entry di volatilitas mati ────────────
        band_width_pct = (upper[i] - lower[i]) / middle[i] * 100 if middle[i] > 0 else 0.0
        meta["band_width_pct"] = band_width_pct
        if band_width_pct < self.s.bb_min_band_width_pct:
            return Signal(reason=f"BB band terlalu sempit ({band_width_pct:.2f}%)", meta=meta)

        # ── Trigger: close <= lower band & RSI oversold ───────────────────
        if last_close > lower[i]:
            return Signal(reason=f"Close {last_close:.2f} > lower band {lower[i]:.2f}", meta=meta)

        if r[i] >= self.s.bb_rsi_max:
            return Signal(reason=f"RSI {r[i]:.1f} tidak oversold (>= {self.s.bb_rsi_max})", meta=meta)

        sl = last_close - a[i] * self.s.bb_atr_sl_mult
        tp = float(middle[i])
        if sl >= last_close or tp <= last_close:
            return Signal(reason="SL/TP tidak valid", meta=meta)

        return Signal(
            should_buy=True,
            reason=f"BB-revert {last_close:.2f} <= lower {lower[i]:.2f} (RSI {r[i]:.1f})",
            meta=meta,
            stop_loss=float(sl),
            take_profit=tp,
        )
