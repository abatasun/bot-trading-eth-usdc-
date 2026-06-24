"""Grid Trading Backtest Module — historical simulation engine.

Simulates a grid trading strategy on historical 5-minute OHLCV data.
Places buy orders below current price and sell orders above at fixed intervals.
When price oscillates, orders get filled and profit comes from the spread.

Grid types:
- Fixed grid: constant percentage spacing between levels.
- Dynamic grid (ATR-based): spacing adapts to volatility.

Fee/slippage model:
- BUY:  effective_price = level * (1 + fee_pct + slippage_pct)
- SELL: effective_price = level * (1 - fee_pct - slippage_pct)

Performance optimization:
- ATR is pre-computed once using numpy vectorized operations.
- Grid levels stored as numpy arrays for fast comparison.
- Minimal per-candle object creation.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np

from src.models import Candle


# ── Data Loading ──────────────────────────────────────────────────────────


def load_candles_from_csv(path: str) -> List[Candle]:
    """Load OHLCV candles from CSV file.

    Expected columns: timestamp, open, high, low, close, volume.
    """
    csv_path = Path(path)
    if not csv_path.exists():
        raise FileNotFoundError(f"CSV file not found: {path}")

    candles: List[Candle] = []

    with open(csv_path, "r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)

        if reader.fieldnames is None:
            raise ValueError(f"CSV file is empty or has no header: {path}")

        actual_cols = {col.strip().lower() for col in reader.fieldnames}
        required_cols = {"timestamp", "open", "high", "low", "close", "volume"}
        missing = required_cols - actual_cols
        if missing:
            raise ValueError(f"CSV missing columns: {missing}")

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
class GridConfig:
    """Grid trading strategy parameters."""

    # Grid parameters
    grid_size_pct: float = 1.0       # distance between grid levels (% of price)
    num_grids: int = 10              # number of grid levels above and below
    order_size_pct: float = 0.05     # fraction of total equity per grid order (5%)

    # Dynamic grid (ATR-based)
    dynamic_grid: bool = False       # if True, grid_size = ATR * atr_mult / price * 100
    atr_period: int = 14
    atr_mult: float = 0.5

    # Risk management
    max_position_pct: float = 0.8    # max 80% of equity in one direction
    rebalance_threshold_pct: float = 5.0  # rebalance grid if price moves >5% from center

    # Costs
    fee_pct: float = 0.003           # 0.3% per trade
    slippage_pct: float = 0.002      # 0.2% slippage
    gas_usd_per_swap: float = 0.30   # flat gas cost per swap
    initial_usdc: float = 10000.0


# ── Metrics ───────────────────────────────────────────────────────────────


@dataclass
class GridMetrics:
    """Performance metrics for grid trading backtest.

    NOTE: ``sharpe_ratio`` is a pseudo-Sharpe computed from equity
    mark-to-market changes, not realized strategy returns.
    """

    total_trades: int = 0
    buy_trades: int = 0
    sell_trades: int = 0
    total_return_pct: float = 0.0
    max_drawdown_pct: float = 0.0
    profit_factor: float = 0.0
    sharpe_ratio: float = 0.0
    avg_trades_per_day: float = 0.0
    total_fees_pct: float = 0.0


# ── ATR Computation ───────────────────────────────────────────────────────


def _compute_atr(highs: np.ndarray, lows: np.ndarray, closes: np.ndarray,
                 period: int) -> np.ndarray:
    """Compute Average True Range using exponential moving average.

    Returns array of same length as input; first `period` values use
    expanding window.
    """
    n = len(highs)
    tr = np.empty(n, dtype=np.float64)

    # True Range: max(H-L, |H-Cprev|, |L-Cprev|)
    tr[0] = highs[0] - lows[0]
    for i in range(1, n):
        hl = highs[i] - lows[i]
        hc = abs(highs[i] - closes[i - 1])
        lc = abs(lows[i] - closes[i - 1])
        tr[i] = max(hl, hc, lc)

    # EMA-based ATR
    atr = np.empty(n, dtype=np.float64)
    atr[0] = tr[0]
    alpha = 2.0 / (period + 1)
    for i in range(1, n):
        atr[i] = alpha * tr[i] + (1 - alpha) * atr[i - 1]

    return atr


# ── Grid Trading Engine ───────────────────────────────────────────────────


def run_grid_backtest(candles: List[Candle], config: GridConfig) -> GridMetrics:
    """Simulate grid trading on historical data.

    Parameters
    ----------
    candles : List[Candle]
        Historical 5-minute OHLCV candles (sorted by timestamp).
    config : GridConfig
        Strategy configuration parameters.

    Returns
    -------
    GridMetrics
        Performance metrics from the backtest.
    """
    if len(candles) < max(config.atr_period * 2, 50):
        raise ValueError("Insufficient candles for grid backtest")

    n = len(candles)

    # Pre-extract price arrays for vectorized operations
    highs = np.array([c.high for c in candles], dtype=np.float64)
    lows = np.array([c.low for c in candles], dtype=np.float64)
    closes = np.array([c.close for c in candles], dtype=np.float64)

    # Pre-compute ATR if dynamic grid is enabled
    atr_values: Optional[np.ndarray] = None
    if config.dynamic_grid:
        atr_values = _compute_atr(highs, lows, closes, config.atr_period)

    # ── State variables ───────────────────────────────────────────────
    usdc_balance = config.initial_usdc
    eth_balance = 0.0
    total_fees_paid = 0.0

    # Trade tracking
    total_trades = 0
    buy_trades = 0
    sell_trades = 0
    gross_profit = 0.0
    gross_loss = 0.0

    # Equity tracking for drawdown and Sharpe
    equity_history: List[float] = []
    peak_equity = config.initial_usdc

    # Cost model
    cost_pct = config.fee_pct + config.slippage_pct

    # ── Grid initialization ───────────────────────────────────────────
    center_price = closes[0]
    grid_size_pct = config.grid_size_pct

    # Dynamic grid: compute initial grid size from ATR
    if config.dynamic_grid and atr_values is not None:
        initial_atr = atr_values[config.atr_period]
        grid_size_pct = initial_atr * config.atr_mult / center_price * 100.0
        grid_size_pct = max(grid_size_pct, 0.1)  # floor at 0.1%

    def _build_grid(center: float, size_pct: float, num: int):
        """Build buy and sell grid levels around center price."""
        buy_levels = np.array(
            [center * (1.0 - (i + 1) * size_pct / 100.0) for i in range(num)],
            dtype=np.float64,
        )
        sell_levels = np.array(
            [center * (1.0 + (i + 1) * size_pct / 100.0) for i in range(num)],
            dtype=np.float64,
        )
        return buy_levels, sell_levels

    buy_levels, sell_levels = _build_grid(center_price, grid_size_pct, config.num_grids)

    # Track which levels have active orders (True = order pending)
    buy_active = np.ones(config.num_grids, dtype=bool)
    sell_active = np.ones(config.num_grids, dtype=bool)

    # Track last recompute candle for dynamic grid
    last_dynamic_recompute = 0
    DYNAMIC_RECOMPUTE_INTERVAL = 288  # 1 day of 5-min candles

    # ── Main simulation loop ──────────────────────────────────────────
    for i in range(n):
        candle_low = lows[i]
        candle_high = highs[i]
        candle_close = closes[i]

        # Current equity
        equity = usdc_balance + eth_balance * candle_close
        equity_history.append(equity)

        if equity > peak_equity:
            peak_equity = equity

        # ── Dynamic grid recomputation ────────────────────────────────
        if config.dynamic_grid and atr_values is not None:
            if i - last_dynamic_recompute >= DYNAMIC_RECOMPUTE_INTERVAL and i > config.atr_period:
                last_dynamic_recompute = i
                current_atr = atr_values[i]
                new_grid_size = current_atr * config.atr_mult / candle_close * 100.0
                new_grid_size = max(new_grid_size, 0.1)

                # Only rebuild if grid size changed significantly (>10%)
                if abs(new_grid_size - grid_size_pct) / grid_size_pct > 0.10:
                    grid_size_pct = new_grid_size
                    center_price = candle_close
                    buy_levels, sell_levels = _build_grid(
                        center_price, grid_size_pct, config.num_grids
                    )
                    buy_active[:] = True
                    sell_active[:] = True

        # ── Rebalancing check ─────────────────────────────────────────
        price_drift_pct = abs(candle_close - center_price) / center_price * 100.0
        if price_drift_pct > config.rebalance_threshold_pct:
            center_price = candle_close
            if config.dynamic_grid and atr_values is not None and i > config.atr_period:
                grid_size_pct = atr_values[i] * config.atr_mult / candle_close * 100.0
                grid_size_pct = max(grid_size_pct, 0.1)
            buy_levels, sell_levels = _build_grid(
                center_price, grid_size_pct, config.num_grids
            )
            buy_active[:] = True
            sell_active[:] = True

        # ── Check buy fills ───────────────────────────────────────────
        # Position limit: don't buy if ETH value > max_position_pct of equity
        eth_value_pct = (eth_balance * candle_close) / equity if equity > 0 else 0.0
        can_buy = eth_value_pct < config.max_position_pct

        if can_buy:
            # Find buy levels that were hit (candle low <= buy level)
            hit_mask = buy_active & (buy_levels >= candle_low)
            hit_indices = np.where(hit_mask)[0]

            for idx in hit_indices:
                level_price = buy_levels[idx]
                effective_price = level_price * (1.0 + cost_pct)

                # Order size based on current equity
                order_usdc = config.order_size_pct * equity
                if order_usdc > usdc_balance:
                    order_usdc = usdc_balance
                if order_usdc < 1.0:  # minimum order size
                    continue

                eth_bought = order_usdc / effective_price
                fee_amount = order_usdc * cost_pct

                usdc_balance -= order_usdc
                eth_balance += eth_bought
                total_fees_paid += fee_amount + config.gas_usd_per_swap
                usdc_balance -= config.gas_usd_per_swap

                total_trades += 1
                buy_trades += 1

                # Deactivate this buy level, activate corresponding sell level
                buy_active[idx] = False
                # Place sell at next level up (take profit)
                if idx > 0:
                    sell_idx = idx - 1  # sell levels are indexed from closest to center
                    if sell_idx < config.num_grids:
                        sell_active[sell_idx] = True
                elif idx == 0 and config.num_grids > 0:
                    sell_active[0] = True

                # Re-check position limit
                eth_value_pct = (eth_balance * candle_close) / equity if equity > 0 else 0.0
                if eth_value_pct >= config.max_position_pct:
                    break

        # ── Check sell fills ──────────────────────────────────────────
        # Position limit: don't sell if USDC > max_position_pct of equity
        usdc_value_pct = usdc_balance / equity if equity > 0 else 0.0
        can_sell = usdc_value_pct < config.max_position_pct and eth_balance > 0

        if can_sell:
            # Find sell levels that were hit (candle high >= sell level)
            hit_mask = sell_active & (sell_levels <= candle_high)
            hit_indices = np.where(hit_mask)[0]

            for idx in hit_indices:
                level_price = sell_levels[idx]
                effective_price = level_price * (1.0 - cost_pct)

                # Order size based on current equity
                order_usdc_value = config.order_size_pct * equity
                eth_to_sell = order_usdc_value / candle_close
                if eth_to_sell > eth_balance:
                    eth_to_sell = eth_balance
                if eth_to_sell * candle_close < 1.0:  # minimum order size
                    continue

                usdc_received = eth_to_sell * effective_price
                fee_amount = eth_to_sell * level_price * cost_pct

                eth_balance -= eth_to_sell
                usdc_balance += usdc_received
                total_fees_paid += fee_amount + config.gas_usd_per_swap
                usdc_balance -= config.gas_usd_per_swap

                total_trades += 1
                sell_trades += 1

                # Deactivate this sell level, activate corresponding buy level
                sell_active[idx] = False
                # Place buy at next level down (re-entry)
                if idx > 0:
                    buy_idx = idx - 1
                    if buy_idx < config.num_grids:
                        buy_active[buy_idx] = True
                elif idx == 0 and config.num_grids > 0:
                    buy_active[0] = True

                # Re-check position limit
                usdc_value_pct = usdc_balance / equity if equity > 0 else 0.0
                if usdc_value_pct >= config.max_position_pct:
                    break

    # ── Compute final metrics ─────────────────────────────────────────
    final_equity = usdc_balance + eth_balance * closes[-1]
    total_return_pct = (final_equity - config.initial_usdc) / config.initial_usdc * 100.0

    # Max drawdown
    equity_arr = np.array(equity_history, dtype=np.float64)
    running_max = np.maximum.accumulate(equity_arr)
    drawdowns = (running_max - equity_arr) / running_max * 100.0
    max_drawdown_pct = float(np.max(drawdowns)) if len(drawdowns) > 0 else 0.0

    # Pseudo-Sharpe ratio (annualized, based on 5-min equity changes)
    # NOTE: This uses mark-to-market equity swings, not realized returns.
    if len(equity_arr) > 1:
        returns = np.diff(equity_arr) / equity_arr[:-1]
        returns = returns[np.isfinite(returns)]
        if len(returns) > 0 and np.std(returns) > 0:
            # 5-min bars: 288 per day, 365 days per year
            periods_per_year = 288 * 365
            pseudo_sharpe_ratio = (np.mean(returns) / np.std(returns)) * math.sqrt(periods_per_year)
        else:
            pseudo_sharpe_ratio = 0.0
    else:
        pseudo_sharpe_ratio = 0.0

    # Profit factor — approximate from equity curve
    if len(equity_arr) > 1:
        period_returns = np.diff(equity_arr)
        gains = period_returns[period_returns > 0]
        losses = period_returns[period_returns < 0]
        gross_profit = float(np.sum(gains)) if len(gains) > 0 else 0.0
        gross_loss = float(np.sum(np.abs(losses))) if len(losses) > 0 else 0.0
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else float("inf")
    else:
        profit_factor = 0.0

    # Average trades per day
    duration_seconds = candles[-1].ts - candles[0].ts
    duration_days = duration_seconds / 86400.0
    avg_trades_per_day = total_trades / duration_days if duration_days > 0 else 0.0

    # Total fees as percentage of initial equity
    total_fees_pct = total_fees_paid / config.initial_usdc * 100.0

    return GridMetrics(
        total_trades=total_trades,
        buy_trades=buy_trades,
        sell_trades=sell_trades,
        total_return_pct=round(total_return_pct, 4),
        max_drawdown_pct=round(max_drawdown_pct, 4),
        profit_factor=round(profit_factor, 4) if profit_factor != float("inf") else float("inf"),
        sharpe_ratio=round(pseudo_sharpe_ratio, 4),
        avg_trades_per_day=round(avg_trades_per_day, 2),
        total_fees_pct=round(total_fees_pct, 4),
    )
