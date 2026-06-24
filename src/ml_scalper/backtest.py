"""Walk-forward backtest for ML Scalper.

Simulates the full ML scalper pipeline:
1. Train model on historical window
2. Predict on out-of-sample window
3. Apply policy (confidence threshold, cooldown, daily limits)
4. Track PnL with fee + slippage
5. Roll forward and repeat

Reports: total trades, win rate, return %, max drawdown, profit factor, Sharpe.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np

from src.ml_scalper.features import FeatureEngine
from src.ml_scalper.model import MLScalperModel
from src.ml_scalper.policy import MLScalpAction, MLScalpPolicy, MLScalpPolicyConfig, MLScalpPolicyState, MarketContext, commit
from src.models import Candle

logger = logging.getLogger("ml_scalper.backtest")


@dataclass
class BacktestConfig:
    """Backtest parameters."""
    # Model training
    lookahead_bars: int = 4
    min_move_pct: float = 0.50
    wf_folds: int = 3

    # Costs
    fee_pct: float = 0.05       # 0.05% pool fee
    slippage_pct: float = 0.05  # 0.05% slippage

    # Sizing
    initial_usdc: float = 10_000.0
    initial_eth: float = 0.0
    buy_tranche_pct: float = 0.25
    sell_tranche_pct: float = 0.25
    min_trade_usd: float = 30.0
    min_trade_eth: float = 0.003

    # Walk-forward windows (1h bars)
    train_window_bars: int = 4_000   # ~167 days of 1h data
    test_window_bars: int = 500      # ~21 days of 1h data

    # Policy
    confidence_threshold: float = 0.60
    cooldown_minutes: int = 60
    max_trades_per_day: int = 3
    min_edge_vs_cost_mult: float = 1.2  # optimal from tuning
    min_hold_bars: int = 2  # minimum 2h hold

    # Risk management per trade (1h scalper defaults)
    stop_loss_pct: float = 2.5
    take_profit_pct: float = 4.0
    max_hold_hours: float = 36.0
    use_regime_filter: bool = True
    min_differential: float = 0.12
    daily_stop_loss_pct: float = 1.5
    daily_take_profit_pct: float = 1.5
    max_price_vs_ema50_pct: float = 3.5


@dataclass
class BacktestTrade:
    """Single trade record."""

    timestamp: int
    action: str          # "buy" or "sell"
    price: float
    usdc_amount: float = 0.0
    eth_amount: float = 0.0
    fee_usd: float = 0.0
    confidence: float = 0.0
    reason: str = ""
    fold: int = 0


@dataclass
class EquityPoint:
    """Single point on the equity curve."""
    timestamp: int
    equity_usd: float
    eth_balance: float
    usdc_balance: float
    price: float


@dataclass
class BacktestResult:
    """Backtest performance metrics."""
    total_trades: int = 0
    buy_count: int = 0
    sell_count: int = 0
    win_rate: float = 0.0
    total_return_pct: float = 0.0
    max_drawdown_pct: float = 0.0
    profit_factor: float = 0.0
    sharpe_ratio: float = 0.0
    avg_trade_pnl_pct: float = 0.0
    avg_confidence: float = 0.0
    trades_per_day: float = 0.0
    final_equity_usd: float = 0.0
    initial_equity_usd: float = 0.0
    total_fees_usd: float = 0.0
    fold_returns: List[float] = field(default_factory=list)
    fold_trade_counts: List[int] = field(default_factory=list)
    trades: List[BacktestTrade] = field(default_factory=list)
    equity_curve: List[EquityPoint] = field(default_factory=list)
    error: str = ""

    def summary(self) -> str:
        if self.error:
            return f"ERROR: {self.error}"
        lines = [
            "=" * 60,
            "ML SCALPER BACKTEST RESULTS",
            "=" * 60,
            f"Total Trades:      {self.total_trades} (buy={self.buy_count}, sell={self.sell_count})",
            f"Win Rate:          {self.win_rate:.1f}%",
            f"Total Return:      {self.total_return_pct:+.2f}%",
            f"Max Drawdown:      {self.max_drawdown_pct:.2f}%",
            f"Profit Factor:     {self.profit_factor:.2f}",
            f"Sharpe Ratio:      {self.sharpe_ratio:.2f}",
            f"Avg Trade PnL:     {self.avg_trade_pnl_pct:+.3f}%",
            f"Avg Confidence:    {self.avg_confidence:.3f}",
            f"Trades/Day:        {self.trades_per_day:.1f}",
            f"Total Fees:        ${self.total_fees_usd:.2f}",
            f"Initial Equity:    ${self.initial_equity_usd:,.2f}",
            f"Final Equity:      ${self.final_equity_usd:,.2f}",
            "-" * 60,
        ]
        if self.fold_returns:
            lines.append(f"Walk-Forward Folds: {len(self.fold_returns)}")
            for i, (ret, n_trades) in enumerate(
                zip(self.fold_returns, self.fold_trade_counts)
            ):
                lines.append(f"  Fold {i+1}: {ret:+.2f}%  ({n_trades} trades)")
            lines.append(f"  Mean:   {np.mean(self.fold_returns):+.2f}%")
            lines.append(f"  Stdev:  {np.std(self.fold_returns):.2f}%")
            positive = sum(1 for r in self.fold_returns if r > 0)
            lines.append(f"  Positive folds: {positive}/{len(self.fold_returns)}")
        lines.append("=" * 60)
        return "\n".join(lines)

    def export_equity_csv(self, path: Path) -> None:
        import csv
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["timestamp", "equity_usd", "eth_balance", "usdc_balance", "price"])
            for pt in self.equity_curve:
                writer.writerow([
                    pt.timestamp, f"{pt.equity_usd:.4f}",
                    f"{pt.eth_balance:.6f}", f"{pt.usdc_balance:.4f}",
                    f"{pt.price:.4f}",
                ])

    def export_trades_csv(self, path: Path) -> None:
        import csv
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([
                "timestamp", "fold", "action", "price",
                "usdc_amount", "eth_amount", "fee_usd", "confidence", "reason",
            ])
            for t in self.trades:
                writer.writerow([
                    t.timestamp, t.fold, t.action, f"{t.price:.4f}",
                    f"{t.usdc_amount:.4f}", f"{t.eth_amount:.6f}",
                    f"{t.fee_usd:.4f}", f"{t.confidence:.4f}", t.reason,
                ])


def run_backtest(
    candles: List[Candle],
    config: Optional[BacktestConfig] = None,
) -> BacktestResult:
    """Run walk-forward backtest on historical 5m candles.

    Walk-forward approach:
    1. Train on [cursor : cursor + train_window]
    2. Test  on [cursor + train_window : cursor + train_window + test_window]
    3. Slide forward by test_window and repeat.

    Portfolio state (equity, balances) carries across folds.
    Policy state resets each fold (daily counters, consecutive losses).
    """
    cfg = config or BacktestConfig()
    n = len(candles)

    min_required = cfg.train_window_bars + cfg.test_window_bars + 200
    if n < min_required:
        return BacktestResult(
            error=f"Insufficient data: {n} bars (need >= {min_required})"
        )

    logger.info(
        "Starting ML Scalper backtest: %d bars, train=%d test=%d",
        n, cfg.train_window_bars, cfg.test_window_bars,
    )

    # ── Portfolio state ────────────────────────────────────────────────────
    usdc_balance = cfg.initial_usdc
    eth_balance = cfg.initial_eth
    initial_price = candles[0].close
    initial_equity = usdc_balance + eth_balance * initial_price

    all_trades: List[BacktestTrade] = []
    equity_curve: List[EquityPoint] = []
    fold_returns: List[float] = []
    fold_trade_counts: List[int] = []
    total_fees = 0.0

    feature_engine = FeatureEngine()

    # ── Walk-forward loop ──────────────────────────────────────────────────
    cursor = 0
    fold_idx = 0

    while cursor + cfg.train_window_bars + cfg.test_window_bars <= n:
        train_start = cursor
        train_end = cursor + cfg.train_window_bars
        test_start = train_end
        test_end = min(train_end + cfg.test_window_bars, n)

        fold_idx += 1
        logger.info(
            "Fold %d: train [%d:%d] test [%d:%d]",
            fold_idx, train_start, train_end, test_start, test_end,
        )

        # Fresh policy per fold (resets daily counters, consecutive losses)
        policy_cfg = MLScalpPolicyConfig(
            confidence_threshold=cfg.confidence_threshold,
            min_differential=cfg.min_differential,
            cooldown_minutes=cfg.cooldown_minutes,
            max_trades_per_day=cfg.max_trades_per_day,
            min_edge_vs_cost_mult=cfg.min_edge_vs_cost_mult,
            buy_tranche_pct=cfg.buy_tranche_pct,
            sell_tranche_pct=cfg.sell_tranche_pct,
            min_hold_bars=cfg.min_hold_bars,
            stop_loss_pct=cfg.stop_loss_pct,
            take_profit_pct=cfg.take_profit_pct,
            max_hold_hours=cfg.max_hold_hours,
            use_regime_filter=cfg.use_regime_filter,
            max_price_vs_ema50_pct=cfg.max_price_vs_ema50_pct,
            daily_stop_loss_pct=cfg.daily_stop_loss_pct,
            daily_take_profit_pct=cfg.daily_take_profit_pct,
            use_derivatives_filter=False,
        )
        policy = MLScalpPolicy(policy_cfg)

        # ── Train model ────────────────────────────────────────────────────
        train_candles = candles[train_start:train_end]
        model = MLScalperModel(model_path=None, feature_engine=feature_engine)
        train_result = model.train(
            train_candles,
            lookahead_bars=cfg.lookahead_bars,
            min_move_pct=cfg.min_move_pct,
            n_folds=cfg.wf_folds,
        )

        if train_result.error or not model.is_trained():
            logger.warning("Fold %d training failed: %s", fold_idx, train_result.error)
            cursor += cfg.test_window_bars
            fold_returns.append(0.0)
            fold_trade_counts.append(0)
            continue

        logger.info(
            "Fold %d model: acc=%.3f f1=%.3f classes=%s",
            fold_idx, train_result.accuracy, train_result.f1_macro,
            train_result.class_distribution,
        )

        # ── Compute features for test window (with lookback for warmup) ────
        lookback = 200
        test_candles_with_lookback = candles[max(0, test_start - lookback):test_end]
        features = feature_engine.compute(
            test_candles_with_lookback, start_idx=lookback
        )

        fold_start_equity = usdc_balance + eth_balance * candles[test_start].close
        fold_trades_start = len(all_trades)

        # Fresh policy state per fold
        state = MLScalpPolicyState()
        avg_cost_basis = 0.0
        total_eth_bought = 0.0

        # Pre-compute SMA(50) for regime filter
        # Build close price array for entire test_candles_with_lookback
        all_closes = np.array([c.close for c in test_candles_with_lookback], dtype=float)
        ts_to_bar_idx = {c.ts: i for i, c in enumerate(test_candles_with_lookback)}

        def get_sma50(timestamp: int) -> float:
            """Get SMA(50) at given timestamp."""
            idx = ts_to_bar_idx.get(timestamp)
            if idx is None or idx < 50:
                return 0.0
            return float(np.mean(all_closes[idx-50:idx]))

        # ── Test loop ──────────────────────────────────────────────────────
        for frow in features:
            price = frow.close
            equity = usdc_balance + eth_balance * price

            equity_curve.append(EquityPoint(
                timestamp=frow.timestamp,
                equity_usd=equity,
                eth_balance=eth_balance,
                usdc_balance=usdc_balance,
                price=price,
            ))

            prediction = model.predict(frow)
            if prediction is None:
                continue

            # Compute MarketContext from feature values
            atr_exp = float(frow.values[12]) if not np.isnan(float(frow.values[12])) else 1.0
            tr_str = float(frow.values[10]) if not np.isnan(float(frow.values[10])) else 0.0
            pv_ema = float(frow.values[9]) if not np.isnan(float(frow.values[9])) else 0.0
            bb_w = float(frow.values[13]) if not np.isnan(float(frow.values[13])) else 0.0
            cd = float(frow.values[23]) if not np.isnan(float(frow.values[23])) else 0.0
            ctx = MarketContext(
                atr_expansion=atr_exp,
                trend_strength=tr_str,
                price_vs_ema50_pct=pv_ema,
                bb_width=bb_w,
                consecutive_dir=cd,
            )

            decision = policy.evaluate(
                prediction=prediction,
                state=state,
                eth_balance=eth_balance,
                usdc_balance=usdc_balance,
                equity_usd=equity,
                now_ts=frow.timestamp,
                market_ctx=ctx,
                sma_50=get_sma50(frow.timestamp),
            )

            if decision.action == MLScalpAction.BUY:
                usdc_to_spend = decision.usdc_amount
                if usdc_to_spend < cfg.min_trade_usd:
                    usdc_to_spend = cfg.min_trade_usd
                if usdc_to_spend > usdc_balance:
                    continue
                new_usdc, new_eth, fee = _execute_buy(
                    usdc_to_spend, price, usdc_balance, eth_balance,
                    cfg.fee_pct, cfg.slippage_pct,
                )
                usdc_balance, eth_balance = new_usdc, new_eth
                total_fees += fee
                commit(decision, state)

                # Update average cost basis
                eth_bought = usdc_to_spend / price
                total_cost = avg_cost_basis * total_eth_bought + usdc_to_spend - fee
                total_eth_bought += eth_bought
                avg_cost_basis = total_cost / total_eth_bought if total_eth_bought > 0 else price

                all_trades.append(BacktestTrade(
                    timestamp=frow.timestamp,
                    action="buy",
                    price=price,
                    usdc_amount=usdc_to_spend,
                    eth_amount=eth_bought,
                    fee_usd=fee,
                    confidence=decision.confidence,
                    reason=decision.reason,
                    fold=fold_idx,
                ))

            elif decision.action == MLScalpAction.SELL:
                eth_to_sell = decision.eth_amount
                if eth_to_sell < cfg.min_trade_eth:
                    eth_to_sell = cfg.min_trade_eth
                if eth_to_sell > eth_balance:
                    continue
                new_usdc, new_eth, fee, pnl_pct = _execute_sell(
                    eth_to_sell, price, usdc_balance, eth_balance,
                    cfg.fee_pct, cfg.slippage_pct, avg_cost_basis,
                )
                usdc_balance, eth_balance = new_usdc, new_eth
                total_fees += fee
                commit(decision, state)

                # Track win/loss for consecutive loss brake
                if pnl_pct is not None:
                    if pnl_pct >= 0:
                        state.record_win()
                    else:
                        state.record_loss()

                # Reduce tracked ETH for cost basis (proportional)
                sell_ratio = eth_to_sell / max(eth_balance + eth_to_sell, 1e-9)
                total_eth_bought *= (1.0 - sell_ratio)

                all_trades.append(BacktestTrade(
                    timestamp=frow.timestamp,
                    action="sell",
                    price=price,
                    usdc_amount=eth_to_sell * price,
                    eth_amount=eth_to_sell,
                    fee_usd=fee,
                    confidence=decision.confidence,
                    reason=decision.reason,
                    fold=fold_idx,
                ))

        # ── Fold summary ───────────────────────────────────────────────────
        fold_end_price = candles[min(test_end - 1, n - 1)].close
        fold_end_equity = usdc_balance + eth_balance * fold_end_price
        fold_return = (
            (fold_end_equity - fold_start_equity) / fold_start_equity * 100.0
            if fold_start_equity > 0 else 0.0
        )
        fold_n_trades = len(all_trades) - fold_trades_start
        fold_returns.append(fold_return)
        fold_trade_counts.append(fold_n_trades)
        logger.info(
            "Fold %d: return=%+.2f%% trades=%d equity=$%.2f",
            fold_idx, fold_return, fold_n_trades, fold_end_equity,
        )

        cursor += cfg.test_window_bars

    # ── Final metrics ──────────────────────────────────────────────────────
    final_price = candles[-1].close
    final_equity = usdc_balance + eth_balance * final_price
    total_return = (
        (final_equity - initial_equity) / initial_equity * 100.0
        if initial_equity > 0 else 0.0
    )

    eq_values = [pt.equity_usd for pt in equity_curve]
    max_dd = _max_drawdown(eq_values) if eq_values else 0.0
    sharpe = _compute_sharpe(eq_values) if len(eq_values) > 10 else 0.0
    win_rate, avg_pnl, profit_factor = _compute_trade_metrics(all_trades)

    total_days = (
        (candles[-1].ts - candles[0].ts) / 86400.0
        if n > 1 else 1.0
    )
    trades_per_day = len(all_trades) / max(total_days, 1.0)
    avg_conf = float(np.mean([t.confidence for t in all_trades])) if all_trades else 0.0

    return BacktestResult(
        total_trades=len(all_trades),
        buy_count=sum(1 for t in all_trades if t.action == "buy"),
        sell_count=sum(1 for t in all_trades if t.action == "sell"),
        win_rate=win_rate,
        total_return_pct=total_return,
        max_drawdown_pct=max_dd,
        profit_factor=profit_factor,
        sharpe_ratio=sharpe,
        avg_trade_pnl_pct=avg_pnl,
        avg_confidence=avg_conf,
        trades_per_day=trades_per_day,
        final_equity_usd=final_equity,
        initial_equity_usd=initial_equity,
        total_fees_usd=total_fees,
        fold_returns=fold_returns,
        fold_trade_counts=fold_trade_counts,
        trades=all_trades,
        equity_curve=equity_curve,
    )


# ── Execution helpers ──────────────────────────────────────────────────────────


def _execute_buy(
    usdc_amount: float,
    price: float,
    usdc_balance: float,
    eth_balance: float,
    fee_pct: float,
    slippage_pct: float,
) -> Tuple[float, float, float]:
    """Execute a buy: USDC → ETH. Returns (new_usdc, new_eth, fee_usd)."""
    cost_pct = (fee_pct + slippage_pct) / 100.0
    fee_usd = usdc_amount * cost_pct
    eth_received = (usdc_amount - fee_usd) / price
    return usdc_balance - usdc_amount, eth_balance + eth_received, fee_usd


def _execute_sell(
    eth_amount: float,
    price: float,
    usdc_balance: float,
    eth_balance: float,
    fee_pct: float,
    slippage_pct: float,
    avg_cost_basis: float,
) -> Tuple[float, float, float, Optional[float]]:
    """Execute a sell: ETH -> USDC. Returns (new_usdc, new_eth, fee_usd, pnl_pct)."""
    cost_pct = (fee_pct + slippage_pct) / 100.0
    gross_usdc = eth_amount * price
    fee_usd = gross_usdc * cost_pct
    usdc_received = gross_usdc - fee_usd

    pnl_pct: Optional[float] = None
    if avg_cost_basis > 0:
        pnl_pct = (price - avg_cost_basis) / avg_cost_basis * 100.0

    return usdc_balance + usdc_received, eth_balance - eth_amount, fee_usd, pnl_pct


# ── Statistics helpers ─────────────────────────────────────────────────────────


def _max_drawdown(equity_curve: List[float]) -> float:
    if not equity_curve:
        return 0.0
    peak = equity_curve[0]
    max_dd = 0.0
    for eq in equity_curve:
        if eq > peak:
            peak = eq
        if peak > 0:
            dd = (peak - eq) / peak * 100.0
            if dd > max_dd:
                max_dd = dd
    return max_dd


def _compute_sharpe(equity_curve: List[float], bars_per_day: int = 24) -> float:
    """Annualized Sharpe from equity curve (1h bars -> 24/day)."""
    if len(equity_curve) < bars_per_day * 2:
        return 0.0
    eq = np.array(equity_curve, dtype=float)
    daily_eq = eq[::bars_per_day]
    if len(daily_eq) < 3:
        return 0.0
    daily_returns = np.diff(daily_eq) / np.maximum(daily_eq[:-1], 1e-9)
    mean_ret = np.mean(daily_returns)
    std_ret = np.std(daily_returns)
    if std_ret < 1e-10:
        return 0.0
    return float(mean_ret / std_ret * np.sqrt(365))


def _compute_trade_metrics(
    trades: List[BacktestTrade],
) -> Tuple[float, float, float]:
    """Compute win rate %, avg PnL %, profit factor from round-trip pairs."""
    if not trades:
        return 0.0, 0.0, 0.0

    pnls: List[float] = []
    last_buy: Optional[BacktestTrade] = None

    for t in trades:
        if t.action == "buy":
            last_buy = t
        elif t.action == "sell" and last_buy is not None:
            if last_buy.price > 0:
                pnl_pct = (t.price - last_buy.price) / last_buy.price * 100.0
                pnls.append(pnl_pct)
            last_buy = None

    if not pnls:
        return 0.0, 0.0, 0.0

    wins = [p for p in pnls if p >= 0]
    losses = [p for p in pnls if p < 0]
    win_rate = len(wins) / len(pnls) * 100.0
    avg_pnl = float(np.mean(pnls))
    gross_profit = sum(wins) if wins else 0.0
    gross_loss = abs(sum(losses)) if losses else 1e-9
    profit_factor = gross_profit / gross_loss

    return win_rate, avg_pnl, profit_factor


