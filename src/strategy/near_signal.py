"""Strategy NEAR_BUY/NEAR_SELL based on alert daemon conditions.

Uses 15m timeframe and evaluates conditions similar to alerts_fast.py
but converts alerts into trading signals.
"""
from __future__ import annotations

import numpy as np
from dataclasses import dataclass
from typing import List, Tuple, Optional

from src.models import Candle
from src.indicators.technical import (
    rsi, ema, atr, atr_spike_ratio, volume_spike_ratio,
    distance_from_ma_pct, is_bullish_rejection,
)


@dataclass
class NearSignal:
    action: str  # 'BUY', 'SELL', 'HOLD'
    confidence: float  # 0-1
    reason: str
    meta: dict


class NearSignalStrategy:
    """15m timeframe signal generator based on alert daemon logic."""
    
    def __init__(self, settings=None):
        self.settings = settings
    
    def _setting(self, key, default):
        if self.settings and hasattr(self.settings, key):
            return getattr(self.settings, key)
        return default
    
    def get_trend(self, candles_1h, candles_4h):
        """Determine trend from 1h and 4h EMAs."""
        if len(candles_1h) < 30 or len(candles_4h) < 50:
            return "neutral"
        c1h = np.array([c.close for c in candles_1h])
        c4h = np.array([c.close for c in candles_4h])
        e20_1h = ema(c1h, 20)
        e50_1h = ema(c1h, 50)
        e50_4h = ema(c4h, 50)
        if np.isnan(e20_1h[-1]) or np.isnan(e50_1h[-1]) or np.isnan(e50_4h[-1]):
            return "neutral"
        trend_1h = "bullish" if e20_1h[-1] > e50_1h[-1] else "bearish"
        trend_4h = "bullish" if e50_1h[-1] > e50_4h[-1] else "bearish"
        if trend_1h == "bullish" and trend_4h == "bullish":
            return "bullish"
        elif trend_1h == "bearish" and trend_4h == "bearish":
            return "bearish"
        return "neutral"
    
    def compute_buy_conditions(self, candles_15m, candles_1h, candles_4h):
        """Compute 6 buy conditions, return list of bool."""
        if len(candles_15m) < 25:
            return [False] * 6
        
        c15 = np.array([c.close for c in candles_15m])
        h15 = np.array([c.high for c in candles_15m])
        l15 = np.array([c.low for c in candles_15m])
        v15 = np.array([c.volume for c in candles_15m])
        
        rsi_val = rsi(c15, 14)[-1]
        ema20 = ema(c15, 20)[-1]
        dist_ema_pct = distance_from_ma_pct(c15, ema20)[-1] * 100
        atr_arr = atr(h15, l15, c15, 14)
        atr_spike = atr_spike_ratio(atr_arr, period=20)[-1]
        vol_spike = volume_spike_ratio(v15, period=20)[-1]
        rejection = is_bullish_rejection(candles_15m[-1].open, candles_15m[-1].high, candles_15m[-1].low, candles_15m[-1].close)
        
        conditions = [
            rsi_val <= 35,                                          # RSI oversold
            dist_ema_pct <= -3.0,                                    # Dist from EMA
            1.0 <= atr_spike <= 4.5,                                 # ATR in range
            vol_spike >= 0.9,                                       # Volume recovery
            rejection,                                               # Bullish rejection
            dist_ema_pct < 8.0                                       # Not parabolic
        ]
        return conditions, rsi_val, dist_ema_pct, atr_spike, vol_spike, rejection
    
    def compute_sell_conditions(self, candles_15m, candles_1h, candles_4h):
        """Compute 4 sell conditions, return list of bool."""
        if len(candles_15m) < 25:
            return [False] * 4
        
        c15 = np.array([c.close for c in candles_15m])
        h15 = np.array([c.high for c in candles_15m])
        l15 = np.array([c.low for c in candles_15m])
        v15 = np.array([c.volume for c in candles_15m])
        
        rsi_val = rsi(c15, 14)[-1]
        ema20 = ema(c15, 20)[-1]
        dist_ema_pct = distance_from_ma_pct(c15, ema20)[-1] * 100
        atr_arr = atr(h15, l15, c15, 14)
        atr_spike = atr_spike_ratio(atr_arr, period=20)[-1]
        vol_spike = volume_spike_ratio(v15, period=20)[-1]
        
        conditions = [
            rsi_val >= 65,                                          # RSI overbought
            dist_ema_pct >= 6.0,                                    # Above EMA
            vol_spike >= 1.5,                                       # Volume spike
            atr_spike < 2.5                                         # Not panic
        ]
        return conditions, rsi_val, dist_ema_pct, atr_spike, vol_spike
    
    def evaluate(self, candles_15m, candles_1h, candles_4h):
        """Evaluate and return NearSignal."""
        trend = self.get_trend(candles_1h, candles_4h)
        
        # Try BUY conditions
        buy_result = self.compute_buy_conditions(candles_15m, candles_1h, candles_4h)
        if len(buy_result) == 6:
            buy_conds, rsi_val, dist_ema, atr_spike, vol_spike, rejection = buy_result
            buy_count = sum(buy_conds)
            
            # Signal BUY if 3+ conditions met AND trend not bearish
            if buy_count >= 3 and trend != "bearish":
                confidence = min(1.0, buy_count / 6)
                reason = f"NEAR_BUY ({buy_count}/6 cond) | trend={trend} RSI={rsi_val:.1f}"
                return NearSignal('BUY', confidence, reason, {
                    'rsi': rsi_val, 'dist_ema': dist_ema, 'conditions_met': buy_count
                })
        
        # Try SELL conditions
        sell_result = self.compute_sell_conditions(candles_15m, candles_1h, candles_4h)
        if len(sell_result) == 4:
            sell_conds, rsi_val, dist_ema, atr_spike, vol_spike = sell_result
            sell_count = sum(sell_conds)
            
            # Signal SELL if 2+ conditions met AND trend not bullish
            if sell_count >= 2 and trend != "bullish":
                confidence = min(1.0, sell_count / 4)
                reason = f"NEAR_SELL ({sell_count}/4 cond) | trend={trend} RSI={rsi_val:.1f}"
                return NearSignal('SELL', confidence, reason, {
                    'rsi': rsi_val, 'dist_ema': dist_ema, 'conditions_met': sell_count
                })
        
        return NearSignal('HOLD', 0.0, "no signal", {'trend': trend})


def evaluate_near_signal(candles_15m, candles_1h, candles_4h, settings=None):
    """Function wrapper for easy import."""
    strategy = NearSignalStrategy(settings)
    return strategy.evaluate(candles_15m, candles_1h, candles_4h)
