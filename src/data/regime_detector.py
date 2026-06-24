"""Market Regime Detector — classify market state for adaptive parameters.

Regimes:
- STRONG_BULL: EMA100 > EMA200, ADX > 25, price > EMA100 + 5%
- WEAK_BULL: EMA100 > EMA200, ADX < 25 or price near EMA100
- RANGING: ADX < 20, EMA100 ≈ EMA200 (within 2%)
- WEAK_BEAR: EMA100 < EMA200, ADX < 25
- STRONG_BEAR: EMA100 < EMA200, ADX > 25, price < EMA100 - 5%

Uses 4H candles for stability (less noise than 1H).
Pure function — no I/O.
"""

from __future__ import annotations

from enum import Enum
from typing import List, Optional

import numpy as np

from src.indicators.technical import adx, ema
from src.models import Candle


class MarketRegime(str, Enum):
    STRONG_BULL = "strong_bull"
    WEAK_BULL = "weak_bull"
    RANGING = "ranging"
    WEAK_BEAR = "weak_bear"
    STRONG_BEAR = "strong_bear"


def detect_regime(candles_4h: List[Candle], *, min_bars: int = 210) -> Optional[MarketRegime]:
    """Detect current market regime from 4H candles.

    Returns None if insufficient data.
    """
    if len(candles_4h) < min_bars:
        return None

    closes = np.array([c.close for c in candles_4h], dtype=float)
    highs = np.array([c.high for c in candles_4h], dtype=float)
    lows = np.array([c.low for c in candles_4h], dtype=float)

    ema100 = ema(closes, 100)
    ema200 = ema(closes, 200)
    adx_arr = adx(highs, lows, closes, 14)

    e100 = float(ema100[-1])
    e200 = float(ema200[-1])
    adx_val = float(adx_arr[-1]) if not np.isnan(adx_arr[-1]) else 15.0
    price = float(closes[-1])

    if np.isnan(e100) or np.isnan(e200):
        return None

    # Trend direction
    bullish = e100 > e200
    ema_spread_pct = abs(e100 - e200) / e200 * 100

    # Price distance from EMA100
    price_dist_pct = (price - e100) / e100 * 100

    # Ranging: EMAs very close together + low ADX
    if ema_spread_pct < 2.0 and adx_val < 20:
        return MarketRegime.RANGING

    if bullish:
        if adx_val > 25 and price_dist_pct > 3.0:
            return MarketRegime.STRONG_BULL
        return MarketRegime.WEAK_BULL
    else:
        if adx_val > 25 and price_dist_pct < -3.0:
            return MarketRegime.STRONG_BEAR
        return MarketRegime.WEAK_BEAR


# Adaptive parameter presets per regime
REGIME_PARAMS = {
    MarketRegime.STRONG_BULL: {
        "buy_rsi_max": 35.0,       # relax — buy dips in bull
        "sell_rsi_min": 80.0,      # ketat — don't sell too early
        "buy_tranche_pct": 0.45,   # bigger buys
        "sell_tranche_pct": 0.20,  # smaller sells
        "buy_cooldown_hours": 6.0,
        "sell_cooldown_hours": 18.0,
    },
    MarketRegime.WEAK_BULL: {
        "buy_rsi_max": 30.0,
        "sell_rsi_min": 75.0,
        "buy_tranche_pct": 0.35,
        "sell_tranche_pct": 0.30,
        "buy_cooldown_hours": 10.0,
        "sell_cooldown_hours": 12.0,
    },
    MarketRegime.RANGING: {
        "buy_rsi_max": 28.0,
        "sell_rsi_min": 72.0,
        "buy_tranche_pct": 0.30,
        "sell_tranche_pct": 0.35,
        "buy_cooldown_hours": 12.0,
        "sell_cooldown_hours": 10.0,
    },
    MarketRegime.WEAK_BEAR: {
        "buy_rsi_max": 25.0,       # ketat — careful in bear
        "sell_rsi_min": 70.0,      # relax — sell rallies
        "buy_tranche_pct": 0.20,   # smaller buys
        "sell_tranche_pct": 0.40,  # bigger sells
        "buy_cooldown_hours": 18.0,
        "sell_cooldown_hours": 8.0,
    },
    MarketRegime.STRONG_BEAR: {
        "buy_rsi_max": 22.0,       # very ketat — only extreme panic
        "sell_rsi_min": 68.0,      # relax — sell any bounce
        "buy_tranche_pct": 0.15,   # tiny buys
        "sell_tranche_pct": 0.45,  # aggressive sells
        "buy_cooldown_hours": 24.0,
        "sell_cooldown_hours": 6.0,
    },
}
