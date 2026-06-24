"""CLI untuk scalp-accumulator paper bot.

Usage:
    python -m src.accumulator_scalp_cli paper run --eth 0.5 --usdc 2000
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from src.accumulator_scalp.policy import ScalpPolicyConfig
from src.accumulator_scalp.runner import ScalpRunnerOptions, run_loop
from src.config import load_settings


DEFAULT_STATE = Path("./logs/scalp_state.json")
DEFAULT_LOG = Path("./logs/scalp_paper.csv")


def main() -> int:
    parser = argparse.ArgumentParser(prog="scalp_cli", description="Scalp accumulator CLI")
    parser.add_argument("--debug", action="store_true")
    sub = parser.add_subparsers(dest="cmd")

    # paper run
    p_paper = sub.add_parser("paper")
    p_paper_sub = p_paper.add_subparsers(dest="paper_cmd")

    p_run = p_paper_sub.add_parser("run")
    p_run.add_argument("--eth", type=float, default=0.5)
    p_run.add_argument("--usdc", type=float, default=2000.0)
    p_run.add_argument("--poll-seconds", type=float, default=300.0)  # 5 menit
    p_run.add_argument("--state", default=str(DEFAULT_STATE))
    p_run.add_argument("--log", default=str(DEFAULT_LOG))
    p_run.add_argument("--candle-limit", type=int, default=500)

    args = parser.parse_args()

    level = logging.DEBUG if args.debug else logging.INFO
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.cmd == "paper" and getattr(args, "paper_cmd", None) == "run":
        settings = load_settings()
        cfg = ScalpPolicyConfig.from_settings(settings)
        opts = ScalpRunnerOptions(
            state_path=Path(args.state),
            log_path=Path(args.log),
            poll_seconds=args.poll_seconds,
            candle_limit=args.candle_limit,
            mode="paper",
            start_eth=args.eth,
            start_usdc=args.usdc,
        )
        print(f"[scalp] State: {opts.state_path}")
        print(f"[scalp] Log  : {opts.log_path}")
        print(f"[scalp] Modal: {opts.start_eth:.4f} ETH + ${opts.start_usdc:,.0f}")
        print(f"[scalp] TF   : {settings.scalp_timeframe} | Poll: {opts.poll_seconds}s")
        print(f"[scalp] Ctrl+C untuk berhenti.")
        asyncio.run(run_loop(settings, cfg, opts))
    else:
        parser.print_help()
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
