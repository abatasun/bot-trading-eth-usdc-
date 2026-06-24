"""CLI entry point for the Multi-Signal Bottom Detector.

Subcommands:

- ``run``      : continuous evaluation loop aligned to 4H UTC boundaries
                 (00:00, 04:00, 08:00, 12:00, 16:00, 20:00).
                 State persistent di ``logs/bottom_detector_state.json``.

- ``tick``     : single evaluation cycle, persist state, exit 0 on success /
                 non-zero on failure.

- ``status``   : print last eval timestamp, confluence score, signal strengths,
                 buy active status, thresholds.

- ``backtest`` : accept --start-date/--end-date or --data-file, run historical
                 scoring, report buy signal count, avg score, bottom overlap %.

Run continuous mode:

    python -m src.bottom_detector_cli run

Single tick (for Task Scheduler):

    python -m src.bottom_detector_cli tick

Check status:

    python -m src.bottom_detector_cli status

Backtest:

    python -m src.bottom_detector_cli backtest --data-file candles.csv
    python -m src.bottom_detector_cli backtest --start-date 2024-01-01 --end-date 2024-03-01
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import logging
import os
import signal
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp

from dotenv import load_dotenv
load_dotenv()  # Load .env into os.environ (for Telegram credentials etc.)

from src.bottom_detector.config import BottomDetectorSettings
from src.bottom_detector.detector import BottomDetector
from src.bottom_detector.fetchers.exchange_flow import ExchangeFlowFetcher
from src.bottom_detector.fetchers.funding_rate import FundingRateFetcher
from src.bottom_detector.models import DetectorState
from src.bottom_detector.multi import (
    MultiAssetDetector,
    MultiAssetNotifier,
    parse_asset_list,
    state_path_for_symbol,
)
from src.bottom_detector.notifier import BottomDetectorNotifier
from src.bottom_detector.scheduler import (
    next_4h_boundary,
    seconds_until_next_boundary,
    should_evaluate,
)
from src.bottom_detector.state_store import load_state, save_state, STATE_FILE_PATH
from src.macro_bottom_detector.config import MacroConfig
from src.macro_bottom_detector.detector import MacroDetector
from src.macro_bottom_detector.notifier import MacroNotifier
from src.macro_bottom_detector.state_store import load_macro_state, state_path_for_symbol as macro_state_path_for_symbol

logger = logging.getLogger(__name__)


# ── Helpers ───────────────────────────────────────────────────────────────


def _setup_logging(debug: bool = False) -> None:
    """Configure logging for the CLI."""
    level = logging.DEBUG if debug else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _log_evaluation_result(result, detector: BottomDetector) -> None:
    """Log evaluation result at INFO level per requirement 11.1."""
    available_count = sum(1 for v in result.signal_available.values() if v)
    total_count = len(result.signal_available)
    buy_active = detector.state.is_buy_active

    strengths_str = ", ".join(
        f"{name}={strength:.3f}"
        for name, strength in sorted(result.signal_strengths.items())
    )

    logger.info(
        "Evaluation complete: score=%.3f, signals=[%s], "
        "available=%d/%d, buy_active=%s",
        result.score,
        strengths_str,
        available_count,
        total_count,
        buy_active,
    )


def _write_multi_shared_state(results, detector) -> None:
    """Write shared state from multi-asset evaluation results.

    Builds the assets_data dict from all successful results and writes
    to the shared state file for grid/swing bot consumption.
    """
    try:
        from src.bottom_detector.shared_state import write_bottom_state

        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        assets_data: dict[str, dict] = {}

        for r in results:
            if r.success and r.confluence_result is not None:
                state = detector.states.get(r.symbol)
                is_buy_active = state.is_buy_active if state else False
                assets_data[r.symbol] = {
                    "score": r.confluence_result.score,
                    "is_alert_active": is_buy_active,
                    "updated_at": now_iso,
                }

        if assets_data:
            write_bottom_state(assets_data)
    except Exception as e:
        logger.debug("Failed to write bottom detector shared state (multi): %s", e)


async def _fetch_candles_4h(session: aiohttp.ClientSession) -> list[dict]:
    """Fetch 4H candles using the existing OHLCV infrastructure."""
    from src.config import load_settings
    from src.data.ohlcv import OHLCVClient

    settings = load_settings()
    client = OHLCVClient(
        session,
        settings.pool_address,
        "binance",
        "",
    )
    candles = await client.get("4h", limit=200)
    # Convert Candle dataclass to dict for the detector
    # Analyzers expect "timestamp" key (not "ts")
    return [
        {
            "timestamp": c.ts,
            "open": c.open,
            "high": c.high,
            "low": c.low,
            "close": c.close,
            "volume": c.volume,
        }
        for c in candles
    ]


async def _run_evaluation(
    detector: BottomDetector,
    session: aiohttp.ClientSession,
    funding_fetcher: FundingRateFetcher,
    flow_fetcher: ExchangeFlowFetcher,
    notifier: BottomDetectorNotifier,
) -> bool:
    """Run a single evaluation cycle. Returns True on success, False on failure."""
    eval_timestamp = int(time.time())

    try:
        # Fetch data
        candles_4h = await _fetch_candles_4h(session)
        funding_rates = await funding_fetcher.fetch(session)
        exchange_flows = await flow_fetcher.fetch()

        # Evaluate
        result = detector.evaluate(
            candles_4h=candles_4h,
            funding_rates=funding_rates,
            exchange_flows=exchange_flows,
            eval_timestamp=eval_timestamp,
        )

        # Log result
        _log_evaluation_result(result, detector)

        # Handle notifications (threshold crossing)
        if detector.state.is_buy_active:
            await notifier.notify_threshold_crossing(result, session)
        else:
            notifier.reset()

        # Write shared state for grid/swing bot consumption
        try:
            from src.bottom_detector.shared_state import write_bottom_state

            write_bottom_state({
                "ETH": {
                    "score": result.score,
                    "is_alert_active": detector.state.is_buy_active,
                    "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                },
            })
        except Exception as e:
            logger.debug("Failed to write bottom detector shared state: %s", e)

        # Persist state
        save_state(detector.state)
        return True

    except Exception as e:
        logger.error("Evaluation failed: %s", str(e)[:200])
        # Still try to persist state on failure
        try:
            save_state(detector.state)
        except Exception:
            pass
        return False


# ── Subcommands ───────────────────────────────────────────────────────────


async def _cmd_run(args: argparse.Namespace) -> int:
    """Continuous evaluation loop aligned to 4H UTC boundaries."""
    config = BottomDetectorSettings()
    state = load_state() or DetectorState()
    detector = BottomDetector(config, state)
    notifier = BottomDetectorNotifier.from_env()
    funding_fetcher = FundingRateFetcher()
    flow_fetcher = ExchangeFlowFetcher(api_url=config.flow_api)

    # SIGINT handler — persist state and exit cleanly
    shutdown_event = asyncio.Event()

    def _handle_sigint(*_):
        logger.info("SIGINT received — persisting state and shutting down.")
        save_state(detector.state)
        shutdown_event.set()

    signal.signal(signal.SIGINT, _handle_sigint)

    print(f"[bottom_detector] State: {STATE_FILE_PATH}")
    print(f"[bottom_detector] Confluence threshold: {config.confluence_threshold}")
    print(f"[bottom_detector] Exit threshold: {config.exit_threshold}")
    print("[bottom_detector] Running continuous loop (4H UTC boundaries). Ctrl+C to stop.")

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        # Check if we should evaluate immediately (no recent eval or fresh start)
        now_ts = int(time.time())
        if should_evaluate(state.last_eval_timestamp, now_ts):
            logger.info("No recent evaluation — running immediate evaluation.")
            await _run_evaluation(
                detector, session, funding_fetcher, flow_fetcher, notifier
            )

        # Main loop
        while not shutdown_event.is_set():
            now_ts = int(time.time())
            wait_seconds = seconds_until_next_boundary(now_ts)
            next_boundary_ts = next_4h_boundary(now_ts)
            next_boundary_dt = datetime.fromtimestamp(
                next_boundary_ts, tz=timezone.utc
            )
            logger.info(
                "Next evaluation in %.0f seconds (at %s UTC).",
                wait_seconds,
                next_boundary_dt.strftime("%H:%M"),
            )

            # Wait until next boundary or shutdown
            try:
                await asyncio.wait_for(
                    shutdown_event.wait(), timeout=wait_seconds
                )
                # If we get here, shutdown was requested
                break
            except asyncio.TimeoutError:
                pass  # Timer expired — time to evaluate

            if shutdown_event.is_set():
                break

            await _run_evaluation(
                detector, session, funding_fetcher, flow_fetcher, notifier
            )

    return 0


async def _cmd_tick(args: argparse.Namespace) -> int:
    """Single evaluation cycle, persist state, exit 0 on success / non-zero on failure."""
    try:
        config = BottomDetectorSettings()
    except Exception as e:
        logger.error("Configuration error: %s", e)
        return 1

    state = load_state() or DetectorState()
    detector = BottomDetector(config, state)
    notifier = BottomDetectorNotifier.from_env()
    funding_fetcher = FundingRateFetcher()
    flow_fetcher = ExchangeFlowFetcher(api_url=config.flow_api)

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        success = await _run_evaluation(
            detector, session, funding_fetcher, flow_fetcher, notifier
        )

    return 0 if success else 1


def _cmd_status(args: argparse.Namespace) -> int:
    """Print last eval timestamp, confluence score, signal strengths, buy active, thresholds."""
    state = load_state()

    if state is None:
        print("No evaluation data available.")
        print(f"(State file: {STATE_FILE_PATH})")
        return 0

    # Load config for threshold display
    try:
        config = BottomDetectorSettings()
    except Exception:
        config = None

    bar = "=" * 64
    print(bar)
    print("  BOTTOM DETECTOR STATUS")
    print(bar)

    # Last evaluation timestamp
    if state.last_eval_timestamp is not None:
        eval_dt = datetime.fromtimestamp(
            state.last_eval_timestamp, tz=timezone.utc
        )
        print(f"  Last evaluation  : {eval_dt.isoformat(timespec='seconds')}")
    else:
        print("  Last evaluation  : never")

    # Confluence score
    print(f"  Confluence score : {state.confluence_score:.3f}")

    # Signal strengths (from signal_active — shows which are active)
    print("  Signal active    :")
    for signal_name, active in sorted(state.signal_active.items()):
        status_str = "active" if active else "inactive"
        print(f"    {signal_name:<16}: {status_str}")

    # Buy active status
    buy_str = "yes" if state.is_buy_active else "no"
    print(f"  Buy active       : {buy_str}")

    # Thresholds
    if config is not None:
        print(f"  Entry threshold  : {config.confluence_threshold:.3f}")
        print(f"  Exit threshold   : {config.exit_threshold:.3f}")

    print(bar)
    return 0


async def _cmd_backtest(args: argparse.Namespace) -> int:
    """Run historical scoring and report buy signal metrics."""
    try:
        config = BottomDetectorSettings()
    except Exception as e:
        print(f"Configuration error: {e}")
        return 1

    # Load candle data
    data_file = getattr(args, "data_file", None)
    start_date = getattr(args, "start_date", None)
    end_date = getattr(args, "end_date", None)

    candles: list[dict] = []

    if data_file:
        # Load from CSV
        p = Path(data_file)
        if not p.exists():
            print(f"Data file not found: {data_file}")
            return 1

        with p.open("r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                try:
                    candles.append({
                        "ts": int(float(row["timestamp"])),
                        "open": float(row["open"]),
                        "high": float(row["high"]),
                        "low": float(row["low"]),
                        "close": float(row["close"]),
                        "volume": float(row["volume"]),
                    })
                except (KeyError, ValueError):
                    continue

        if not candles:
            print("No valid candles found in data file.")
            return 1

        print(f"Loaded {len(candles)} candles from {data_file}")

    elif start_date and end_date:
        # Fetch via OHLCV
        print(f"Fetching 4H candles from {start_date} to {end_date}...")
        timeout = aiohttp.ClientTimeout(total=120)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            try:
                candles = await _fetch_candles_4h(session)
            except Exception as e:
                print(f"Failed to fetch candles: {e}")
                return 1

        if not candles:
            print("No candles fetched.")
            return 1

        print(f"Fetched {len(candles)} candles.")
    else:
        print("Provide either --data-file or --start-date/--end-date.")
        return 1

    # Run backtest: slide a window across candles and score each 4H boundary
    if len(candles) < 100:
        print(f"Insufficient data for backtest (need >= 100 candles, got {len(candles)}).")
        return 1

    # Sort candles by timestamp
    candles.sort(key=lambda c: c["ts"])

    entry_threshold = config.confluence_threshold
    exit_threshold = config.exit_threshold

    buy_signals: list[dict] = []
    scores: list[float] = []
    is_buy_active = False

    # Slide window: evaluate at each candle from index 99 onward
    for i in range(99, len(candles)):
        window = candles[: i + 1]
        eval_ts = candles[i]["ts"]

        # Create a fresh detector for each evaluation (no external data for backtest)
        state = DetectorState(is_buy_active=is_buy_active)
        detector = BottomDetector(config, state)

        result = detector.evaluate(
            candles_4h=window,
            funding_rates=None,
            exchange_flows=None,
            eval_timestamp=eval_ts,
        )

        scores.append(result.score)
        is_buy_active = detector.state.is_buy_active

        if detector.should_buy(result):
            buy_signals.append({
                "timestamp": eval_ts,
                "score": result.score,
                "close": candles[i]["close"],
            })

    # Compute bottom overlap %
    # A bottom is defined as a price within 5% of the lowest close in a rolling 7-day window
    # Assuming 4H candles: 7 days = 42 candles
    window_size = 42
    closes = [c["close"] for c in candles]
    bottom_indices: set[int] = set()

    for i in range(len(closes)):
        start_idx = max(0, i - window_size // 2)
        end_idx = min(len(closes), i + window_size // 2 + 1)
        window_closes = closes[start_idx:end_idx]
        window_low = min(window_closes)
        if closes[i] <= window_low * 1.05:
            bottom_indices.add(i)

    # Count buy signals that overlap with bottoms
    overlap_count = 0
    for sig in buy_signals:
        # Find the candle index for this signal
        for idx, c in enumerate(candles):
            if c["ts"] == sig["timestamp"]:
                if idx in bottom_indices:
                    overlap_count += 1
                break

    overlap_pct = (overlap_count / len(buy_signals) * 100) if buy_signals else 0.0
    avg_score = sum(s["score"] for s in buy_signals) / len(buy_signals) if buy_signals else 0.0

    # Print results
    bar = "=" * 64
    print()
    print(bar)
    print("  BOTTOM DETECTOR BACKTEST RESULTS")
    print(bar)
    print(f"  Candles evaluated : {len(candles)}")
    print(f"  Buy signals       : {len(buy_signals)}")
    print(f"  Avg score at buy  : {avg_score:.3f}")
    print(f"  Bottom overlap    : {overlap_pct:.1f}%")
    print(f"  Entry threshold   : {entry_threshold:.3f}")
    print(f"  Exit threshold    : {exit_threshold:.3f}")
    print(bar)

    return 0


# ── Multi-Asset Subcommands ───────────────────────────────────────────────


async def _cmd_run_multi(args: argparse.Namespace) -> int:
    """Continuous multi-asset evaluation loop aligned to 4H UTC boundaries."""
    config = BottomDetectorSettings()
    assets = parse_asset_list(os.environ.get("BOTTOM_MULTI_ASSETS"))
    detector = MultiAssetDetector(config, assets)
    notifier = MultiAssetNotifier.from_env()

    # SIGINT handler — persist all states and exit cleanly
    shutdown_event = asyncio.Event()

    def _handle_sigint(*_):
        logger.info("SIGINT received — persisting all asset states and shutting down.")
        detector.persist_states()
        shutdown_event.set()

    signal.signal(signal.SIGINT, _handle_sigint)

    print(f"[bottom_detector] Multi-asset mode: {len(assets)} assets")
    print(f"[bottom_detector] Assets: {', '.join(assets)}")
    print(f"[bottom_detector] Confluence threshold: {config.confluence_threshold}")
    print(f"[bottom_detector] Exit threshold: {config.exit_threshold}")
    print("[bottom_detector] Running continuous loop (4H UTC boundaries). Ctrl+C to stop.")

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        # Check if we should evaluate immediately
        # Use the earliest last_eval_timestamp across all assets
        earliest_eval = None
        for symbol in assets:
            state = detector.states.get(symbol)
            if state and state.last_eval_timestamp is not None:
                if earliest_eval is None or state.last_eval_timestamp < earliest_eval:
                    earliest_eval = state.last_eval_timestamp

        now_ts = int(time.time())
        if earliest_eval is None or should_evaluate(earliest_eval, now_ts):
            logger.info("No recent evaluation — running immediate multi-asset evaluation.")
            results = await detector.evaluate_all(session)
            for r in results:
                if r.success and r.confluence_result is not None:
                    state = detector.states.get(r.symbol)
                    is_buy_active = state.is_buy_active if state else False
                    await notifier.handle_result(
                        r.symbol, r.confluence_result, is_buy_active, session
                    )
            detector.persist_states()
            _write_multi_shared_state(results, detector)

        # Main loop
        while not shutdown_event.is_set():
            now_ts = int(time.time())
            wait_seconds = seconds_until_next_boundary(now_ts)
            next_boundary_ts = next_4h_boundary(now_ts)
            next_boundary_dt = datetime.fromtimestamp(
                next_boundary_ts, tz=timezone.utc
            )
            logger.info(
                "Next multi-asset evaluation in %.0f seconds (at %s UTC).",
                wait_seconds,
                next_boundary_dt.strftime("%H:%M"),
            )

            # Wait until next boundary or shutdown
            try:
                await asyncio.wait_for(
                    shutdown_event.wait(), timeout=wait_seconds
                )
                break
            except asyncio.TimeoutError:
                pass  # Timer expired — time to evaluate

            if shutdown_event.is_set():
                break

            results = await detector.evaluate_all(session)
            for r in results:
                if r.success and r.confluence_result is not None:
                    state = detector.states.get(r.symbol)
                    is_buy_active = state.is_buy_active if state else False
                    await notifier.handle_result(
                        r.symbol, r.confluence_result, is_buy_active, session
                    )
            detector.persist_states()
            _write_multi_shared_state(results, detector)

    return 0


async def _cmd_tick_multi(args: argparse.Namespace) -> int:
    """Single multi-asset evaluation cycle, persist states, exit."""
    try:
        config = BottomDetectorSettings()
    except Exception as e:
        logger.error("Configuration error: %s", e)
        return 1

    assets = parse_asset_list(os.environ.get("BOTTOM_MULTI_ASSETS"))
    detector = MultiAssetDetector(config, assets)
    notifier = MultiAssetNotifier.from_env()

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        results = await detector.evaluate_all(session)
        for r in results:
            if r.success and r.confluence_result is not None:
                state = detector.states.get(r.symbol)
                is_buy_active = state.is_buy_active if state else False
                await notifier.handle_result(
                    r.symbol, r.confluence_result, is_buy_active, session
                )
        detector.persist_states()
        _write_multi_shared_state(results, detector)

    # Return non-zero if all assets failed
    success_count = sum(1 for r in results if r.success)
    if success_count == 0:
        return 1
    return 0


def _cmd_status_multi(args: argparse.Namespace) -> int:
    """Print status for all configured assets in a table format."""
    assets = parse_asset_list(os.environ.get("BOTTOM_MULTI_ASSETS"))

    bar = "=" * 72
    print(bar)
    print("  MULTI-ASSET BOTTOM DETECTOR STATUS")
    print(bar)
    print(f"  {'Symbol':<8} {'Score':<8} {'Buy Active':<12} {'Last Eval'}")
    print(f"  {'-'*6:<8} {'-'*5:<8} {'-'*10:<12} {'-'*19}")

    for symbol in assets:
        path = state_path_for_symbol(symbol)
        state = load_state(path)

        if state is None:
            print(f"  {symbol:<8} {'—':<8} {'—':<12} {'never'}")
            continue

        score_str = f"{state.confluence_score:.3f}"
        buy_str = "yes" if state.is_buy_active else "no"

        if state.last_eval_timestamp is not None:
            eval_dt = datetime.fromtimestamp(
                state.last_eval_timestamp, tz=timezone.utc
            )
            eval_str = eval_dt.strftime("%Y-%m-%d %H:%M:%S")
        else:
            eval_str = "never"

        print(f"  {symbol:<8} {score_str:<8} {buy_str:<12} {eval_str}")

    print(bar)
    return 0


# ── Macro Subcommands ─────────────────────────────────────────────────────


def seconds_until_next_midnight_utc(now_ts: int) -> float:
    """Compute seconds until next 00:00 UTC from a given Unix timestamp.

    Parameters
    ----------
    now_ts : int
        Current Unix timestamp in seconds.

    Returns
    -------
    float
        Seconds remaining until the next 00:00 UTC boundary.
    """
    now_dt = datetime.fromtimestamp(now_ts, tz=timezone.utc)
    # Next midnight is start of next day
    next_midnight = now_dt.replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    # If we're already at exactly midnight, schedule for next day
    if next_midnight <= now_dt:
        next_midnight = next_midnight + timedelta(days=1)
    return (next_midnight - now_dt).total_seconds()


async def _cmd_tick_macro(args: argparse.Namespace) -> int:
    """Single macro evaluation cycle for all configured assets."""
    try:
        config = MacroConfig()
    except Exception as e:
        logger.error("Macro configuration error: %s", e)
        return 1

    detector = MacroDetector(config)
    notifier = MacroNotifier.from_env()

    eval_timestamp = int(time.time())

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        results = await detector.evaluate_all(session)

        # Send alerts for assets that meet threshold + cooldown
        for r in results:
            if r.success and detector.should_alert(r.symbol, eval_timestamp):
                sent = await notifier.send_macro_alert(
                    r.symbol, r.result, session
                )
                if sent:
                    detector.record_alert(r.symbol, eval_timestamp)

        detector.persist_states()

    # Return non-zero if all assets failed
    success_count = sum(1 for r in results if r.success)
    if success_count == 0:
        return 1
    return 0


async def _cmd_run_macro(args: argparse.Namespace) -> int:
    """Continuous macro evaluation loop — runs once per day at 00:00 UTC."""
    try:
        config = MacroConfig()
    except Exception as e:
        logger.error("Macro configuration error: %s", e)
        return 1

    detector = MacroDetector(config)
    notifier = MacroNotifier.from_env()

    # SIGINT handler — persist states and exit cleanly
    shutdown_event = asyncio.Event()

    def _handle_sigint(*_):
        logger.info("SIGINT received — persisting macro states and shutting down.")
        detector.persist_states()
        shutdown_event.set()

    signal.signal(signal.SIGINT, _handle_sigint)

    print(f"[macro_detector] Assets: {', '.join(detector.assets)}")
    print(f"[macro_detector] Confluence threshold: {config.confluence_threshold}")
    print(f"[macro_detector] Cooldown: {config.alert_cooldown_days} days")
    print("[macro_detector] Running continuous daily loop (00:00 UTC). Ctrl+C to stop.")

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        # Run immediate evaluation on startup
        logger.info("Running immediate macro evaluation on startup.")
        eval_timestamp = int(time.time())
        results = await detector.evaluate_all(session)
        for r in results:
            if r.success and detector.should_alert(r.symbol, eval_timestamp):
                sent = await notifier.send_macro_alert(
                    r.symbol, r.result, session
                )
                if sent:
                    detector.record_alert(r.symbol, eval_timestamp)
        detector.persist_states()

        # Main loop — sleep until next 00:00 UTC
        while not shutdown_event.is_set():
            now_ts = int(time.time())
            wait_seconds = seconds_until_next_midnight_utc(now_ts)
            next_midnight_dt = datetime.fromtimestamp(
                now_ts + int(wait_seconds), tz=timezone.utc
            )
            logger.info(
                "Next macro evaluation in %.0f seconds (at %s UTC).",
                wait_seconds,
                next_midnight_dt.strftime("%Y-%m-%d %H:%M"),
            )

            # Wait until next midnight or shutdown
            try:
                await asyncio.wait_for(
                    shutdown_event.wait(), timeout=wait_seconds
                )
                break
            except asyncio.TimeoutError:
                pass  # Timer expired — time to evaluate

            if shutdown_event.is_set():
                break

            eval_timestamp = int(time.time())
            results = await detector.evaluate_all(session)
            for r in results:
                if r.success and detector.should_alert(r.symbol, eval_timestamp):
                    sent = await notifier.send_macro_alert(
                        r.symbol, r.result, session
                    )
                    if sent:
                        detector.record_alert(r.symbol, eval_timestamp)
            detector.persist_states()

    return 0


def _cmd_status_macro(args: argparse.Namespace) -> int:
    """Display macro state for all configured assets in a table format."""
    try:
        config = MacroConfig()
    except Exception as e:
        print(f"Macro configuration error: {e}")
        return 1

    assets = config.parse_assets()

    bar = "=" * 78
    print(bar)
    print("  MACRO BOTTOM DETECTOR STATUS")
    print(bar)
    print(
        f"  {'Symbol':<8} {'Score':<8} {'Macro Bottom':<14} "
        f"{'Last Alert':<22} {'Cooldown'}"
    )
    print(
        f"  {'-'*6:<8} {'-'*5:<8} {'-'*12:<14} "
        f"{'-'*19:<22} {'-'*8}"
    )

    for symbol in assets:
        state = load_macro_state(symbol)

        if state is None:
            print(
                f"  {symbol:<8} {'—':<8} {'—':<14} "
                f"{'never':<22} {'—'}"
            )
            continue

        score_str = f"{state.score:.3f}"
        bottom_str = "YES" if state.is_macro_bottom else "no"

        if state.last_alert_ts is not None:
            alert_dt = datetime.fromtimestamp(
                state.last_alert_ts, tz=timezone.utc
            )
            alert_str = alert_dt.strftime("%Y-%m-%d %H:%M:%S")

            # Compute cooldown status
            now_ts = int(time.time())
            elapsed_days = (now_ts - state.last_alert_ts) / 86400
            if elapsed_days < config.alert_cooldown_days:
                remaining = config.alert_cooldown_days - elapsed_days
                cooldown_str = f"{remaining:.0f}d left"
            else:
                cooldown_str = "ready"
        else:
            alert_str = "never"
            cooldown_str = "ready"

        print(
            f"  {symbol:<8} {score_str:<8} {bottom_str:<14} "
            f"{alert_str:<22} {cooldown_str}"
        )

    print(bar)
    return 0


# ── Argument parsing ──────────────────────────────────────────────────────


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    p = argparse.ArgumentParser(
        prog="bottom_detector_cli",
        description="Multi-Signal Bottom Detector CLI",
    )
    p.add_argument("--debug", action="store_true", help="Enable debug logging")

    sub = p.add_subparsers(dest="cmd", required=True)

    # run
    s_run = sub.add_parser("run", help="Continuous evaluation loop (4H UTC boundaries)")
    s_run.add_argument("--multi", action="store_true", help="Multi-asset mode")
    s_run.add_argument("--macro", action="store_true", help="Macro bottom detector mode (daily)")

    # tick
    s_tick = sub.add_parser("tick", help="Single evaluation cycle, persist state, exit")
    s_tick.add_argument("--multi", action="store_true", help="Multi-asset mode")
    s_tick.add_argument("--macro", action="store_true", help="Macro bottom detector mode")

    # status
    s_status = sub.add_parser("status", help="Print current detector status")
    s_status.add_argument("--multi", action="store_true", help="Show all assets")
    s_status.add_argument("--macro", action="store_true", help="Show macro detector status")

    # backtest
    s_bt = sub.add_parser("backtest", help="Run historical scoring on candle data")
    s_bt.add_argument(
        "--start-date",
        type=str,
        default=None,
        help="Start date (YYYY-MM-DD) for fetching candles",
    )
    s_bt.add_argument(
        "--end-date",
        type=str,
        default=None,
        help="End date (YYYY-MM-DD) for fetching candles",
    )
    s_bt.add_argument(
        "--data-file",
        type=str,
        default=None,
        help="Path to CSV file (columns: timestamp, open, high, low, close, volume)",
    )

    return p.parse_args()


# ── Main ──────────────────────────────────────────────────────────────────


def main() -> None:
    """CLI entry point."""
    args = parse_args()
    _setup_logging(args.debug)

    if args.cmd == "run":
        if getattr(args, "macro", False):
            try:
                exit_code = asyncio.run(_cmd_run_macro(args))
            except KeyboardInterrupt:
                print("\n[macro_detector] Stopped (Ctrl+C).")
                exit_code = 0
        elif getattr(args, "multi", False):
            try:
                exit_code = asyncio.run(_cmd_run_multi(args))
            except KeyboardInterrupt:
                print("\n[bottom_detector] Multi-asset stopped (Ctrl+C).")
                exit_code = 0
        else:
            try:
                exit_code = asyncio.run(_cmd_run(args))
            except KeyboardInterrupt:
                print("\n[bottom_detector] Stopped (Ctrl+C).")
                exit_code = 0
        sys.exit(exit_code)

    elif args.cmd == "tick":
        if getattr(args, "macro", False):
            exit_code = asyncio.run(_cmd_tick_macro(args))
        elif getattr(args, "multi", False):
            exit_code = asyncio.run(_cmd_tick_multi(args))
        else:
            exit_code = asyncio.run(_cmd_tick(args))
        sys.exit(exit_code)

    elif args.cmd == "status":
        if getattr(args, "macro", False):
            exit_code = _cmd_status_macro(args)
        elif getattr(args, "multi", False):
            exit_code = _cmd_status_multi(args)
        else:
            exit_code = _cmd_status(args)
        sys.exit(exit_code)

    elif args.cmd == "backtest":
        exit_code = asyncio.run(_cmd_backtest(args))
        sys.exit(exit_code)


if __name__ == "__main__":
    main()
