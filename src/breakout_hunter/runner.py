"""Breakout Hunter runner — paper trading loop and tick execution."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable, List, Optional

import aiohttp

from src.models import Candle

from src.breakout_hunter.config import BreakoutHunterConfig
from src.breakout_hunter.policy import Action, BreakoutPolicy, BreakoutSignal, Position
from src.breakout_hunter.state_store import BreakoutState, load_state, save_state

logger = logging.getLogger("breakout_hunter")


FetchFn = Callable[[int, str], Awaitable[List[Candle]]]


class BreakoutHunterRunner:
    """Paper trading runner for the Breakout Hunter strategy.

    Usage:
        runner = BreakoutHunterRunner(config)
        # Single tick:
        await runner.tick(fetch_fn, session)
        # Continuous loop:
        await runner.run_loop(fetch_fn)
    """

    def __init__(self, config: BreakoutHunterConfig) -> None:
        self.config = config
        self.policy = BreakoutPolicy(config)
        self.state: BreakoutState = load_state(config.state_file) or BreakoutState()
        self._fetch_count: int = 0

    # ------------------------------------------------------------------
    # Tick
    # ------------------------------------------------------------------

    async def tick(
        self,
        fetch_fn: FetchFn,
        session: aiohttp.ClientSession,
    ) -> None:
        """Run one evaluation tick: fetch candles, evaluate, execute, persist."""
        now = time.time()

        # Load latest state
        fresh = load_state(self.config.state_file)
        if fresh is not None:
            self.state = fresh

        logger.info(
            "[%s] Tick start | paper_eth=%.4f paper_usdc=%.2f",
            datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-%d %H:%M"),
            self.state.paper_eth,
            self.state.paper_usdc,
        )

        # Fetch candles
        candles = await fetch_fn(days=30, interval="1h")
        self._fetch_count += 1

        if candles is None or len(candles) < 50:
            logger.warning("Insufficient candle data — skipping tick")
            return

        # Current ETH price
        eth_price = candles[-1].close

        # Reconstruct position from state
        position = self.state.to_position()

        # Evaluate
        signal = self.policy.evaluate(candles, position)

        # Execute
        if signal.action == Action.BUY:
            await self._exec_buy(signal, eth_price, now)
        elif signal.action == Action.SELL_TP1:
            await self._exec_sell_tp1(eth_price, now)
        elif signal.action in (Action.SELL_TRAILING, Action.SELL_TIMEOUT):
            await self._exec_sell_full(signal, eth_price, now)

        # Persist
        save_state(self.state, self.config.state_file)

        # Telegram info log
        await self._notify_status(signal, eth_price)

    # ------------------------------------------------------------------
    # Paper execution
    # ------------------------------------------------------------------

    async def _exec_buy(self, signal: BreakoutSignal, eth_price: float, now: float) -> None:
        """Execute a paper buy."""
        trade_usdc = self.config.capital_usd * self.config.trade_size_pct
        if self.state.paper_usdc < trade_usdc:
            logger.warning("Insufficient usdc for buy: %.2f < %.2f", self.state.paper_usdc, trade_usdc)
            return

        fee = trade_usdc * self.config.fee_pct
        net_usdc = trade_usdc - fee
        size_eth = net_usdc / eth_price

        self.state.paper_usdc -= trade_usdc
        self.state.paper_eth += size_eth
        self.state.total_buys += 1
        self.state.last_buy_ts = now
        self.state.last_buy_price = eth_price
        self.state.equity_peak_usd = max(
            self.state.equity_peak_usd,
            self.state.paper_usdc + self.state.paper_eth * eth_price,
        )

        # Build position
        pos = Position(
            entry_price=signal.entry_price or eth_price,
            size_eth=size_eth,
            size_usdc=trade_usdc,
            stop_loss=signal.stop_loss or (eth_price * 0.97),
            tp1_price=signal.tp1_price or (eth_price * 1.03),
            high_water=eth_price,
            trailing_stop=0.0,
            tp1_done=False,
            opened_at=now,
        )
        self.state.position_entry_price = pos.entry_price
        self.state.position_size_eth = pos.size_eth
        self.state.position_size_usdc = pos.size_usdc
        self.state.position_stop_loss = pos.stop_loss
        self.state.position_tp1_price = pos.tp1_price
        self.state.position_high_water = pos.high_water
        self.state.position_trailing_stop = pos.trailing_stop
        self.state.position_tp1_done = pos.tp1_done
        self.state.position_opened_at = pos.opened_at

        logger.info(
            "BUY  | price=%.4f size_eth=%.4f usdc=%.2f fee=%.2f | "
            "sl=%.4f tp1=%.4f",
            eth_price, size_eth, trade_usdc, fee,
            pos.stop_loss, pos.tp1_price,
        )

    async def _exec_sell_tp1(self, eth_price: float, now: float) -> None:
        """Sell 50% of position at TP1."""
        if self.state.position_size_eth <= 0:
            return

        half_eth = self.state.position_size_eth * 0.5
        gross = half_eth * eth_price
        fee = gross * self.config.fee_pct
        net = gross - fee

        self.state.paper_eth -= half_eth  # remove sold ETH from balance
        self.state.paper_usdc += net
        self.state.position_size_eth = half_eth
        self.state.position_tp1_done = True
        # Update trailing stop to current price - 2*ATR (ATR not available here, use 2%)
        atr_est = eth_price * 0.02
        self.state.position_high_water = eth_price
        self.state.position_trailing_stop = eth_price - 2.0 * atr_est

        logger.info(
            "SELL 50%% TP1 | price=%.4f eth=%.4f net=%.2f fee=%.2f | "
            "remaining_eth=%.4f",
            eth_price, half_eth, net, fee, self.state.position_size_eth,
        )

    async def _exec_sell_full(
        self, signal: BreakoutSignal, eth_price: float, now: float
    ) -> None:
        """Close the entire remaining position."""
        size_eth = self.state.position_size_eth
        if size_eth <= 0:
            return

        gross = size_eth * eth_price
        fee = gross * self.config.fee_pct
        net = gross - fee

        self.state.paper_eth = 0.0
        self.state.paper_usdc += net
        self.state.total_sells += 1
        self.state.last_sell_ts = now

        # Clear position
        self._clear_position()

        pnl = net - self.state.position_size_usdc
        logger.info(
            "SELL FULL (%s) | price=%.4f eth=%.4f net=%.2f fee=%.2f | "
            "pnl=%.2f",
            signal.action.value, eth_price, size_eth, net, fee, pnl,
        )

    def _clear_position(self) -> None:
        self.state.position_entry_price = 0.0
        self.state.position_size_eth = 0.0
        self.state.position_size_usdc = 0.0
        self.state.position_stop_loss = 0.0
        self.state.position_tp1_price = 0.0
        self.state.position_high_water = 0.0
        self.state.position_trailing_stop = 0.0
        self.state.position_tp1_done = False
        self.state.position_opened_at = 0.0

    # ------------------------------------------------------------------
    # Telegram
    # ------------------------------------------------------------------

    async def _notify_status(self, signal: BreakoutSignal, eth_price: float) -> None:
        equity = self.state.paper_usdc + self.state.paper_eth * eth_price
        logger.info(
            "Status | equity=%.2f paper_eth=%.4f paper_usdc=%.2f | "
            "signal=%s %s",
            equity, self.state.paper_eth, self.state.paper_usdc,
            signal.action.value, signal.reason,
        )

    # ------------------------------------------------------------------
    # Continuous loop
    # ------------------------------------------------------------------

    async def run_loop(self, fetch_fn: FetchFn) -> None:
        """Run the bot continuously, sleeping `sleep_interval` between ticks."""
        logger.info(
            "Breakout Hunter starting | capital=$%.0f trade_size=%.0f%% | "
            "state_file=%s",
            self.config.capital_usd,
            self.config.trade_size_pct * 100,
            self.config.state_file,
        )

        async with aiohttp.ClientSession() as session:
            while True:
                try:
                    await self.tick(fetch_fn, session)
                except Exception as e:
                    logger.exception("Tick error: %s", e)

                logger.debug("Sleeping %ds before next tick", self.config.sleep_interval)
                await asyncio.sleep(self.config.sleep_interval)