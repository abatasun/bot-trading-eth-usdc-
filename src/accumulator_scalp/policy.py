"""Scalp-accumulator policy: micro round-trip di TF kecil (1m/5m/15m).

Filosofi
--------
Sama dengan swing: tujuan utama = menambah jumlah ETH. Bedanya:
- Timeframe lebih kecil (5m default)
- Indikator lebih responsif (RSI 7, EMA 9/21, VWAP rolling)
- Cooldown dalam menit, bukan jam
- Tranche lebih kecil tapi lebih sering

Sell logic (DISTRIBUTION micro)
-------------------------------
Semua syarat harus terpenuhi:
- RSI(7) >= scalp_sell_rsi_min (default 65)
- Momentum(5) >= scalp_sell_momentum_min (default +0.8%)
- Volume spike >= scalp_sell_volume_spike x MA20
- Close > VWAP (harga di atas fair value)
- (Opsional) Trend align: EMA9 < EMA21 (downtrend mulai, jual sebelum turun)

Buy logic (RE-ACCUMULATION micro)
---------------------------------
Semua syarat harus terpenuhi:
- RSI(7) <= scalp_buy_rsi_max (default 35)
- Momentum(5) <= scalp_buy_momentum_max (default -0.5%)
- Volume spike >= scalp_buy_volume_spike x MA20
- Close < VWAP (harga di bawah fair value)
- (Opsional) Trend align: EMA9 > EMA21 (uptrend mulai, beli sebelum naik)

Cost gate
---------
Sebelum eksekusi, cek apakah expected price movement (dari momentum)
cukup besar untuk cover 2x round-trip cost. Kalau tidak, skip.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import List, Optional

import numpy as np

from src.config import Settings
from src.indicators.technical import (
    ema,
    momentum_pct,
    rolling_vwap,
    rsi,
    volume_ma,
    volume_spike_ratio,
)
from src.models import Candle


class ScalpAction(str, Enum):
    HOLD = "hold"
    BUY = "buy"
    SELL = "sell"


@dataclass
class ScalpDecision:
    action: ScalpAction = ScalpAction.HOLD
    reason: str = ""
    usdc_amount: float = 0.0
    eth_amount: float = 0.0
    meta: dict = field(default_factory=dict)


@dataclass
class ScalpPolicyConfig:
    """Konfigurasi scalping policy."""

    # Indikator
    rsi_period: int = 7
    ema_fast: int = 9
    ema_slow: int = 21
    vwap_period: int = 20
    momentum_period: int = 5

    # SELL params
    sell_rsi_min: float = 65.0
    sell_momentum_min: float = 0.8
    sell_volume_spike: float = 1.8
    sell_above_vwap: bool = True
    sell_tranche_pct: float = 0.15
    sell_max_tranches: int = 5
    sell_cooldown_min: float = 30.0

    # BUY params
    buy_rsi_max: float = 35.0
    buy_momentum_max: float = -0.5
    buy_volume_spike: float = 1.5
    buy_below_vwap: bool = True
    buy_tranche_pct: float = 0.20
    buy_max_tranches: int = 5
    buy_cooldown_min: float = 30.0

    # Risk
    max_trades_per_day: int = 20
    emergency_dd_pct: float = 15.0
    min_trade_usd: float = 30.0
    min_trade_eth: float = 0.003
    min_edge_vs_cost_mult: float = 2.0

    # Trend filter
    require_trend_align: bool = True

    @classmethod
    def from_settings(cls, s: Settings) -> "ScalpPolicyConfig":
        return cls(
            rsi_period=s.scalp_rsi_period,
            ema_fast=s.scalp_ema_fast,
            ema_slow=s.scalp_ema_slow,
            vwap_period=s.scalp_vwap_period,
            momentum_period=s.scalp_momentum_period,
            sell_rsi_min=s.scalp_sell_rsi_min,
            sell_momentum_min=s.scalp_sell_momentum_min,
            sell_volume_spike=s.scalp_sell_volume_spike,
            sell_above_vwap=s.scalp_sell_above_vwap,
            sell_tranche_pct=s.scalp_sell_tranche_pct,
            sell_max_tranches=s.scalp_sell_max_tranches,
            sell_cooldown_min=s.scalp_sell_cooldown_min,
            buy_rsi_max=s.scalp_buy_rsi_max,
            buy_momentum_max=s.scalp_buy_momentum_max,
            buy_volume_spike=s.scalp_buy_volume_spike,
            buy_below_vwap=s.scalp_buy_below_vwap,
            buy_tranche_pct=s.scalp_buy_tranche_pct,
            buy_max_tranches=s.scalp_buy_max_tranches,
            buy_cooldown_min=s.scalp_buy_cooldown_min,
            max_trades_per_day=s.scalp_max_trades_per_day,
            emergency_dd_pct=s.scalp_emergency_dd_pct,
            min_trade_usd=s.scalp_min_trade_usd,
            min_trade_eth=s.scalp_min_trade_eth,
            min_edge_vs_cost_mult=s.scalp_min_edge_vs_cost_mult,
            require_trend_align=s.scalp_require_trend_align,
        )


@dataclass
class ScalpPolicyState:
    """Runtime state untuk scalp policy."""

    last_sell_ts: Optional[int] = None
    last_buy_ts: Optional[int] = None
    sell_tranches_used: int = 0
    buy_tranches_used: int = 0
    last_rsi: Optional[float] = None

    # Emergency stop
    equity_peak_usd: float = 0.0
    emergency_stopped: bool = False
    emergency_reason: str = ""

    # Daily trade counter
    trade_count_by_day: dict = field(default_factory=dict)

    def trades_today(self, now_ts: int) -> int:
        key = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        return int(self.trade_count_by_day.get(key, 0))

    def register_trade(self, now_ts: int) -> None:
        key = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        self.trade_count_by_day[key] = int(self.trade_count_by_day.get(key, 0)) + 1
        # GC kunci lama
        cutoff_ts = now_ts - 7 * 24 * 3600
        cutoff_key = datetime.fromtimestamp(cutoff_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        for k in list(self.trade_count_by_day.keys()):
            if k < cutoff_key:
                del self.trade_count_by_day[k]


def _minutes_since(now_ts: int, prev_ts: Optional[int]) -> float:
    if prev_ts is None:
        return float("inf")
    return (now_ts - prev_ts) / 60.0


def evaluate(
    candles: List[Candle],
    state: ScalpPolicyState,
    cfg: ScalpPolicyConfig,
    *,
    eth_balance: float,
    usdc_balance: float,
    equity_usd: float,
    cost_pct: float = 0.001,  # total round-trip cost estimate (fee+slip)
) -> ScalpDecision:
    """Hitung sinyal scalp pada bar terakhir yang sudah tutup.

    ``cost_pct``: estimasi total cost per swap (pool fee + slippage).
    Dipakai untuk cost gate: skip kalau expected move < cost × min_edge_mult.
    """

    # -- Emergency stop --
    if equity_usd > state.equity_peak_usd:
        state.equity_peak_usd = equity_usd
    if state.equity_peak_usd > 0 and not state.emergency_stopped:
        dd = (state.equity_peak_usd - equity_usd) / state.equity_peak_usd * 100.0
        if dd >= cfg.emergency_dd_pct:
            state.emergency_stopped = True
            state.emergency_reason = (
                f"equity drawdown {dd:.1f}% >= {cfg.emergency_dd_pct:.1f}%"
            )
    if state.emergency_stopped:
        return ScalpDecision(
            action=ScalpAction.HOLD,
            reason=f"emergency_stop: {state.emergency_reason}",
            meta={"emergency_stopped": True},
        )

    # -- Validasi data minimum --
    min_bars = max(cfg.ema_slow, cfg.vwap_period, cfg.rsi_period * 2) + 10
    if len(candles) < min_bars:
        return ScalpDecision(reason="insufficient history")

    # Buang bar in-flight (terakhir mungkin belum tutup)
    c = candles[:-1] if len(candles) > 2 else candles
    last_ts = c[-1].ts

    h = np.array([x.high for x in c], dtype=float)
    lo = np.array([x.low for x in c], dtype=float)
    cl = np.array([x.close for x in c], dtype=float)
    vol = np.array([x.volume for x in c], dtype=float)

    # -- Indikator --
    rsi_arr = rsi(cl, cfg.rsi_period)
    ema_f = ema(cl, cfg.ema_fast)
    ema_s = ema(cl, cfg.ema_slow)
    vwap_arr = rolling_vwap(h, lo, cl, vol, cfg.vwap_period)
    mom_arr = momentum_pct(cl, cfg.momentum_period)
    vol_spike_arr = volume_spike_ratio(vol, 20)

    i = -1
    last_close = float(cl[i])
    rsi_val = float(rsi_arr[i]) if not np.isnan(rsi_arr[i]) else None
    ema_f_val = float(ema_f[i]) if not np.isnan(ema_f[i]) else None
    ema_s_val = float(ema_s[i]) if not np.isnan(ema_s[i]) else None
    vwap_val = float(vwap_arr[i]) if not np.isnan(vwap_arr[i]) else None
    mom_val = float(mom_arr[i]) if not np.isnan(mom_arr[i]) else None
    vol_spike = float(vol_spike_arr[i]) if not np.isnan(vol_spike_arr[i]) else None

    # Trend alignment
    trend_up = (ema_f_val is not None and ema_s_val is not None and ema_f_val > ema_s_val)
    trend_down = (ema_f_val is not None and ema_s_val is not None and ema_f_val < ema_s_val)

    # -- Cycle reset --
    if rsi_val is not None and state.last_rsi is not None:
        if state.last_rsi >= 50.0 > rsi_val and state.sell_tranches_used > 0:
            state.sell_tranches_used = 0
        if state.last_rsi <= 50.0 < rsi_val and state.buy_tranches_used > 0:
            state.buy_tranches_used = 0
    state.last_rsi = rsi_val

    meta = {
        "ts": last_ts,
        "close": last_close,
        "rsi": rsi_val,
        "ema_fast": ema_f_val,
        "ema_slow": ema_s_val,
        "vwap": vwap_val,
        "momentum": mom_val,
        "vol_spike": vol_spike,
        "trend_up": trend_up,
        "trend_down": trend_down,
        "sell_tranches_used": state.sell_tranches_used,
        "buy_tranches_used": state.buy_tranches_used,
    }

    # -- Daily trade limit --
    if state.trades_today(last_ts) >= cfg.max_trades_per_day:
        return ScalpDecision(
            action=ScalpAction.HOLD,
            reason=f"max_trades_per_day ({cfg.max_trades_per_day})",
            meta=meta,
        )

    # -- Cost gate helper --
    def _cost_gate_ok(expected_move_pct: float) -> bool:
        """True kalau expected move cukup besar vs cost."""
        min_move = cost_pct * 100.0 * cfg.min_edge_vs_cost_mult
        return abs(expected_move_pct) >= min_move

    # -- SELL (distribute) --
    if (
        eth_balance > cfg.min_trade_eth
        and rsi_val is not None
        and mom_val is not None
        and vol_spike is not None
        and vwap_val is not None
    ):
        cooldown_ok = _minutes_since(last_ts, state.last_sell_ts) >= cfg.sell_cooldown_min
        tranche_ok = state.sell_tranches_used < cfg.sell_max_tranches
        rsi_hot = rsi_val >= cfg.sell_rsi_min
        mom_hot = mom_val >= cfg.sell_momentum_min
        vol_ok = vol_spike >= cfg.sell_volume_spike
        vwap_ok = (not cfg.sell_above_vwap) or (last_close > vwap_val)
        trend_ok = (not cfg.require_trend_align) or trend_down or (not trend_up)
        cost_ok = _cost_gate_ok(mom_val)

        if (
            cooldown_ok and tranche_ok and rsi_hot and mom_hot
            and vol_ok and vwap_ok and trend_ok and cost_ok
        ):
            sell_eth = eth_balance * cfg.sell_tranche_pct
            if sell_eth >= cfg.min_trade_eth:
                meta["sell_tranche"] = state.sell_tranches_used + 1
                return ScalpDecision(
                    action=ScalpAction.SELL,
                    reason=(
                        f"scalp_sell_{state.sell_tranches_used + 1}: "
                        f"RSI {rsi_val:.1f} mom {mom_val:+.2f}% "
                        f"vol {vol_spike:.1f}x close>VWAP"
                    ),
                    eth_amount=sell_eth,
                    meta=meta,
                )

    # -- BUY (re-accumulate) --
    if (
        usdc_balance > cfg.min_trade_usd
        and rsi_val is not None
        and mom_val is not None
        and vol_spike is not None
        and vwap_val is not None
    ):
        cooldown_ok = _minutes_since(last_ts, state.last_buy_ts) >= cfg.buy_cooldown_min
        tranche_ok = state.buy_tranches_used < cfg.buy_max_tranches
        rsi_cold = rsi_val <= cfg.buy_rsi_max
        mom_cold = mom_val <= cfg.buy_momentum_max
        vol_ok = vol_spike >= cfg.buy_volume_spike
        vwap_ok = (not cfg.buy_below_vwap) or (last_close < vwap_val)
        trend_ok = (not cfg.require_trend_align) or trend_up or (not trend_down)
        cost_ok = _cost_gate_ok(mom_val)

        if (
            cooldown_ok and tranche_ok and rsi_cold and mom_cold
            and vol_ok and vwap_ok and trend_ok and cost_ok
        ):
            buy_usd = usdc_balance * cfg.buy_tranche_pct
            if buy_usd >= cfg.min_trade_usd:
                meta["buy_tranche"] = state.buy_tranches_used + 1
                return ScalpDecision(
                    action=ScalpAction.BUY,
                    reason=(
                        f"scalp_buy_{state.buy_tranches_used + 1}: "
                        f"RSI {rsi_val:.1f} mom {mom_val:+.2f}% "
                        f"vol {vol_spike:.1f}x close<VWAP"
                    ),
                    usdc_amount=buy_usd,
                    meta=meta,
                )

    return ScalpDecision(action=ScalpAction.HOLD, reason="no_trigger", meta=meta)


def commit(decision: ScalpDecision, state: ScalpPolicyState) -> None:
    """Update state setelah decision dieksekusi."""
    if decision.action == ScalpAction.SELL:
        state.last_sell_ts = decision.meta.get("ts")
        state.sell_tranches_used += 1
        if decision.meta.get("ts") is not None:
            state.register_trade(int(decision.meta["ts"]))
    elif decision.action == ScalpAction.BUY:
        state.last_buy_ts = decision.meta.get("ts")
        state.buy_tranches_used += 1
        if decision.meta.get("ts") is not None:
            state.register_trade(int(decision.meta["ts"]))
