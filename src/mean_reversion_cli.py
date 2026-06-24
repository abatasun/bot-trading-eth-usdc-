"""CLI for Mean Reversion (Bollinger Bands) Paper Trading Bot.

Subcommands
-----------

- ``run``      : start continuous paper-trading loop (5-min aligned).
- ``status``   : display current state file summary.

Examples
--------

    # Start paper trading loop
    python -m src.mean_reversion_cli run

    # Show current bot state
    python -m src.mean_reversion_cli status
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from src.mean_reversion.runner import (
    BB_PERIOD,
    BB_STD_MULT,
    MIN_BAND_WIDTH_PCT,
    RSI_BUY_MAX,
    RSI_PERIOD,
    RSI_SELL_MIN,
    STATE_FILE,
    STOP_LOSS_PCT,
    MeanRevState,
    _load_state,
    run_loop,
    tick,
)


# ── Logging Setup ─────────────────────────────────────────────────────────


def _setup_logging(debug: bool = False) -> None:
    level = logging.DEBUG if debug else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


# ── Subcommand: run ───────────────────────────────────────────────────────


async def _cmd_run(args: argparse.Namespace) -> int:
    """Start the continuous paper trading loop."""
    print("=" * 60)
    print("  Mean Reversion (Bollinger Bands) — Paper Trading")
    print("=" * 60)
    print(f"  BB Period     : {BB_PERIOD}")
    print(f"  BB Std Mult   : {BB_STD_MULT}")
    print(f"  RSI Period    : {RSI_PERIOD}")
    print(f"  RSI Buy <=    : {RSI_BUY_MAX}")
    print(f"  RSI Sell >=   : {RSI_SELL_MIN}")
    print(f"  Stop Loss     : {STOP_LOSS_PCT}%")
    print(f"  Min BW        : {MIN_BAND_WIDTH_PCT}%")
    print(f"  Exit          : Opposite band")
    print(f"  State file    : {STATE_FILE}")
    print(f"  Ctrl+C to stop gracefully.")
    print("=" * 60)

    await run_loop()
    return 0


# ── Subcommand: status ────────────────────────────────────────────────────


def _cmd_status(args: argparse.Namespace) -> int:
    """Display current state."""
    state = _load_state()

    print("=" * 50)
    print("  Mean Reversion Bot — Status")
    print("=" * 50)
    print(f"  Position      : {state.position}")
    print(f"  Entry Price   : ${state.entry_price:.4f}" if state.entry_price > 0 else "  Entry Price   : —")
    print(f"  USDC Balance  : ${state.usdc_balance:.4f}")
    print(f"  ETH Balance   : {state.eth_balance:.8f}")
    print(f"  Total Trades  : {state.total_trades}")
    print(f"  Total PnL     : {state.total_pnl_pct:+.4f}%")
    print(f"  Last Updated  : {state.updated_at or 'never'}")
    print("=" * 50)

    return 0


# ── Main ──────────────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="mean_reversion_cli",
        description="Mean Reversion (Bollinger Bands) Paper Trading Bot",
    )
    parser.add_argument("--debug", action="store_true", help="Enable debug logging")

    subparsers = parser.add_subparsers(dest="command")

    # run
    subparsers.add_parser("run", help="Start paper trading loop")

    # status
    subparsers.add_parser("status", help="Show current state")

    args = parser.parse_args()
    _setup_logging(args.debug)

    if args.command == "run":
        return asyncio.run(_cmd_run(args))
    elif args.command == "status":
        return _cmd_status(args)
    else:
        parser.print_help()
        return 1


if __name__ == "__main__":
    sys.exit(main())
