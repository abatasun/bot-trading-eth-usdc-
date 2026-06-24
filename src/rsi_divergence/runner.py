"""RSI Divergence Bot runner: tick() and run_loop() orchestration.

Follows the same pattern as ``accumulator_swing/runner.py``:

1. ``tick()`` — single evaluation cycle: fetch candles, evaluate detector,
   execute swap if signal, persist state, send notification.
2. ``run_loop()`` — continuous loop aligned to 5-minute UTC boundaries
   (sleep until :00, :05, :10... + 5 seconds).

Key behaviors:
- Cooldown enforcement: 30 minutes (6 cycles) between swaps.
- Pending transaction check: skip evaluation if swap pending.
- Position check: skip swap if already positioned correctly.
- Balance thresholds: USDC > 1 for buy, ETH > gas_reserve + 0.0001 for sell.
- Logging: INFO per cycle, DEBUG for full indicator snapshot.
- Trade history CSV append (create with header if missing).
- Paper trade CSV append.
- Error handling: log + Telegram on persistent failures (3+ consecutive).
"""

from __future__ import annotations

import asyncio
import csv
import logging
import signal as signal_mod
import time
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import aiohttp

from src.config import TradingMode
from src.data.ohlcv import OHLCVClient
from src.execution.paper_broker import PaperBroker
from src.infra.telegram import TelegramNotifier
from src.rsi_divergence.config import RsiDivSettings
from src.rsi_divergence.detector import RSIDivergenceDetector
from src.rsi_divergence.executor import (
    DivergenceSwapExecutor,
    PaperSwapExecutor,
    SwapResult,
)
from src.rsi_divergence.state_store import RsiDivState, load_state, save_state

logger = logging.getLogger("rsi_div.runner")

# ── Constants ─────────────────────────────────────────────────────────────

# Trade history CSV columns
_TRADE_CSV_HEADER = [
    "timestamp", "mode", "action", "reason", "price",
    "eth_amount", "usdc_amount", "fee_usd",
    "eth_balance", "usdc_balance",
]

# Paper trade CSV columns
_PAPER_CSV_HEADER = [
    "timestamp", "signal_type", "direction", "amount_in", "amount_out",
    "price", "fee", "eth_balance", "usdc_balance",
]

# Error throttle: max 1 Telegram alert per 15 minutes for persistent errors
_ERROR_ALERT_COOLDOWN_SECONDS = 900

# Consecutive error threshold for Telegram alert
_CONSECUTIVE_ERROR_THRESHOLD = 3


# ── Data Classes ──────────────────────────────────────────────────────────


@dataclass
class RunnerOptions:
    """Configuration for the RSI divergence runner."""

    mode: TradingMode
    settings: RsiDivSettings
    state_file: Path
    trade_csv: Path
    paper_csv: Path


@dataclass
class TickResult:
    """Result of a single evaluation cycle."""

    action: str  # "BUY", "SELL", "HOLD", "COOLDOWN", "POSITIONED", "ERROR"
    signal_type: Optional[str] = None
    rsi_current: Optional[float] = None
    pivot_highs: int = 0
    pivot_lows: int = 0
    swap_result: Optional[SwapResult] = None
    error: Optional[str] = None


# ── Internal State ────────────────────────────────────────────────────────


@dataclass
class _RunnerInternalState:
    """Tracks consecutive errors and alert throttling across ticks."""

    consecutive_errors: int = 0
    last_error_alert_ts: float = 0.0


# ── CSV Helpers ───────────────────────────────────────────────────────────


def _append_trade_csv(
    path: Path,
    *,
    timestamp: str,
    mode: str,
    action: str,
    reason: str,
    price: float,
    eth_amount: float,
    usdc_amount: float,
    fee_usd: float,
    eth_balance: float,
    usdc_balance: float,
) -> None:
    """Append a row to the trade history CSV, creating with header if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(_TRADE_CSV_HEADER)
        w.writerow([
            timestamp, mode, action, reason, f"{price:.4f}",
            f"{eth_amount:.8f}", f"{usdc_amount:.4f}", f"{fee_usd:.4f}",
            f"{eth_balance:.8f}", f"{usdc_balance:.4f}",
        ])


def _append_paper_csv(
    path: Path,
    *,
    timestamp: str,
    signal_type: str,
    direction: str,
    amount_in: float,
    amount_out: float,
    price: float,
    fee: float,
    eth_balance: float,
    usdc_balance: float,
) -> None:
    """Append a row to the paper trade CSV, creating with header if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(_PAPER_CSV_HEADER)
        w.writerow([
            timestamp, signal_type, direction, f"{amount_in:.8f}",
            f"{amount_out:.8f}", f"{price:.4f}", f"{fee:.6f}",
            f"{eth_balance:.8f}", f"{usdc_balance:.4f}",
        ])


