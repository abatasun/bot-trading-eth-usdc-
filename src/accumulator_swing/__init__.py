"""Swing accumulator: tambah jumlah ETH lewat rebalance round-trip.

Berbeda dengan ``accumulator`` (DCA murni: USDC → ETH terus, tidak pernah
jual), modul ini melakukan **rebalance two-way**: jual ETH saat market
euphoric → beli kembali saat panic pullback. Tujuan utamanya adalah
menambah jumlah ETH dari waktu ke waktu, BUKAN profit USD.

Sub-modul:

- ``policy``    : pure logic untuk decide sinyal SELL distribusi atau
                  BUY re-akumulasi berdasarkan RSI, EMA, ATR, BB, volume.
- ``backtest``  : simulasi historis dengan model biaya realistis dan
                  metrik denominasi ETH (initial vs final ETH, growth %).
- ``runner``    : runner async untuk paper & live mode (Uniswap V3).

Tidak menyentuh modul ``accumulator`` (DCA-only), ``strategy/`` (USD-PnL
swing trader), atau ``main.py``. Pakai CLI tersendiri di
``src.accumulator_swing_cli``.
"""

from src.accumulator_swing.policy import (
    SwingAction,
    SwingDecision,
    SwingPolicyConfig,
    SwingPolicyState,
    evaluate as evaluate_swing,
)

__all__ = [
    "SwingAction",
    "SwingDecision",
    "SwingPolicyConfig",
    "SwingPolicyState",
    "evaluate_swing",
]
