"""CLI entry point for the Altcoin Top Detector.

Subcommands:

- ``tick``   : single evaluation cycle — evaluate all assets once, persist
               states, send notifications if thresholds crossed, then exit.

- ``run``    : continuous loop mode — calculate next 4H UTC boundary, sleep
               until that boundary, run tick logic, repeat forever.

- ``status`` : print current state for all assets from persisted JSON files
               in a formatted table.

Run continuous mode:

    python -m src.top_detector_cli run

Single tick (for Task Scheduler):

    python -m src.top_detector_cli tick

Check status:

    python -m src.top_detector_cli status
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Allow direct invocation via `python src/top_detector_cli.py`
_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from dotenv import load_dotenv
load_dotenv()  # Load .env into os.environ (for Telegram credentials etc.)

import aiohttp

from src.top_detector.config import TopDetectorSettings
from src.top_detector.multi import MultiAssetTopDetector
from src.top_detector.notifier import TopDetectorNotifier
from src.top_detector.shared_state import write_top_state
from src.top_detector.state_store import load_state

logger = logging.getLogger(__name__)

# Performance warning threshold in seconds (Requirement 9.5)
CYCLE_DURATION_WARNING_SECONDS = 120


# ── 4H Boundary Calculation ──────────────────────────────────────────────


def next_4h_boundary(now_ts: int) -> int:
    """Calculate the next 4H UTC boundary strictly after the given timestamp.

    Valid boundaries: 00:00, 04:00, 08:00, 12:00, 16:00, 20:00 UTC.

    Parameters
    ----------
    now_ts : int
        Current Unix timestamp in seconds.

    Returns
    -------
    int
        Unix timestamp of the next 4H boundary (strictly > now_ts).
    """
    now_dt = datetime.fromtimestamp(now_ts, tz=timezone.utc)

    # Current hour rounded down to nearest 4H boundary
    current_boundary_hour = (now_dt.hour // 4) * 4

    # Next boundary is current_boundary_hour + 4
    next_boundary_hour = current_boundary_hour + 4

    if next_boundary_hour >= 24:
        # Rolls over to next day
        next_dt = now_dt.replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        next_dt = next_dt + timedelta(days=1)
    else:
        next_dt = now_dt.replace(
            hour=next_boundary_hour, minute=0, second=0, microsecond=0
        )

    # If we're exactly at a boundary, the next one is 4 hours later
    if int(next_dt.timestamp()) <= now_ts:
        next_dt = next_dt + timedelta(hours=4)

    return int(next_dt.timestamp())


def seconds_until_next_4h_boundary(now_ts: int) -> float:
    """Compute seconds until the next 4H UTC boundary.

    Parameters
    ----------
    now_ts : int
        Current Unix timestamp in seconds.

    Returns
    -------
    float
        Seconds remaining until the next 4H boundary.
    """
    return float(next_4h_boundary(now_ts) - now_ts)


# ── Helpers ───────────────────────────────────────────────────────────────


def _setup_logging(debug: bool = False) -> None:
    """Configure logging for the CLI."""
    level = logging.DEBUG if debug else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _write_shared_state(
    config: TopDetectorSettings,
    detector: MultiAssetTopDetector,
    results: list,
) -> None:
    """Build and write the shared state file for grid/swing bot consumption.

    Converts evaluation results into the shared state format and writes
    atomically via write_top_state().
    """
    from datetime import datetime, timezone

    assets_data: dict[str, dict] = {}
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

    for r in results:
        if not r.success or r.confluence_result is None:
            continue

        symbol = r.symbol
        score = r.confluence_result.score
        state = detector.states.get(symbol)
        is_alert_active = state.is_alert_active if state else False

        tier = config.get_alert_tier(score)
        grid_action = config.get_grid_action(score)
        swing_action = config.get_swing_action(score)

        assets_data[symbol] = {
            "score": round(score, 4),
            "tier": tier,
            "grid_action": grid_action,
            "swing_action": swing_action,
            "is_alert_active": is_alert_active,
            "updated_at": now_iso,
        }

    if assets_data:
        try:
            write_top_state(assets_data)
        except Exception as e:
            logger.warning("Failed to write shared top state: %s", e)


async def _run_tick_logic(
    config: TopDetectorSettings,
    detector: MultiAssetTopDetector,
    notifier: TopDetectorNotifier,
    session: aiohttp.ClientSession,
) -> int:
    """Execute a single evaluation cycle (tick logic).

    Returns 0 on success (at least one asset succeeded), 1 if all failed.
    Logs a performance warning if the cycle exceeds 120 seconds.
    """
    start_time = time.time()

    results = await detector.evaluate_all(session)

    # Handle notifications for each result
    for r in results:
        if r.success and r.confluence_result is not None:
            state = detector.states.get(r.symbol)
            is_alert_active = state.is_alert_active if state else False
            await notifier.handle_result(
                r.symbol, r.confluence_result, is_alert_active, session
            )

    # Persist states
    detector.persist_states()

    # Write shared state file for grid/swing bot consumption
    _write_shared_state(config, detector, results)

    # Check cycle duration (Requirement 9.5)
    elapsed = time.time() - start_time
    if elapsed > CYCLE_DURATION_WARNING_SECONDS:
        logger.warning(
            "Evaluation cycle took %.1f seconds (exceeds %d second threshold).",
            elapsed,
            CYCLE_DURATION_WARNING_SECONDS,
        )

    # Return non-zero if all assets failed
    success_count = sum(1 for r in results if r.success)
    if success_count == 0:
        return 1
    return 0


# ── Subcommands ───────────────────────────────────────────────────────────


async def _cmd_tick(args: argparse.Namespace) -> int:
    """Single evaluation cycle: evaluate all assets once, persist, exit."""
    try:
        config = TopDetectorSettings()
    except Exception as e:
        logger.error("Configuration error: %s", e)
        return 1

    assets = config.get_asset_list()
    detector = MultiAssetTopDetector(config, assets)
    notifier = TopDetectorNotifier.from_env()

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        return await _run_tick_logic(config, detector, notifier, session)


async def _cmd_run(args: argparse.Namespace) -> int:
    """Continuous loop: calculate next 4H boundary, sleep, evaluate, repeat."""
    try:
        config = TopDetectorSettings()
    except Exception as e:
        logger.error("Configuration error: %s", e)
        return 1

    assets = config.get_asset_list()
    detector = MultiAssetTopDetector(config, assets)
    notifier = TopDetectorNotifier.from_env()

    # SIGINT handler — persist states and exit cleanly
    shutdown_event = asyncio.Event()

    def _handle_sigint(*_):
        logger.info("SIGINT received — persisting top detector states and shutting down.")
        detector.persist_states()
        shutdown_event.set()

    signal.signal(signal.SIGINT, _handle_sigint)

    print(f"[top_detector] Multi-asset mode: {len(assets)} assets")
    print(f"[top_detector] Assets: {', '.join(assets)}")
    print(f"[top_detector] Confluence threshold: {config.confluence_threshold}")
    print(f"[top_detector] Exit threshold: {config.exit_threshold}")
    print("[top_detector] Running continuous loop (4H UTC boundaries). Ctrl+C to stop.")

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        # Main loop
        while not shutdown_event.is_set():
            now_ts = int(time.time())
            wait_seconds = seconds_until_next_4h_boundary(now_ts)
            next_boundary_ts = next_4h_boundary(now_ts)
            next_boundary_dt = datetime.fromtimestamp(
                next_boundary_ts, tz=timezone.utc
            )
            logger.info(
                "Next top detector evaluation in %.0f seconds (at %s UTC).",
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

            await _run_tick_logic(config, detector, notifier, session)

    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    """Print current state for all assets from persisted JSON files."""
    try:
        config = TopDetectorSettings()
    except Exception as e:
        print(f"Configuration error: {e}")
        return 1

    assets = config.get_asset_list()

    bar = "=" * 72
    print(bar)
    print("  ALTCOIN TOP DETECTOR STATUS")
    print(bar)
    print(f"  {'Symbol':<8} {'Score':<8} {'Alert Active':<14} {'Last Eval'}")
    print(f"  {'-'*6:<8} {'-'*5:<8} {'-'*12:<14} {'-'*19}")

    for symbol in assets:
        state = load_state(symbol)

        # Check if state has any evaluation data
        if state.last_eval_timestamp is None:
            print(f"  {symbol:<8} {'—':<8} {'—':<14} {'never'}")
            continue

        score_str = f"{state.confluence_score:.3f}"
        alert_str = "YES" if state.is_alert_active else "no"

        eval_dt = datetime.fromtimestamp(
            state.last_eval_timestamp, tz=timezone.utc
        )
        eval_str = eval_dt.strftime("%Y-%m-%d %H:%M:%S")

        print(f"  {symbol:<8} {score_str:<8} {alert_str:<14} {eval_str}")

    print(bar)
    return 0


# ── Argument parsing ──────────────────────────────────────────────────────


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    p = argparse.ArgumentParser(
        prog="top_detector_cli",
        description="Altcoin Top Detector CLI",
    )
    p.add_argument("--debug", action="store_true", help="Enable debug logging")

    sub = p.add_subparsers(dest="cmd", required=True)

    # tick
    sub.add_parser("tick", help="Single evaluation cycle (evaluate all assets once and exit)")

    # run
    sub.add_parser("run", help="Continuous loop mode (4H UTC boundaries)")

    # status
    sub.add_parser("status", help="Print current state for all assets")

    return p.parse_args()


def main() -> None:
    """CLI entry point."""
    args = parse_args()

    if args.cmd == "status":
        # Status is a simple print command — suppress library logging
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
