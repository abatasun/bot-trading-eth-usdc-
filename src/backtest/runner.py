"""Backtest engine dengan model biaya realistis dan journal lengkap.

Perubahan vs versi sebelumnya:

- Slippage flat 50 bps diganti ``CostModel`` yang juga memperhitungkan
  pool fee Uniswap V3 (0.05% default) + estimasi MEV + gas USD per swap.
  Pool fee + slippage dipotong DUA KALI per round-trip (buy & sell).
- Setiap trade direkam sebagai ``TradeRecord`` (entry/exit ts, harga,
  size, PnL, fees) untuk diagregasi ``compute_metrics``.
- Equity curve (mark-to-market) di-sample tiap bar agar bisa hitung
  max drawdown yang benar, bukan hanya saat trade close.
- ``BacktestResult`` sekarang menyimpan ``PerformanceMetrics`` lengkap
  + journal trade + block_reasons (debug filter).
- API lama (``trades``, ``wins``, ``losses``, ``pnl_usd`` dll) tetap
  ada lewat properti agar CLI lama tidak putus.
- BUGFIX: cooldown sekarang berbasis timestamp candle (bukan wallclock).
  Bug lama menyebabkan dua loss pertama mengunci backtest 4 jam
  wallclock — yang otomatis berlaku sampai run selesai (= seluruh sisa
  data tidak ditradingkan).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional

from src.backtest.costs import CostModel
from src.backtest.metrics import PerformanceMetrics, TradeRecord, compute_metrics
from src.config import Settings
from src.models import Candle, Position, TradeStatus
from src.risk.manager import RiskManager
from src.strategy import make_strategy


def _resample_1h_to_15m(candles_1h: List[Candle]) -> List[Candle]:
    """Roughly resample 1h candles to 15m by repeating each candle 4 times with adjusted timestamps."""
    out = []
    for c in candles_1h:
        for j in range(4):
            ts = c.ts + j * 900  # 15 min = 900 sec
            out.append(Candle(ts=ts, open=c.open, high=c.high, low=c.low, close=c.close, volume=c.volume / 4))
    return out

logger = logging.getLogger(__name__)


@dataclass
class BacktestResult:
    metrics: PerformanceMetrics
    trade_journal: List[TradeRecord] = field(default_factory=list)
    block_reasons: List[str] = field(default_factory=list)

    # Backward-compatible shortcuts (CLI lama memakai field ini).
    @property
    def trades(self) -> int:
        return self.metrics.trades

    @property
    def wins(self) -> int:
        return self.metrics.wins

    @property
    def losses(self) -> int:
        return self.metrics.losses

    @property
    def pnl_usd(self) -> float:
        return self.metrics.pnl_usd

    @property
    def max_dd_pct(self) -> float:
        return self.metrics.max_drawdown_pct

    @property
    def final_cash_usd(self) -> float:
        return self.metrics.final_equity


def _slice_upto(candles: List[Candle], end: int) -> List[Candle]:
    return candles[: end + 1]


def _mark_equity(cash: float, risk: RiskManager, price: float) -> float:
    held = sum(p.size_eth for p in risk.open_positions)
    return cash + held * price


@dataclass
class _OpenLeg:
    """Leg buy yang masih terbuka — untuk match dengan exit & hitung fees."""

    position: Position
    entry_ts: int
    entry_fee_usd: float
    notional_usd: float        # USDC yang dibayar untuk beli ETH (gross, sebelum gas)
    cost_basis_usd: float      # notional + gas entry — jadi PnL = proceeds_net − cost_basis_usd


def run_backtest(
    settings: Settings,
    candles_1h: List[Candle],
    candles_4h: List[Candle],
    start_equity: float,
    *,
    cost_model: Optional[CostModel] = None,
    start_index: Optional[int] = None,
    end_index: Optional[int] = None,
) -> BacktestResult:
    """Jalankan backtest pada candle 1H (4H sebagai filter trend).

    Parameters
    ----------
    cost_model
        Biaya realistis. Jika ``None`` akan dibuat dari ``Settings``.
    start_index, end_index
        Slice indeks pada ``candles_1h`` untuk walk-forward.
    """

    strat = make_strategy(settings)
    risk = RiskManager(settings)
    costs = cost_model or CostModel.from_settings(settings)

    cash = float(start_equity)
    equity_curve: List[float] = [cash]
    journal: List[TradeRecord] = []
    block_reasons: List[str] = []
    open_legs: dict[str, _OpenLeg] = {}

    warmup = settings.ema_slow + settings.rsi_period + 5
    lo = max(warmup, start_index if start_index is not None else warmup)
    hi = min(len(candles_1h) - 1, end_index if end_index is not None else len(candles_1h) - 1)

    if hi - lo < 2:
        logger.warning(
            "Data 1H tidak cukup untuk dianalisis (warmup=%d, range=%d..%d).",
            warmup, lo, hi,
        )
        metrics = compute_metrics(journal, equity_curve, start_equity, bars_analyzed=0)
        return BacktestResult(metrics=metrics, trade_journal=journal, block_reasons=block_reasons)

    bars_analyzed = 0

    for i in range(lo, hi):
        h1 = _slice_upto(candles_1h, i)
        h4_end = min(len(candles_4h) - 1, max(0, i // 4))
        h4 = _slice_upto(candles_4h, h4_end)

        bar = h1[-1]
        price = float(bar.close)
        gas = settings.max_gas_gwei * 0.5
        bars_analyzed += 1
        # Clock backtest = timestamp candle. Dipakai untuk cooldown agar
        # window cooldown bekerja dalam waktu pasar, bukan waktu wallclock.
        now = datetime.fromtimestamp(bar.ts, tz=timezone.utc)

        h15 = _resample_1h_to_15m(h1)
        try:
            sig = strat.evaluate(h1, h4, gas_gwei=gas, candles_15m=h15)
        except TypeError:
            sig = strat.evaluate(h1, h4, gas_gwei=gas)
        if not sig.should_buy and not sig.should_sell:
            block_reasons.append(sig.reason)

        risk.update_trailing(price)

        # ── EXITS via SL / TP / trailing ─────────────────────────────────────
        for p in risk.check_exits(price):
            cash, trade = _close_position(
                p, price, bar.ts, "tp_sl_trail", cash, costs, open_legs
            )
            journal.append(trade)
            if trade.pnl_usd >= 0:
                risk.register_win()
            else:
                risk.register_loss(now=now)

        # ── EXIT karena sinyal jual strategi (mis. death cross) ──────────────
        if sig.should_sell and risk.open_positions:
            for p in risk.close_on_signal(price):
                cash, trade = _close_position(
                    p, price, bar.ts, sig.reason or "strategy_sell", cash, costs, open_legs
                )
                journal.append(trade)
                if trade.pnl_usd >= 0:
                    risk.register_win()
                else:
                    risk.register_loss(now=now)

        # ── ENTRY ────────────────────────────────────────────────────────────
        if sig.should_buy and risk.can_open(now=now) and not risk.in_cooldown(now=now):
            eq_now = _mark_equity(cash, risk, price)
            # Sizing: kalau strategi memberi SL eksplisit (ATR-based), ukur
            # posisi dari risk-per-trade vs jarak ke SL. Kalau tidak, pakai
            # SL persen default dari Settings.
            if sig.stop_loss is not None and sig.stop_loss < price:
                size_eth = risk.size_eth_for_stop(eq_now, price, sig.stop_loss)
            else:
                size_eth = risk.size_eth_for_risk(eq_now, price)

            if size_eth > 0:
                # Biaya gas dipotong langsung. Cost model menentukan ETH yang
                # benar-benar masuk wallet vs USDC yang dikeluarkan.
                usdc_spend = size_eth * price  # target notional kotor
                eff_eth = costs.buy_eth_out(usdc_spend, price)
                gas_cost = costs.gas_usd_per_swap

                if cash >= usdc_spend + gas_cost and eff_eth > 0:
                    cash -= (usdc_spend + gas_cost)
                    p = risk.open_long(
                        price,
                        eff_eth,
                        stop_loss=sig.stop_loss,
                        take_profit=sig.take_profit,
                    )
                    # entry fee = selisih antara ETH yang "diharapkan" (size_eth)
                    # dan ETH yang benar-benar diterima, dinilai pada harga
                    # spot, plus gas. Ini fee USD yang dibayar di sisi entry.
                    entry_fee_usd = (size_eth - eff_eth) * price + gas_cost
                    open_legs[p.id] = _OpenLeg(
                        position=p,
                        entry_ts=bar.ts,
                        entry_fee_usd=max(0.0, entry_fee_usd),
                        notional_usd=usdc_spend,
                        cost_basis_usd=usdc_spend + gas_cost,
                    )

        # ── Sample equity curve mark-to-market untuk drawdown akurat ─────────
        equity_curve.append(_mark_equity(cash, risk, price))

    # ── Tutup posisi sisa di harga terakhir ──────────────────────────────────
    if candles_1h:
        last_bar = candles_1h[hi]
        last_price = float(last_bar.close)
        for p in list(risk.open_positions):
            cash, trade = _close_position(
                p, last_price, last_bar.ts, "end_of_test", cash, costs, open_legs
            )
            journal.append(trade)
            p.status = TradeStatus.CLOSED
        risk.open_positions.clear()
        equity_curve.append(cash)

    metrics = compute_metrics(journal, equity_curve, start_equity, bars_analyzed=bars_analyzed)

    if logger.isEnabledFor(logging.DEBUG):
        logger.debug(
            "Backtest done: trades=%d wins=%d pf=%.2f expect=%.2f",
            metrics.trades, metrics.wins, metrics.profit_factor, metrics.expectancy,
        )

    return BacktestResult(
        metrics=metrics,
        trade_journal=journal,
        block_reasons=block_reasons,
    )


def _close_position(
    p: Position,
    exit_price: float,
    exit_ts: int,
    reason: str,
    cash: float,
    costs: CostModel,
    open_legs: dict[str, _OpenLeg],
) -> tuple[float, TradeRecord]:
    """Jual posisi `p` di `exit_price`, update `cash`, kembalikan TradeRecord."""

    proceeds = costs.sell_usdc_out(p.size_eth, exit_price)
    cash += proceeds - costs.gas_usd_per_swap

    leg = open_legs.pop(p.id, None)
    entry_fee = leg.entry_fee_usd if leg else 0.0
    entry_ts = leg.entry_ts if leg else 0
    cost_basis = leg.cost_basis_usd if leg else (p.size_eth * p.entry_price)

    # exit fee = selisih antara nilai notional kotor dan proceeds bersih, plus gas
    gross_proceeds = p.size_eth * exit_price
    exit_fee_usd = max(0.0, gross_proceeds - proceeds) + costs.gas_usd_per_swap

    # PnL bersih = proceeds_bersih − cost_basis (yang sudah include gas entry)
    #            − gas exit (sudah dipotong dari cash di atas)
    # cost_basis_usd = USDC dibayar saat beli + gas entry
    pnl = (proceeds - costs.gas_usd_per_swap) - cost_basis

    trade = TradeRecord(
        entry_ts=entry_ts,
        exit_ts=exit_ts,
        entry_price=p.entry_price,
        exit_price=exit_price,
        size_eth=p.size_eth,
        pnl_usd=pnl,
        fees_usd=entry_fee + exit_fee_usd,
        reason=reason,
    )
    return cash, trade
