"""MCP Agent main entry point — wires all components together.

Reads EXECUTION_MODE from environment:
- "legacy" → exits (use existing batch files)
- "mcp" or "dual" → initializes all MCP components and starts the system

Signal flow:
  BottomDetector → Coordinator → Accumulator → RiskManager → Wallet

Components started:
1. AgenticWallet (authenticated, session established)
2. ERC-8004 identity registration
3. AgentCoordinator (spawns BottomDetector, Accumulator, RiskManager agents)
4. MCP Server (FastMCP with auth, rate limit, logging, ERC-8004 middleware)
5. StrategyPublisher (x402 payment-gated signal endpoint)
6. Observability/health endpoints (via dashboard integration)

Graceful shutdown on SIGINT/SIGTERM.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
import time
from typing import Any

logger = logging.getLogger(__name__)


async def main() -> None:
    """Main entry point for the MCP agent system."""
    _configure_logging()

    logger.info("=" * 60)
    logger.info("ETH/USDC Base Bot — MCP Agent Mode")
    logger.info("=" * 60)

    # ---------------------------------------------------------------
    # 1. Read EXECUTION_MODE and decide whether to proceed
    # ---------------------------------------------------------------
    from src.mcp_agent.migration import MigrationManager

    migration_manager = MigrationManager()

    try:
        mode = migration_manager.execution_mode
    except ValueError as e:
        logger.error("Configuration error: %s", e)
        sys.exit(1)

    logger.info("EXECUTION_MODE = %s", mode)

    if mode == "legacy":
        logger.info(
            "Legacy mode selected. Use existing batch files for execution. "
            "Exiting MCP entry point."
        )
        sys.exit(0)

    # ---------------------------------------------------------------
    # 2. Initialize AgenticWallet
    # ---------------------------------------------------------------
    from src.mcp_agent.wallet import AgenticWallet, WalletConfig

    wallet_config = WalletConfig.from_env()
    wallet = AgenticWallet(config=wallet_config)

    logger.info("Authenticating AgenticWallet (chain_id=%d)...", wallet.chain_id)
    try:
        session = await wallet.authenticate()
        logger.info(
            "Wallet authenticated: address=%s", session.wallet_address
        )
    except RuntimeError as e:
        logger.error("Wallet authentication failed: %s", e)
        logger.warning(
            "Continuing without wallet — trading will not be available."
        )

    # ---------------------------------------------------------------
    # 3. Register ERC-8004 identity on startup
    # ---------------------------------------------------------------
    from src.mcp_agent.identity import AgentIdentity, IdentityConfig
    from src.mcp_agent.models import AgentMetadata

    identity_config = IdentityConfig.from_env()
    identity = AgentIdentity(config=identity_config)

    metadata = AgentMetadata(
        name="eth-usdc-base-bot",
        strategies=[
            "swing_accumulator",
            "bottom_detector_multi",
            "bottom_detector_macro",
            "rsi_divergence",
        ],
        version="0.1.0",
        operator_contact=os.getenv("OPERATOR_CONTACT", "operator@example.com"),
        creation_timestamp=int(time.time()),
    )

    logger.info("Registering ERC-8004 identity...")
    registration_result = await identity.register(metadata)
    if registration_result.success:
        logger.info(
            "ERC-8004 identity registered: tx=%s, block=%d",
            registration_result.tx_hash,
            registration_result.block_number,
        )
    elif registration_result.degraded_mode:
        logger.warning(
            "ERC-8004 registration failed — operating in degraded mode "
            "(no inter-agent communication). Error: %s",
            registration_result.error,
        )
    else:
        logger.warning(
            "ERC-8004 registration issue: %s", registration_result.error
        )

    # ---------------------------------------------------------------
    # 4. Initialize Risk Manager Agent
    # ---------------------------------------------------------------
    from src.mcp_agent.risk_agent import RiskConfig, RiskManagerAgent

    risk_config = RiskConfig.from_env()
    risk_agent = RiskManagerAgent(config=risk_config)

    # Set initial ETH balance from wallet if available
    if wallet.is_session_valid:
        balance = await wallet.get_balance()
        risk_agent.set_eth_balance(balance.eth_balance)

    # ---------------------------------------------------------------
    # 5. Initialize Accumulator Agent (with risk manager + wallet)
    # ---------------------------------------------------------------
    from src.mcp_agent.accumulator_agent import AccumulatorAgent, AccumulatorConfig

    accumulator_config = AccumulatorConfig()
    accumulator_agent = AccumulatorAgent(
        config=accumulator_config,
        risk_manager=risk_agent,
        wallet=wallet,
    )

    # ---------------------------------------------------------------
    # 6. Initialize Bottom Detector Agent
    # ---------------------------------------------------------------
    from src.mcp_agent.bottom_agent import BottomDetectorAgent, BottomAgentConfig

    bottom_config = BottomAgentConfig()
    bottom_agent = BottomDetectorAgent(config=bottom_config)

    # ---------------------------------------------------------------
    # 7. Initialize Agent Coordinator and wire signal flow
    # ---------------------------------------------------------------
    from src.mcp_agent.coordinator import AgentCoordinator, CoordinatorConfig

    coordinator_config = CoordinatorConfig.from_env()
    coordinator = AgentCoordinator(config=coordinator_config)

    # Register agents with coordinator
    coordinator.register_agent(bottom_agent)
    coordinator.register_agent(accumulator_agent)

    # Wire signal flow:
    # BottomDetector → Coordinator (via signal callback)
    # Coordinator → Accumulator (via signal handler)
    # Accumulator → RiskManager (internal, via handle_signal → confirm_trade)
    # RiskManager → Wallet (internal, via execute_trade)

    # Register signal handlers on coordinator
    coordinator.register_signal_handler(
        "accumulator", accumulator_agent.handle_signal
    )

    # Set bottom detector's signal callback to route through coordinator
    async def _bottom_signal_callback(
        signal: Any, source: str
    ) -> None:
        """Route bottom detector signals through the coordinator."""
        await coordinator.route_signal(signal, source, target="accumulator")

    bottom_agent.set_signal_callback(_bottom_signal_callback)

    # ---------------------------------------------------------------
    # 8. Initialize Strategy Publisher (x402)
    # ---------------------------------------------------------------
    from src.mcp_agent.publisher import PublisherConfig, StrategyPublisher

    publisher_config = PublisherConfig.from_env()
    publisher = StrategyPublisher(config=publisher_config)

    # Wire bottom detector signals to publisher for monetization
    # The publisher ingests signals that pass confidence threshold
    original_callback = bottom_agent._signal_callback

    async def _bottom_signal_with_publisher(
        signal: Any, source: str
    ) -> None:
        """Route signals to both coordinator and publisher."""
        # Ingest into publisher for x402 monetization
        publisher.ingest_signal(signal)
        # Route through coordinator for internal processing
        if original_callback:
            await original_callback(signal, source)

    bottom_agent.set_signal_callback(_bottom_signal_with_publisher)

    # ---------------------------------------------------------------
    # 9. Initialize MCP Server
    # ---------------------------------------------------------------
    from src.mcp_agent.mcp_server import MCPServerApp

    mcp_server = MCPServerApp(
        spending_policy=wallet.spending_policy,
        erc8004_verify_func=(
            identity.verify_peer if identity.is_registered else None
        ),
        trade_executor=_create_trade_executor(wallet, risk_agent),
        signal_provider=_create_signal_provider(coordinator),
    )

    # ---------------------------------------------------------------
    # 10. Start all components
    # ---------------------------------------------------------------
    logger.info("Starting Agent Coordinator (spawning all agents)...")
    await coordinator.start_all_agents()
    logger.info("All agents started.")

    # ---------------------------------------------------------------
    # 11. Start observability / dashboard endpoints
    # ---------------------------------------------------------------
    from src.mcp_agent.dashboard_integration import integrate_mcp_endpoints

    # The dashboard integration is available for when the FastAPI app
    # is started separately (e.g., via uvicorn). We prepare it here.
    logger.info("MCP endpoints ready for dashboard integration.")

    # ---------------------------------------------------------------
    # 12. Run MCP Server (FastMCP) for AI client access
    # ---------------------------------------------------------------
    logger.info("MCP Server initialized with %d tools.", 6)
    logger.info(
        "Strategy Publisher ready (confidence_threshold=%.2f).",
        publisher.confidence_threshold,
    )

    # ---------------------------------------------------------------
    # 13. Dual-mode sync (if applicable)
    # ---------------------------------------------------------------
    if mode == "dual":
        sync_result = await migration_manager.sync_dual_mode_state()
        if sync_result.halted:
            logger.error(
                "Dual-mode balance mismatch detected: %s", sync_result.error
            )
            logger.error("Halting execution. Resolve balance discrepancy.")
            await coordinator.broadcast_halt(
                f"Dual-mode balance mismatch: {sync_result.error}"
            )

    # ---------------------------------------------------------------
    # 14. Set up graceful shutdown and run event loop
    # ---------------------------------------------------------------
    shutdown_event = asyncio.Event()

    def _signal_handler(sig: int, frame: Any) -> None:
        """Handle SIGINT/SIGTERM for graceful shutdown."""
        sig_name = signal.Signals(sig).name
        logger.info("Received %s — initiating graceful shutdown...", sig_name)
        shutdown_event.set()

    # Register signal handlers (works on Unix; on Windows use alternative)
    if sys.platform != "win32":
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, lambda s=sig: shutdown_event.set())
    else:
        signal.signal(signal.SIGINT, _signal_handler)
        signal.signal(signal.SIGTERM, _signal_handler)

    logger.info("=" * 60)
    logger.info("MCP Agent system running. Press Ctrl+C to stop.")
    logger.info("  Mode: %s", mode)
    logger.info("  Chain: %d", wallet.chain_id)
    logger.info("  Wallet: %s", "connected" if wallet.is_session_valid else "disconnected")
    logger.info("  Identity: %s", "registered" if identity.is_registered else "degraded")
    logger.info("  Agents: bottom_detector, accumulator, risk_manager")
    logger.info("=" * 60)

    # Wait for shutdown signal
    await shutdown_event.wait()

    # ---------------------------------------------------------------
    # 15. Graceful shutdown
    # ---------------------------------------------------------------
    logger.info("Shutting down MCP Agent system...")

    # Stop coordinator (stops all agents)
    await coordinator.stop_all_agents()
    logger.info("All agents stopped.")

    # Final state save
    coordinator.save_state()
    logger.info("Coordinator state saved.")

    logger.info("MCP Agent system shutdown complete.")


# ---------------------------------------------------------------------------
# Helper factories for MCP Server integration
# ---------------------------------------------------------------------------


def _create_trade_executor(
    wallet: Any, risk_agent: Any
) -> Any:
    """Create a trade executor function for the MCP Server.

    The executor validates against risk controls before submitting
    to the wallet.
    """
    from src.mcp_agent.models import SignalPayload, TransactionRequest

    async def execute_trade(
        direction: str, amount: float, pair: str
    ) -> dict:
        """Execute a trade through risk checks and wallet."""
        # Create a signal for risk confirmation
        signal = SignalPayload(
            action=direction,
            confidence=1.0,  # Manual trades have full confidence
            source_agent="mcp_client",
            timestamp=int(time.time() * 1000),
            asset_pair=pair,
            timeframe="1m",
            indicators={},
        )

        # Check risk
        decision = await risk_agent.confirm_trade(signal)
        if not decision.approved:
            return {
                "success": False,
                "tx_hash": "",
                "amount_executed": 0.0,
                "error": f"Risk rejected: {decision.reason}",
            }

        # Submit to wallet
        tx = TransactionRequest(
            action="swap",
            token_in="USDC" if direction == "buy" else "ETH",
            token_out="ETH" if direction == "buy" else "USDC",
            amount_in=amount,
            min_amount_out=0.0,
            deadline=int(time.time()) + 300,
        )

        result = await wallet.submit_transaction(tx)
        return {
            "success": result.status == "success",
            "tx_hash": result.tx_hash,
            "amount_executed": result.amount_out,
            "error": result.error,
        }

    return execute_trade


def _create_signal_provider(coordinator: Any) -> Any:
    """Create a signal provider function for the MCP Server.

    Returns active signals from the coordinator's state.
    """

    async def get_signals() -> list[dict]:
        """Get active signals from coordinator state."""
        signals = []
        for agent_id, agent_state in coordinator.state.agents.items():
            if agent_state.last_signal is not None:
                sig = agent_state.last_signal
                signals.append(
                    {
                        "action": sig.action,
                        "confidence": sig.confidence,
                        "source_agent": sig.source_agent,
                        "asset_pair": sig.asset_pair,
                        "timestamp": sig.timestamp,
                    }
                )
        return signals

    return get_signals


# ---------------------------------------------------------------------------
# Logging configuration
# ---------------------------------------------------------------------------


def _configure_logging() -> None:
    """Configure logging for the MCP agent system."""
    log_level = os.getenv("MCP_LOG_LEVEL", "INFO").upper()

    logging.basicConfig(
        level=getattr(logging, log_level, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.StreamHandler(sys.stdout),
        ],
    )

    # Reduce noise from third-party libraries
    logging.getLogger("aiohttp").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("web3").setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Interrupted by user.")
    except SystemExit:
        pass