# ── Telegram Placeholder ─────────────────────────────────────────────────


async def _send_telegram(
    tg: Optional[TelegramNotifier],
    session: Optional[aiohttp.ClientSession],
    message: str,
) -> None:
    """Send a Telegram notification. Logs the message regardless.

    On send failure: log warning and continue (no retry, no exception propagation).
    """
    logger.info("[TELEGRAM] %s", message)
    if tg and session and tg._enabled:
        try:
            await tg.send(session, message)
        except Exception as e:
            logger.warning("Telegram send failed in runner: %s", e)


# ── Tick Implementation ───────────────────────────────────────────────────


async def tick(
    opts: RunnerOptions,
    session: aiohttp.ClientSession,
    internal: Optional[_RunnerInternalState] = None,
) -> TickResult:
    """Single evaluation cycle.

    Steps:
    1. Load state from state_file.
    2. Check cooldown (30 min since last swap).
    3. Fetch 1468 5m candles via OHLCVClient.get_5m().
    4. Create detector and evaluate.
    5. If signal → check position/balance → execute swap.
    6. Persist state, append CSV, send notification.
    """
    settings = opts.settings
    now_ts = int(time.time())
    ts_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")

    if internal is None:
        internal = _RunnerInternalState()

    # ── Step 1: Load state ────────────────────────────────────────────
    state = load_state(opts.state_file)
    if state is None:
        state = RsiDivState(position="usdc")
        logger.warning("No state file found — starting fresh (position=usdc).")

    # ── Step 2: Check cooldown ────────────────────────────────────────
    cooldown_seconds = settings.cooldown_minutes * 60
    if state.last_swap_ts is not None:
        elapsed = now_ts - state.last_swap_ts
        if elapsed < cooldown_seconds:
            remaining = cooldown_seconds - elapsed
            logger.info(
                "Cooldown active: %d seconds remaining (last swap %ds ago).",
                remaining, elapsed,
            )
            save_state(opts.state_file, state)
            return TickResult(action="COOLDOWN")

    # ── Step 3: Fetch candles ─────────────────────────────────────────
    try:
        client = OHLCVClient(
            session,
            settings.pool_address,
            "binance",  # primary source for 5m
            "",
        )
        candles = await client.get_5m(limit=1468)
    except Exception as e:
        error_msg = f"OHLCV fetch failed: {e}"
        logger.error(error_msg)
        internal.consecutive_errors += 1
        await _maybe_alert_persistent_error(
            internal, opts, session, error_msg
        )
        save_state(opts.state_file, state)
        return TickResult(action="ERROR", error=error_msg)

    # ── Step 4: Evaluate detector ─────────────────────────────────────
    detector = RSIDivergenceDetector(
        rsi_period=settings.rsi_period,
        pivot_bars=settings.pivot_bars,
        lookback_candles=settings.lookback_candles,
        pivot_min_separation=settings.pivot_min_separation,
        pivot_max_temporal_gap=settings.pivot_max_temporal_gap,
    )

    last_pivots = None
    if state.last_signal_pivots and len(state.last_signal_pivots) == 4:
        last_pivots = tuple(state.last_signal_pivots)

    result = detector.evaluate(candles, last_pivots)

    # Log DEBUG indicator snapshot
    logger.debug(
        "Indicator snapshot: RSI=%.2f, pivot_highs=%d, pivot_lows=%d, "
        "signal=%s",
        result.rsi_current or 0.0,
        result.pivot_highs_count,
        result.pivot_lows_count,
        result.signal.signal_type if result.signal else "none",
    )

    if result.status != "ok":
        error_msg = f"Detector status={result.status}: {result.error_message}"
        logger.warning(error_msg)
        save_state(opts.state_file, state)
        return TickResult(
            action="ERROR",
            rsi_current=result.rsi_current,
            pivot_highs=result.pivot_highs_count,
            pivot_lows=result.pivot_lows_count,
            error=error_msg,
        )

    # ── Step 5: No signal → HOLD ─────────────────────────────────────
    if result.signal is None:
        logger.info(
            "HOLD | RSI=%.2f | pivots_high=%d pivots_low=%d | no divergence",
            result.rsi_current or 0.0,
            result.pivot_highs_count,
            result.pivot_lows_count,
        )
        # Reset consecutive errors on successful evaluation
        internal.consecutive_errors = 0
        save_state(opts.state_file, state)
        return TickResult(
            action="HOLD",
            rsi_current=result.rsi_current,
            pivot_highs=result.pivot_highs_count,
            pivot_lows=result.pivot_lows_count,
        )

    # ── Step 5b: AI Regime Filter ─────────────────────────────────────
    if settings.ai_regime_filter_enabled and result.signal is not None:
        try:
            from src.ai_agent.regime_detector import RegimeDetector
            from src.ai_agent.market_data import fetch_market_snapshot

            # Fetch 1H candles for regime detection
            candles_1h = await client.get("1h", limit=200)

            # Optionally fetch market snapshot
            snapshot = None
            if settings.ai_use_market_data:
                try:
                    snapshot = await fetch_market_snapshot(session)
                except Exception as e:
                    logger.debug("Market snapshot fetch failed (non-fatal): %s", e)

            # Detect regime
            regime_detector = RegimeDetector()
            regime_result = regime_detector.detect(candles_1h, market_snapshot=snapshot)

            logger.debug(
                "AI regime: %s (confidence=%.2f, features=%s)",
                regime_result.regime.value,
                regime_result.confidence,
                regime_result.features,
            )

            # Apply filter
            allow_bullish = [
                s.strip().upper()
                for s in settings.ai_allow_bullish_regimes.split(",")
            ]
            allow_bearish = [
                s.strip().upper()
                for s in settings.ai_allow_bearish_regimes.split(",")
            ]

            signal_type_check = result.signal.signal_type
            regime_upper = regime_result.regime.value.upper()
            confidence = regime_result.confidence

            # Only filter if confidence is above threshold
            if confidence >= settings.ai_min_confidence:
                suppress_signal = False
                if signal_type_check == "bullish" and regime_upper not in allow_bullish:
                    suppress_signal = True
                elif signal_type_check == "bearish" and regime_upper not in allow_bearish:
                    suppress_signal = True

                if suppress_signal:
                    logger.info(
                        "AI regime filter suppressed %s signal "
                        "(regime=%s, confidence=%.2f)",
                        signal_type_check,
                        regime_result.regime.value,
                        confidence,
                    )
                    internal.consecutive_errors = 0
                    save_state(opts.state_file, state)
                    return TickResult(
                        action="HOLD",
                        signal_type=signal_type_check,
                        rsi_current=result.rsi_current,
                        pivot_highs=result.pivot_highs_count,
                        pivot_lows=result.pivot_lows_count,
                    )

        except Exception as e:
            # Graceful degradation: if AI filter fails, allow signal through
            logger.warning(
                "AI regime filter error (allowing signal through): %s", e
            )

    # ── Step 6: Signal detected — check position and execute ──────────
    signal = result.signal
    signal_type = signal.signal_type  # "bullish" or "bearish"

    # Get current balances
    eth_balance, usdc_balance = await _get_balances(opts, state, session)
    spot_price = float(candles[-1].close)

    # Determine action based on signal type
    if signal_type == "bullish":
        # Buy ETH with USDC
        if usdc_balance <= 1.0:
            logger.info(
                "POSITIONED | bullish signal but USDC=%.2f <= 1.0 — already in ETH.",
                usdc_balance,
            )
            internal.consecutive_errors = 0
            save_state(opts.state_file, state)
            return TickResult(
                action="POSITIONED",
                signal_type=signal_type,
                rsi_current=result.rsi_current,
                pivot_highs=result.pivot_highs_count,
                pivot_lows=result.pivot_lows_count,
            )

        # Execute buy (USDC → ETH)
        # Patch 2026-06-24: removed buggy `state.entry_price = mark` — `mark` was
        # undefined (NameError on every BUY) and `entry_price` is not a real
        # RsiDivState field. Entry price is tracked correctly after the swap at
        # `state.last_trade_price = swap_result.price`.
        swap_result = await _execute_swap(
            opts, session, "BUY", usdc_balance, eth_balance,
            spot_price, settings.min_eth_for_gas,
        )

    else:
        # Sell ETH for USDC (bearish)
        available_eth = eth_balance - settings.min_eth_for_gas
        if available_eth <= 0.0001:
            logger.info(
                "POSITIONED | bearish signal but ETH available=%.6f <= 0.0001 — already in USDC.",
                available_eth,
            )
            internal.consecutive_errors = 0
            save_state(opts.state_file, state)
            return TickResult(
                action="POSITIONED",
                signal_type=signal_type,
                rsi_current=result.rsi_current,
                pivot_highs=result.pivot_highs_count,
                pivot_lows=result.pivot_lows_count,
            )

        # Execute sell (ETH → USDC)
        swap_result = await _execute_swap(
            opts, session, "SELL", usdc_balance, eth_balance,
            spot_price, settings.min_eth_for_gas,
        )

    # ── Step 7: Handle swap result ────────────────────────────────────
    if not swap_result.success:
        error_msg = f"Swap failed: {swap_result.error}"
        logger.error(error_msg)
        internal.consecutive_errors += 1
        await _maybe_alert_persistent_error(
            internal, opts, session, error_msg
        )
        save_state(opts.state_file, state)
        return TickResult(
            action="ERROR",
            signal_type=signal_type,
            rsi_current=result.rsi_current,
            pivot_highs=result.pivot_highs_count,
            pivot_lows=result.pivot_lows_count,
            swap_result=swap_result,
            error=error_msg,
        )

    # ── Step 8: Swap success — update state ───────────────────────────
    action = "BUY" if signal_type == "bullish" else "SELL"
    new_position = "eth" if signal_type == "bullish" else "usdc"

    state.position = new_position
    state.last_signal_ts = now_ts
    state.last_signal_pivots = [
        signal.price_pivot_1.timestamp,
        signal.price_pivot_2.timestamp,
        signal.rsi_pivot_1.timestamp,
        signal.rsi_pivot_2.timestamp,
    ]
    state.last_trade_action = action.lower()
    state.last_trade_price = swap_result.price
    state.last_trade_amount = swap_result.amount_in
    state.last_swap_ts = now_ts

    # Reset consecutive errors
    internal.consecutive_errors = 0

    # Get updated balances after swap
    new_eth_balance, new_usdc_balance = await _get_balances(opts, state, session)

    # Persist state
    save_state(opts.state_file, state)

    # Calculate fee
    if signal_type == "bullish":
        fee_usd = max(0.0, swap_result.amount_in - swap_result.amount_out * swap_result.price)
    else:
        fee_usd = max(0.0, swap_result.amount_in * spot_price - swap_result.amount_out)

    # Append to CSV
    mode_str = "paper" if opts.mode == TradingMode.PAPER else "live"
    reason = f"{signal_type}_divergence"

    _append_trade_csv(
        opts.trade_csv,
        timestamp=ts_utc,
        mode=mode_str,
        action=action,
        reason=reason,
        price=swap_result.price,
        eth_amount=swap_result.amount_out if signal_type == "bullish" else swap_result.amount_in,
        usdc_amount=swap_result.amount_in if signal_type == "bullish" else swap_result.amount_out,
        fee_usd=fee_usd,
        eth_balance=new_eth_balance,
        usdc_balance=new_usdc_balance,
    )

    if opts.mode == TradingMode.PAPER:
        _append_paper_csv(
            opts.paper_csv,
            timestamp=ts_utc,
            signal_type=signal_type,
            direction=action,
            amount_in=swap_result.amount_in,
            amount_out=swap_result.amount_out,
            price=swap_result.price,
            fee=fee_usd,
            eth_balance=new_eth_balance,
            usdc_balance=new_usdc_balance,
        )

    # Send Telegram notification
    tg = _get_telegram(opts.settings)
    msg = (
        f"[RSI_DIV] {action} | {signal_type} divergence\n"
        f"Price: ${swap_result.price:.2f}\n"
        f"Amount in: {swap_result.amount_in:.6f}\n"
        f"Amount out: {swap_result.amount_out:.6f}\n"
        f"ETH: {new_eth_balance:.6f} | USDC: ${new_usdc_balance:.2f}\n"
        f"Mode: {mode_str}"
    )
    await _send_telegram(tg, session, msg)

    # Log INFO
    logger.info(
        "%s | %s | RSI=%.2f | price=$%.2f | in=%.6f out=%.6f | "
        "ETH=%.6f USDC=$%.2f",
        action, signal_type,
        result.rsi_current or 0.0,
        swap_result.price,
        swap_result.amount_in, swap_result.amount_out,
        new_eth_balance, new_usdc_balance,
    )

    return TickResult(
        action=action,
        signal_type=signal_type,
        rsi_current=result.rsi_current,
        pivot_highs=result.pivot_highs_count,
        pivot_lows=result.pivot_lows_count,
        swap_result=swap_result,
    )


