"""ML Scalper continuous loop — runs tick every hour (1h candles).

Usage:
    python ml_scalper_loop.py

Paper mode: simulates trades with hardcoded initial balances.
Live mode: executes real Binance spot market orders, reads real balances.

Designed to be started by START_BOT.bat or run standalone.
Aligns to 1-hour candle boundaries for consistency with model timeframe.
"""
import asyncio
import logging
import os
import signal
import sys
import time
from datetime import datetime, timezone
from typing import Optional, Tuple

import aiohttp
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("ml_scalper.loop")

POLL_SECONDS = 900  # 15 minutes  # 1 hour (matches 1h candle timeframe)
RUNNING = True

# Telegram alert for trades
_TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
_TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID", "")


async def _send_tg_alert(msg: str) -> None:
    """Send trade alert to Telegram."""
    if not _TG_TOKEN or not _TG_CHAT:
        return
    url = f"https://api.telegram.org/bot{_TG_TOKEN}/sendMessage"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json={"chat_id": _TG_CHAT, "text": msg[:4000]}, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status >= 400:
                    logger.warning("TG alert failed: %s", resp.status)
    except Exception as e:
        logger.debug("TG alert error: %s", e)


def _handle_signal(signum, frame):
    global RUNNING
    logger.info("Received signal %d — shutting down gracefully...", signum)
    RUNNING = False


signal.signal(signal.SIGINT, _handle_signal)
signal.signal(signal.SIGTERM, _handle_signal)


def _seconds_until_next_candle() -> float:
    """Seconds until next 15-minute boundary (:00, :15, :30, :45) + buffer."""
    now = time.time()
    remainder = now % POLL_SECONDS
    wait = POLL_SECONDS - remainder + 300  # +5 min buffer for candle to close
    return wait


def _init_live_executor(settings):
    """Create BinanceSpotExecutor for live mode."""
    from src.execution.binance_spot import BinanceSpotExecutor

    shared = settings.get_shared()
    if not shared.binance_api_key or not shared.binance_api_secret:
        logger.error("BINANCE_API_KEY and BINANCE_API_SECRET required for live mode")
        sys.exit(1)
    return BinanceSpotExecutor(shared.binance_api_key, shared.binance_api_secret)


def _init_paper_balances(settings) -> Tuple[float, float]:
    """Set up paper balances from config (50/50 ETH/USDC split for realism)."""
    total = settings.initial_usdc
    half = total / 2.0
    eth_balance = half / max(2000.0, 1.0) if half > 0 else 0.0
    usdc_balance = half
    return (eth_balance, usdc_balance)


