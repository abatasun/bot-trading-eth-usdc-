"""Paper runner untuk scalp-accumulator.

Loop async: fetch candle 5m, evaluate, execute paper, persist state.
Poll setiap 5 menit (sesuai TF scalp).
"""

from __future__ import annotations

import asyncio
import csv
import logging
import signal
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import aiohttp

from src.accumulator_scalp.policy import (
    ScalpAction,
    ScalpDecision,
    ScalpPolicyConfig,
    ScalpPolicyState,
    commit,
    evaluate,
)
from src.accumulator_scalp.state_store import (
    ScalpPaperPortfolio,
    StoredScalpState,
    load_state,
    save_state,
)
from src.backtest.costs import CostModel
from src.config import Settings
from src.data.ohlcv import OHLCVClient
from src.infra.telegram import TelegramNotifier

logger = logging.getLogger("scalp.runner")


@dataclass
class ScalpRunnerOptions:
    state_path: Path
    log_path: Path
    poll_seconds: float
    candle_limit: int
    mode: str
    start_eth: float = 0.0
    start_usdc: float = 0.0


def _log_action(log_path: Path, **kwargs) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not log_path.exists()
    with log_path.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow([
                "ts_utc", "mode", "action", "reason", "price",
                "eth_delta", "usdc_delta", "fee_usd",
                "eth_balance", "usdc_balance", "equity_usd",
            ])
        w.writerow([
            kwargs.get("ts_utc", ""),
            kwargs.get("mode", "paper"),
            kwargs.get("action", ""),
            kwargs.get("reason", ""),
            f"{kwargs.get('price', 0):.4f}",
            f"{kwargs.get('eth_delta', 0):+.8f}",
            f"{kwargs.get('usdc_delta', 0):+.4f}",
            f"{kwargs.get('fee_usd', 0):.4f}",
            f"{kwargs.get('eth_balance', 0):.8f}",
            f"{kwargs.get('usdc_balance', 0):.4f}",
            f"{kwargs.get('equity_usd', 0):.4f}",
        ])


