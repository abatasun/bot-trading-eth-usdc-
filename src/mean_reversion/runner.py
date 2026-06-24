"""Mean Reversion (Bollinger Bands) Paper Trading Runner.

Simplified runner for paper trading the mean reversion strategy:
- Fetches 5m candles every 5 minutes (aligned to UTC boundaries)
- Computes Bollinger Bands and RSI on the latest data
- Checks entry/exit conditions using best config from backtest
- Executes paper trades (simulated, no on-chain)
- Persists state to logs/mean_reversion_state.json
- Logs trades to logs/mean_reversion_paper.csv
- Sends Telegram notifications on trades
"""

from __future__ import annotations

import asyncio
import csv
import json
import logging
import os
import signal as signal_mod
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import aiohttp
import numpy as np

from src.data.ohlcv import OHLCVClient
from src.indicators.technical import bollinger, rsi
from src.infra.telegram import TelegramNotifier
from src.models import Candle

logger = logging.getLogger("mean_rev.runner")

# ── Strategy Config (best params from backtest) ───────────────────────────

BB_PERIOD = 20
BB_STD_MULT = 3.0
RSI_PERIOD = 14
RSI_BUY_MAX = 40.0
RSI_SELL_MIN = 60.0
STOP_LOSS_PCT = 1.5
MIN_BAND_WIDTH_PCT = 2.0
FEE_PCT = 0.003
SLIPPAGE_PCT = 0.002
CANDLE_LIMIT = 200  # enough for BB(20) + RSI(14) + buffer

# ── File Paths ────────────────────────────────────────────────────────────

STATE_FILE = Path("logs/mean_reversion_state.json")
PAPER_CSV = Path("logs/mean_reversion_paper.csv")

# ── Paper CSV Header ──────────────────────────────────────────────────────

_PAPER_CSV_HEADER = [
    "timestamp", "action", "price", "effective_price", "reason",
    "eth_amount", "usdc_amount", "pnl_pct",
    "eth_balance", "usdc_balance", "total_trades", "total_pnl_pct",
]


# ── State ─────────────────────────────────────────────────────────────────


@dataclass
class MeanRevState:
    """Paper trading state persisted to JSON."""

    position: str = "usdc"  # "usdc", "long", "short"
    entry_price: float = 0.0
    entry_ts: int = 0
    usdc_balance: float = 10000.0
    eth_balance: float = 0.0
    total_trades: int = 0
    total_pnl_pct: float = 0.0
    updated_at: str = ""


def _load_state() -> MeanRevState:
    """Load state from JSON file, or return fresh state."""
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            return MeanRevState(**data)
        except Exception as e:
            logger.warning("Failed to load state: %s — starting fresh", e)
    return MeanRevState()


def _save_state(state: MeanRevState) -> None:
    """Persist state to JSON file."""
    state.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(
        json.dumps(asdict(state), indent=2),
        encoding="utf-8",
    )


# ── CSV Logging ───────────────────────────────────────────────────────────


def _append_csv(
    action: str,
    price: float,
    effective_price: float,
    reason: str,
    eth_amount: float,
    usdc_amount: float,
    pnl_pct: float,
    state: MeanRevState,
) -> None:
    """Append a trade row to the paper CSV."""
    PAPER_CSV.parent.mkdir(parents=True, exist_ok=True)
    new_file = not PAPER_CSV.exists()
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with PAPER_CSV.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(_PAPER_CSV_HEADER)
        w.writerow([
            ts, action, f"{price:.4f}", f"{effective_price:.4f}", reason,
            f"{eth_amount:.8f}", f"{usdc_amount:.4f}", f"{pnl_pct:.4f}",
            f"{state.eth_balance:.8f}", f"{state.usdc_balance:.4f}",
            state.total_trades, f"{state.total_pnl_pct:.4f}",
        ])


# ── Telegram ──────────────────────────────────────────────────────────────