async def main():
    from src.ml_scalper.config import load_ml_scalp_settings
    from src.ml_scalper.runner import MLScalperRunner
    from src.ml_scalper_cli import fetch_binance

    settings = load_ml_scalp_settings()
    runner = MLScalperRunner(settings)

    if not runner.model.is_trained():
        logger.error("Model not trained! Run: python -m src.ml_scalper_cli train --days 200")
        sys.exit(1)

    logger.info(
        "ML Scalper loop started | mode=%s | timeframe=1H | threshold=%.2f | "
        "tranche_buy=%.0f%% tranche_sell=%.0f%% | cooldown=%dm",
        settings.trading_mode,
        settings.confidence_threshold,
        settings.buy_tranche_pct * 100,
        settings.sell_tranche_pct * 100,
        settings.cooldown_minutes,
    )

    is_live = settings.trading_mode == "live"

    if is_live:
        executor = _init_live_executor(settings)
        eth_balance, usdc_balance = await executor.get_balances()
        logger.info(
            "Live balances from Binance: ETH=%.4f USDC=$%.2f",
            eth_balance, usdc_balance,
        )
    else:
        executor = None
        eth_balance = runner._paper_eth
        usdc_balance = runner._paper_usdc
        if eth_balance == 0.0 and usdc_balance == 0.0:
            eth_balance, usdc_balance = _init_paper_balances(settings)
        logger.info(
            "Paper balances: ETH=%.4f USDC=$%.2f",
            eth_balance, usdc_balance,
        )

    tick_count = 0
    error_count = 0

    while RUNNING:
        try:
            # Wait for next 1h candle
            wait = _seconds_until_next_candle()
            logger.info("Next tick in %.0fs (at next 15m boundary)", wait)

            # Sleep in small increments so we can catch signals
            sleep_end = time.time() + wait
            while RUNNING and time.time() < sleep_end:
                time.sleep(min(10, sleep_end - time.time()))

            if not RUNNING:
                break

            tick_count += 1
            logger.info("─── Tick #%d ───", tick_count)

            # Fetch recent data (10 days = 240 bars for feature warmup)
            candles = await fetch_binance(days=10, interval="1h")
            if len(candles) < 200:
                logger.warning("Insufficient candles: %d", len(candles))
                continue

            eth_price = candles[-1].close

            # Refresh live balances before each tick
            if is_live and executor:
                eth_balance, usdc_balance = await executor.get_balances()

            # Run tick
            decision = await runner.tick(candles, eth_balance, usdc_balance, eth_price)

            # Execute if not hold
            if decision.action.value != "hold":
                if is_live and executor:
                    from src.ml_scalper.policy import commit
                    from src.ml_scalper.state_store import save_state

                    trade_ok = False
                    # Live execution via Binance spot
                    if decision.action.value == "buy" and decision.usdc_amount > 0:
                        result = await executor.market_buy_usdc(decision.usdc_amount)
                        if result:
                            trade_ok = True
                            eth_received, usdc_spent, fee_qty, fee_asset = result
                            eth_balance += eth_received
                            usdc_balance -= usdc_spent
                            logger.info(
                                "EXECUTED BUY: $%.2f → %.6f ETH @ $%.2f (1H) | "
                                "Balances: %.4f ETH / $%.2f USDC | fee=%.6f %s",
                                usdc_spent, eth_received, eth_price,
                                eth_balance, usdc_balance, fee_qty, fee_asset,
                            )
                            eq = usdc_balance + eth_balance * eth_price
                            await _send_tg_alert(
                                f"🟢 ML Scalper BUY (LIVE 1H)\n"
                                f"${usdc_spent:.2f} → {eth_received:.6f} ETH @ ${eth_price:.2f}\n"
                                f"Conf: {decision.confidence:.3f} | Fee: {fee_qty:.6f} {fee_asset}\n"
                                f"Equity: ${eq:.2f}"
                            )
                        else:
                            logger.error("Binance BUY failed")
                    elif decision.action.value == "sell" and decision.eth_amount > 0:
                        result = await executor.market_sell_eth(decision.eth_amount)
                        if result:
                            trade_ok = True
                            usdc_received, eth_sold, fee_qty, fee_asset = result
                            eth_balance -= eth_sold
                            usdc_balance += usdc_received
                            logger.info(
                                "EXECUTED SELL: %.6f ETH → $%.2f @ $%.2f (1H) | "
                                "Balances: %.4f ETH / $%.2f USDC | fee=%.6f %s",
                                eth_sold, usdc_received, eth_price,
                                eth_balance, usdc_balance, fee_qty, fee_asset,
                            )
                            eq = usdc_balance + eth_balance * eth_price
                            await _send_tg_alert(
                                f"🔴 ML Scalper SELL (LIVE 1H)\n"
                                f"{eth_sold:.6f} ETH → ${usdc_received:.2f} @ ${eth_price:.2f}\n"
                                f"Conf: {decision.confidence:.3f} | Fee: {fee_qty:.6f} {fee_asset}\n"
                                f"Equity: ${eq:.2f}"
                            )
                        else:
                            logger.error("Binance SELL failed")
                    if trade_ok:
                        commit(decision, runner.state)
                        save_state(
                            runner.state,
                            settings.state_file,
                            paper_eth=eth_balance,
                            paper_usdc=usdc_balance,
                        )
                        runner._log_trade(
                            decision, eth_balance, usdc_balance,
                            usdc_balance + eth_balance * eth_price,
                        )
                else:
                    await runner.execute_decision(
                        decision, eth_balance, usdc_balance, eth_price,
                    )
                    eth_balance = runner._paper_eth
                    usdc_balance = runner._paper_usdc
                    if decision.action.value == "buy":
                        eq = usdc_balance + eth_balance * eth_price
                        await _send_tg_alert(
                            f"🟢 ML Scalper BUY (1H)\n"
                            f"${decision.usdc_amount:.2f} @ ${eth_price:.2f}\n"
                            f"Conf: {decision.confidence:.3f}\n"
                            f"Equity: ${eq:.2f}"
                        )
                    elif decision.action.value == "sell":
                        eq = usdc_balance + eth_balance * eth_price
                        await _send_tg_alert(
                            f"🔴 ML Scalper SELL (1H)\n"
                            f"{decision.eth_amount:.6f} ETH @ ${eth_price:.2f}\n"
                            f"Conf: {decision.confidence:.3f}\n"
                            f"Equity: ${eq:.2f}"
                        )

            # Log equity
            equity = usdc_balance + eth_balance * eth_price
            logger.info(
                "Equity: $%.2f | ETH=%.4f USDC=$%.2f | Price=$%.2f",
                equity, eth_balance, usdc_balance, eth_price,
            )

            error_count = 0  # Reset on success

        except KeyboardInterrupt:
            break
        except Exception as e:
            error_count += 1
            logger.error("Tick error (#%d): %s", error_count, e, exc_info=True)
            if error_count >= 5:
                logger.critical("Too many consecutive errors — stopping")
                break
            time.sleep(60)  # Wait 1 min before retry

    logger.info("ML Scalper loop stopped. Total ticks: %d", tick_count)


if __name__ == "__main__":
    asyncio.run(main())
