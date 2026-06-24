"""Runner for asset rotation bot — orchestrates the evaluation loop."""

from __future__ import annotations

import asyncio
import logging
import signal
import time
from datetime import datetime, timedelta, timezone

import aiohttp

from .analyzer import analyze_all
from .config import ARConfig
from .executor import execute
from .fetcher import fetch_all
from .models import PortfolioState
from .policy import evaluate
from .notifier import AssetRotationNotifier
from .state_store import load_state, save_state

logger = logging.getLogger(__name__)

# Reuse same 4H boundary logic from top_detector_cli
def next_4h_boundary(now_ts: int) -> int:
    """Calculate the next 4H UTC boundary strictly after the given timestamp."""
    now_dt = datetime.fromtimestamp(now_ts, tz=timezone.utc)
    current_boundary_hour = (now_dt.hour // 4) * 4
    next_boundary_hour = current_boundary_hour + 4

    if next_boundary_hour >= 24:
        next_dt = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        next_dt = next_dt + timedelta(days=1)
    else:
        next_dt = now_dt.replace(
            hour=next_boundary_hour, minute=0, second=0, microsecond=0
        )

    if int(next_dt.timestamp()) <= now_ts:
        next_dt = next_dt + timedelta(hours=4)

    return int(next_dt.timestamp())


def seconds_until_next_4h_boundary(now_ts: int) -> float:
    """Compute seconds until the next 4H UTC boundary."""
    return float(next_4h_boundary(now_ts) - now_ts)


class AssetRotationRunner:
    """Orchestrates the asset rotation evaluation loop."""

    def __init__(self, config: ARConfig):
        self.config = config
        self.assets = [s.strip() for s in config.assets.split(",")]
        self._notifier = AssetRotationNotifier()

    async def tick(self, session: aiohttp.ClientSession) -> PortfolioState:
        """Execute a single evaluation cycle.

        Parameters
        ----------
        session : aiohttp.ClientSession
            Shared HTTP session.

        Returns
        -------
        PortfolioState
            Updated portfolio state.
        """
        # 1. Fetch candles
        candles = await fetch_all(
            assets=self.assets,
            session=session,
            limit=self.config.lookback_bars,
            interval=self.config.interval,
        )

        # 2. Analyze
        scores = analyze_all(candles, self.config)

        # 3. Current time
        now_ts = int(time.time())

        # 4. Load state
        state = load_state()

        # 5. Evaluate
        decision = evaluate(scores, state, self.config, now_ts)

        # 6. Build prices dict for executor
        prices = {sym: scores[sym].price for sym in scores}

        # 7. Execute
        new_state = execute(decision, state, prices, self.config)

        # 8. Persist
        save_state(new_state)

        # 9. Log summary
        equity = new_state.cash_usd + sum(
            new_state.holdings.get(sym, 0) * prices.get(sym, 0)
            for sym in new_state.holdings
        )
        # Patch 2026-06-23: calculate P&L using entry_prices
        cost_basis = 0.0
        for sym, qty in new_state.holdings.items():
            ep = new_state.entry_prices.get(sym)
            if ep:
                cost_basis += qty * ep
        total_cost = cost_basis + new_state.cash_usd
        pnl = equity - total_cost if total_cost > 0 else 0
        pnl_pct = (pnl / total_cost * 100) if total_cost > 0 else 0
        logger.info(
            "Tick: action=%s from=%s to=%s tranche=%.2f equity=%.2f cash=%.2f holdings=%s reason=%s P&L=$%.2f (%+.2f%%)",
            decision.action,
            decision.from_symbol,
            decision.to_symbol,
            decision.tranche_amount_usd,
            equity,
            new_state.cash_usd,
            new_state.holdings,
            decision.reason,
            pnl, pnl_pct,
        )

        # Notify Telegram on trade
        try:
            await self._notifier.notify_trade(session, decision, new_state, equity)
        except Exception:
            logger.exception("Notification failed")
        return new_state

    async def run(self) -> None:
        """Run the continuous evaluation loop.

        Runs at every 4H UTC boundary until interrupted.
        """
        shutdown_event = asyncio.Event()

        def _handle_sigint(*_):
            logger.info("SIGINT received — saving state and shutting down.")
            save_state(load_state())
            shutdown_event.set()

        signal.signal(signal.SIGINT, _handle_sigint)

        print(f"[asset_rotation] Assets: {', '.join(self.assets)}")
        print(f"[asset_rotation] Running continuous loop (4H UTC boundaries). Ctrl+C to stop.")

        timeout = aiohttp.ClientTimeout(total=60)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            while not shutdown_event.is_set():
                now_ts = int(time.time())
                wait_seconds = seconds_until_next_4h_boundary(now_ts)
                next_boundary_ts = next_4h_boundary(now_ts)
                next_boundary_dt = datetime.fromtimestamp(
                    next_boundary_ts, tz=timezone.utc
                )
                logger.info(
                    "Next asset rotation evaluation in %.0f seconds (at %s UTC).",
                    wait_seconds,
                    next_boundary_dt.strftime("%H:%M"),
                )

                try:
                    await asyncio.wait_for(
                        shutdown_event.wait(), timeout=wait_seconds
                    )
                    break
                except asyncio.TimeoutError:
                    pass

                if shutdown_event.is_set():
                    break

                await self.tick(session)