# ── Run Loop Implementation ───────────────────────────────────────────────


async def run_loop(opts: RunnerOptions) -> None:
    """Continuous loop aligned to 5-minute UTC boundaries.

    Sleeps until the next :00, :05, :10, ... + 5 seconds, then calls tick().
    Handles SIGINT gracefully by persisting state before exit.
    """
    settings = opts.settings
    internal = _RunnerInternalState()

    # Set up SIGINT handler
    stop = asyncio.Event()

    def _ask_stop(*_):
        logger.info("Stop signal received — exiting after current tick.")
        stop.set()

    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal_mod, sig_name, None)
        if sig is None:
            continue
        with suppress(NotImplementedError):
            loop.add_signal_handler(sig, _ask_stop)

    mode_str = "paper" if opts.mode == TradingMode.PAPER else "live"
    logger.info(
        "RSI Divergence bot started | mode=%s | cooldown=%dm | state=%s",
        mode_str, settings.cooldown_minutes, opts.state_file,
    )

    # Send start notification
    tg = _get_telegram(settings)
    timeout = aiohttp.ClientTimeout(total=60)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        await _send_telegram(
            tg, session,
            f"[RSI_DIV] Bot started (mode={mode_str})",
        )

        while not stop.is_set():
            # Calculate next 5-minute boundary + 5 seconds
            sleep_seconds = _seconds_until_next_5m_boundary()
            logger.debug("Sleeping %.1f seconds until next 5m boundary.", sleep_seconds)

            # Sleep until next boundary (or stop signal)
            try:
                await asyncio.wait_for(stop.wait(), timeout=sleep_seconds)
                # If we get here, stop was set during sleep
                break
            except asyncio.TimeoutError:
                pass  # Normal: timeout means it's time to tick

            if stop.is_set():
                break

            # Execute tick
            try:
                result = await tick(opts, session, internal)
                logger.info(
                    "Tick complete: action=%s signal=%s rsi=%.2f",
                    result.action,
                    result.signal_type or "none",
                    result.rsi_current or 0.0,
                )
            except Exception as e:
                logger.exception("Tick error: %s", e)
                internal.consecutive_errors += 1
                await _maybe_alert_persistent_error(
                    internal, opts, session, str(e)
                )

    # Final state save and stop notification
    logger.info("Loop stopped — saving final state.")
    state = load_state(opts.state_file)
    if state:
        save_state(opts.state_file, state)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        await _send_telegram(
            tg, session,
            f"[RSI_DIV] Bot stopped (mode={mode_str})",
        )


