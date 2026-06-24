"""Mean Reversion (Bollinger Bands) Backtest Engine.

Strategy: Buy when price touches/crosses the lower Bollinger Band (oversold),
sell when price touches/crosses the upper Bollinger Band (overbought).
Price tends to revert to the mean (middle band).

Supports:
- Configurable BB period and standard deviation multiplier
- RSI confirmation filter
- Multiple exit modes: middle band, opposite band, trailing stop
- Stop loss protection
- Band width filter (avoid low volatility)
- Cooldown between trades
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np

from src.indicators.technical import bollinger, rsi as compute_rsi
from src.models import Candle


# ── Data Loading ──────────────────────────────────────────────────────────


def load_candles_from_csv(path: str) -> List[Candle]:
    """Load OHLCV candles from CSV file."""
    csv_path = Path(path)
    if not csv_path.exists():
        raise FileNotFoundError(f"CSV file not found: {path}")

    candles: List[Candle] = []

    with open(csv_path, "r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            raise ValueError(f"CSV file is empty or has no header: {path}")

        for row in reader:
            try:
                ts = int(float(row["timestamp"]))
                o = float(row["open"])
                h = float(row["high"])
                lo = float(row["low"])
                c = float(row["close"])
                v = float(row["volume"])
            except (ValueError, KeyError):
                continue

            if o <= 0 or h <= 0 or lo <= 0 or c <= 0:
                continue
            if h < lo:
                continue

            candles.append(Candle(ts=ts, open=o, high=h, low=lo, close=c, volume=v))

    if not candles:
        raise ValueError(f"No valid candles in: {path}")

    candles.sort(key=lambda x: x.ts)
    return candles


# ── Configuration ─────────────────────────────────────────────────────────


@dataclass
class MeanRevConfig:
    """Mean Reversion strategy parameters."""

    # Bollinger Band parameters
    bb_period: int = 20              # SMA period for middle band
    bb_std_mult: float = 2.0        # standard deviation multiplier

    # Entry conditions
    entry_mode: str = "touch"        # "touch" (price <= lower) or "cross"
    rsi_confirmation: bool = False   # require RSI filter for entries
    rsi_period: int = 14
    rsi_buy_max: float = 40.0       # only buy when RSI <= this
    rsi_sell_min: float = 60.0      # only sell when RSI >= this

    # Exit conditions
    exit_at_middle: bool = True      # exit at middle band (SMA)
    exit_at_opposite: bool = False   # exit at opposite band
    trailing_exit: bool = False      # use trailing stop after entry
    trailing_pct: float = 1.0       # trailing stop offset %
    stop_loss_pct: float = 2.0      # stop loss below entry

    # Position sizing
    position_size_pct: float = 1.0   # fraction of balance per trade

    # Cooldown
    cooldown_candles: int = 6        # min candles between trades

    # Band width filter (avoid trading in low volatility)
    min_band_width_pct: float = 1.0  # minimum band width as % of price

    # Costs
    fee_pct: float = 0.001           # 0.1% fee per side (CEX maker)
    slippage_pct: float = 0.0005     # 0.05% slippage (limit orders)
    initial_usdc: float = 10000.0


# ── Metrics ───────────────────────────────────────────────────────────────


@dataclass
class MeanRevMetrics:
    """Backtest performance metrics."""

    total_trades: int = 0
    win_rate: float = 0.0              # percentage 0-100
    total_return_pct: float = 0.0
    max_drawdown_pct: float = 0.0
    profit_factor: float = 0.0
    sharpe_ratio: float = 0.0
    avg_trade_duration_candles: float = 0.0
    avg_trades_per_day: float = 0.0
    total_fees_pct: float = 0.0


# ── Trade Record ──────────────────────────────────────────────────────────


@dataclass
class _Trade:
    """Internal trade record."""

    side: str  # "long" or "short"
    entry_idx: int = 0
    exit_idx: int = 0
    entry_price: float = 0.0
    exit_price: float = 0.0
    pnl_pct: float = 0.0
    fee_cost: float = 0.0


# ── Backtest Engine ───────────────────────────────────────────────────────


def run_backtest(candles: List[Candle], config: MeanRevConfig) -> MeanRevMetrics:
    """Run mean reversion backtest on candle data.

    Returns MeanRevMetrics with performance statistics.
    """
    n = len(candles)
    if n < config.bb_period + 10:
        raise ValueError(
            f"Need at least {config.bb_period + 10} candles, got {n}"
        )

    # ── Pre-compute indicators (vectorized) ───────────────────────────
    closes = np.array([c.close for c in candles], dtype=float)
    highs = np.array([c.high for c in candles], dtype=float)
    lows = np.array([c.low for c in candles], dtype=float)

    # Bollinger Bands
    lower_band, middle_band, upper_band = bollinger(
        closes, period=config.bb_period, k=config.bb_std_mult
    )

    # Band width as % of middle band
    band_width_pct = np.full(n, np.nan, dtype=float)
    valid_mid = (~np.isnan(middle_band)) & (middle_band > 0)
    band_width_pct[valid_mid] = (
        (upper_band[valid_mid] - lower_band[valid_mid]) / middle_band[valid_mid] * 100.0
    )

    # RSI (if needed)
    rsi_values: Optional[np.ndarray] = None
    if config.rsi_confirmation:
        rsi_values = compute_rsi(closes, period=config.rsi_period)

    # ── Simulation loop ───────────────────────────────────────────────
    total_cost_pct = config.fee_pct + config.slippage_pct  # per side
    round_trip_cost_pct = 2.0 * total_cost_pct  # entry + exit
    trades: List[_Trade] = []
    balance = config.initial_usdc
    peak_balance = balance
    max_drawdown_pct = 0.0

    # State
    in_position = False
    position_side = ""  # "long" or "short"
    entry_price = 0.0  # raw entry price (no cost adjustment)
    entry_idx = 0
    trailing_high = 0.0
    trailing_low = float("inf")
    last_trade_exit_idx = -config.cooldown_candles  # allow first trade immediately

    # Start after indicators are valid
    start_idx = config.bb_period
    if config.rsi_confirmation:
        start_idx = max(start_idx, config.rsi_period + 1)

    for i in range(start_idx, n):
        close_i = closes[i]
        high_i = highs[i]
        low_i = lows[i]

        # Skip if bands not valid
        if np.isnan(lower_band[i]) or np.isnan(upper_band[i]):
            continue

        # ── Exit logic (check before entry) ───────────────────────────
        if in_position:
            should_exit = False
            exit_price = close_i

            if position_side == "long":
                # Stop loss
                sl_price = entry_price * (1.0 - config.stop_loss_pct / 100.0)
                if low_i <= sl_price:
                    should_exit = True
                    exit_price = sl_price

                # Trailing stop
                elif config.trailing_exit:
                    trailing_high = max(trailing_high, high_i)
                    trail_stop = trailing_high * (1.0 - config.trailing_pct / 100.0)
                    if close_i <= trail_stop:
                        should_exit = True
                        exit_price = trail_stop

                # Exit at middle band
                elif config.exit_at_middle and close_i >= middle_band[i]:
                    should_exit = True
                    exit_price = close_i

                # Exit at opposite (upper) band
                elif config.exit_at_opposite and close_i >= upper_band[i]:
                    should_exit = True
                    exit_price = close_i

            elif position_side == "short":
                # Stop loss for short
                sl_price = entry_price * (1.0 + config.stop_loss_pct / 100.0)
                if high_i >= sl_price:
                    should_exit = True
                    exit_price = sl_price

                # Trailing stop for short
                elif config.trailing_exit:
                    trailing_low = min(trailing_low, low_i)
                    trail_stop = trailing_low * (1.0 + config.trailing_pct / 100.0)
                    if close_i >= trail_stop:
                        should_exit = True
                        exit_price = trail_stop

                # Exit at middle band (short)
                elif config.exit_at_middle and close_i <= middle_band[i]:
                    should_exit = True
                    exit_price = close_i

                # Exit at opposite (lower) band for short
                elif config.exit_at_opposite and close_i <= lower_band[i]:
                    should_exit = True
                    exit_price = close_i

            if should_exit:
                # Calculate PnL with round-trip costs
                if position_side == "long":
                    gross_pnl_pct = (exit_price - entry_price) / entry_price * 100.0
                else:  # short
                    gross_pnl_pct = (entry_price - exit_price) / entry_price * 100.0

                net_pnl_pct = gross_pnl_pct - round_trip_cost_pct * 100.0

                # Update balance
                trade_size = balance * config.position_size_pct
                balance += trade_size * net_pnl_pct / 100.0

                # Track drawdown
                peak_balance = max(peak_balance, balance)
                dd = (peak_balance - balance) / peak_balance * 100.0
                max_drawdown_pct = max(max_drawdown_pct, dd)

                trades.append(_Trade(
                    side=position_side,
                    entry_idx=entry_idx,
                    exit_idx=i,
                    entry_price=entry_price,
                    exit_price=exit_price,
                    pnl_pct=net_pnl_pct,
                    fee_cost=round_trip_cost_pct * 100.0,
                ))

                in_position = False
                last_trade_exit_idx = i
                continue

        # ── Entry logic ───────────────────────────────────────────────
        if in_position:
            continue

        # Cooldown check
        if (i - last_trade_exit_idx) < config.cooldown_candles:
            continue

        # Band width filter
        if np.isnan(band_width_pct[i]) or band_width_pct[i] < config.min_band_width_pct:
            continue

        # ── Long entry: price touches/crosses lower band ──────────────
        buy_signal = False
        if config.entry_mode == "touch":
            buy_signal = close_i <= lower_band[i]
        elif config.entry_mode == "cross":
            # Cross mode: previous close below lower, current close above lower
            if i > 0 and closes[i - 1] < lower_band[i - 1] and close_i >= lower_band[i]:
                buy_signal = True

        if buy_signal:
            # RSI confirmation
            if config.rsi_confirmation and rsi_values is not None:
                if np.isnan(rsi_values[i]) or rsi_values[i] > config.rsi_buy_max:
                    buy_signal = False

        # ── Short entry: price touches/crosses upper band ─────────────
        sell_signal = False
        if not buy_signal:
            if config.entry_mode == "touch":
                sell_signal = close_i >= upper_band[i]
            elif config.entry_mode == "cross":
                if i > 0 and closes[i - 1] > upper_band[i - 1] and close_i <= upper_band[i]:
                    sell_signal = True

            if sell_signal and config.rsi_confirmation and rsi_values is not None:
                if np.isnan(rsi_values[i]) or rsi_values[i] < config.rsi_sell_min:
                    sell_signal = False

        # ── Execute entry ─────────────────────────────────────────────
        if buy_signal:
            entry_price = close_i  # raw price, costs applied at PnL calc
            entry_idx = i
            in_position = True
            position_side = "long"
            trailing_high = high_i
            trailing_low = low_i

            # Track drawdown
            peak_balance = max(peak_balance, balance)

        elif sell_signal:
            entry_price = close_i  # raw price, costs applied at PnL calc
            entry_idx = i
            in_position = True
            position_side = "short"
            trailing_high = high_i
            trailing_low = low_i

            peak_balance = max(peak_balance, balance)

    # ── Force close any open position at end ──────────────────────────
    if in_position:
        exit_price = closes[-1]
        if position_side == "long":
            gross_pnl_pct = (exit_price - entry_price) / entry_price * 100.0
        else:
            gross_pnl_pct = (entry_price - exit_price) / entry_price * 100.0

        net_pnl_pct = gross_pnl_pct - round_trip_cost_pct * 100.0

        trade_size = balance * config.position_size_pct
        balance += trade_size * net_pnl_pct / 100.0

        peak_balance = max(peak_balance, balance)
        dd = (peak_balance - balance) / peak_balance * 100.0
        max_drawdown_pct = max(max_drawdown_pct, dd)

        trades.append(_Trade(
            side=position_side,
            entry_idx=entry_idx,
            exit_idx=n - 1,
            entry_price=entry_price,
            exit_price=exit_price,
            pnl_pct=net_pnl_pct,
            fee_cost=round_trip_cost_pct * 100.0,
        ))

    # ── Compute metrics ───────────────────────────────────────────────
    return _compute_metrics(trades, config, n, balance)


def _compute_metrics(
    trades: List[_Trade],
    config: MeanRevConfig,
    n_candles: int,
    final_balance: float,
) -> MeanRevMetrics:
    """Compute performance metrics from trade list."""
    total_trades = len(trades)

    if total_trades == 0:
        return MeanRevMetrics(
            total_trades=0,
            win_rate=0.0,
            total_return_pct=(final_balance - config.initial_usdc) / config.initial_usdc * 100.0,
            max_drawdown_pct=0.0,
            profit_factor=0.0,
            sharpe_ratio=0.0,
            avg_trade_duration_candles=0.0,
            avg_trades_per_day=0.0,
            total_fees_pct=0.0,
        )

    # Win rate
    wins = sum(1 for t in trades if t.pnl_pct > 0)
    win_rate = wins / total_trades * 100.0

    # Total return
    total_return_pct = (final_balance - config.initial_usdc) / config.initial_usdc * 100.0

    # Profit factor
    gross_profit = sum(t.pnl_pct for t in trades if t.pnl_pct > 0)
    gross_loss = abs(sum(t.pnl_pct for t in trades if t.pnl_pct < 0))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float("inf")

    # Sharpe ratio (annualized from per-trade returns)
    returns = np.array([t.pnl_pct for t in trades], dtype=float)
    if len(returns) > 1 and np.std(returns) > 0:
        # Annualize: assume 5-min candles, 288 per day, 365 days
        avg_duration = np.mean([t.exit_idx - t.entry_idx for t in trades])
        trades_per_year = (288 * 365) / max(avg_duration, 1)
        sharpe_ratio = (np.mean(returns) / np.std(returns)) * np.sqrt(trades_per_year)
    else:
        sharpe_ratio = 0.0

    # Average trade duration
    durations = [t.exit_idx - t.entry_idx for t in trades]
    avg_trade_duration = np.mean(durations) if durations else 0.0

    # Trades per day (288 candles per day at 5-min)
    total_days = n_candles / 288.0
    avg_trades_per_day = total_trades / total_days if total_days > 0 else 0.0

    # Total fees
    total_fees_pct = sum(t.fee_cost for t in trades)

    # Max drawdown (recompute from equity curve)
    equity = config.initial_usdc
    peak = equity
    max_dd = 0.0
    for t in trades:
        trade_size = equity * config.position_size_pct
        equity += trade_size * t.pnl_pct / 100.0
        peak = max(peak, equity)
        dd = (peak - equity) / peak * 100.0
        max_dd = max(max_dd, dd)

    return MeanRevMetrics(
        total_trades=total_trades,
        win_rate=win_rate,
        total_return_pct=total_return_pct,
        max_drawdown_pct=max_dd,
        profit_factor=profit_factor,
        sharpe_ratio=sharpe_ratio,
        avg_trade_duration_candles=avg_trade_duration,
        avg_trades_per_day=avg_trades_per_day,
        total_fees_pct=total_fees_pct,
    )
