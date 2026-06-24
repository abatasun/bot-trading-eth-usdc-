"""Regime-gated strategy wrapper.

Membungkus strategi inner (mis. ``DonchianBreakoutATR`` atau
``PullbackTrendStrategy``) dan hanya meneruskan sinyal BUY-nya saat
``RegimeDetector`` menyatakan regime saat ini termasuk dalam set
``regime_allow_entry``.

Penting:

- Sinyal SELL (mis. exit defensif breakout, death cross pullback)
  TETAP DITERUSKAN apa pun regime-nya. Tujuannya supaya posisi yang
  sudah terbuka tidak tertahan saat kondisi memburuk.
- Tambah ``meta["regime"]`` untuk transparansi & metrik.
"""

from __future__ import annotations

import logging
from typing import List, Set

from src.config import Settings
from src.models import Candle, Signal
from src.strategy.regime import Regime, RegimeDetector

logger = logging.getLogger(__name__)


def _parse_allowed(spec: str) -> Set[Regime]:
    out: Set[Regime] = set()
    for token in (spec or "").split(","):
        t = token.strip().lower()
        if not t:
            continue
        try:
            out.add(Regime(t))
        except ValueError:
            logger.warning("Regime tidak dikenal di regime_allow_entry: %r", t)
    if not out:
        out = {Regime.TREND_UP}  # fallback aman
    return out


class RegimeGatedStrategy:
    """Bungkus strategi inner dengan filter regime."""

    def __init__(self, settings: Settings, inner) -> None:
        self.s = settings
        self.inner = inner
        self.detector = RegimeDetector(settings)
        self.allowed = _parse_allowed(settings.regime_allow_entry)

    def evaluate(
        self,
        candles_1h: List[Candle],
        candles_4h: List[Candle],
        gas_gwei: float | None,
    ) -> Signal:
        sig = self.inner.evaluate(candles_1h, candles_4h, gas_gwei=gas_gwei)
        reading = self.detector.read(candles_1h)
        sig.meta["regime"] = reading.regime.value
        sig.meta["regime_smoothed"] = reading.is_smoothed
        sig.meta["adx"] = reading.adx
        sig.meta["ema_slope_pct"] = reading.ema_slope_pct

        # SELL signals diteruskan apa adanya — exit defensif tidak dipengaruhi gate.
        if not sig.should_buy:
            return sig

        if not reading.is_smoothed:
            return Signal(
                reason=f"Regime belum stabil ({reading.regime.value}, butuh {self.s.regime_min_consecutive} bar konsisten)",
                meta=sig.meta,
            )
        if reading.regime not in self.allowed:
            return Signal(
                reason=f"Regime {reading.regime.value} tidak diizinkan (allow={sorted(r.value for r in self.allowed)})",
                meta=sig.meta,
            )
        return sig
