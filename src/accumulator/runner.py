"""Live runner accumulator: paper & (kelak) live.

Tugas runner:

1. Ambil candle 1H terbaru tiap interval poll (default 1 jam).
2. Panggil ``policy.evaluate()`` dengan state persistent.
3. Eksekusi setiap ``BuyAction`` lewat broker yang sesuai (paper / live).
4. Persist state agar restart tidak reset.
5. Log setiap aksi ke CSV + console.

Mode ``paper``: tidak ada transaksi on-chain. Saldo diubah di
``PaperPortfolio``. Cocok untuk monitoring beberapa minggu sebelum live.

Mode ``live`` (BELUM diimplementasikan di file ini): hook akan
memanggil ``UniswapV3Executor`` yang sudah ada di repo. Sengaja
dibiarkan stub agar tidak ada eksekusi nyata sebelum Anda siap.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import logging
import signal
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

import aiohttp

from src.accumulator.policy import (
    AccumulatorConfig,
    AccumulatorState,
    BuyAction,
    evaluate,
)
from src.accumulator.state_store import (
    PaperPortfolio,
    StoredState,
    load_state,
    save_state,
)
from src.backtest.costs import CostModel
from src.config import Settings, load_settings
from src.data.ohlcv import OHLCVClient
from src.models import Candle

logger = logging.getLogger("accumulator")


@dataclass
class RunnerOptions:
    state_path: Path
    log_path: Path
    poll_seconds: float
    candle_limit: int
    mode: str  # "paper" or "live" (live not implemented)
    start_usdc: float


def _log_action(
    log_path: Path,
    *,
    ts_utc: str,
    mode: str,
    reason: str,
    price: float,
    usd_in: float,
    eth_out: float,
    fee_usd: float,
    eth_balance: float,
    usdc_balance: float,
) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not log_path.exists()
    with log_path.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow([
                "ts_utc", "mode", "reason", "price",
                "usd_in", "eth_out", "fee_usd",
                "eth_balance", "usdc_balance",
            ])
        w.writerow([
            ts_utc, mode, reason, f"{price:.4f}",
            f"{usd_in:.4f}", f"{eth_out:.8f}", f"{fee_usd:.4f}",
            f"{eth_balance:.8f}", f"{usdc_balance:.4f}",
        ])


def _exec_paper(
    actions: List[BuyAction],
    price: float,
    portfolio: PaperPortfolio,
    costs: CostModel,
    log_path: Path,
) -> int:
    """Jalankan aksi di portfolio paper. Return jumlah aksi yang berhasil."""
    n = 0
    for act in actions:
        if act.usd_amount <= 0:
            continue
        gas = costs.gas_usd_per_swap
        if portfolio.usdc < act.usd_amount + gas:
            logger.warning(
                "Skip %s: USDC paper tidak cukup (%.2f < %.2f).",
                act.reason, portfolio.usdc, act.usd_amount + gas,
            )
            continue
        eth_out = costs.buy_eth_out(act.usd_amount, price)
        if eth_out <= 0:
            continue
        portfolio.usdc -= (act.usd_amount + gas)
        portfolio.eth += eth_out
        fee = max(0.0, act.usd_amount - eth_out * price) + gas
        ts_utc = datetime.fromtimestamp(act.ts, tz=timezone.utc).isoformat(timespec="seconds")
        logger.info(
            "[PAPER] %s @ $%.2f | spend $%.2f -> %.6f ETH | fee $%.2f | balance %.6f ETH + $%.2f",
            act.reason, price, act.usd_amount, eth_out, fee,
            portfolio.eth, portfolio.usdc,
        )
        _log_action(
            log_path,
            ts_utc=ts_utc,
            mode="paper",
            reason=act.reason,
            price=price,
            usd_in=act.usd_amount,
            eth_out=eth_out,
            fee_usd=fee,
            eth_balance=portfolio.eth,
            usdc_balance=portfolio.usdc,
        )
        n += 1
    return n


async def _tick(
    session: aiohttp.ClientSession,
    settings: Settings,
    cfg: AccumulatorConfig,
    state: StoredState,
    costs: CostModel,
    opts: RunnerOptions,
) -> None:
    client = OHLCVClient(
        session,
        settings.pool_address,
        settings.ohlcv_provider,
        settings.dexscreener_pair_url,
    )
    candles: List[Candle] = await client.get("1h", limit=opts.candle_limit)
    if not candles:
        logger.warning("Tidak dapat candle 1H.")
        return

    price = float(candles[-1].close)

    # Snapshot equity untuk log
    if state.paper_portfolio is None:
        state.paper_portfolio = PaperPortfolio(eth=0.0, usdc=opts.start_usdc, start_usdc=opts.start_usdc)
        logger.info("Init paper portfolio: $%.0f USDC.", opts.start_usdc)

    portfolio = state.paper_portfolio
    equity = portfolio.equity_usd(price)
    eth_count = portfolio.eth

    actions = evaluate(candles, state.policy_state, cfg, available_usd=portfolio.usdc)
    n_exec = 0
    if actions:
        n_exec = _exec_paper(actions, price, portfolio, costs, opts.log_path)

    save_state(opts.state_path, state)

    logger.info(
        "tick | price=$%.2f | actions=%d/%d | ETH=%.6f USDC=$%.2f equity=$%.2f",
        price, n_exec, len(actions),
        portfolio.eth, portfolio.usdc, portfolio.equity_usd(price),
    )


async def run_loop(
    settings: Settings,
    cfg: AccumulatorConfig,
    opts: RunnerOptions,
) -> None:
    if opts.mode == "live":
        raise NotImplementedError(
            "Mode live BELUM diimplementasikan. Pakai paper dulu untuk validasi."
        )

    costs = CostModel.from_settings(settings)
    state = load_state(opts.state_path) or StoredState(mode=opts.mode)
    if state.mode != opts.mode:
        logger.warning(
            "State file mode=%r tapi runner diminta %r. Akan pakai requested mode.",
            state.mode, opts.mode,
        )
        state.mode = opts.mode

    logger.info(
        "Accumulator dimulai mode=%s | poll=%ss | state=%s | log=%s",
        opts.mode, opts.poll_seconds, opts.state_path, opts.log_path,
    )

    stop = asyncio.Event()

    def _ask_stop(*_):
        logger.info("Sinyal stop diterima — keluar setelah tick selesai.")
        stop.set()

    # Windows tidak support add_signal_handler untuk SIGTERM, jadi guard.
    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        with suppress(NotImplementedError):
            loop.add_signal_handler(sig, _ask_stop)

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        while not stop.is_set():
            try:
                await _tick(session, settings, cfg, state, costs, opts)
            except Exception as e:  # noqa: BLE001
                logger.exception("Tick error: %s", e)
            try:
                await asyncio.wait_for(stop.wait(), timeout=opts.poll_seconds)
            except asyncio.TimeoutError:
                pass

    logger.info("Loop berhenti. Saving state terakhir...")
    save_state(opts.state_path, state)
