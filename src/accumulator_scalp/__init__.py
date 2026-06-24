"""Scalp accumulator: tambah jumlah ETH lewat micro round-trip di TF kecil.

Berbeda dengan ``accumulator_swing`` (1H, RSI 75/30, cooldown 12 jam),
modul ini dirancang untuk timeframe 1m/5m/15m dengan:

- Indikator lebih pendek (RSI 7, EMA 9/21, VWAP rolling 20)
- Threshold lebih rendah (RSI 65/35 vs 75/30)
- Cooldown dalam menit (30 menit vs 12 jam)
- Tranche lebih kecil tapi lebih sering
- Cost-aware: skip entry kalau expected edge < 2x total cost

Tujuan tetap sama: NAMBAH JUMLAH ETH, bukan profit USD.

Sub-modul:
- ``policy``   : pure logic sinyal SELL/BUY berdasar VWAP, RSI, momentum, volume
- ``backtest`` : simulasi historis dengan metrik ETH-denominated
"""

from src.accumulator_scalp.policy import (
    ScalpAction,
    ScalpDecision,
    ScalpPolicyConfig,
    ScalpPolicyState,
    evaluate as evaluate_scalp,
)

__all__ = [
    "ScalpAction",
    "ScalpDecision",
    "ScalpPolicyConfig",
    "ScalpPolicyState",
    "evaluate_scalp",
]
