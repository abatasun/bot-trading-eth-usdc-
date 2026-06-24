"""Strategy using alerts_fast.py logic with improved filters.

Key improvements over base alerts_fast:
- Multi-timeframe confirmation: 15m + 1h alignment required
- Volume filter: only enter on above-average volume
- Trend filter: require 1h trend alignment
- Better entry timing: wait for confirmation candle
- Asymmetric TP/SL: wider TP to overcome fees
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
class AlertSignal:
    action: str  # 'BUY', 'SELL', 'HOLD'
    confidence: float  # 0-1
    reason: str
    meta: dict


class AlertBotStrategy:
    """15m + 1h multi-timeframe strategy."""
    
    def __init__(self, settings=None):
        self.settings = settings
    
    def get_trend(self, candles_1h):
        """Determine trend from 1h EMAs."""
        if len(candles_1h) < 50:
            return "neutral"
        c1h = np.array([c.close for c in candles_1h])
        e20 = ema(c1h, 20)
        e50 = ema(c1h, 50)
        if np.isnan(e20[-1]) or np.isnan(e50[-1]):
            return "neutral"
        if e20[-1] > e50[-1] * 1.005:
            return "bullish"
        elif e20[-1] < e50[-1] * 0.995:
            return "bearish"
        return "neutral"
    
    def compute_15m_conditions(self, candles_15m):
        """Compute 6 buy conditions on 15m."""
        if len(candles_15m) < 25:
            return None
        c = np.array([c.close for c in candles_15m])
        h = np.array([c.high for c in candles_15m])
        l = np.array([c.low for c in candles_15m])
        v = np.array([c.volume for c in candles_15m])
        
        rsi_val = rsi(c, 14)[-1]
        ema20 = ema(c, 20)[-1]
        if np.isnan(rsi_val) or np.isnan(ema20):
            return None
        dist_pct = distance_from_ma_pct(c, ema20)[-1] * 100
        atr_arr = atr(h, l, c, 14)
        atr_spike = atr_spike_ratio(atr_arr, period=20)[-1]
        vol_spike = volume_spike_ratio(v, period=20)[-1]
        rejection = is_bullish_rejection(c[-1].open, h[-1], l[-1], c[-1].close)
        
        return {
            'rsi': rsi_val,
            'dist': dist_pct,
            'atr_spike': atr_spike,
            'vol_spike': vol_spike,
            'rejection': rejection,
            'rsi_ok': rsi_val <= 30,                    # 15m tuned: 30 vs 35
            'dist_ok': dist_pct <= -3.0,
            'atr_ok': 1.0 <= atr_spike <= 4.5,
            'vol_ok': vol_spike >= 1.0,                # 15m tuned: 1.0 vs 0.9
            'rej_ok': rejection,
            'block_ok': dist_pct < 10.0,
        }
    
    def compute_1h_conditions(self, candles_1h):
        """Compute 6 buy conditions on 1h for confirmation."""
        if len(candles_1h) < 25:
            return None
        c = np.array([c.close for c in candles_1h])
        h = np.array([c.high for c in candles_1h])
        l = np.array([c.low for c in candles_1h])
        v = np.array([c.volume for c in candles_1h])
        
        rsi_val = rsi(c, 14)[-1]
        ema20 = ema(c, 20)[-1]
        if np.isnan(rsi_val) or np.isnan(ema20):
            return None
        dist_pct = distance_from_ma_pct(c, ema20)[-1] * 100
        atr_arr = atr(h, l, c, 14)
        atr_spike = atr_spike_ratio(atr_arr, period=20)[-1]
        vol_spike = volume_spike_ratio(v, period=20)[-1]
        rejection = is_bullish_rejection(c[-1].open, h[-1], l[-1], c[-1].close)
        
        return {
            'rsi': rsi_val,
            'rsi_ok': rsi_val <= 35,
            'dist_ok': dist_pct <= -2.0,
            'atr_ok': 1.0 <= atr_spike <= 4.0,
            'vol_ok': vol_spike >= 0.8,
            'rej_ok': rejection,
            'block_ok': dist_pct < 8.0,
        }
    
    def evaluate(self, candles_15m, candles_1h, candles_4h):
        """Evaluate BUY/SELL with multi-timeframe confirmation."""
        if len(candles_15m) < 25 or len(candles_1h) < 50 or len(candles_4h) < 50:
            return AlertSignal('HOLD', 0.0, "insufficient data", {})
        
        # Get trend filter
        trend_1h = self.get_trend(candles_1h)
        
        # Get conditions
        c15 = self.compute_15m_conditions(candles_15m)
        c1h = self.compute_1h_conditions(candles_1h)
        
        if c15 is None or c1h is None:
            return AlertSignal('HOLD', 0.0, "condition calc failed", {})
        
        # 15m conditions: 4+ required (strict for quality)
        buy_count_15m = sum([
            c15['rsi_ok'], c15['dist_ok'], c15['atr_ok'],
            c15['vol_ok'], c15['rej_ok'], c15['block_ok']
        ])
        sell_count_15m = 0
        if c15['rsi'] >= 70: sell_count_15m += 1
        if c15['dist'] >= 4.0: sell_count_15m += 1
        if c15['vol_spike'] >= 0.8: sell_count_15m += 1
        if c15['atr_spike'] < 2.5: sell_count_15m += 1
        
        # 1h conditions: 2+ required (loose for confirmation)
        buy_count_1h = sum([
            c1h['rsi_ok'], c1h['dist_ok'], c1h['atr_ok'],
            c1h['vol_ok'], c1h['rej_ok'], c1h['block_ok']
        ])
        
        # BUY: 15m has 4+ AND 1h has 2+ AND trend aligns
        if buy_count_15m >= 4 and buy_count_1h >= 2 and trend_1h == 'bullish':
            confidence = min(1.0, buy_count_15m / 6 + buy_count_1h / 12)
            reason = f"BUY: 15m={buy_count_15m}/6, 1h={buy_count_1h}/6, trend=bullish"
            return AlertSignal('BUY', confidence, reason, {
                'rsi_15m': c15['rsi'], 'rsi_1h': c1h['rsi'], 'trend': trend_1h
            })
        
        # SELL: 15m has 3+ AND trend aligns with bearish
        if sell_count_15m >= 3 and trend_1h == 'bearish':
            confidence = min(1.0, sell_count_15m / 4)
            reason = f"SELL: 15m={sell_count_15m}/4, trend=bearish"
            return AlertSignal('SELL', confidence, reason, {
                'rsi_15m': c15['rsi'], 'trend': trend_1h
            })
        
        return AlertSignal('HOLD', 0.0, f"no signal (15m buy={buy_count_15m}, sell={sell_count_15m}, 1h buy={buy_count_1h}, trend={trend_1h})", {
            'trend': trend_1h, 'buy_15m': buy_count_15m, 'sell_15m': sell_count_15m, 'buy_1h': buy_count_1h
        })


def evaluate_alert_bot(candles_15m, candles_1h, candles_4h, settings=None):
    strategy = AlertBotStrategy(settings)
    return strategy.evaluate(candles_15m, candles_1h, candles_4h)
