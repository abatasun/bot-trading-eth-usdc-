"""Policy: kapan dan berapa banyak USDC dipakai untuk beli ETH.

Tiga aturan terpisah, semua opsional, semua bisa aktif bersamaan:

1. **Weekly DCA**: Beli ETH senilai ``weekly_usd`` setiap N hari sekali
   (default 7). Penanggalan berbasis timestamp candle: bot mencari bar
   pertama dari setiap interval N hari sejak start.

2. **Dip 24h**: Kalau close turun >= ``dip_24h_pct`` % dari close 24 jam
   lalu, beli ``dip_24h_usd``. Cooldown ``dip_24h_cooldown_hours``
   sesudah pembelian agar tidak menumpuk beli di satu candle.

3. **Drawdown ATH**: Kalau close turun >= ``dd_pct`` % dari titik
   tertinggi N hari terakhir (``dd_lookback_days``), beli ``dd_usd``.
   Cooldown sama seperti dip.

Semua aturan tunduk ke saldo USDC. Kalau USDC tidak cukup, beli yang
bisa dibeli dan lanjut. Tidak ada penjualan ETH dalam bentuk apa pun.

Modul ini PURE — tidak melakukan I/O. Cocok untuk backtest dan
nantinya driver live yang sama.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import List, Optional

import numpy as np

from src.models import Candle


@dataclass
class AccumulatorConfig:
    # Weekly DCA
    weekly_usd: float = 50.0
    weekly_interval_days: int = 7
    enable_weekly: bool = True

    # 24-hour dip buy
    dip_24h_pct: float = 7.0           # turun >= % dari 24h lalu = trigger
    dip_24h_usd: float = 100.0         # ekstra buy
    dip_24h_cooldown_hours: float = 24.0
    enable_dip_24h: bool = True

    # Drawdown dari ATH lookback
    dd_pct: float = 15.0               # turun >= % dari high N hari
    dd_lookback_days: int = 30
    dd_usd: float = 200.0
    dd_cooldown_hours: float = 48.0
    enable_dd: bool = True


@dataclass
class BuyAction:
    ts: int
    usd_amount: float
    reason: str


@dataclass
class AccumulatorState:
    """State runtime — di-share antara backtest & live driver."""

    last_weekly_buy_ts: Optional[int] = None
    last_dip_24h_buy_ts: Optional[int] = None
    last_dd_buy_ts: Optional[int] = None


def _hours_since(now_ts: int, prev_ts: Optional[int]) -> float:
    if prev_ts is None:
        return float("inf")
    return (now_ts - prev_ts) / 3600.0


def evaluate(
    candles_1h: List[Candle],
    state: AccumulatorState,
    cfg: AccumulatorConfig,
    *,
    available_usd: float,
) -> List[BuyAction]:
    """Hitung daftar pembelian yang harus dilakukan pada bar terakhir.

    Multiple aturan bisa trigger di bar yang sama (mis. weekly+dip).
    Semua dieksekusi, dengan urutan: weekly → dip 24h → drawdown.
    Hak prioritas saat saldo tipis: weekly first (paling penting untuk
    konsistensi), lalu dip, lalu drawdown.
    """
    if not candles_1h or available_usd <= 0:
        return []

    last = candles_1h[-1]
    now_ts = last.ts
    closes = np.array([c.close for c in candles_1h], dtype=float)
    actions: List[BuyAction] = []
    remaining_usd = float(available_usd)

    # ── 1. Weekly DCA ────────────────────────────────────────────────────
    if cfg.enable_weekly and cfg.weekly_usd > 0:
        interval_sec = cfg.weekly_interval_days * 24 * 3600
        due = (
            state.last_weekly_buy_ts is None
            or (now_ts - state.last_weekly_buy_ts) >= interval_sec
        )
        if due and remaining_usd > 0:
            amount = min(cfg.weekly_usd, remaining_usd)
            actions.append(BuyAction(ts=now_ts, usd_amount=amount, reason="weekly_dca"))
            remaining_usd -= amount
            state.last_weekly_buy_ts = now_ts

    # ── 2. 24h dip ───────────────────────────────────────────────────────
    if (
        cfg.enable_dip_24h
        and cfg.dip_24h_usd > 0
        and len(closes) >= 25
        and remaining_usd > 0
    ):
        cooldown_ok = _hours_since(now_ts, state.last_dip_24h_buy_ts) >= cfg.dip_24h_cooldown_hours
        if cooldown_ok:
            ref_close = float(closes[-25])  # 24 bar 1H lalu
            if ref_close > 0:
                drop_pct = (ref_close - float(closes[-1])) / ref_close * 100.0
                if drop_pct >= cfg.dip_24h_pct:
                    amount = min(cfg.dip_24h_usd, remaining_usd)
                    actions.append(BuyAction(
                        ts=now_ts,
                        usd_amount=amount,
                        reason=f"dip_24h_{drop_pct:.1f}pct",
                    ))
                    remaining_usd -= amount
                    state.last_dip_24h_buy_ts = now_ts

    # ── 3. Drawdown dari ATH lookback ────────────────────────────────────
    if (
        cfg.enable_dd
        and cfg.dd_usd > 0
        and remaining_usd > 0
    ):
        cooldown_ok = _hours_since(now_ts, state.last_dd_buy_ts) >= cfg.dd_cooldown_hours
        if cooldown_ok:
            lookback_bars = cfg.dd_lookback_days * 24
            window = closes[-lookback_bars:] if len(closes) >= lookback_bars else closes
            if len(window) > 0:
                peak = float(np.max(window))
                if peak > 0:
                    dd = (peak - float(closes[-1])) / peak * 100.0
                    if dd >= cfg.dd_pct:
                        amount = min(cfg.dd_usd, remaining_usd)
                        actions.append(BuyAction(
                            ts=now_ts,
                            usd_amount=amount,
                            reason=f"drawdown_{dd:.1f}pct_from_{cfg.dd_lookback_days}d_high",
                        ))
                        remaining_usd -= amount
                        state.last_dd_buy_ts = now_ts

    return actions
