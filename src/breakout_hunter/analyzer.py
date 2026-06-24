"""Breakout detection and technical indicator computation."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional

from src.models import Candle


@dataclass
class BreakoutCheck:
    """Result of a single breakout evaluation."""

    breakout: bool
    pivot_high: float
    close: float
    atr: float
    volume_ratio: float
    rsi: float
    reason: str


@dataclass
class Indicators:
    """Computed technical indicators for the most recent candle."""

    atr: float
    rsi: float
    volume_sma: float
    volume_ratio: float  # current vol / SMA


class BreakoutAnalyzer:
    """Detects price breakouts and computes indicators.

    All methods are pure and stateless — they only read candle data.
    """

    def __init__(
        self,
        pivot_lookback: int = 4,
        volume_ma_period: int = 20,
        volume_spike_mult: float = 1.5,
        rsi_period: int = 14,
        rsi_entry_threshold: float = 55.0,
        atr_period: int = 14,
        stop_loss_atr_mult: float = 1.5,
    ) -> None:
        self.pivot_lookback = pivot_lookback
        self.volume_ma_period = volume_ma_period
        self.volume_spike_mult = volume_spike_mult
        self.rsi_period = rsi_period
        self.rsi_entry_threshold = rsi_entry_threshold
        self.atr_period = atr_period
        self.stop_loss_atr_mult = stop_loss_atr_mult

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def check_breakout(self, candles: List[Candle]) -> Optional[BreakoutCheck]:
        """Return breakout signal if conditions are met, else None.

        Entry conditions (all must be true):
        1. Price closes above the pivot high of the prior `pivot_lookback` bars.
        2. Volume > volume_spike_mult × 20-bar volume SMA.
        3. RSI(14) > rsi_entry_threshold.

        Requires at least pivot_lookback + volume_ma_period + rsi_period candles.
        """
        min_required = self.pivot_lookback + self.volume_ma_period + self.rsi_period
        if len(candles) < min_required:
            return None

        # Last closed candle is the candidate
        current = candles[-1]
        prev = candles[-2:]

        # 1. Pivot high from prior `pivot_lookback` bars (excluding current)
        lookback_start = -(self.pivot_lookback + 1)
        prior = candles[lookback_start:-1]
        pivot_high = max(c.high for c in prior)

        price_broke = current.close > pivot_high

        # 2. Volume confirmation
        ind = self._compute_indicators(candles)
        vol_confirmed = ind.volume_ratio >= self.volume_spike_mult

        # 3. RSI momentum
        rsi_ok = ind.rsi > self.rsi_entry_threshold

        if price_broke and vol_confirmed and rsi_ok:
            reason = (
                f"breakout above pivot {pivot_high:.4f} "
                f"vol_ratio={ind.volume_ratio:.2f} rsi={ind.rsi:.1f}"
            )
            return BreakoutCheck(
                breakout=True,
                pivot_high=pivot_high,
                close=current.close,
                atr=ind.atr,
                volume_ratio=ind.volume_ratio,
                rsi=ind.rsi,
                reason=reason,
            )

        # Detailed failure reason for logging
        reasons: List[str] = []
        if not price_broke:
            reasons.append(f"no_break(pivot={pivot_high:.4f}, close={current.close:.4f})")
        if not vol_confirmed:
            reasons.append(f"low_vol(vol_ratio={ind.volume_ratio:.2f})")
        if not rsi_ok:
            reasons.append(f"rsi_low({ind.rsi:.1f})")

        return BreakoutCheck(
            breakout=False,
            pivot_high=pivot_high,
            close=current.close,
            atr=ind.atr,
            volume_ratio=ind.volume_ratio,
            rsi=ind.rsi,
            reason="; ".join(reasons),
        )

    def compute_indicators(self, candles: List[Candle]) -> Optional[Indicators]:
        """Return indicators for the most recent candle."""
        min_required = max(self.volume_ma_period, self.rsi_period) + self.atr_period
        if len(candles) < min_required:
            return None
        return self._compute_indicators(candles)

    # ------------------------------------------------------------------
    # Internal indicator helpers
    # ------------------------------------------------------------------

    def _compute_indicators(self, candles: List[Candle]) -> Indicators:
        atr = self._true_range_atr(candles)
        rsi = self._rsi(candles)
        vol_sma = self._volume_sma(candles)
        cur_vol = candles[-1].volume
        vol_ratio = cur_vol / vol_sma if vol_sma > 0 else 0.0
        return Indicators(
            atr=atr,
            rsi=rsi,
            volume_sma=vol_sma,
            volume_ratio=vol_ratio,
        )

    def _true_range_atr(self, candles: List[Candle]) -> float:
        """Compute Average True Range over `atr_period` bars."""
        period = self.atr_period
        if len(candles) < period + 1:
            return 0.0
        trs: List[float] = []
        for i in range(len(candles) - period, len(candles)):
            high = candles[i].high
            low = candles[i].low
            prev_close = candles[i - 1].close
            tr = max(
                high - low,
                abs(high - prev_close),
                abs(low - prev_close),
            )
            trs.append(tr)
        return sum(trs) / len(trs) if trs else 0.0

    def _rsi(self, candles: List[Candle]) -> float:
        """Compute RSI(14) for the most recent candle."""
        period = self.rsi_period
        if len(candles) < period + 1:
            return 50.0
        gains: List[float] = []
        losses: List[float] = []
        for i in range(len(candles) - period, len(candles)):
            delta = candles[i].close - candles[i - 1].close
            if delta > 0:
                gains.append(delta)
                losses.append(0.0)
            else:
                gains.append(0.0)
                losses.append(abs(delta))
        avg_gain = sum(gains) / period
        avg_loss = sum(losses) / period
        if avg_loss == 0:
            return 100.0
        rs = avg_gain / avg_loss
        return 100.0 - (100.0 / (1.0 + rs))

    def _volume_sma(self, candles: List[Candle]) -> float:
        """Simple moving average of volume over `volume_ma_period`."""
        period = self.volume_ma_period
        if len(candles) < period:
            return 0.0
        window = [c.volume for c in candles[-period:]]
        return sum(window) / period