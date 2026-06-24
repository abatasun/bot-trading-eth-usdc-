"""CLI entry point for Breakout Hunter.

Usage:
    python -m src.breakout_hunter run
    python -m src.breakout_hunter tick
    python -m src.breakout_hunter status
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from src.breakout_hunter.config import BreakoutHunterConfig
from src.breakout_hunter.runner import BreakoutHunterRunner
from src.breakout_hunter.state_store import load_state

logger = logging.getLogger("breakout_hunter")


def _setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


async def _fetch_binance(days: int = 30, interval: str = "1h"):
    """Reuse the existing fetch_binance helper from ml_scalper_cli."""
    from src.ml_scalper_cli import fetch_binance
    return await fetch_binance(days=days, interval=interval)


def cmd_run(args: argparse.Namespace) -> int:
    _setup_logging(args.log_level)
    kwargs: dict = {}
    if args.state_file:
        kwargs["state_file"] = Path(args.state_file)
    config = BreakoutHunterConfig(
        sleep_interval=args.interval,
        **kwargs,
    )
    runner = BreakoutHunterRunner(config)
    asyncio.run(runner.run_loop(_fetch_binance))
    return 0


def cmd_tick(args: argparse.Namespace) -> int:
    _setup_logging(args.log_level)
    kwargs: dict = {}
    if args.state_file:
        kwargs["state_file"] = Path(args.state_file)
    config = BreakoutHunterConfig(**kwargs)
    runner = BreakoutHunterRunner(config)

    async def do_tick():
        async with aiohttp.ClientSession() as session:
            await runner.tick(_fetch_binance, session)

    import aiohttp
    asyncio.run(do_tick())
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    state_file = Path(args.state_file or "logs/breakout_hunter_state.json")
    state = load_state(state_file)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    print(f"\n=== Breakout Hunter Status ===  ({now})")
    print(f"State file : {state_file}")

    if state is None:
        print("No state file found — never run or corrupt.")
        return 0

    equity = state.paper_usdc + state.paper_eth * 3500.0  # rough mark
    print(f"Paper ETH  : {state.paper_eth:.4f}")
    print(f"Paper USDC : ${state.paper_usdc:.2f}")
    print(f"Est. Equity: ${equity:.2f}  (peak: ${state.equity_peak_usd:.2f})")
    print(f"Total buys : {state.total_buys}")
    print(f"Total sells: {state.total_sells}")

    if state.has_position():
        print("\n--- Open Position ---")
        print(f"  Entry   : {state.position_entry_price:.4f}")
        print(f"  Size    : {state.position_size_eth:.4f} ETH")
        print(f"  SL      : {state.position_stop_loss:.4f}")
        print(f"  TP1     : {state.position_tp1_price:.4f}")
        print(f"  HW      : {state.position_high_water:.4f}")
        print(f"  Trail   : {state.position_trailing_stop:.4f}")
        print(f"  TP1 done: {state.position_tp1_done}")
        opened = datetime.fromtimestamp(state.position_opened_at, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
        print(f"  Opened  : {opened}")
    else:
        print("\nNo open position.")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m src.breakout_hunter")
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING"])
    parser.add_argument("--state-file", default=None)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="continuous evaluation loop")
    p_run.add_argument("--interval", type=int, default=300)

    p_tick = sub.add_parser("tick", help="single evaluation tick then exit")

    p_status = sub.add_parser("status", help="print current state and exit")

    args = parser.parse_args()

    if args.cmd == "run":
        return cmd_run(args)
    if args.cmd == "tick":
        return cmd_tick(args)
    if args.cmd == "status":
        return cmd_status(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())