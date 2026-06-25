"""Cross-DEX Arbitrage Backtest — parameter sweep and simulation.

Simulates arbitrage opportunities between multiple DEX pools (Uniswap V3,
Aerodrome, BaseSwap) on Base L2 for ETH/USDC.

IMPORTANT DISCLAIMER:
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
This is a SIMULATION of arbitrage opportunities, NOT real historical data.
Real cross-DEX arbitrage requires:
  • Low-latency execution (< 100ms block time on Base)
  • Simultaneous monitoring of multiple pool contracts on-chain
  • Competition with other MEV/arb bots (Flashbots, private mempools)
  • Tick-level orderbook/liquidity data from each pool
  • Smart contract infrastructure (atomic multi-hop swaps)

Profitability depends heavily on:
  • Competition (opportunity_fill_rate parameter)
  • Gas costs (Base L2 is ~$0.03-0.10 per swap vs $5-50 on L1)
  • Execution speed and reliability
  • Available liquidity at each price level
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Parameter sweep tests:
- min_spread_pct: [0.05, 0.10, 0.15, 0.20]
- trade_size_usd: [200, 500, 1000, 2000]
- opportunity_fill_rate: [0.3, 0.5, 0.7]
- gas_cost_usd: [0.03, 0.05, 0.10]
- volatility_spread_mult: [2.0, 3.0, 5.0]

Prints top 10 results and detailed metrics for best config.
Saves results to logs/arbitrage_results.csv.
"""

from __future__ import annotations

import csv
import itertools
import sys
import time
from pathlib import Path

# Add project root to path
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from src.arbitrage.backtest import (
    ArbConfig,
    ArbMetrics,
    load_candles_from_csv,
    run_arb_backtest,
)


# ── Configuration ─────────────────────────────────────────────────────────

DATA_PATH = project_root / "logs" / "data" / "ethusdc_5m_90d.csv"
OUTPUT_PATH = project_root / "logs" / "arbitrage_results.csv"

# Parameter sweep ranges
MIN_SPREAD_VALUES = [0.05, 0.10, 0.15, 0.20]
TRADE_SIZE_VALUES = [200, 500, 1000, 2000]
FILL_RATE_VALUES = [0.3, 0.5, 0.7]
GAS_COST_VALUES = [0.03, 0.05, 0.10]
VOL_MULT_VALUES = [2.0, 3.0, 5.0]


# ── Helpers ───────────────────────────────────────────────────────────────


def format_metrics_row(rank: int, config: ArbConfig, metrics: ArbMetrics) -> str:
    """Format a single result row for console output."""
    return (
        f"{rank:>3} | {config.min_spread_pct:>6.2f}% | "
        f"${config.trade_size_usd:>6,.0f} | {config.opportunity_fill_rate:>5.0%} | "
        f"${config.gas_cost_usd:>5.2f} | {config.volatility_spread_mult:>4.1f}x | "
        f"{metrics.executed_trades:>5} | {metrics.total_return_pct:>8.2f}% | "
        f"{metrics.max_drawdown_pct:>6.2f}% | {metrics.sharpe_ratio:>7.3f} | "
        f"${metrics.net_profit_usd:>8.2f} | {metrics.avg_trades_per_day:>5.1f}"
    )


def print_table_header() -> None:
    """Print the results table header."""
    header = (
        f"{'#':>3} | {'Spread':>7} | "
        f"{'Size':>7} | {'Fill%':>5} | "
        f"{'Gas':>6} | {'VMul':>5} | "
        f"{'Trades':>5} | {'Return':>9} | "
        f"{'MaxDD':>7} | {'Sharpe':>7} | "
        f"{'NetProfit':>9} | {'T/Day':>5}"
    )
    print("\n" + "=" * len(header))
    print(header)
    print("-" * len(header))


