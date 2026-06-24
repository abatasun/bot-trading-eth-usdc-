"""CLI for RSI Divergence Trading Bot.

Subcommands
-----------

- ``paper run``     : continuous paper-trading loop (5-min aligned).
- ``paper tick``    : single evaluation cycle (paper mode), exit 0/1.
- ``live run``      : continuous live-trading loop (requires --yes or confirmation).
- ``live tick``     : single evaluation cycle (live mode), exit 0/1.
- ``status``        : display current state file summary.
- ``backtest``      : run divergence strategy on historical data.

Examples
--------

    # Paper trading continuous loop
    python -m src.rsi_divergence_cli paper run

    # Single paper tick (cron-friendly)
    python -m src.rsi_divergence_cli paper tick

    # Live trading (requires confirmation)
    python -m src.rsi_divergence_cli live run --yes

    # Show current bot state
    python -m src.rsi_divergence_cli status

    # Backtest from CSV
    python -m src.rsi_divergence_cli backtest --data-file data.csv
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from src.config import TradingMode
from src.rsi_divergence.config import RsiDivSettings
from src.rsi_divergence.runner import RunnerOptions, run_loop, tick
from src.rsi_divergence.state_store import load_state, save_state

logger = logging.getLogger("rsi_div.cli")

# ── Defaults ──────────────────────────────────────────────────────────────

DEFAULT_STATE_FILE = Path("logs/rsi_divergence_state.json")
DEFAULT_TRADE_CSV = Path("logs/rsi_divergence_trades.csv")
DEFAULT_PAPER_CSV = Path("logs/rsi_divergence_paper.csv")


# ── Logging Setup ─────────────────────────────────────────────────────────


def _setup_logging(debug: bool = False) -> None:
    level = logging.DEBUG if debug else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


# ── Runner Options Builder ────────────────────────────────────────────────


def _build_runner_opts(settings: RsiDivSettings, mode: TradingMode) -> RunnerOptions:
    """Build RunnerOptions from settings and mode."""
    return RunnerOptions(
        mode=mode,
        settings=settings,
        state_file=settings.state_file,
        trade_csv=DEFAULT_TRADE_CSV,
        paper_csv=DEFAULT_PAPER_CSV,
    )


# ── Subcommand: paper run ─────────────────────────────────────────────────


async def _cmd_paper_run(args: argparse.Namespace) -> int:
    settings = RsiDivSettings(trading_mode=TradingMode.PAPER)
    opts = _build_runner_opts(settings, TradingMode.PAPER)

    print(f"[paper] RSI Divergence Bot starting...")
    print(f"[paper] State file : {opts.state_file}")
    print(f"[paper] Trade CSV  : {opts.trade_csv}")
    print(f"[paper] Paper CSV  : {opts.paper_csv}")
    print(f"[paper] RSI period : {settings.rsi_period}")
    print(f"[paper] Lookback   : {settings.lookback_days}d ({settings.lookback_candles} candles)")
    print(f"[paper] Cooldown   : {settings.cooldown_minutes}m")
    print(f"[paper] Ctrl+C to stop gracefully.")

    await run_loop(opts)
    return 0


# ── Subcommand: live run ──────────────────────────────────────────────────


async def _cmd_live_run(args: argparse.Namespace) -> int:
    settings = RsiDivSettings(trading_mode=TradingMode.LIVE)
    opts = _build_runner_opts(settings, TradingMode.LIVE)

    print(f"[LIVE] RSI Divergence Bot starting...")
    print(f"[LIVE] State file : {opts.state_file}")
    print(f"[LIVE] Trade CSV  : {opts.trade_csv}")
    print(f"[LIVE] RSI period : {settings.rsi_period}")
    print(f"[LIVE] Lookback   : {settings.lookback_days}d ({settings.lookback_candles} candles)")
    print(f"[LIVE] Cooldown   : {settings.cooldown_minutes}m")
    print(f"[LIVE] WARNING: This will send real transactions to Base mainnet.")

    if not args.yes:
        ans = input("[LIVE] Are you sure? (y/N): ").strip().lower()
        if ans not in ("y", "yes"):
            print("Cancelled.")
            return 0

    await run_loop(opts)
    return 0


# ── Subcommand: paper tick ────────────────────────────────────────────────


async def _cmd_paper_tick(args: argparse.Namespace) -> int:
    settings = RsiDivSettings(trading_mode=TradingMode.PAPER)
    opts = _build_runner_opts(settings, TradingMode.PAPER)

    # Handle missing state file gracefully
    state = load_state(opts.state_file)
    if state is None:
        print("[paper tick] No state file found — starting fresh.")

    import aiohttp

    timeout = aiohttp.ClientTimeout(total=60)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            result = await tick(opts, session)
        print(
            f"[paper tick] action={result.action} "
            f"signal={result.signal_type or 'none'} "
            f"rsi={result.rsi_current or 0.0:.2f}"
        )
        if result.error:
            print(f"[paper tick] error: {result.error}")
            return 1
        return 0
    except Exception as e:
        logger.exception("Paper tick failed: %s", e)
        print(f"[paper tick] FAILED: {e}")
        return 1


# ── Subcommand: live tick ─────────────────────────────────────────────────


async def _cmd_live_tick(args: argparse.Namespace) -> int:
    settings = RsiDivSettings(trading_mode=TradingMode.LIVE)
    opts = _build_runner_opts(settings, TradingMode.LIVE)

    # Handle missing state file gracefully
    state = load_state(opts.state_file)
    if state is None:
        print("[live tick] No state file found — starting fresh.")

    import aiohttp

    timeout = aiohttp.ClientTimeout(total=60)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            result = await tick(opts, session)
        print(
            f"[live tick] action={result.action} "
            f"signal={result.signal_type or 'none'} "
            f"rsi={result.rsi_current or 0.0:.2f}"
        )
        if result.error:
            print(f"[live tick] error: {result.error}")
            return 1
        return 0
    except Exception as e:
        logger.exception("Live tick failed: %s", e)
        print(f"[live tick] FAILED: {e}")
        return 1


# ── Subcommand: status ────────────────────────────────────────────────────


def _cmd_status(args: argparse.Namespace) -> int:
    state_path = Path(getattr(args, "state", DEFAULT_STATE_FILE))
    state = load_state(state_path)

    if state is None:
        print(f"No state found at '{state_path}'.")
        return 0

    bar = "=" * 64
    print(bar)
    print(f"  RSI DIVERGENCE BOT STATE   ({state_path})")
    print(bar)
    print(f"  Position         : {state.position.upper()}")
    print(f"  Updated at (UTC) : {state.updated_at or 'unknown'}")

    if state.last_trade_action:
        print(f"  Last trade       : {state.last_trade_action.upper()}")
        if state.last_trade_price:
            print(f"  Last trade price : ${state.last_trade_price:.2f}")
        if state.last_trade_amount:
            print(f"  Last trade amount: {state.last_trade_amount:.6f}")

    if state.last_signal_ts:
        from datetime import datetime, timezone

        signal_dt = datetime.fromtimestamp(state.last_signal_ts, tz=timezone.utc)
        print(f"  Last signal      : {signal_dt.isoformat(timespec='seconds')}")

    if state.last_swap_ts:
        from datetime import datetime, timezone

        swap_dt = datetime.fromtimestamp(state.last_swap_ts, tz=timezone.utc)
        print(f"  Last swap        : {swap_dt.isoformat(timespec='seconds')}")

    # Try to show balances from settings (paper mode initial values)
    try:
        settings = RsiDivSettings()
        if settings.trading_mode == TradingMode.PAPER:
            print(f"  Mode             : PAPER")
            print(f"  Initial ETH      : {settings.paper_initial_eth:.6f}")
            print(f"  Initial USDC     : ${settings.paper_initial_usdc:,.2f}")
        else:
            print(f"  Mode             : LIVE")
    except Exception:
        pass

    print(bar)
    return 0


# ── Subcommand: backtest ──────────────────────────────────────────────────


async def _cmd_backtest(args: argparse.Namespace) -> int:
    """Run backtest on historical data."""
    try:
        from src.rsi_divergence.backtest import BacktestConfig, run_backtest
    except ImportError:
        print("Backtest module not yet implemented (src.rsi_divergence.backtest).")
        return 1

    # Build config from CLI args
    config = BacktestConfig(
        lookback_candles=getattr(args, "lookback", 1440),
        rsi_period=getattr(args, "rsi_period", 14),
        pivot_bars=getattr(args, "pivot_bars", 5),
        fee_pct=getattr(args, "fee_pct", 0.003),
        slippage_pct=getattr(args, "slippage_pct", 0.005),
        initial_usdc=getattr(args, "initial_usdc", 10000.0),
        cooldown_candles=getattr(args, "cooldown_candles", 6),
    )

    # Load data
    data_file = getattr(args, "data_file", None)
    start_date = getattr(args, "start_date", None)
    end_date = getattr(args, "end_date", None)

    if data_file:
        # Load from CSV
        import csv

        candles = []
        from src.models import Candle

        p = Path(data_file)
        if not p.exists():
            print(f"Data file not found: {data_file}")
            return 1

        with p.open("r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                try:
                    candles.append(Candle(
                        ts=int(float(row["timestamp"])),
                        open=float(row["open"]),
                        high=float(row["high"]),
                        low=float(row["low"]),
                        close=float(row["close"]),
                        volume=float(row["volume"]),
                    ))
                except (KeyError, ValueError):
                    continue

        if not candles:
            print("No valid candles found in data file.")
            return 1

        print(f"Loaded {len(candles)} candles from {data_file}")
    elif start_date and end_date:
        # Fetch via OHLCV
        print(f"Fetching 5m candles from {start_date} to {end_date}...")
        import aiohttp

        settings = RsiDivSettings()
        from src.data.ohlcv import OHLCVClient

        timeout = aiohttp.ClientTimeout(total=120)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            client = OHLCVClient(
                session,
                settings.pool_address,
                "binance",
                "",
            )
            # Fetch enough candles for lookback + warmup (capped to what sources can provide)
            fetch_limit = min(config.lookback_candles + 2 * config.rsi_period + 200, 1468)
            fetch_limit = max(fetch_limit, 300)  # minimum useful amount
            candles = await client.get_5m(limit=fetch_limit)

        print(f"Fetched {len(candles)} candles.")
    else:
        print("Provide either --data-file or --start-date/--end-date.")
        return 1

    # Run backtest
    metrics = run_backtest(candles, config)

    # Print results
    bar = "=" * 64
    print()
    print(bar)
    print("  RSI DIVERGENCE BACKTEST RESULTS")
    print(bar)
    print(f"  Total trades       : {metrics.total_trades}")
    print(f"  Win rate           : {metrics.win_rate:.1f}%")
    print(f"  Total return       : {metrics.total_return_pct:+.2f}%")
    print(f"  Max drawdown       : {metrics.max_drawdown_pct:.2f}%")
    print(f"  Profit factor      : {metrics.profit_factor:.2f}")
    print(f"  Sharpe ratio       : {metrics.sharpe_ratio:.2f}")
    print(bar)
    return 0


# ── Argument Parser ───────────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser with subcommands."""
    parser = argparse.ArgumentParser(
        prog="python -m src.rsi_divergence_cli",
        description="RSI Divergence Trading Bot CLI",
    )
    parser.add_argument(
        "--debug", action="store_true", help="Enable DEBUG logging"
    )

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # ── paper ─────────────────────────────────────────────────────────
    paper_parser = subparsers.add_parser("paper", help="Paper trading mode")
    paper_sub = paper_parser.add_subparsers(dest="action", help="Paper actions")

    paper_run = paper_sub.add_parser("run", help="Continuous paper trading loop")
    paper_run.set_defaults(func=_cmd_paper_run, is_async=True)

    paper_tick = paper_sub.add_parser(
        "tick", help="Single evaluation cycle (paper)"
    )
    paper_tick.set_defaults(func=_cmd_paper_tick, is_async=True)

    # ── live ──────────────────────────────────────────────────────────
    live_parser = subparsers.add_parser("live", help="Live trading mode")
    live_sub = live_parser.add_subparsers(dest="action", help="Live actions")

    live_run = live_sub.add_parser("run", help="Continuous live trading loop")
    live_run.add_argument(
        "--yes", action="store_true",
        help="Skip interactive confirmation for live trading",
    )
    live_run.set_defaults(func=_cmd_live_run, is_async=True)

    live_tick = live_sub.add_parser(
        "tick", help="Single evaluation cycle (live)"
    )
    live_tick.set_defaults(func=_cmd_live_tick, is_async=True)

    # ── status ────────────────────────────────────────────────────────
    status_parser = subparsers.add_parser(
        "status", help="Display current bot state"
    )
    status_parser.add_argument(
        "--state", default=str(DEFAULT_STATE_FILE),
        help="Path to state file (default: %(default)s)",
    )
    status_parser.set_defaults(func=_cmd_status, is_async=False)

    # ── backtest ──────────────────────────────────────────────────────
    bt_parser = subparsers.add_parser(
        "backtest", help="Run backtest on historical data"
    )
    bt_parser.add_argument(
        "--data-file", type=str, default=None,
        help="Path to CSV file with columns: timestamp, open, high, low, close, volume",
    )
    bt_parser.add_argument(
        "--start-date", type=str, default=None,
        help="Start date (YYYY-MM-DD) for fetching data",
    )
    bt_parser.add_argument(
        "--end-date", type=str, default=None,
        help="End date (YYYY-MM-DD) for fetching data",
    )
    bt_parser.add_argument(
        "--lookback", type=int, default=1440,
        help="Lookback window in candles (default: 1440, range: 100-5000)",
    )
    bt_parser.add_argument(
        "--rsi-period", type=int, default=14,
        help="RSI period (default: 14, range: 2-50)",
    )
    bt_parser.add_argument(
        "--pivot-bars", type=int, default=5,
        help="Pivot detection bars (default: 5, range: 1-20)",
    )
    bt_parser.add_argument(
        "--initial-usdc", type=float, default=10000.0,
        help="Initial USDC balance for backtest (default: 10000)",
    )
    bt_parser.add_argument(
        "--fee-pct", type=float, default=0.003,
        help="Fee percentage per swap (default: 0.003 = 0.3%%)",
    )
    bt_parser.add_argument(
        "--slippage-pct", type=float, default=0.005,
        help="Slippage percentage per swap (default: 0.005 = 0.5%%)",
    )
    bt_parser.add_argument(
        "--cooldown-candles", type=int, default=6,
        help="Cooldown in candles between swaps (default: 6 = 30 min)",
    )
    bt_parser.set_defaults(func=_cmd_backtest, is_async=True)

    return parser


# ── Main Entry Point ──────────────────────────────────────────────────────


def main() -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args()

    if not hasattr(args, "func"):
        parser.print_help()
        return 0

    _setup_logging(debug=args.debug)

    if getattr(args, "is_async", False):
        try:
            return asyncio.run(args.func(args))
        except KeyboardInterrupt:
            print("\nInterrupted — state persisted.")
            return 0
    else:
        return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
