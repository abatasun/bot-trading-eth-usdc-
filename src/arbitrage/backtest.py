"""Cross-DEX Arbitrage Backtest — simulation engine.

Simulates arbitrage opportunities between multiple DEX pools on Base L2.
Uses historical 5-minute candle data as reference price and models inter-pool
price discrepancies with a stochastic volatility-dependent spread model.

Simulation approach:
1. Each candle provides a "reference price" (the true market price).
2. Spread between pools is modeled as a random variable that widens during
   high-volatility periods (large candle ranges).
3. Opportunities are filtered by profitability (spread > costs), competition
   (other bots filling first), and rate limits.

Cost model (Base L2):
- Gas: ~$0.03-0.10 per swap (L2 is cheap)
- Pool fees: 0.05% per swap (Uniswap V3 lowest tier)
- Slippage: ~0.02% per swap for moderate size ($500)
- Total round-trip cost: 2 * (fee + slippage) + gas/trade_size

Key insight: Base L2 gas is ~100x cheaper than Ethereum L1, making small
arbitrage opportunities ($0.50-$5.00 profit) viable that would be unprofitable
on mainnet.
"""

from __future__ import annotations

import csv
import math
from collections import deque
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
class ArbConfig:
    """Cross-DEX arbitrage simulation parameters."""

    # Spread thresholds
    min_spread_pct: float = 0.10        # minimum spread to trigger arb (0.1%)

    # Cost model (Base L2)
    gas_cost_usd: float = 0.05          # typical Base L2 gas cost per swap (~$0.05)
    pool_fee_pct: float = 0.05          # Uniswap V3 0.05% fee tier (per swap)
    slippage_pct: float = 0.02          # 0.02% slippage per swap

    # Execution
    trade_size_usd: float = 500.0       # size per arb trade (limited by liquidity)
    max_trades_per_hour: int = 10       # rate limit

    # Spread simulation parameters
    base_spread_mean: float = 0.03      # mean spread between pools (%)
    base_spread_std: float = 0.02       # std of spread
    volatility_spread_mult: float = 3.0  # spread widens by this mult during high vol
    volatility_threshold_pct: float = 1.0  # candle range > this = "high volatility"

    # Capital
    initial_usdc: float = 10000.0

    # Opportunity decay
    opportunity_fill_rate: float = 0.5  # 50% of opportunities get filled before us


# ── Metrics ───────────────────────────────────────────────────────────────


@dataclass
class ArbMetrics:
    """Arbitrage backtest performance metrics."""

    total_opportunities: int = 0        # total spread events detected
    executed_trades: int = 0            # trades actually executed
    missed_trades: int = 0             # missed due to competition/rate limit
    total_return_pct: float = 0.0
    max_drawdown_pct: float = 0.0
    sharpe_ratio: float = 0.0
    avg_profit_per_trade_usd: float = 0.0
    total_gas_cost_usd: float = 0.0
    total_fees_usd: float = 0.0
    net_profit_usd: float = 0.0
    avg_trades_per_day: float = 0.0
    roi_annualized_pct: float = 0.0
    win_rate_pct: float = 0.0
    high_vol_opportunities: int = 0
    low_vol_opportunities: int = 0


# ── Backtest Engine ───────────────────────────────────────────────────────


