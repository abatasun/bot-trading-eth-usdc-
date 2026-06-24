"""CLI entry point for the asset rotation bot."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

# Allow direct invocation via `python -m src.asset_rotation`
_REPO_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from dotenv import load_dotenv
load_dotenv()

import aiohttp

from .config import ARConfig
from .runner import AssetRotationRunner
from .state_store import load_state

logger = logging.getLogger(__name__)


def _setup_logging(debug: bool = False) -> None:
    level = logging.DEBUG if debug else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


async def _cmd_tick(args: argparse.Namespace) -> int:
    """Single evaluation cycle."""
    try:
        config = ARConfig()
    except Exception as e:
        logger.error("Configuration error: %s", e)
        return 1

    runner = AssetRotationRunner(config)
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        await runner.tick(session)
    return 0


async def _cmd_run(args: argparse.Namespace) -> int:
    """Continuous loop mode."""
    try:
        config = ARConfig()
    except Exception as e:
        logger.error("Configuration error: %s", e)
        return 1

    runner = AssetRotationRunner(config)
    await runner.run()
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    """Print current portfolio state."""
    state = load_state()

    bar = "=" * 60
    print(bar)
    print("  ASSET ROTATION BOT — STATUS")
    print(bar)
    print(f"  Cash:        ${state.cash_usd:,.2f}")
    print(f"  Equity Peak: ${state.equity_peak_usd:,.2f}")

    if state.holdings:
        print(f"  {'Symbol':<8} {'Amount':<18} {'Est. Value':<12}")
        print(f"  {'-'*6:<8} {'-'*15:<18} {'-'*10:<12}")
        for sym, amount in sorted(state.holdings.items()):
            print(f"  {sym:<8} {amount:<18.6f}")
    else:
        print("  Holdings: none")

    print(bar)
    return 0


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    p = argparse.ArgumentParser(
        prog="asset_rotation",
        description="Asset Rotation Bot CLI",
    )
    p.add_argument("--debug", action="store_true", help="Enable debug logging")

    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("tick", help="Single evaluation cycle and exit")
    sub.add_parser("run", help="Continuous loop (4H UTC boundaries)")
    sub.add_parser("status", help="Print current portfolio state")

    return p.parse_args()


def main() -> None:
    """CLI entry point."""
    args = parse_args()

    if args.cmd == "status":
        logging.basicConfig(level=logging.WARNING)
        exit_code = _cmd_status(args)
    elif args.cmd == "tick":
        _setup_logging(debug=args.debug)
        exit_code = asyncio.run(_cmd_tick(args))
    elif args.cmd == "run":
        _setup_logging(debug=args.debug)
        exit_code = asyncio.run(_cmd_run(args))
    else:
        print(f"Unknown command: {args.cmd}")
        exit_code = 1

    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()