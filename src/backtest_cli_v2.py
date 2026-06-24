"""Backtesting Engine CLI v2 — subcommand-based interface.

Entry point for the detector backtesting engine with four subcommands:
  download  — fetch historical candle and funding rate data from Binance
  run       — execute backtest with sliding window detector
  sweep     — parameter optimization via grid search
  report    — generate summary from saved results

CLI arguments override environment variable defaults loaded via BacktestSettings.

Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 10.3
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from datetime import date, datetime

logger = logging.getLogger(__name__)

# ── Default asset list (11 altcoins) ──────────────────────────────────────────

DEFAULT_ASSETS: list[str] = [
    "ETH", "BTC", "SOL", "XRP", "DOGE",
    "XLM", "AVAX", "NEAR", "SUI", "LTC", "TRX",
]

# ── Helpers ───────────────────────────────────────────────────────────────────


def _parse_range(value: str) -> tuple[float, float, float]:
    """Parse a 'start:end:step' range string into a tuple of floats.

    Raises
    ------
    argparse.ArgumentTypeError
        If the format is invalid or values are not valid floats.
    """
    parts = value.split(":")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(
            f"Range must be in format start:end:step, got '{value}'"
        )
    try:
        start, end, step = float(parts[0]), float(parts[1]), float(parts[2])
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"Range values must be numbers, got '{value}'"
        )
    if step <= 0:
        raise argparse.ArgumentTypeError(
            f"Step must be positive, got step={step}"
        )
    if start > end:
        raise argparse.ArgumentTypeError(
            f"Start must be <= end, got start={start} > end={end}"
        )
    return (start, end, step)


def _parse_assets(value: str) -> list[str]:
    """Parse comma-separated asset list into uppercase symbols."""
    return [s.strip().upper() for s in value.split(",") if s.strip()]


def _valid_date(value: str) -> str:
    """Validate ISO 8601 date format (YYYY-MM-DD).

    Returns the validated date string.

    Raises
    ------
    argparse.ArgumentTypeError
        If the date is not valid ISO 8601.
    """
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"Invalid date format: '{value}'. Use YYYY-MM-DD."
        )
    return value


def _today_str() -> str:
    """Return today's date as YYYY-MM-DD string."""
    return date.today().isoformat()