def _build_telegram() -> TelegramNotifier:
    """Build TelegramNotifier from env vars."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
    return TelegramNotifier(token, chat_id)


async def _send_telegram(
    tg: TelegramNotifier,
    session: aiohttp.ClientSession,
    message: str,
) -> None:
    """Send Telegram notification, log regardless."""
    logger.info("[TELEGRAM] %s", message)
    if tg._enabled:
        try:
            await tg.send(session, message)
        except Exception as e:
            logger.warning("Telegram send failed: %s", e)


# ── Trade Execution (Paper) ───────────────────────────────────────────────


def _enter_long(state: MeanRevState, price: float) -> str:
    """Enter long position (buy ETH with USDC)."""
    eff_price = price * (1 + FEE_PCT + SLIPPAGE_PCT)
    eth_amount = state.usdc_balance / eff_price
    state.eth_balance = eth_amount
    state.usdc_balance = 0.0
    state.entry_price = eff_price
    state.entry_ts = int(time.time())
    state.position = "long"
    _append_csv("BUY", price, eff_price, "lower_band+rsi", eth_amount, 0.0, 0.0, state)
    return "BUY"


def _exit_long(state: MeanRevState, price: float, reason: str) -> str:
    """Exit long position (sell ETH for USDC)."""
    eff_price = price * (1 - FEE_PCT - SLIPPAGE_PCT)
    usdc_out = state.eth_balance * eff_price
    pnl_pct = (eff_price - state.entry_price) / state.entry_price * 100
    state.usdc_balance = usdc_out
    eth_sold = state.eth_balance
    state.eth_balance = 0.0
    state.position = "usdc"
    state.total_trades += 1
    state.total_pnl_pct += pnl_pct
    state.entry_price = 0.0
    state.entry_ts = 0
    _append_csv(
        "SELL", price, eff_price, reason,
        0.0, usdc_out, pnl_pct, state,
    )
    return f"SELL({reason}) pnl={pnl_pct:+.2f}%"


def _enter_short(state: MeanRevState, price: float) -> str:
    """Enter short position (sell ETH / borrow — simulated)."""
    eff_price = price * (1 - FEE_PCT - SLIPPAGE_PCT)
    # In paper mode, simulate short by tracking notional
    eth_amount = state.usdc_balance / price  # notional size
    state.eth_balance = eth_amount  # track notional
    state.usdc_balance = 0.0
    state.entry_price = eff_price
    state.entry_ts = int(time.time())
    state.position = "short"
    _append_csv("SHORT", price, eff_price, "upper_band+rsi", eth_amount, 0.0, 0.0, state)
    return "SHORT"


def _exit_short(state: MeanRevState, price: float, reason: str) -> str:
    """Exit short position (buy back — simulated)."""
    eff_price = price * (1 + FEE_PCT + SLIPPAGE_PCT)
    # PnL for short: entry - exit
    pnl_pct = (state.entry_price - eff_price) / state.entry_price * 100
    # Recover USDC: original notional * (1 + pnl)
    original_usdc = state.eth_balance * state.entry_price
    usdc_out = original_usdc * (1 + pnl_pct / 100)
    state.usdc_balance = usdc_out
    state.eth_balance = 0.0
    state.position = "usdc"
    state.total_trades += 1
    state.total_pnl_pct += pnl_pct
    state.entry_price = 0.0
    state.entry_ts = 0
    _append_csv(
        "COVER", price, eff_price, reason,
        0.0, usdc_out, pnl_pct, state,
    )
    return f"COVER({reason}) pnl={pnl_pct:+.2f}%"


# ── Tick (Single Evaluation Cycle) ────────────────────────────────────────


async def tick(session: aiohttp.ClientSession, state: MeanRevState) -> str:
    """Single evaluation cycle. Returns action taken."""
    # Fetch candles
    client = OHLCVClient(session, "0xd0b53D9277642d899DF5C87A3966A349A798F224", "binance", "")
    candles = await client.get_5m(limit=CANDLE_LIMIT)

    closes = np.array([c.close for c in candles])
    highs = np.array([c.high for c in candles])
    lows = np.array([c.low for c in candles])

    # Compute indicators
    lower, middle, upper = bollinger(closes, period=BB_PERIOD, k=BB_STD_MULT)
    rsi_values = rsi(closes, period=RSI_PERIOD)

    current_price = closes[-1]
    current_rsi = rsi_values[-1] if not np.isnan(rsi_values[-1]) else 50.0
    current_lower = lower[-1]
    current_upper = upper[-1]
    current_middle = middle[-1]

    # Band width check
    band_width_pct = (
        (current_upper - current_lower) / current_middle * 100
        if current_middle > 0
        else 0
    )

    action = "HOLD"

    # ── Exit logic (if in position) ───────────────────────────────────
    if state.position == "long":
        sl_price = state.entry_price * (1 - STOP_LOSS_PCT / 100)
        if current_price <= sl_price:
            action = _exit_long(state, sl_price, "stop_loss")
        elif current_price >= current_upper:
            action = _exit_long(state, current_price, "upper_band")

    elif state.position == "short":
        sl_price = state.entry_price * (1 + STOP_LOSS_PCT / 100)
        if current_price >= sl_price:
            action = _exit_short(state, sl_price, "stop_loss")
        elif current_price <= current_lower:
            action = _exit_short(state, current_price, "lower_band")

    # ── Entry logic (if not in position) ──────────────────────────────
    elif state.position == "usdc":
        if band_width_pct >= MIN_BAND_WIDTH_PCT:
            # Buy signal: price at lower band + RSI oversold
            if current_price <= current_lower and current_rsi <= RSI_BUY_MAX:
                action = _enter_long(state, current_price)
            # Sell signal: price at upper band + RSI overbought
            elif current_price >= current_upper and current_rsi >= RSI_SELL_MIN:
                action = _enter_short(state, current_price)

    # Log
    logger.info(
        "%s | price=$%.2f | RSI=%.1f | BB=[%.2f, %.2f, %.2f] | BW=%.2f%% | pos=%s | bal=$%.2f",
        action, current_price, current_rsi,
        current_lower, current_middle, current_upper,
        band_width_pct, state.position,
        state.usdc_balance + state.eth_balance * current_price,
    )

    # Save state
    _save_state(state)

    return action


# ── Time Alignment ────────────────────────────────────────────────────────


def _seconds_until_next_5m() -> float:
    """Seconds until next 5-minute UTC boundary + 5s offset."""
    now = time.time()
    # Next 5-min boundary
    interval = 300  # 5 minutes
    next_boundary = (int(now) // interval + 1) * interval
    # Add 5 seconds offset to let candle close
    return (next_boundary + 5) - now


# ── Run Loop ──────────────────────────────────────────────────────────────


async def run_loop() -> None:
    """Continuous loop aligned to 5-minute UTC boundaries."""
    state = _load_state()
    tg = _build_telegram()

    # Estimate current equity
    equity_est = state.usdc_balance + state.eth_balance * 2500  # rough estimate
    logger.info(
        "Mean Reversion bot started | pos=%s | balance≈$%.2f | trades=%d | pnl=%.2f%%",
        state.position, equity_est, state.total_trades, state.total_pnl_pct,
    )

    # Graceful shutdown
    shutdown = asyncio.Event()

    def _handle_signal(*_):
        logger.info("Shutdown signal received — stopping after current tick.")
        shutdown.set()

    for sig in (signal_mod.SIGINT, signal_mod.SIGTERM):
        try:
            asyncio.get_event_loop().add_signal_handler(sig, _handle_signal)
        except (NotImplementedError, RuntimeError):
            # Windows doesn't support add_signal_handler
            signal_mod.signal(sig, _handle_signal)

    async with aiohttp.ClientSession() as session:
        # Send startup notification
        await _send_telegram(
            tg, session,
            f"🟢 Mean Reversion bot started\n"
            f"Position: {state.position}\n"
            f"Balance: ${equity_est:.2f}\n"
            f"Trades: {state.total_trades} | PnL: {state.total_pnl_pct:+.2f}%",
        )

        while not shutdown.is_set():
            # Sleep until next 5-min boundary
            sleep_sec = _seconds_until_next_5m()
            logger.debug("Sleeping %.1f seconds until next tick...", sleep_sec)

            # Use wait with timeout for graceful shutdown
            try:
                await asyncio.wait_for(shutdown.wait(), timeout=sleep_sec)
                break  # shutdown was set
            except asyncio.TimeoutError:
                pass  # normal — time to tick

            try:
                action = await tick(session, state)

                # Send Telegram on trades (not HOLD)
                if action != "HOLD":
                    price_est = state.usdc_balance if state.position == "usdc" else 0
                    await _send_telegram(
                        tg, session,
                        f"📊 Mean Rev | {action}\n"
                        f"Position: {state.position}\n"
                        f"USDC: ${state.usdc_balance:.2f} | ETH: {state.eth_balance:.6f}\n"
                        f"Trades: {state.total_trades} | Total PnL: {state.total_pnl_pct:+.2f}%",
                    )

            except Exception as e:
                logger.error("Tick error: %s", e, exc_info=True)
                await _send_telegram(tg, session, f"⚠️ Mean Rev tick error: {e}")

        # Shutdown message
        await _send_telegram(tg, session, "🔴 Mean Reversion bot stopped.")
        logger.info("Mean Reversion bot stopped.")
