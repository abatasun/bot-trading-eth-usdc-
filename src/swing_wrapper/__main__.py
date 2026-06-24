"""CLI entry point — runs the monitoring loop every 30 minutes."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
import time
from datetime import datetime, timezone

import aiohttp

from src.swing_wrapper.monitor import ProfitMonitor

logger = logging.getLogger(__name__)

CYCLE_SECONDS = 30 * 60  # 30 minutes


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [swing_wrapper] %(levelname)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _load_env() -> tuple[str, str]:
    """Return (telegram_token, telegram_chat_id) from environment."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    return token, chat_id


async def _run_cycle(monitor: ProfitMonitor, session: aiohttp.ClientSession) -> None:
    """Execute one monitoring cycle and log summary."""
    result = await monitor.check_and_alert(session)

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    equity = result["equity"]
    pnl = result["pnl_pct"]
    eth = result["eth_balance"]

    if not result["has_position"]:
        logger.info("[%s] No ETH position", now)
        return

    pnl_str = f"+{pnl:.2f}%" if pnl is not None else "n/a"
    alert_str = " [ALERT SENT]" if result["alert_sent"] else ""
    rate_str = " [rate-limited]" if result["rate_limited"] else ""

    logger.info(
        "[%s] Equity=$%.2f PnL=%s ETH=%.4f%s%s",
        now, equity, pnl_str, eth, alert_str, rate_str,
    )


async def _main() -> None:
    _setup_logging()
    logger.info("Swing Wrapper started — cycle every %ds", CYCLE_SECONDS)

    token, chat_id = _load_env()
    if not token or not chat_id:
        logger.warning(
            "Telegram credentials not set (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID) "
            "— running in log-only mode"
        )

    monitor = ProfitMonitor(telegram_token=token, telegram_chat_id=chat_id)

    running = True
    def on_signal(sig, frame):
        nonlocal running
        logger.info("Shutdown signal received")
        running = False
    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)

    async with aiohttp.ClientSession() as session:
        # Run first cycle immediately, then every CYCLE_SECONDS
        await _run_cycle(monitor, session)

        while running:
            # Calculate time to next 30-minute boundary
            now_ts = time.time()
            next_cycle = ((int(now_ts) // CYCLE_SECONDS) + 1) * CYCLE_SECONDS
            wait = max(5, next_cycle - now_ts)

            logger.debug("Next cycle in %.0f seconds", wait)
            sleep_end = time.time() + wait
            while running and time.time() < sleep_end:
                await asyncio.sleep(min(10, sleep_end - time.time()))

            if not running:
                break
            await _run_cycle(monitor, session)

    logger.info("Swing Wrapper stopped")


def main() -> int:
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())