"""CLI for regime-gated grid trading bot.

Usage:
    python -m src.grid_cli run --usdc 3000
    python -m src.grid_cli status
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path

from src.config import load_settings
from src.grid_trading.runner import GridRunnerOptions, run_loop, _load_state


def main():
    parser = argparse.ArgumentParser(description="Grid Trading Bot (regime-gated)")
    sub = parser.add_subparsers(dest="cmd")

    # Validators
    def _positive_float(val):
        v = float(val)
        if v <= 0:
            raise argparse.ArgumentTypeError(f"must be > 0, got {v}")
        return v
    def _nonneg_float(val):
        v = float(val)
        if v < 0:
            raise argparse.ArgumentTypeError(f"must be >= 0, got {v}")
        return v
    def _positive_int(val):
        v = int(val)
        if v <= 0:
            raise argparse.ArgumentTypeError(f"must be > 0, got {v}")
        return v
    def _grid_pct_type(val):
        v = float(val)
        if v <= 0 or v > 50:
            raise argparse.ArgumentTypeError(f"must be between 0 and 50, got {v}")
        return v
    def _inventory_cap_type(val):
        v = float(val)
        if v <= 0 or v >= 100:
            raise argparse.ArgumentTypeError(f"must be between 0 and 100, got {v}")
        return v
    def _emergency_stop_type(val):
        v = float(val)
        if v <= 0 or v > 100:
            raise argparse.ArgumentTypeError(f"must be between 0 and 100, got {v}")
        return v
    def _poll_type(val):
        v = float(val)
        if v < 5:
            raise argparse.ArgumentTypeError(f"must be >= 5, got {v}")
        return v

    # Run
    run_p = sub.add_parser("run", help="Start grid bot loop")
    run_p.add_argument("--usdc", type=_positive_float, default=4000.0, help="Starting USDC")
    run_p.add_argument("--eth", type=_nonneg_float, default=0.0, help="Starting ETH")
    run_p.add_argument("--grid-pct", type=_grid_pct_type, default=2.0, help="Grid size %%")
    run_p.add_argument("--grids", type=_positive_int, default=6, help="Number of grid levels")
    run_p.add_argument("--poll", type=_poll_type, default=300.0, help="Poll seconds")
    run_p.add_argument("--state", default="./logs/grid_state.json")
    run_p.add_argument("--log", default="./logs/grid_trades.csv")
    # Safety parameters
    run_p.add_argument("--inventory-cap", type=_inventory_cap_type, default=60.0,
                       help="Max ETH %% of equity (stop buying if exceeded)")
    run_p.add_argument("--emergency-stop-pct", type=_emergency_stop_type, default=15.0,
                       help="Deactivate grid if price moves >%% from center")

    # Status
    stat_p = sub.add_parser("status", help="Show grid state")
    stat_p.add_argument("--state", default="./logs/grid_state.json")

    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.cmd == "run":
        settings = load_settings()
        opts = GridRunnerOptions(
            state_path=Path(args.state),
            log_path=Path(args.log),
            poll_seconds=args.poll,
            grid_size_pct=args.grid_pct,
            num_grids=args.grids,
            start_eth=args.eth,
            start_usdc=args.usdc,
            inventory_cap_pct=args.inventory_cap,
            emergency_stop_pct=args.emergency_stop_pct,
        )
        print(f"[Grid] Starting | USDC=${args.usdc} | grid={args.grid_pct}% × {args.grids}")
        print(f"[Grid] Safety: inventory_cap={args.inventory_cap}%% | emergency_stop={args.emergency_stop_pct}%%")
        print(f"[Grid] Regime-gated: only trades when market is RANGING")
        print(f"[Grid] Ctrl+C to stop")
        asyncio.run(run_loop(settings, opts))

    elif args.cmd == "status":
        state = _load_state(Path(args.state))
        if not state:
            print("No grid state file found.")
            return
        print(f"Grid Bot Status:")
        print(f"  Active: {state.is_active}")
        print(f"  Regime: {state.last_regime}")
        print(f"  Center: ${state.center_price:.2f}")
        print(f"  ETH: {state.eth_balance:.6f}")
        print(f"  USDC: ${state.usdc_balance:.2f}")
        print(f"  Trades: {state.total_trades}")
        print(f"  Profit: ${state.total_profit_usdc:+.2f}")
        print(f"  Updated: {state.updated_at}")
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
