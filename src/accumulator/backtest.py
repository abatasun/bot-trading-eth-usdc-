"""Backtest accumulator: ukur ETH yang terkumpul, BUKAN profit dolar.

Metrik yang relevan untuk akumulasi:

- ``total_eth``      : jumlah ETH yang terkumpul.
- ``total_usd_in``   : modal USD yang habis dipakai beli.
- ``avg_cost_usd``   : harga rata-rata pembelian (total_usd_in/total_eth).
- ``vs_lump_sum``    : perbandingan jumlah ETH vs. kalau semua modal
                        dipakai sekali di candle pertama (lump sum).
- ``vs_weekly_only`` : perbandingan vs DCA mingguan saja tanpa dip rules.
- ``vs_buy_hold_dollar`` : nilai dolar akhir akumulasi vs nilai dolar
                            kalau Anda hanya HODL USDC (= modal awal).

Bot ini SUKSES kalau:
- ``avg_cost_usd`` lebih rendah dari harga rata-rata pasar di periode
  yang sama (ada timing edge dari dip rules), DAN
- ``total_eth`` lebih besar dari weekly_only-baseline (dip rules berguna).

Ingat: kalau ETH turun di periode backtest, nilai dolar akhir bisa
lebih rendah dari modal awal. Itu BUKAN kegagalan strategi — tujuan
strategi ini akumulasi ETH, bukan menjaga nilai dolar.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import List, Optional

from src.accumulator.policy import (
    AccumulatorConfig,
    AccumulatorState,
    BuyAction,
    evaluate,
)
from src.backtest.costs import CostModel
from src.config import Settings
from src.models import Candle

logger = logging.getLogger(__name__)


@dataclass
class AccumulatorTrade:
    ts: int
    price: float
    usd_in: float
    eth_out: float
    fee_usd: float
    reason: str


@dataclass
class AccumulatorResult:
    trades: List[AccumulatorTrade] = field(default_factory=list)
    total_eth: float = 0.0
    total_usd_in: float = 0.0
    total_fees_usd: float = 0.0
    final_eth: float = 0.0
    final_usdc: float = 0.0
    final_value_usd: float = 0.0
    avg_cost_usd: float = 0.0
    market_avg_price: float = 0.0
    bars_analyzed: int = 0
    # Untuk perbandingan
    lump_sum_eth: float = 0.0
    weekly_only_eth: float = 0.0

    def summary(self, start_usdc: float) -> str:
        bar = "=" * 60
        roi_eth_vs_lump = (
            (self.total_eth / self.lump_sum_eth - 1) * 100 if self.lump_sum_eth else 0.0
        )
        roi_eth_vs_weekly = (
            (self.total_eth / self.weekly_only_eth - 1) * 100 if self.weekly_only_eth else 0.0
        )
        cost_vs_market = (
            (self.avg_cost_usd / self.market_avg_price - 1) * 100
            if self.market_avg_price else 0.0
        )
        nominal_pl = self.final_value_usd - start_usdc
        return "\n".join([
            bar,
            "  AKUMULATOR — RINGKASAN",
            bar,
            f"  Bars dianalisis     : {self.bars_analyzed}",
            f"  Total transaksi     : {len(self.trades)}",
            f"  Total USD dipakai   : ${self.total_usd_in:,.2f}  / ${start_usdc:,.0f}",
            f"  Total fees          : ${self.total_fees_usd:,.2f}",
            f"  Total ETH terkumpul : {self.total_eth:.6f} ETH",
            f"  Avg cost            : ${self.avg_cost_usd:,.2f} per ETH",
            f"  Harga rata2 pasar   : ${self.market_avg_price:,.2f} per ETH",
            f"  Cost vs market      : {cost_vs_market:+.2f}%   "
            f"(negatif = beli lebih murah dari rata2)",
            "",
            f"  Saldo akhir         : {self.final_eth:.6f} ETH + ${self.final_usdc:,.2f} USDC",
            f"  Nilai dolar akhir   : ${self.final_value_usd:,.2f}  "
            f"(vs modal ${start_usdc:,.0f}: {nominal_pl:+,.2f})",
            "",
            "  PERBANDINGAN AKUMULASI ETH",
            f"  - Strategi ini      : {self.total_eth:.6f} ETH",
            f"  - Lump sum di awal  : {self.lump_sum_eth:.6f} ETH  ({roi_eth_vs_lump:+.2f}%)",
            f"  - Weekly only       : {self.weekly_only_eth:.6f} ETH  ({roi_eth_vs_weekly:+.2f}%)",
            bar,
        ])


def _avg_market_price(candles: List[Candle]) -> float:
    if not candles:
        return 0.0
    closes = [c.close for c in candles if c.close > 0]
    return sum(closes) / len(closes) if closes else 0.0


def run_backtest(
    settings: Settings,
    candles_1h: List[Candle],
    start_usdc: float,
    cfg: Optional[AccumulatorConfig] = None,
    *,
    cost_model: Optional[CostModel] = None,
    warmup_bars: int = 24 * 30,  # 30 hari, agar drawdown lookback punya data
) -> AccumulatorResult:
    """Simulasikan accumulator pada seri candle 1H."""
    cfg = cfg or AccumulatorConfig()
    costs = cost_model or CostModel.from_settings(settings)

    state = AccumulatorState()
    eth = 0.0
    usdc = float(start_usdc)
    trades: List[AccumulatorTrade] = []
    total_fees = 0.0

    if len(candles_1h) <= warmup_bars + 1:
        logger.warning(
            "Data terlalu pendek (%d candle, butuh > %d).", len(candles_1h), warmup_bars + 1
        )

    bars_analyzed = 0
    for i in range(warmup_bars, len(candles_1h)):
        slice_ = candles_1h[: i + 1]
        bar = slice_[-1]
        bars_analyzed += 1
        actions = evaluate(slice_, state, cfg, available_usd=usdc)
        if not actions:
            continue

        price = float(bar.close)
        for act in actions:
            if act.usd_amount <= 0 or usdc < act.usd_amount + costs.gas_usd_per_swap:
                continue
            eth_out = costs.buy_eth_out(act.usd_amount, price)
            if eth_out <= 0:
                continue
            gas = costs.gas_usd_per_swap
            usdc -= (act.usd_amount + gas)
            eth += eth_out
            fee = (act.usd_amount - eth_out * price) + gas
            total_fees += max(0.0, fee)
            trades.append(AccumulatorTrade(
                ts=bar.ts,
                price=price,
                usd_in=act.usd_amount,
                eth_out=eth_out,
                fee_usd=max(0.0, fee),
                reason=act.reason,
            ))

    # Hitung baselines untuk perbandingan
    final_price = float(candles_1h[-1].close) if candles_1h else 0.0
    first_price_after_warmup = (
        float(candles_1h[warmup_bars].close) if len(candles_1h) > warmup_bars else final_price
    )

    lump_sum_eth = (
        costs.buy_eth_out(start_usdc, first_price_after_warmup)
        if first_price_after_warmup > 0
        else 0.0
    )

    # Weekly-only baseline: copy config tapi matikan dip & drawdown.
    weekly_cfg = AccumulatorConfig(
        weekly_usd=cfg.weekly_usd,
        weekly_interval_days=cfg.weekly_interval_days,
        enable_weekly=cfg.enable_weekly,
        dip_24h_usd=0.0,
        enable_dip_24h=False,
        dd_usd=0.0,
        enable_dd=False,
    )
    weekly_state = AccumulatorState()
    weekly_eth = 0.0
    weekly_usdc = float(start_usdc)
    for i in range(warmup_bars, len(candles_1h)):
        slice_ = candles_1h[: i + 1]
        bar = slice_[-1]
        actions = evaluate(slice_, weekly_state, weekly_cfg, available_usd=weekly_usdc)
        for act in actions:
            if act.usd_amount <= 0 or weekly_usdc < act.usd_amount + costs.gas_usd_per_swap:
                continue
            eth_out = costs.buy_eth_out(act.usd_amount, float(bar.close))
            if eth_out <= 0:
                continue
            weekly_usdc -= (act.usd_amount + costs.gas_usd_per_swap)
            weekly_eth += eth_out

    res = AccumulatorResult(
        trades=trades,
        total_eth=eth,
        total_usd_in=sum(t.usd_in for t in trades),
        total_fees_usd=total_fees,
        final_eth=eth,
        final_usdc=usdc,
        final_value_usd=eth * final_price + usdc,
        avg_cost_usd=(sum(t.usd_in for t in trades) / eth) if eth > 0 else 0.0,
        market_avg_price=_avg_market_price(candles_1h[warmup_bars:]),
        bars_analyzed=bars_analyzed,
        lump_sum_eth=lump_sum_eth,
        weekly_only_eth=weekly_eth,
    )
    return res