def print_detailed_metrics(config: ArbConfig, metrics: ArbMetrics) -> None:
    """Print detailed metrics for a single configuration."""
    print("\n" + "=" * 65)
    print("  BEST CONFIGURATION — Detailed Metrics")
    print("=" * 65)
    print(f"\n  ── Strategy Parameters ──────────────────────────────────")
    print(f"  Min Spread Threshold:    {config.min_spread_pct:.2f}%")
    print(f"  Trade Size:              ${config.trade_size_usd:,.0f}")
    print(f"  Max Trades/Hour:         {config.max_trades_per_hour}")
    print(f"  Opportunity Fill Rate:   {config.opportunity_fill_rate:.0%}")
    print(f"\n  ── Cost Model (Base L2) ─────────────────────────────────")
    print(f"  Gas Cost per Swap:       ${config.gas_cost_usd:.3f}")
    print(f"  Pool Fee (per swap):     {config.pool_fee_pct:.3f}%")
    print(f"  Slippage (per swap):     {config.slippage_pct:.3f}%")
    gas_pct = config.gas_cost_usd / config.trade_size_usd * 100
    total_cost = 2 * config.pool_fee_pct + 2 * config.slippage_pct + gas_pct
    print(f"  Total Round-Trip Cost:   {total_cost:.4f}%")
    print(f"\n  ── Spread Simulation ────────────────────────────────────")
    print(f"  Base Spread Mean:        {config.base_spread_mean:.3f}%")
    print(f"  Base Spread Std:         {config.base_spread_std:.3f}%")
    print(f"  Volatility Multiplier:   {config.volatility_spread_mult:.1f}x")
    print(f"  Volatility Threshold:    {config.volatility_threshold_pct:.1f}% candle range")
    print(f"\n  ── Capital ──────────────────────────────────────────────")
    print(f"  Initial Capital:         ${config.initial_usdc:,.0f}")
    print(f"\n  ── Performance ──────────────────────────────────────────")
    print(f"  Net Profit:              ${metrics.net_profit_usd:,.2f}")
    print(f"  Total Return:            {metrics.total_return_pct:+.2f}%")
    print(f"  Annualized ROI:          {metrics.roi_annualized_pct:+.1f}%")
    print(f"  Max Drawdown:            {metrics.max_drawdown_pct:.2f}%")
    print(f"  Sharpe Ratio:            {metrics.sharpe_ratio:.3f}")
    print(f"  Win Rate:                {metrics.win_rate_pct:.1f}%")
    print(f"\n  ── Trade Statistics ─────────────────────────────────────")
    print(f"  Total Opportunities:     {metrics.total_opportunities}")
    print(f"    ├─ High-Vol Opps:      {metrics.high_vol_opportunities}")
    print(f"    └─ Low-Vol Opps:       {metrics.low_vol_opportunities}")
    print(f"  Executed Trades:         {metrics.executed_trades}")
    print(f"  Missed Trades:           {metrics.missed_trades}")
    print(f"  Avg Trades/Day:          {metrics.avg_trades_per_day:.1f}")
    print(f"  Avg Profit/Trade:        ${metrics.avg_profit_per_trade_usd:.3f}")
    print(f"\n  ── Cost Breakdown ───────────────────────────────────────")
    print(f"  Total Gas Paid:          ${metrics.total_gas_cost_usd:.2f}")
    print(f"  Total Pool Fees:         ${metrics.total_fees_usd:.2f}")
    total_costs = metrics.total_gas_cost_usd + metrics.total_fees_usd
    print(f"  Total Costs:             ${total_costs:.2f}")
    gross = metrics.net_profit_usd + total_costs
    cost_ratio = (total_costs / gross * 100) if gross > 0 else 0
    print(f"  Cost/Gross Ratio:        {cost_ratio:.1f}%")
    print("=" * 65)

    # Key insights
    print("\n  ── Key Insights ─────────────────────────────────────────")
    print(f"  • Base L2 gas advantage: ${config.gas_cost_usd:.2f}/swap vs ~$5-50 on L1")
    print(f"  • Competition filter: {(1-config.opportunity_fill_rate)*100:.0f}% of opps taken by other bots")
    if metrics.high_vol_opportunities > 0:
        hv_pct = metrics.high_vol_opportunities / metrics.total_opportunities * 100
        print(f"  • {hv_pct:.0f}% of opportunities occur during high-volatility periods")
    print(f"  • Avg profit ${metrics.avg_profit_per_trade_usd:.3f} per trade on ${config.trade_size_usd:,.0f} size")
    if metrics.avg_profit_per_trade_usd > 0:
        trades_to_double = config.initial_usdc / metrics.avg_profit_per_trade_usd
        days_to_double = trades_to_double / metrics.avg_trades_per_day if metrics.avg_trades_per_day > 0 else float('inf')
        print(f"  • At current rate: ~{days_to_double:.0f} days to double capital")
    print()


# ── Main ──────────────────────────────────────────────────────────────────


