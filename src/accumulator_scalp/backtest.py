"""Backtest scalp-accumulator: ukur pertumbuhan ETH di TF kecil.

Metrik utama sama dengan swing backtest:
- eth_growth_pct: pertumbuhan jumlah ETH
- round-trips, win-rate (ETH-based), profit factor
- max drawdown, fees, trade frequency

Perbedaan kunci vs swing backtest:
- Tidak butuh candles_4h (trend filter internal di TF utama)
- Warmup lebih kecil (50 bar vs 220)
- Cost model lebih sensitif (banyak trade = fee accumulation)
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from statistics import mean, pstdev
from typing import List, Optional, Tuple

from src.accumulator_scalp.policy import (
    ScalpAction,
    ScalpDecision,
    ScalpPolicyConfig,
    ScalpPolicyState,
    commit,
    evaluate,
)
from src.backtest.costs import CostModel
from src.config import Settings
from src.models import Candle

logger = logging.getLogger(__name__)


@dataclass
class ScalpTrade:
    ts: int
    action: str
    price: float
    eth_delta: float
    usdc_delta: float
    fee_usd: float
    reason: str


@dataclass
class ScalpRoundTrip:
    sell_ts: int
    buy_ts: int
    sell_price: float
    buy_price: float
    eth_sold: float
    eth_bought: float
    eth_gain: float
    pnl_usd: float
    fees_usd: float


@dataclass
class ScalpBacktestResult:
    initial_eth: float = 0.0
    initial_usdc: float = 0.0
    final_eth: float = 0.0
    final_usdc: float = 0.0
    final_value_usd: float = 0.0

    eth_growth_pct: float = 0.0
    eth_accumulated: float = 0.0
    buy_and_hold_eth: float = 0.0
    eth_growth_vs_hodl_pct: float = 0.0

    trades: int = 0
    round_trips: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: float = 0.0
    eth_profit_factor: float = 0.0
    expectancy_eth: float = 0.0
    avg_buy_price: float = 0.0
    avg_sell_price: float = 0.0

    max_drawdown_pct: float = 0.0
    sharpe_proxy: float = 0.0
    total_fees_usd: float = 0.0
    bars_analyzed: int = 0

    trade_journal: List[ScalpTrade] = field(default_factory=list)
    round_trip_journal: List[ScalpRoundTrip] = field(default_factory=list)
    equity_curve: List[float] = field(default_factory=list)

    def summary(self) -> str:
        bar = "=" * 64
        return "\n".join([
            bar,
            "  SCALP ACCUMULATOR - RINGKASAN",
            bar,
            f"  Bars dianalisis    : {self.bars_analyzed}",
            f"  Saldo awal         : {self.initial_eth:.6f} ETH + ${self.initial_usdc:,.2f}",
            f"  Saldo akhir        : {self.final_eth:.6f} ETH + ${self.final_usdc:,.2f}",
            f"  Nilai dolar akhir  : ${self.final_value_usd:,.2f}",
            "",
            "  AKUMULASI ETH",
            f"  ETH bertambah      : {self.eth_accumulated:+.6f} ETH",
            f"  ETH growth         : {self.eth_growth_pct:+.2f}%",
            f"  vs Buy & HODL      : {self.eth_growth_vs_hodl_pct:+.2f}%",
            "",
            "  STATISTIK TRADE",
            f"  Eksekusi total     : {self.trades}",
            f"  Round-trips        : {self.round_trips}  ({self.wins}W / {self.losses}L)",
            f"  Win rate (ETH)     : {self.win_rate*100:.1f}%",
            f"  Profit factor (ETH): {self._fmt_pf()}",
            f"  Expectancy ETH/RT  : {self.expectancy_eth:+.6f}",
            f"  Avg buy/sell px    : ${self.avg_buy_price:,.2f} / ${self.avg_sell_price:,.2f}",
            f"  Max drawdown       : {self.max_drawdown_pct:.2f}%",
            f"  Sharpe proxy       : {self.sharpe_proxy:.2f}",
            f"  Total fees         : ${self.total_fees_usd:,.2f}",
            bar,
        ])

    def _fmt_pf(self) -> str:
        return "inf" if self.eth_profit_factor == float("inf") else f"{self.eth_profit_factor:.2f}"


def _max_drawdown_pct(equity: List[float]) -> float:
    if not equity:
        return 0.0
    peak = equity[0]
    max_dd = 0.0
    for v in equity:
        peak = max(peak, v)
        if peak > 0:
            dd = (peak - v) / peak
            max_dd = max(max_dd, dd)
    return float(max_dd * 100)


def _sharpe_proxy(pnls: List[float]) -> float:
    if len(pnls) < 2:
        return 0.0
    mu = mean(pnls)
    sd = pstdev(pnls)
    if sd == 0:
        return 0.0
    return float(mu / sd)


def _match_round_trips(
    journal: List[ScalpTrade],
) -> Tuple[List[ScalpRoundTrip], float, float]:
    """FIFO sell -> buy matching."""
    pending_sell: List[ScalpTrade] = []
    rts: List[ScalpRoundTrip] = []
    total_buy_usd = 0.0
    total_buy_eth = 0.0
    total_sell_usd = 0.0
    total_sell_eth = 0.0

    for t in journal:
        if t.action == "buy":
            total_buy_usd += -t.usdc_delta
            total_buy_eth += t.eth_delta
        else:
            total_sell_usd += t.usdc_delta
            total_sell_eth += -t.eth_delta

    for t in journal:
        if t.action == "sell":
            pending_sell.append(t)
        elif t.action == "buy" and pending_sell:
            sell = pending_sell.pop(0)
            eth_sold = -sell.eth_delta
            eth_bought = t.eth_delta
            pnl = sell.usdc_delta - (-t.usdc_delta)
            eth_gain = eth_bought - eth_sold
            fees = sell.fee_usd + t.fee_usd
            rts.append(ScalpRoundTrip(
                sell_ts=sell.ts,
                buy_ts=t.ts,
                sell_price=sell.price,
                buy_price=t.price,
                eth_sold=eth_sold,
                eth_bought=eth_bought,
                eth_gain=eth_gain,
                pnl_usd=pnl,
                fees_usd=fees,
            ))

    avg_buy_px = (total_buy_usd / total_buy_eth) if total_buy_eth > 0 else 0.0
    avg_sell_px = (total_sell_usd / total_sell_eth) if total_sell_eth > 0 else 0.0
    return rts, avg_buy_px, avg_sell_px


def run_backtest(
    settings: Settings,
    candles: List[Candle],
    *,
    initial_eth: float = 0.5,
    initial_usdc: float = 2_000.0,
    cfg: Optional[ScalpPolicyConfig] = None,
    cost_model: Optional[CostModel] = None,
    warmup_bars: int = 50,
) -> ScalpBacktestResult:
    """Jalankan backtest scalp-accumulator."""
    cfg = cfg or ScalpPolicyConfig.from_settings(settings)
    costs = cost_model or CostModel.from_settings(settings)
    cost_pct = costs.total_swap_cost_pct

    state = ScalpPolicyState()
    eth = float(initial_eth)
    usdc = float(initial_usdc)
    journal: List[ScalpTrade] = []
    equity_curve: List[float] = []
    total_fees = 0.0
    bars_analyzed = 0

    if len(candles) <= warmup_bars + 1:
        logger.warning("Data terlalu pendek (%d bar, perlu > %d).", len(candles), warmup_bars + 1)

    state.equity_peak_usd = eth * float(candles[warmup_bars].close) + usdc if (
        len(candles) > warmup_bars
    ) else (eth * float(candles[-1].close) + usdc)

    for i in range(warmup_bars, len(candles)):
        slice_c = candles[:i + 1]
        bar = slice_c[-1]
        price = float(bar.close)
        equity = eth * price + usdc
        bars_analyzed += 1

        decision = evaluate(
            slice_c,
            state,
            cfg,
            eth_balance=eth,
            usdc_balance=usdc,
            equity_usd=equity,
            cost_pct=cost_pct,
        )

        if decision.action == ScalpAction.SELL:
            eth_to_sell = decision.eth_amount
            if eth_to_sell > 0 and eth >= eth_to_sell:
                proceeds = costs.sell_usdc_out(eth_to_sell, price)
                gas = costs.gas_usd_per_swap
                fee_usd = max(0.0, eth_to_sell * price - proceeds) + gas
                if proceeds > gas:
                    eth -= eth_to_sell
                    usdc += proceeds - gas
                    total_fees += fee_usd
                    journal.append(ScalpTrade(
                        ts=int(decision.meta.get("ts", bar.ts)),
                        action="sell",
                        price=price,
                        eth_delta=-eth_to_sell,
                        usdc_delta=proceeds - gas,
                        fee_usd=fee_usd,
                        reason=decision.reason,
                    ))
                    commit(decision, state)

        elif decision.action == ScalpAction.BUY:
            usd_to_spend = decision.usdc_amount
            gas = costs.gas_usd_per_swap
            if usd_to_spend > 0 and usdc >= usd_to_spend + gas:
                eth_out = costs.buy_eth_out(usd_to_spend, price)
                if eth_out > 0:
                    fee_usd = max(0.0, usd_to_spend - eth_out * price) + gas
                    eth += eth_out
                    usdc -= (usd_to_spend + gas)
                    total_fees += fee_usd
                    journal.append(ScalpTrade(
                        ts=int(decision.meta.get("ts", bar.ts)),
                        action="buy",
                        price=price,
                        eth_delta=eth_out,
                        usdc_delta=-usd_to_spend,
                        fee_usd=fee_usd,
                        reason=decision.reason,
                    ))
                    commit(decision, state)

        equity_curve.append(eth * price + usdc)

    # -- Statistik akhir --
    final_price = float(candles[-1].close) if candles else 0.0
    final_value = eth * final_price + usdc

    rts, avg_buy_px, avg_sell_px = _match_round_trips(journal)
    eth_gains = [r.eth_gain for r in rts]
    pnls = [r.pnl_usd for r in rts]
    wins = sum(1 for g in eth_gains if g > 0)
    losses = sum(1 for g in eth_gains if g <= 0)
    win_rate = wins / len(rts) if rts else 0.0

    eth_gross_gain = sum(g for g in eth_gains if g > 0)
    eth_gross_loss = sum(g for g in eth_gains if g < 0)
    eth_pf = (eth_gross_gain / abs(eth_gross_loss)) if eth_gross_loss < 0 else (
        float("inf") if eth_gross_gain > 0 else 0.0
    )
    expectancy_eth = (sum(eth_gains) / len(eth_gains)) if eth_gains else 0.0

    hodl_price_start = float(candles[warmup_bars].close) if len(candles) > warmup_bars else final_price
    hodl_eth = initial_eth + costs.buy_eth_out(initial_usdc, hodl_price_start) if initial_usdc > 0 else initial_eth
    eth_growth = ((eth - initial_eth) / initial_eth * 100.0) if initial_eth > 0 else (
        ((eth - hodl_eth) / hodl_eth * 100.0) if hodl_eth > 0 else 0.0
    )
    eth_vs_hodl = ((eth - hodl_eth) / hodl_eth * 100.0) if hodl_eth > 0 else 0.0

    return ScalpBacktestResult(
        initial_eth=initial_eth,
        initial_usdc=initial_usdc,
        final_eth=eth,
        final_usdc=usdc,
        final_value_usd=final_value,
        eth_growth_pct=eth_growth,
        eth_accumulated=eth - initial_eth,
        buy_and_hold_eth=hodl_eth,
        eth_growth_vs_hodl_pct=eth_vs_hodl,
        trades=len(journal),
        round_trips=len(rts),
        wins=wins,
        losses=losses,
        win_rate=win_rate,
        eth_profit_factor=eth_pf,
        expectancy_eth=expectancy_eth,
        avg_buy_price=avg_buy_px,
        avg_sell_price=avg_sell_px,
        max_drawdown_pct=_max_drawdown_pct(equity_curve),
        sharpe_proxy=_sharpe_proxy(pnls),
        total_fees_usd=total_fees,
        bars_analyzed=bars_analyzed,
        trade_journal=journal,
        round_trip_journal=rts,
        equity_curve=equity_curve,
    )