# ── Parser construction ───────────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser with all subcommands.

    Returns
    -------
    argparse.ArgumentParser
        Configured parser with download, run, sweep, and report subcommands.
    """
    parser = argparse.ArgumentParser(
        prog="backtest_v2",
        description="Backtesting Engine for Top/Bottom Detector evaluation",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python -m src.backtest_cli_v2 download --start-date 2024-01-01\n"
            "  python -m src.backtest_cli_v2 run --detector bottom --assets ETH,BTC\n"
            "  python -m src.backtest_cli_v2 sweep --detector top --threshold-range 0.5:0.9:0.1\n"
            "  python -m src.backtest_cli_v2 report --format csv\n"
        ),
    )

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # ── download subcommand ───────────────────────────────────────────
    dl_parser = subparsers.add_parser(
        "download",
        help="Download historical candle and funding rate data from Binance",
        description="Fetch 4H OHLCV candles and funding rates for backtesting.",
        epilog=(
            "Examples:\n"
            "  backtest_v2 download --start-date 2024-01-01\n"
            "  backtest_v2 download --start-date 2024-01-01 --end-date 2024-06-01 "
            "--assets ETH,BTC --concurrency 5\n"
        ),
    )
    dl_parser.add_argument(
        "--start-date",
        type=_valid_date,
        required=True,
        help="Start date in YYYY-MM-DD format (required)",
    )
    dl_parser.add_argument(
        "--end-date",
        type=_valid_date,
        default=None,
        help="End date in YYYY-MM-DD format (default: today)",
    )
    dl_parser.add_argument(
        "--assets",
        type=_parse_assets,
        default=None,
        help="Comma-separated asset symbols (default: all 11)",
    )
    dl_parser.add_argument(
        "--concurrency",
        type=int,
        default=3,
        help="Max concurrent downloads (default: 3)",
    )

    # ── run subcommand ────────────────────────────────────────────────
    run_parser = subparsers.add_parser(
        "run",
        help="Execute backtest with sliding window detector",
        description="Run detector on historical data and compute performance metrics.",
        epilog=(
            "Examples:\n"
            "  backtest_v2 run --detector bottom\n"
            "  backtest_v2 run --detector top --assets ETH,SOL "
            "--lookforward 48 --output results.csv\n"
        ),
    )
    run_parser.add_argument(
        "--detector",
        type=str,
        required=True,
        choices=["top", "bottom"],
        help="Detector type: top or bottom (required)",
    )
    run_parser.add_argument(
        "--assets",
        type=_parse_assets,
        default=None,
        help="Comma-separated asset symbols (default: all 11)",
    )
    run_parser.add_argument(
        "--start-date",
        type=_valid_date,
        default=None,
        help="Start date filter in YYYY-MM-DD format (default: earliest available)",
    )
    run_parser.add_argument(
        "--end-date",
        type=_valid_date,
        default=None,
        help="End date filter in YYYY-MM-DD format (default: latest available)",
    )
    run_parser.add_argument(
        "--lookforward",
        type=int,
        default=24,
        help="Lookforward window in hours (default: 24)",
    )
    run_parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="Optional CSV output path for results",
    )

    # ── sweep subcommand ──────────────────────────────────────────────
    sweep_parser = subparsers.add_parser(
        "sweep",
        help="Parameter optimization via grid search",
        description="Run backtest across parameter combinations to find optimal config.",
        epilog=(
            "Examples:\n"
            "  backtest_v2 sweep --detector top --threshold-range 0.5:0.9:0.1\n"
            "  backtest_v2 sweep --detector bottom --threshold-range 0.4:0.8:0.05 "
            "--weight-range 0.0:3.0:0.5 --workers 4 --top-n 20\n"
        ),
    )
    sweep_parser.add_argument(
        "--detector",
        type=str,
        required=True,
        choices=["top", "bottom"],
        help="Detector type: top or bottom (required)",
    )
    sweep_parser.add_argument(
        "--assets",
        type=_parse_assets,
        default=None,
        help="Comma-separated asset symbols (default: all 11)",
    )
    sweep_parser.add_argument(
        "--threshold-range",
        type=_parse_range,
        default=None,
        help="Confluence threshold range as start:end:step (e.g., 0.5:0.9:0.1)",
    )
    sweep_parser.add_argument(
        "--weight-range",
        type=_parse_range,
        default=None,
        help="Signal weight range as start:end:step (e.g., 0.0:3.0:0.5)",
    )
    sweep_parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Number of parallel workers (default: CPU count - 1)",
    )
    sweep_parser.add_argument(
        "--top-n",
        type=int,
        default=10,
        help="Number of top results to display (default: 10)",
    )

    # ── report subcommand ─────────────────────────────────────────────
    report_parser = subparsers.add_parser(
        "report",
        help="Generate summary report from saved backtest results",
        description="Read results from directory and display formatted report.",
        epilog=(
            "Examples:\n"
            "  backtest_v2 report\n"
            "  backtest_v2 report --results-dir data/backtest/ --format csv\n"
        ),
    )
    report_parser.add_argument(
        "--results-dir",
        type=str,
        default="data/backtest/",
        help="Directory containing backtest results (default: data/backtest/)",
    )
    report_parser.add_argument(
        "--format",
        type=str,
        choices=["table", "csv"],
        default="table",
        help="Output format: table or csv (default: table)",
    )

    return parser


# ── Subcommand handlers ───────────────────────────────────────────────────────


def _get_settings_with_overrides(args: argparse.Namespace):
    """Load BacktestSettings with CLI argument overrides.

    CLI arguments take precedence over environment variables.
    """
    from src.backtest.backtest_config import BacktestSettings

    # Build override kwargs from CLI args
    overrides: dict = {}

    if hasattr(args, "lookforward") and args.lookforward is not None:
        overrides["lookforward_hours"] = args.lookforward

    if hasattr(args, "concurrency") and args.concurrency is not None:
        overrides["max_concurrent_downloads"] = args.concurrency

    if hasattr(args, "workers") and args.workers is not None:
        overrides["sweep_workers"] = args.workers

    # Create settings with overrides
    if overrides:
        return BacktestSettings(**overrides)
    return BacktestSettings()


def _resolve_assets(args: argparse.Namespace) -> list[str]:
    """Resolve asset list from CLI args, defaulting to all 11."""
    if hasattr(args, "assets") and args.assets is not None:
        return args.assets
    return DEFAULT_ASSETS[:]


async def cmd_download(args: argparse.Namespace) -> int:
    """Execute the download subcommand.

    Returns exit code (0 = success, 1 = error).
    """
    from src.backtest.downloader import download_candles, download_funding_rates

    settings = _get_settings_with_overrides(args)
    assets = _resolve_assets(args)
    end_date = args.end_date or _today_str()
    concurrency = settings.max_concurrent_downloads

    # Date validation: reject start_date > end_date (Requirement 1.3)
    if args.start_date > end_date:
        print(
            f"Error: start-date ({args.start_date}) is after end-date ({end_date}).",
            file=sys.stderr,
        )
        return 1

    try:
        from tqdm import tqdm
    except ImportError:
        # Fallback if tqdm not installed
        def tqdm(iterable, **kwargs):
            return iterable

    logger.info(
        f"Downloading data for {len(assets)} assets: {', '.join(assets)}"
    )
    logger.info(f"Date range: {args.start_date} to {end_date}")
    logger.debug(f"Concurrency: {concurrency}")

    print(f"Downloading data for {len(assets)} assets: {', '.join(assets)}")
    print(f"Date range: {args.start_date} to {end_date}")
    print(f"Concurrency: {concurrency}")
    print()

    # Download candles with progress
    print("Downloading 4H candles...")
    candle_results = await download_candles(
        assets=assets,
        start_date=args.start_date,
        end_date=end_date,
        concurrency=concurrency,
    )

    for r in tqdm(candle_results, desc="Candles", unit="asset"):
        if r.status == "ok":
            logger.info(f"  {r.asset}: {r.candles_downloaded} candles ({r.date_range[0]} to {r.date_range[1]})")
        elif r.status == "no_data":
            logger.warning(f"  {r.asset}: no data available")
        else:
            logger.error(f"  {r.asset}: error - {r.message}")

    # Download funding rates with progress
    print("\nDownloading funding rates...")
    funding_results = await download_funding_rates(
        assets=assets,
        start_date=args.start_date,
        end_date=end_date,
        concurrency=concurrency,
    )

    for r in tqdm(funding_results, desc="Funding", unit="asset"):
        if r.status == "ok":
            logger.info(f"  {r.asset}: {r.candles_downloaded} entries ({r.date_range[0]} to {r.date_range[1]})")
        elif r.status == "no_data":
            logger.warning(f"  {r.asset}: no funding data available")
        else:
            logger.error(f"  {r.asset}: error - {r.message}")

    # Summary
    ok_candles = sum(1 for r in candle_results if r.status == "ok")
    ok_funding = sum(1 for r in funding_results if r.status == "ok")
    failed_candles = sum(1 for r in candle_results if r.status == "error")
    failed_funding = sum(1 for r in funding_results if r.status == "error")

    if failed_candles > 0 or failed_funding > 0:
        logger.warning(
            f"Some downloads failed: {failed_candles} candle(s), {failed_funding} funding"
        )

    print(f"\nDone: {ok_candles}/{len(assets)} candle downloads, "
          f"{ok_funding}/{len(assets)} funding downloads successful.")

    return 0


async def cmd_run(args: argparse.Namespace) -> int:
    """Execute the run subcommand.

    Returns exit code (0 = success, 1 = error).
    """
    from src.backtest.backtest_config import BacktestSettings
    from src.backtest.data_loader import load_candles, load_funding_rates
    from src.backtest.detector_metrics import compute_performance_metrics
    from src.backtest.detector_runner import run_sliding_window

    try:
        from tqdm import tqdm
    except ImportError:
        def tqdm(iterable, **kwargs):
            return iterable

    settings = _get_settings_with_overrides(args)
    assets = _resolve_assets(args)
    detector_type = args.detector
    lookforward_candles = settings.lookforward_candles

    # Default warmup bars
    warmup_bars = 60 if detector_type == "top" else 100

    logger.info(f"Running {detector_type} detector backtest for {len(assets)} assets")
    logger.debug(
        f"Lookforward: {settings.lookforward_hours}h ({lookforward_candles} candles), "
        f"warmup: {warmup_bars} bars"
    )

    print(f"Running {detector_type} detector backtest")
    print(f"Assets: {', '.join(assets)}")
    print(f"Lookforward: {settings.lookforward_hours}h ({lookforward_candles} candles)")
    print()

    all_results: list[tuple[str, "PerformanceMetrics"]] = []
    failed_assets: list[str] = []

    for asset in tqdm(assets, desc="Backtesting", unit="asset"):
        try:
            # Load candle data
            candle_path = f"data/backtest/{asset.lower()}_4h.csv"
            try:
                candles = load_candles(candle_path)
            except FileNotFoundError:
                logger.error(f"{asset}: candle file not found: {candle_path}")
                failed_assets.append(asset)
                continue
            except Exception as e:
                logger.error(f"{asset}: failed to load candles: {e}")
                failed_assets.append(asset)
                continue

            # Load funding data (optional)
            funding_path = f"data/backtest/{asset.lower()}_funding.csv"
            try:
                funding_rates = load_funding_rates(funding_path)
            except FileNotFoundError:
                funding_rates = None
                logger.warning(f"{asset}: no funding data file, proceeding without")
            except Exception as e:
                funding_rates = None
                logger.warning(f"{asset}: failed to load funding data ({e}), proceeding without")

            # Run sliding window
            logger.debug(f"{asset}: running sliding window detector")
            alerts = run_sliding_window(
                candles=candles,
                funding_rates=funding_rates,
                detector_type=detector_type,
                confluence_threshold=0.65,
                exit_threshold=0.30,
                weights={},
                warmup_bars=warmup_bars,
            )

            # Compute metrics
            logger.debug(f"{asset}: computing performance metrics ({len(alerts)} alerts)")
            metrics = compute_performance_metrics(
                alerts=alerts,
                candles=candles,
                detector_type=detector_type,
                lookforward_candles=lookforward_candles,
                accuracy_threshold_pct=settings.accuracy_threshold_pct,
            )

            all_results.append((asset, metrics))
            logger.info(f"{asset}: {metrics.total_alerts} alerts, accuracy={metrics.accuracy_rate}")

        except Exception as e:
            # Per-asset error isolation: one asset failing doesn't stop others
            logger.error(f"{asset}: unexpected error during backtest: {e}")
            failed_assets.append(asset)
            continue

    # Log summary of failures
    if failed_assets:
        logger.warning(
            f"{len(failed_assets)} asset(s) failed: {', '.join(failed_assets)}"
        )

    # Display results
    if all_results:
        try:
            from src.backtest.reporter import format_summary_table
            print("\n" + format_summary_table(all_results))
        except ImportError:
            # Reporter not yet available — basic output
            print(f"\nResults for {len(all_results)} assets:")
            for asset, m in all_results:
                acc = f"{m.accuracy_rate:.2f}%" if m.accuracy_rate is not None else "N/A"
                print(f"  {asset}: {m.total_alerts} alerts, accuracy={acc}")
    else:
        print("\nNo results — all assets failed or had no data.")

    # Export CSV if requested
    if args.output and all_results:
        try:
            from src.backtest.reporter import export_results_csv
            export_results_csv(all_results, args.output)
            logger.info(f"Results exported to: {args.output}")
            print(f"\nResults exported to: {args.output}")
        except ImportError:
            logger.warning("Reporter module not available for CSV export")

    return 0


async def cmd_sweep(args: argparse.Namespace) -> int:
    """Execute the sweep subcommand.

    Returns exit code (0 = success, 1 = error).
    """
    from src.backtest.backtest_config import BacktestSettings
    from src.backtest.data_loader import load_candles, load_funding_rates
    from src.backtest.data_models import SweepConfig
    from src.backtest.sweep import run_parameter_sweep

    settings = _get_settings_with_overrides(args)
    assets = _resolve_assets(args)
    detector_type = args.detector
    lookforward_candles = settings.lookforward_candles
    workers = settings.get_effective_sweep_workers()
    top_n = args.top_n

    # Build sweep config
    threshold_range = args.threshold_range or (0.5, 0.9, 0.1)
    weight_range = args.weight_range or (0.0, 3.0, 1.0)

    sweep_config = SweepConfig(
        threshold_range=threshold_range,
        weight_range=weight_range,
        workers=workers,
        top_n=top_n,
    )

    logger.info(f"Parameter sweep: {detector_type} detector, {len(assets)} assets")
    logger.debug(
        f"Threshold range: {threshold_range}, Weight range: {weight_range}, "
        f"Workers: {workers}, Top-N: {top_n}"
    )

    print(f"Parameter sweep: {detector_type} detector")
    print(f"Assets: {', '.join(assets)}")
    print(f"Threshold range: {threshold_range[0]:.2f} to {threshold_range[1]:.2f} step {threshold_range[2]:.2f}")
    print(f"Weight range: {weight_range[0]:.2f} to {weight_range[1]:.2f} step {weight_range[2]:.2f}")
    print(f"Workers: {workers}, Top-N: {top_n}")
    print()

    all_sweep_results = []
    failed_assets: list[str] = []

    for asset in assets:
        try:
            # Load data
            candle_path = f"data/backtest/{asset.lower()}_4h.csv"
            try:
                candles = load_candles(candle_path)
            except FileNotFoundError:
                logger.error(f"{asset}: candle file not found: {candle_path}")
                failed_assets.append(asset)
                continue
            except Exception as e:
                logger.error(f"{asset}: failed to load candles: {e}")
                failed_assets.append(asset)
                continue

            funding_path = f"data/backtest/{asset.lower()}_funding.csv"
            try:
                funding_rates = load_funding_rates(funding_path)
            except FileNotFoundError:
                funding_rates = None
                logger.warning(f"{asset}: no funding data file, proceeding without")
            except Exception as e:
                funding_rates = None
                logger.warning(f"{asset}: failed to load funding data ({e}), proceeding without")

            # Run sweep
            logger.info(f"{asset}: starting parameter sweep")
            results = run_parameter_sweep(
                candles=candles,
                funding_rates=funding_rates,
                detector_type=detector_type,
                sweep_config=sweep_config,
                lookforward_candles=lookforward_candles,
                accuracy_threshold_pct=settings.accuracy_threshold_pct,
            )
            all_sweep_results.extend(results)
            logger.info(f"{asset}: sweep complete, {len(results)} results")

        except Exception as e:
            # Per-asset error isolation: one asset failing doesn't stop others
            logger.error(f"{asset}: unexpected error during sweep: {e}")
            failed_assets.append(asset)
            continue

    # Log summary of failures
    if failed_assets:
        logger.warning(
            f"{len(failed_assets)} asset(s) failed: {', '.join(failed_assets)}"
        )

    if all_sweep_results:
        print(f"\nTop {top_n} configurations:")
        for r in all_sweep_results[:top_n]:
            acc = f"{r.metrics.accuracy_rate:.2f}%" if r.metrics.accuracy_rate is not None else "N/A"
            print(f"  #{r.rank} [{r.asset}] accuracy={acc} params={r.params}")
    else:
        print("\nNo valid sweep results found.")

    return 0


async def cmd_report(args: argparse.Namespace) -> int:
    """Execute the report subcommand.

    Returns exit code (0 = success, 1 = error).
    """
    results_dir = args.results_dir
    output_format = args.format

    if not os.path.isdir(results_dir):
        logger.error(f"Results directory not found: {results_dir}")
        print(f"Error: Results directory not found: {results_dir}", file=sys.stderr)
        print(f"  Run 'backtest_v2 run' first to generate results.", file=sys.stderr)
        return 1

    try:
        from src.backtest.reporter import format_summary_table
    except ImportError:
        logger.error("Reporter module not available")
        print("Error: Reporter module not available.", file=sys.stderr)
        return 1

    # Scan for result CSV files
    import glob
    result_files = sorted(glob.glob(os.path.join(results_dir, "results_*.csv")))

    if not result_files:
        logger.info(f"No result files found in {results_dir}")
        print(f"No result files found in {results_dir}")
        print("  Run 'backtest_v2 run --output <path>' first to generate results.")
        return 0

    logger.info(f"Found {len(result_files)} result file(s) in {results_dir}")
    print(f"Found {len(result_files)} result file(s) in {results_dir}")

    if output_format == "table":
        # Display latest results as table
        latest = result_files[-1]
        logger.debug(f"Reading latest results: {latest}")
        print(f"\nLatest results: {latest}")
        try:
            import csv as csv_mod
            with open(latest, "r") as f:
                reader = csv_mod.DictReader(f)
                rows = list(reader)
            if rows:
                from src.backtest.data_models import PerformanceMetrics
                results = []
                for row in rows:
                    m = PerformanceMetrics(
                        total_alerts=int(row.get("total_alerts", 0)),
                        accuracy_rate=float(row["accuracy_rate"]) if row.get("accuracy_rate") and row["accuracy_rate"] != "N/A" else None,
                        false_positive_rate=float(row["false_positive_rate"]) if row.get("false_positive_rate") and row["false_positive_rate"] != "N/A" else None,
                        average_return=float(row["average_return"]) if row.get("average_return") and row["average_return"] != "N/A" else None,
                        median_return=float(row["median_return"]) if row.get("median_return") and row["median_return"] != "N/A" else None,
                        max_drawdown=float(row["max_drawdown"]) if row.get("max_drawdown") and row["max_drawdown"] != "N/A" else None,
                        average_duration_candles=float(row["avg_duration"]) if row.get("avg_duration") and row["avg_duration"] != "N/A" else None,
                    )
                    results.append((row.get("asset", "?"), m))
                print(format_summary_table(results))
            else:
                print("  (empty results file)")
        except Exception as e:
            logger.error(f"Error reading results: {e}")
            return 1
    else:
        # CSV format — just print the latest file path
        latest = result_files[-1]
        print(f"\nLatest CSV: {latest}")

    return 0


# ── Main entry point ──────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    """Main CLI entry point.

    Parameters
    ----------
    argv : list[str] | None
        Command-line arguments. If None, uses sys.argv[1:].

    Returns
    -------
    int
        Exit code (0 = success, non-zero = error).
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        print("\nError: Please specify a subcommand.", file=sys.stderr)
        return 1

    # Set up logging
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )

    # Dispatch to subcommand handler
    handlers = {
        "download": cmd_download,
        "run": cmd_run,
        "sweep": cmd_sweep,
        "report": cmd_report,
    }

    handler = handlers[args.command]
    return asyncio.run(handler(args))


if __name__ == "__main__":
    sys.exit(main())