async def _tick(
    session: aiohttp.ClientSession,
    settings: Settings,
    cfg: ScalpPolicyConfig,
    state: StoredScalpState,
    costs: CostModel,
    opts: ScalpRunnerOptions,
    tg: Optional[TelegramNotifier] = None,
) -> None:
    client = OHLCVClient(
        session,
        settings.pool_address,
        settings.ohlcv_provider,
        settings.dexscreener_pair_url,
    )
    # Fetch 5m candles (atau sesuai scalp_timeframe)
    tf = settings.scalp_timeframe
    candles = await client.get(tf, limit=opts.candle_limit)
    if not candles:
        logger.warning("Tidak dapat candle %s.", tf)
        return

    price = float(candles[-1].close)

    if state.paper_portfolio is None:
        state.paper_portfolio = ScalpPaperPortfolio(
            eth=opts.start_eth,
            usdc=opts.start_usdc,
            start_eth=opts.start_eth,
            start_usdc=opts.start_usdc,
        )
        logger.info("Init scalp paper: %.6f ETH + $%.0f", opts.start_eth, opts.start_usdc)

    eth = state.paper_portfolio.eth
    usdc = state.paper_portfolio.usdc
    equity = state.paper_portfolio.equity_usd(price)

    decision = evaluate(
        candles, state.policy_state, cfg,
        eth_balance=eth, usdc_balance=usdc,
        equity_usd=equity, cost_pct=costs.total_swap_cost_pct,
    )

    executed = False
    ts_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")

    if decision.action == ScalpAction.SELL:
        eth_to_sell = decision.eth_amount
        if eth_to_sell > 0 and state.paper_portfolio.eth >= eth_to_sell:
            proceeds = costs.sell_usdc_out(eth_to_sell, price)
            gas = costs.gas_usd_per_swap
            if proceeds > gas:
                fee_usd = max(0.0, eth_to_sell * price - proceeds) + gas
                state.paper_portfolio.eth -= eth_to_sell
                state.paper_portfolio.usdc += proceeds - gas
                executed = True
                _log_action(opts.log_path, ts_utc=ts_utc, mode="paper",
                            action="SELL", reason=decision.reason, price=price,
                            eth_delta=-eth_to_sell, usdc_delta=proceeds - gas,
                            fee_usd=fee_usd, eth_balance=state.paper_portfolio.eth,
                            usdc_balance=state.paper_portfolio.usdc,
                            equity_usd=state.paper_portfolio.equity_usd(price))
                logger.info("[SCALP] SELL %.6f ETH @ $%.2f", eth_to_sell, price)
                if tg and session:
                    await tg.sell(session,
                        f"[SCALP] SELL {eth_to_sell:.4f} ETH @ ${price:.2f}\n"
                        f"balance: {state.paper_portfolio.eth:.4f} ETH + ${state.paper_portfolio.usdc:.2f}")

    elif decision.action == ScalpAction.BUY:
        usd_to_spend = decision.usdc_amount
        gas = costs.gas_usd_per_swap
        if usd_to_spend > 0 and state.paper_portfolio.usdc >= usd_to_spend + gas:
            eth_out = costs.buy_eth_out(usd_to_spend, price)
            if eth_out > 0:
                fee_usd = max(0.0, usd_to_spend - eth_out * price) + gas
                state.paper_portfolio.eth += eth_out
                state.paper_portfolio.usdc -= (usd_to_spend + gas)
                executed = True
                _log_action(opts.log_path, ts_utc=ts_utc, mode="paper",
                            action="BUY", reason=decision.reason, price=price,
                            eth_delta=eth_out, usdc_delta=-usd_to_spend,
                            fee_usd=fee_usd, eth_balance=state.paper_portfolio.eth,
                            usdc_balance=state.paper_portfolio.usdc,
                            equity_usd=state.paper_portfolio.equity_usd(price))
                logger.info("[SCALP] BUY $%.2f -> %.6f ETH @ $%.2f", usd_to_spend, eth_out, price)
                if tg and session:
                    await tg.buy(session,
                        f"[SCALP] BUY ${usd_to_spend:.2f} -> {eth_out:.4f} ETH @ ${price:.2f}\n"
                        f"balance: {state.paper_portfolio.eth:.4f} ETH + ${state.paper_portfolio.usdc:.2f}")

    if executed:
        commit(decision, state.policy_state)

    save_state(opts.state_path, state)

    bal_eth = state.paper_portfolio.eth
    bal_usdc = state.paper_portfolio.usdc
    logger.info(
        "tick | px=$%.2f | %-25s | %s ETH=%.6f USDC=$%.2f eq=$%.2f",
        price, decision.reason[:25],
        "EXEC" if executed else "----",
        bal_eth, bal_usdc, bal_eth * price + bal_usdc,
    )


async def run_loop(settings: Settings, cfg: ScalpPolicyConfig, opts: ScalpRunnerOptions) -> None:
    costs = CostModel.from_settings(settings)
    state = load_state(opts.state_path) or StoredScalpState(mode=opts.mode)

    tg = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    if tg._enabled:
        logger.info("Telegram notifications enabled.")

    logger.info(
        "Scalp accumulator dimulai mode=%s | poll=%ss | tf=%s | state=%s",
        opts.mode, opts.poll_seconds, settings.scalp_timeframe, opts.state_path,
    )

    stop = asyncio.Event()

    def _ask_stop(*_):
        stop.set()

    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        with suppress(NotImplementedError):
            loop.add_signal_handler(sig, _ask_stop)

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        if tg._enabled:
            await tg.info(session, f"Scalp bot started (paper, poll={opts.poll_seconds:.0f}s)")
        while not stop.is_set():
            try:
                await _tick(session, settings, cfg, state, costs, opts, tg=tg)
            except Exception as e:
                logger.exception("Scalp tick error: %s", e)
            try:
                await asyncio.wait_for(stop.wait(), timeout=opts.poll_seconds)
            except asyncio.TimeoutError:
                pass

    save_state(opts.state_path, state)
    logger.info("Scalp loop stopped.")