def main() -> None:
    print("=" * 65)
    print("  CROSS-DEX ARBITRAGE SIMULATION — ETH/USDC on Base L2")
    print("=" * 65)
    print()
    print("  Pools simulated: Uniswap V3, Aerodrome, BaseSwap")
    print("  Strategy: Buy cheap pool → Sell expensive pool (atomic)")
    print()
    print("  ⚠  SIMULATION ONLY — See disclaimer above for limitations")
    print()

    print(f"Loading data from: {DATA_PATH}")
    candles = load_candles_from_csv(str(DATA_PATH))
    print(f"Loaded {len(candles)} candles ({len(candles)/288:.1f} days)")
    print(f"Price range: ${min(c.close for c in candles):,.2f} - "
          f"${max(c.close for c in candles):,.2f}")

    # Pre-compute some stats about the data
    ranges = [(c.high - c.low) / c.close * 100 for c in candles]
    high_vol_candles = sum(1 for r in ranges if r > 1.0)
    print(f"High-volatility candles (>1% range): {high_vol_candles} "
          f"({high_vol_candles/len(candles)*100:.1f}%)")

    # ── Parameter Sweep ───────────────────────────────────────────────
    print("\n\n── Parameter Sweep ─────────────────────────────────────────")

    combos = list(itertools.product(
        MIN_SPREAD_VALUES,
        TRADE_SIZE_VALUES,
        FILL_RATE_VALUES,
        GAS_COST_VALUES,
        VOL_MULT_VALUES,
    ))
    total_combos = len(combos)
    print(f"Testing {total_combos} parameter combinations...")
    print(f"  min_spread:  {MIN_SPREAD_VALUES}")
    print(f"  trade_size:  {TRADE_SIZE_VALUES}")
    print(f"  fill_rate:   {FILL_RATE_VALUES}")
    print(f"  gas_cost:    {GAS_COST_VALUES}")
    print(f"  vol_mult:    {VOL_MULT_VALUES}")

    results: list[tuple[ArbConfig, ArbMetrics]] = []
    start_time = time.time()

    for idx, (min_spread, trade_size, fill_rate, gas_cost, vol_mult) in enumerate(combos, 1):
        if idx % 100 == 0 or idx == 1:
            elapsed = time.time() - start_time
            rate = idx / elapsed if elapsed > 0 else 0
            eta = (total_combos - idx) / rate if rate > 0 else 0
            print(f"  [{idx}/{total_combos}] elapsed={elapsed:.1f}s, "
                  f"rate={rate:.0f}/s, ETA={eta:.0f}s")

        config = ArbConfig(
            min_spread_pct=min_spread,
            trade_size_usd=trade_size,
            opportunity_fill_rate=fill_rate,
            gas_cost_usd=gas_cost,
            volatility_spread_mult=vol_mult,
        )

        try:
            metrics = run_arb_backtest(candles, config)
            results.append((config, metrics))
        except (ValueError, ZeroDivisionError):
            continue

    total_elapsed = time.time() - start_time
    print(f"\nCompleted {len(results)} runs in {total_elapsed:.1f}s "
          f"({len(results)/total_elapsed:.0f} runs/s)")

    # ── Sort and display top 10 by return ─────────────────────────────
    results.sort(key=lambda x: x[1].total_return_pct, reverse=True)

    print("\n\n── TOP 10 RESULTS (by Total Return) ────────────────────────")
    print_table_header()
    for i, (cfg, met) in enumerate(results[:10], 1):
        print(format_metrics_row(i, cfg, met))

    # ── Top 5 by Sharpe ───────────────────────────────────────────────
    results_by_sharpe = sorted(results, key=lambda x: x[1].sharpe_ratio, reverse=True)
    print("\n\n── TOP 5 BY SHARPE RATIO ────────────────────────────────────")
    print_table_header()
    for i, (cfg, met) in enumerate(results_by_sharpe[:5], 1):
        print(format_metrics_row(i, cfg, met))

    # ── Top 5 by profit per trade (efficiency) ────────────────────────
    results_by_efficiency = sorted(
        results, key=lambda x: x[1].avg_profit_per_trade_usd, reverse=True
    )
    print("\n\n── TOP 5 BY PROFIT/TRADE (Efficiency) ──────────────────────")
    print_table_header()
    for i, (cfg, met) in enumerate(results_by_efficiency[:5], 1):
        print(format_metrics_row(i, cfg, met))

    # ── Detailed metrics for best config ──────────────────────────────
    if results:
        best_config, best_metrics = results[0]
        print_detailed_metrics(best_config, best_metrics)

    # ── Sensitivity Analysis ──────────────────────────────────────────
    print("\n── SENSITIVITY ANALYSIS ─────────────────────────────────────")
    print("\n  Impact of Competition (opportunity_fill_rate):")
    print(f"  {'Fill Rate':<12} {'Avg Return':<12} {'Avg Trades/Day':<15}")
    print(f"  {'-'*40}")
    for fr in FILL_RATE_VALUES:
        subset = [(c, m) for c, m in results if c.opportunity_fill_rate == fr]
        if subset:
            avg_ret = sum(m.total_return_pct for _, m in subset) / len(subset)
            avg_tpd = sum(m.avg_trades_per_day for _, m in subset) / len(subset)
            print(f"  {fr:<12.0%} {avg_ret:<12.2f}% {avg_tpd:<15.1f}")

    print("\n  Impact of Gas Cost:")
    print(f"  {'Gas Cost':<12} {'Avg Return':<12} {'Avg Profit/Trade':<15}")
    print(f"  {'-'*40}")
    for gc in GAS_COST_VALUES:
        subset = [(c, m) for c, m in results if c.gas_cost_usd == gc]
        if subset:
            avg_ret = sum(m.total_return_pct for _, m in subset) / len(subset)
            avg_ppt = sum(m.avg_profit_per_trade_usd for _, m in subset) / len(subset)
            print(f"  ${gc:<11.2f} {avg_ret:<12.2f}% ${avg_ppt:<14.3f}")

    print("\n  Impact of Volatility Multiplier:")
    print(f"  {'Vol Mult':<12} {'Avg Return':<12} {'Avg Opps':<15}")
    print(f"  {'-'*40}")
    for vm in VOL_MULT_VALUES:
        subset = [(c, m) for c, m in results if c.volatility_spread_mult == vm]
        if subset:
            avg_ret = sum(m.total_return_pct for _, m in subset) / len(subset)
            avg_opps = sum(m.total_opportunities for _, m in subset) / len(subset)
            print(f"  {vm:<12.1f}x {avg_ret:<12.2f}% {avg_opps:<15.0f}")

    # ── Save all results to CSV ───────────────────────────────────────
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = [
        "min_spread_pct", "trade_size_usd", "opportunity_fill_rate",
        "gas_cost_usd", "volatility_spread_mult",
        "total_opportunities", "executed_trades", "missed_trades",
        "total_return_pct", "max_drawdown_pct", "sharpe_ratio",
        "avg_profit_per_trade_usd", "total_gas_cost_usd", "total_fees_usd",
        "net_profit_usd", "avg_trades_per_day", "roi_annualized_pct",
        "win_rate_pct", "high_vol_opportunities", "low_vol_opportunities",
    ]

    with open(OUTPUT_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()

        for cfg, met in results:
            row = {
                "min_spread_pct": cfg.min_spread_pct,
                "trade_size_usd": cfg.trade_size_usd,
                "opportunity_fill_rate": cfg.opportunity_fill_rate,
                "gas_cost_usd": cfg.gas_cost_usd,
                "volatility_spread_mult": cfg.volatility_spread_mult,
                "total_opportunities": met.total_opportunities,
                "executed_trades": met.executed_trades,
                "missed_trades": met.missed_trades,
                "total_return_pct": round(met.total_return_pct, 4),
                "max_drawdown_pct": round(met.max_drawdown_pct, 4),
                "sharpe_ratio": round(met.sharpe_ratio, 4),
                "avg_profit_per_trade_usd": round(met.avg_profit_per_trade_usd, 6),
                "total_gas_cost_usd": round(met.total_gas_cost_usd, 2),
                "total_fees_usd": round(met.total_fees_usd, 2),
                "net_profit_usd": round(met.net_profit_usd, 2),
                "avg_trades_per_day": round(met.avg_trades_per_day, 2),
                "roi_annualized_pct": round(met.roi_annualized_pct, 2),
                "win_rate_pct": round(met.win_rate_pct, 2),
                "high_vol_opportunities": met.high_vol_opportunities,
                "low_vol_opportunities": met.low_vol_opportunities,
            }
            writer.writerow(row)

    print(f"\n\nResults saved to: {OUTPUT_PATH}")
    print(f"Total configurations tested: {len(results)}")
    print()
    print("━" * 65)
    print("  REMINDER: This is a simulation. Real-world results depend on")
    print("  execution infrastructure, competition, and market conditions.")
    print("━" * 65)


if __name__ == "__main__":
    main()
