"""Runner script for the Trading Decision Agent.

Wires all components together and starts the evaluation loop.

Usage:
    # Advisory mode (default) — hanya log + Telegram, tidak eksekusi trade
    set AI_AGENT_MODE=advisory
    python run_ai_agent.py

    # Active mode — eksekusi trade via Uniswap V3
    set AI_AGENT_MODE=active
    python run_ai_agent.py
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from pathlib import Path
from typing import List, Optional

import aiohttp
from dotenv import load_dotenv

# Load .env
load_dotenv()

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("logs/ai_agent.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger("ai_agent.runner")

# ─── Imports ──────────────────────────────────────────────────────────────────

from src.ai_agent.decision_agent import TradingDecisionAgent
from src.ai_agent.models import DecisionOutput, PortfolioSnapshot
from src.ai_agent.paper_tracker import PaperTracker
from src.ai_agent.regime_detector import RegimeDetector
from src.ai_agent.ml_classifier import MLRegimeClassifier
from src.ai_agent.signal_adapters import (
    BottomDetectorMacroAdapter,
    BottomDetectorMultiAdapter,
    MLClassifierAdapter,
    PriceActionAdapter,
    RegimeDetectorAdapter,
    RSIDivergenceAdapter,
)
from src.config import Settings
from src.data.ohlcv import OHLCVClient
from src.execution.web3_client import Web3Stack
from src.infra.telegram import TelegramNotifier
from src.models import Candle
from src.rsi_divergence.detector import RSIDivergenceDetector


# ─── Globals ──────────────────────────────────────────────────────────────────

_session: Optional[aiohttp.ClientSession] = None
_ohlcv: Optional[OHLCVClient] = None
_web3: Optional[Web3Stack] = None
_telegram: Optional[TelegramNotifier] = None
_settings: Optional[Settings] = None
_paper_tracker: Optional[PaperTracker] = None


# ─── Candle Providers ─────────────────────────────────────────────────────────


async def _get_candles_1h() -> List[Candle]:
    """Fetch 1H candles from Binance (200 bars)."""
    global _session, _ohlcv
    if _ohlcv is None or _session is None:
        return []
    try:
        candles = await _ohlcv.get("1h", limit=200)
        return candles or []
    except Exception as e:
        logger.error("Failed to fetch 1H candles: %s", e)
        return []


async def _get_candles_4h() -> List[Candle]:
    """Fetch 4H candles from Binance (200 bars)."""
    global _session, _ohlcv
    if _ohlcv is None or _session is None:
        return []
    try:
        candles = await _ohlcv.get("4h", limit=200)
        return candles or []
    except Exception as e:
        logger.error("Failed to fetch 4H candles: %s", e)
        return []


# ─── Portfolio Function ───────────────────────────────────────────────────────


async def _get_portfolio() -> PortfolioSnapshot:
    """Read wallet balance from Base L2 chain."""
    global _web3, _ohlcv, _session

    try:
        # Get current ETH price from latest candle
        candles = await _get_candles_1h()
        eth_price = candles[-1].close if candles else 2500.0

        # Get on-chain balances
        if _web3 is not None:
            snapshot = await _web3.snapshot(eth_price)
            total_value = snapshot.eth_balance * eth_price + snapshot.usdc_balance
            exposure_pct = (
                (snapshot.eth_balance * eth_price / total_value * 100)
                if total_value > 0
                else 50.0
            )
            return PortfolioSnapshot(
                eth_balance=snapshot.eth_balance,
                usdc_balance=snapshot.usdc_balance,
                eth_price_usd=eth_price,
                total_value_usd=total_value,
                exposure_pct=exposure_pct,
            )
    except Exception as e:
        logger.error("Failed to get portfolio: %s", e)

    # Fallback: return empty portfolio (agent will output hold)
    return PortfolioSnapshot(
        eth_balance=0.0,
        usdc_balance=0.0,
        eth_price_usd=0.0,
        total_value_usd=0.0,
        exposure_pct=50.0,
    )


# ─── Telegram Function ────────────────────────────────────────────────────────


async def _send_telegram(message: str) -> None:
    """Send Telegram notification."""
    global _telegram, _session
    if _telegram is None or _session is None:
        return
    try:
        await _telegram.send(_session, message)
    except Exception as e:
        logger.warning("Telegram send failed: %s", e)


# ─── Execute Function (Active Mode) ──────────────────────────────────────────


async def _execute_trade(decision: DecisionOutput) -> bool:
    """Execute trade via Uniswap V3 on Base L2.

    Only called in active mode.
    """
    global _web3, _session, _settings

    if _web3 is None or _web3.account is None or _settings is None:
        logger.error("Cannot execute: Web3 stack not initialized or no private key")
        return False

    try:
        from src.execution.uniswap_v3 import UniswapV3Executor

        executor = UniswapV3Executor(_web3.w3, _settings, _web3.account)

        # Get current ETH price
        candles = await _get_candles_1h()
        eth_price = candles[-1].close if candles else 0.0
        if eth_price <= 0:
            logger.error("Cannot execute: no ETH price available")
            return False

        if decision.action.value == "buy":
            # Buy ETH with USDC
            usdc_amount = decision.recommended_size_usd
            if usdc_amount < 10:
                logger.warning("Trade too small: $%.2f", usdc_amount)
                return False
            result = await executor.swap_usdc_to_eth(usdc_amount, eth_price)
            logger.info("BUY executed: %.2f USDC → ETH (tx: %s)", usdc_amount, result)
            return True

        elif decision.action.value == "sell":
            # Sell ETH for USDC
            eth_amount = decision.recommended_size_usd / eth_price
            if eth_amount < 0.001:
                logger.warning("Trade too small: %.6f ETH", eth_amount)
                return False
            result = await executor.swap_eth_to_usdc(eth_amount, eth_price)
            logger.info("SELL executed: %.6f ETH → USDC (tx: %s)", eth_amount, result)
            return True

    except Exception as e:
        logger.error("Trade execution failed: %s", e)
        await _send_telegram(f"⚠️ [AI Agent] Trade execution FAILED: {e}")
        return False

    return False


# ─── Build Adapters ───────────────────────────────────────────────────────────


def _build_adapters() -> dict:
    """Create all signal adapters wired to real data sources."""

    # In-process detectors
    regime_detector = RegimeDetector()
    rsi_detector = RSIDivergenceDetector()
    ml_classifier = MLRegimeClassifier()

    adapters = {
        # In-process: RegimeDetector with 1H candles
        "regime_detector": RegimeDetectorAdapter(
            detector=regime_detector,
            candles_provider=_get_candles_1h,
        ),
        # File-based: Bottom Detector Multi (reads state file)
        "bottom_detector_multi": BottomDetectorMultiAdapter(
            state_path=Path("logs/bottom_detector_state.json"),
        ),
        # File-based: Bottom Detector Macro (reads state file)
        "bottom_detector_macro": BottomDetectorMacroAdapter(
            state_path=Path("logs/bottom_detector_state_eth.json"),
            symbol="eth",
        ),
        # In-process: RSI Divergence with 1H candles
        "rsi_divergence": RSIDivergenceAdapter(
            detector=rsi_detector,
            candles_provider=_get_candles_1h,
        ),
        # In-process: ML Classifier with 1H candles
        "ml_classifier": MLClassifierAdapter(
            classifier=ml_classifier,
            candles_provider=_get_candles_1h,
        ),
        # Computed: Price Action from 1H candles
        "price_action": PriceActionAdapter(
            candles_provider=_get_candles_1h,
            lookback=50,
        ),
    }

    return adapters


# ─── Main ─────────────────────────────────────────────────────────────────────


async def main():
    """Initialize all components and run the AI Agent."""
    global _session, _ohlcv, _web3, _telegram, _settings, _paper_tracker

    # Ensure logs directory exists
    Path("logs").mkdir(exist_ok=True)

    # Load settings
    _settings = Settings()

    # Initialize paper tracker (virtual $1000 USDC portfolio)
    _paper_tracker = PaperTracker(initial_usdc=1000.0)

    # Create aiohttp session
    _session = aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=30),
        headers={"User-Agent": "eth-usdc-base-bot/ai-agent"},
    )

    try:
        # Initialize OHLCV client (Binance)
        _ohlcv = OHLCVClient(
            session=_session,
            pool_address=os.getenv("POOL_ADDRESS", ""),
            provider=os.getenv("OHLCV_PROVIDER", "binance"),
            dexscreener_pair_path=os.getenv("DEXSCREENER_PAIR_URL", ""),
        )

        # Initialize Web3 stack (for balance reading + execution)
        _web3 = Web3Stack(_settings)

        # Initialize Telegram
        token = os.getenv("TELEGRAM_BOT_TOKEN", "")
        chat_id = os.getenv("TELEGRAM_CHAT_ID", "")
        _telegram = TelegramNotifier(token=token, chat_id=chat_id)

        # Build signal adapters
        adapters = _build_adapters()

        # Determine execution function based on mode
        mode = os.getenv("AI_AGENT_MODE", "advisory").lower()
        execute_fn = _execute_trade if mode == "active" else None

        logger.info("=" * 60)
        logger.info("  🤖 Trading Decision Agent")
        logger.info("  Mode: %s", mode.upper())
        logger.info("  Eval interval: 15 min")
        logger.info("  Signal sources: %d", len(adapters))
        logger.info("=" * 60)

        # Create and run the agent
        agent = TradingDecisionAgent(
            config_path=Path("config/ai_agent_config.json"),
            adapters=adapters,
            telegram_send_fn=_send_telegram,
            portfolio_fn=_get_portfolio,
            execute_fn=execute_fn,
        )

        # Handle graceful shutdown
        loop = asyncio.get_event_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, agent.stop)
            except NotImplementedError:
                # Windows doesn't support add_signal_handler
                pass

        # Run the evaluation loop with paper tracking
        logger.info("📝 Paper tracker active: virtual $%.0f USDC portfolio", _paper_tracker.state.initial_usdc)
        agent._running = True
        await agent._send_startup_notification()

        eval_count = 0
        try:
            while agent._running:
                # Check config hot-reload
                if agent._config_manager.check_reload():
                    agent._config = agent._config_manager.config
                    agent._aggregator.config = agent._config

                if not agent._is_paused:
                    # Evaluate
                    decision = await agent.evaluate_once()

                    # Paper track the decision
                    candles = await _get_candles_1h()
                    eth_price = candles[-1].close if candles else 0.0
                    if eth_price > 0:
                        trade_msg = _paper_tracker.process_decision(decision, eth_price)
                        if trade_msg:
                            await _send_telegram(trade_msg)

                    # Print summary every 4 evaluations (1 hour)
                    eval_count += 1
                    if eval_count % 4 == 0 and eth_price > 0:
                        summary = _paper_tracker.summary(eth_price)
                        logger.info("\n%s", summary)
                else:
                    await agent._check_recovery()

                await asyncio.sleep(agent._config.eval_interval_sec)
        except asyncio.CancelledError:
            pass

        # Print final summary
        candles = await _get_candles_1h()
        eth_price = candles[-1].close if candles else 0.0
        if eth_price > 0:
            logger.info("\n%s", _paper_tracker.summary(eth_price))

    except KeyboardInterrupt:
        logger.info("Shutting down (Ctrl+C)...")
    except Exception as e:
        logger.error("Fatal error: %s", e, exc_info=True)
    finally:
        if _session and not _session.closed:
            await _session.close()
        logger.info("AI Agent stopped.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