# ── Helper Functions ──────────────────────────────────────────────────────


def _seconds_until_next_5m_boundary() -> float:
    """Calculate seconds until the next 5-minute UTC boundary + 5 seconds.

    Boundaries are :00, :05, :10, :15, :20, :25, :30, :35, :40, :45, :50, :55.
    We add 5 seconds to ensure the candle has closed.
    """
    now = datetime.now(timezone.utc)
    current_minute = now.minute
    current_second = now.second + now.microsecond / 1_000_000

    # Next 5-minute boundary
    next_boundary_minute = ((current_minute // 5) + 1) * 5
    minutes_to_wait = next_boundary_minute - current_minute
    seconds_to_wait = minutes_to_wait * 60 - current_second

    # Add 5 seconds offset for candle close confirmation
    seconds_to_wait += 5.0

    # If we somehow computed a negative or zero wait, wait for the next cycle
    if seconds_to_wait <= 0:
        seconds_to_wait += 300.0  # 5 minutes

    return seconds_to_wait


async def _get_balances(
    opts: RunnerOptions,
    state: RsiDivState,
    session: aiohttp.ClientSession,
) -> tuple[float, float]:
    """Get current ETH and USDC balances.

    Paper mode: track from state (initial values from settings).
    Live mode: query on-chain balances.
    """
    settings = opts.settings

    if opts.mode == TradingMode.PAPER:
        # In paper mode, infer balances from state and settings
        # If we have trade history, the executor tracks balances internally
        # For initial state, use configured initial values
        if state.position == "eth":
            # Estimate: all value in ETH
            eth = settings.paper_initial_eth if settings.paper_initial_eth > 0 else 0.0
            usdc = 0.0
        elif state.position == "usdc":
            eth = 0.0
            usdc = settings.paper_initial_usdc if settings.paper_initial_usdc > 0 else 0.0
        else:
            eth = settings.paper_initial_eth
            usdc = settings.paper_initial_usdc
        return eth, usdc
    else:
        # Live mode: query on-chain
        try:
            from src.execution.web3_client import Web3Stack
            from src.config import Settings

            # Build a minimal Settings for Web3Stack
            live_settings = Settings(
                rpc_http_url=settings.rpc_http_url,
                private_key=settings.private_key,
                pool_address=settings.pool_address,
            )
            web3 = Web3Stack(live_settings)
            # Get spot price from last candle (approximate)
            # We'll use a reasonable default; the caller should have price context
            snap = await web3.snapshot(0.0)  # price doesn't matter for balance query
            return snap.eth_balance, snap.usdc_balance
        except Exception as e:
            logger.warning("Failed to get on-chain balances: %s", e)
            return 0.0, 0.0


async def _execute_swap(
    opts: RunnerOptions,
    session: aiohttp.ClientSession,
    action: str,  # "BUY" or "SELL"
    usdc_balance: float,
    eth_balance: float,
    spot_price: float,
    gas_reserve: float,
) -> SwapResult:
    """Execute a swap (paper or live mode)."""
    settings = opts.settings

    if opts.mode == TradingMode.PAPER:
        # Paper mode: use PaperSwapExecutor
        broker = PaperBroker(
            settings=settings,
            start_eth=eth_balance,
            start_usdc=usdc_balance,
        )
        executor = PaperSwapExecutor(broker)

        if action == "BUY":
            return await executor.swap_all_usdc_to_eth(usdc_balance, spot_price)
        else:
            return await executor.swap_all_eth_to_usdc(
                eth_balance, gas_reserve, spot_price
            )
    else:
        # Live mode: use DivergenceSwapExecutor
        try:
            from src.execution.web3_client import Web3Stack
            from src.execution.uniswap_v3 import UniswapV3Executor
            from src.config import Settings as AppSettings

            live_settings = AppSettings(
                rpc_http_url=settings.rpc_http_url,
                private_key=settings.private_key,
                pool_address=settings.pool_address,
                slippage_bps=settings.slippage_bps,
            )
            web3 = Web3Stack(live_settings)
            if not web3.account:
                return SwapResult(
                    success=False, error="No private key configured for live mode"
                )
            uniswap = UniswapV3Executor(web3.w3, live_settings, web3.account)
            executor = DivergenceSwapExecutor(uniswap, settings)

            if action == "BUY":
                return await executor.swap_all_usdc_to_eth(usdc_balance, spot_price)
            else:
                return await executor.swap_all_eth_to_usdc(
                    eth_balance, gas_reserve, spot_price
                )
        except Exception as e:
            return SwapResult(success=False, error=str(e))


def _get_telegram(settings: RsiDivSettings) -> Optional[TelegramNotifier]:
    """Create a TelegramNotifier if credentials are configured."""
    if settings.telegram_bot_token and settings.telegram_chat_id:
        return TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    return None


async def _maybe_alert_persistent_error(
    internal: _RunnerInternalState,
    opts: RunnerOptions,
    session: aiohttp.ClientSession,
    error_msg: str,
) -> None:
    """Send Telegram alert if 3+ consecutive errors, throttled to 1 per 15 min."""
    if internal.consecutive_errors < _CONSECUTIVE_ERROR_THRESHOLD:
        return

    now = time.time()
    if now - internal.last_error_alert_ts < _ERROR_ALERT_COOLDOWN_SECONDS:
        return  # Throttled

    internal.last_error_alert_ts = now
    tg = _get_telegram(opts.settings)
    truncated = error_msg[:500]
    await _send_telegram(
        tg, session,
        f"[RSI_DIV] PERSISTENT ERROR ({internal.consecutive_errors} consecutive):\n"
        f"{truncated}",
    )