def run_arb_backtest(
    candles: List[Candle],
    config: ArbConfig,
    seed: int = 42,
) -> ArbMetrics:
    """Run cross-DEX arbitrage simulation on historical candle data.

    The simulation models price discrepancies between pools as a stochastic
    process that depends on market volatility (candle range).

    Args:
        candles: Historical 5-minute OHLCV candles.
        config: Arbitrage configuration parameters.
        seed: Random seed for reproducibility.

    Returns:
        ArbMetrics with performance statistics.
    """
    if len(candles) < 2:
        raise ValueError("Need at least 2 candles for backtest")

    rng = np.random.default_rng(seed)
    n = len(candles)

    # ── Pre-compute volatility per candle ─────────────────────────────
    highs = np.array([c.high for c in candles])
    lows = np.array([c.low for c in candles])
    closes = np.array([c.close for c in candles])

    candle_range_pct = (highs - lows) / closes * 100.0
    is_high_vol = candle_range_pct > config.volatility_threshold_pct

    # ── Simulate spreads ──────────────────────────────────────────────
    # Base spread: normal distribution, clipped to >= 0
    base_spreads = rng.normal(config.base_spread_mean, config.base_spread_std, size=n)
    base_spreads = np.maximum(base_spreads, 0.0)

    # During high volatility, multiply spread
    spreads = np.where(
        is_high_vol,
        base_spreads * config.volatility_spread_mult,
        base_spreads,
    )

    # ── Compute cost threshold ────────────────────────────────────────
    # Total cost per arb (round-trip): 2 swaps worth of fees + slippage + gas
    gas_as_pct = config.gas_cost_usd / config.trade_size_usd * 100.0
    total_cost_pct = 2 * config.pool_fee_pct + 2 * config.slippage_pct + gas_as_pct

    # ── Competition filter (pre-generate) ─────────────────────────────
    competition_rolls = rng.random(n)
    we_get_fill = competition_rolls < config.opportunity_fill_rate

    # ── Simulation loop ───────────────────────────────────────────────
    balance = config.initial_usdc
    peak_balance = balance
    max_drawdown_pct = 0.0

    # Rate limiting: track trades in rolling 1-hour window (12 candles at 5m)
    candles_per_hour = 12
    trade_timestamps: deque = deque()  # indices of recent trades

    # Tracking
    total_opportunities = 0
    executed_trades = 0
    missed_competition = 0
    missed_rate_limit = 0
    total_gas = 0.0
    total_fees = 0.0
    profits: List[float] = []
    equity_curve: List[float] = [balance]

    high_vol_opps = 0
    low_vol_opps = 0

    for i in range(n):
        spread = spreads[i]

        # Check if spread exceeds minimum threshold AND is profitable
        net_profit_pct = spread - total_cost_pct
        if net_profit_pct <= 0 or spread < config.min_spread_pct:
            equity_curve.append(balance)
            continue

        # Opportunity detected
        total_opportunities += 1
        if is_high_vol[i]:
            high_vol_opps += 1
        else:
            low_vol_opps += 1

        # Competition filter: did another bot get there first?
        if not we_get_fill[i]:
            missed_competition += 1
            equity_curve.append(balance)
            continue

        # Rate limit check
        # Remove old trades from window
        while trade_timestamps and trade_timestamps[0] <= i - candles_per_hour:
            trade_timestamps.popleft()

        if len(trade_timestamps) >= config.max_trades_per_hour:
            missed_rate_limit += 1
            equity_curve.append(balance)
            continue

        # ── Execute arb trade ─────────────────────────────────────────
        trade_profit_usd = config.trade_size_usd * net_profit_pct / 100.0
        gas_cost = config.gas_cost_usd
        fee_cost = config.trade_size_usd * (2 * config.pool_fee_pct) / 100.0

        # Net profit after all costs (gas already included in net_profit_pct calc,
        # but we track it separately for reporting)
        balance += trade_profit_usd
        total_gas += gas_cost
        total_fees += fee_cost
        profits.append(trade_profit_usd)

        trade_timestamps.append(i)
        executed_trades += 1

        # Update peak and drawdown
        if balance > peak_balance:
            peak_balance = balance
        dd = (peak_balance - balance) / peak_balance * 100.0
        if dd > max_drawdown_pct:
            max_drawdown_pct = dd

        equity_curve.append(balance)

    # ── Compute final metrics ─────────────────────────────────────────
    missed_trades = missed_competition + missed_rate_limit
    net_profit = balance - config.initial_usdc
    total_return_pct = net_profit / config.initial_usdc * 100.0

    # Days in dataset
    if len(candles) >= 2:
        duration_seconds = candles[-1].ts - candles[0].ts
        days = max(duration_seconds / 86400, 1.0)
    else:
        days = 1.0

    avg_trades_per_day = executed_trades / days if days > 0 else 0.0

    # Annualized ROI (compound)
    if total_return_pct > -100:
        roi_annualized = ((1 + total_return_pct / 100) ** (365 / days) - 1) * 100
    else:
        roi_annualized = -100.0

    # Sharpe ratio (daily returns)
    equity_arr = np.array(equity_curve)
    if len(equity_arr) > 1:
        # Group into daily returns (288 candles per day at 5m)
        candles_per_day = 288
        daily_returns = []
        for d_start in range(0, len(equity_arr) - 1, candles_per_day):
            d_end = min(d_start + candles_per_day, len(equity_arr) - 1)
            if equity_arr[d_start] > 0:
                dr = (equity_arr[d_end] - equity_arr[d_start]) / equity_arr[d_start]
                daily_returns.append(dr)

        if len(daily_returns) > 1:
            dr_arr = np.array(daily_returns)
            mean_r = np.mean(dr_arr)
            std_r = np.std(dr_arr, ddof=1)
            sharpe = (mean_r / std_r * math.sqrt(365)) if std_r > 0 else 0.0
        else:
            sharpe = 0.0
    else:
        sharpe = 0.0

    # Average profit per trade
    avg_profit = np.mean(profits) if profits else 0.0

    # Win rate (all arb trades should be profitable by design, but track anyway)
    wins = sum(1 for p in profits if p > 0)
    win_rate = (wins / len(profits) * 100.0) if profits else 0.0

    return ArbMetrics(
        total_opportunities=total_opportunities,
        executed_trades=executed_trades,
        missed_trades=missed_trades,
        total_return_pct=total_return_pct,
        max_drawdown_pct=max_drawdown_pct,
        sharpe_ratio=sharpe,
        avg_profit_per_trade_usd=avg_profit,
        total_gas_cost_usd=total_gas,
        total_fees_usd=total_fees,
        net_profit_usd=net_profit,
        avg_trades_per_day=avg_trades_per_day,
        roi_annualized_pct=roi_annualized,
        win_rate_pct=win_rate,
        high_vol_opportunities=high_vol_opps,
        low_vol_opportunities=low_vol_opps,
    )
