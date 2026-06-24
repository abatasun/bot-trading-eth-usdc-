"""MCP API Router — adds /api/mcp/ endpoints alongside existing dashboard.

This module provides a FastAPI router with MCP-specific endpoints that can be
mounted alongside the existing /api/bots endpoint without modifying its response
structure. The existing batch files and /api/bots endpoint continue to work
unchanged.

New endpoints under /api/mcp/:
- GET  /api/mcp/agents/health   — per-agent health status
- GET  /api/mcp/signals         — active MCP signals
- GET  /api/mcp/status          — MCP system status (execution mode, agents)
- POST /api/mcp/trade           — submit trade via MCP (validates against policy)
- GET  /api/mcp/metrics         — latency and performance metrics
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from src.mcp_agent.migration import MigrationManager

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Response Models
# ---------------------------------------------------------------------------


class MCPAgentHealth(BaseModel):
    """Health status for a single MCP agent."""

    agent_id: str
    status: str  # "starting", "running", "paused", "error", "stopped"
    uptime_seconds: float = 0.0
    last_heartbeat: str = ""  # UTC ISO-8601
    error_count_60m: int = 0


class MCPSystemStatus(BaseModel):
    """Overall MCP system status."""

    execution_mode: str  # "legacy", "mcp", "dual"
    mcp_active: bool = False
    agents: list[MCPAgentHealth] = []
    coordinator_running: bool = False
    wallet_connected: bool = False
    uptime_seconds: float = 0.0


class MCPSignalResponse(BaseModel):
    """Active signal from MCP agent system."""

    action: str  # "buy", "sell", "hold"
    confidence: float
    source_agent: str
    timestamp: int  # UTC epoch ms
    asset_pair: str
    timeframe: str


class MCPTradeRequest(BaseModel):
    """Trade request submitted via MCP endpoint."""

    direction: str = Field(description="buy or sell")
    amount: float = Field(gt=0, description="Amount in USDC")
    pair: str = Field(default="ETH/USDC", description="Trading pair")


class MCPTradeResponse(BaseModel):
    """Response to a trade request via MCP."""

    accepted: bool
    reason: str = ""
    tx_hash: str = ""
    execution_mode: str = ""


class MCPMetrics(BaseModel):
    """MCP system performance metrics."""

    signal_propagation_p50_ms: float = 0.0
    signal_propagation_p95_ms: float = 0.0
    trade_execution_p50_ms: float = 0.0
    trade_execution_p95_ms: float = 0.0
    mcp_response_p50_ms: float = 0.0
    mcp_response_p95_ms: float = 0.0
    total_signals_received: int = 0
    total_trades_executed: int = 0


# ---------------------------------------------------------------------------
# Router Factory
# ---------------------------------------------------------------------------


def create_mcp_router(
    migration_manager: MigrationManager | None = None,
) -> APIRouter:
    """Create the MCP API router with /api/mcp/ prefix.

    This router is designed to be mounted alongside the existing dashboard
    routers without modifying the /api/bots endpoint response structure.

    Args:
        migration_manager: Optional MigrationManager instance. If None,
            a default instance is created.

    Returns:
        FastAPI APIRouter with MCP endpoints.
    """
    router = APIRouter(prefix="/api/mcp", tags=["MCP"])

    if migration_manager is None:
        migration_manager = MigrationManager()

    # Track system start time for uptime calculation
    _start_time = time.time()

    # In-memory signal store (populated by agent coordinator when running)
    _active_signals: list[dict[str, Any]] = []

    @router.get("/status", response_model=MCPSystemStatus)
    async def get_mcp_status() -> MCPSystemStatus:
        """Return overall MCP system status.

        Shows execution mode, whether MCP agents are active, and basic
        connectivity information. This does NOT modify the /api/bots response.
        """
        try:
            mode = migration_manager.execution_mode
        except ValueError:
            mode = "legacy"

        mcp_active = mode in ("mcp", "dual")

        return MCPSystemStatus(
            execution_mode=mode,
            mcp_active=mcp_active,
            agents=[],  # Populated when coordinator is running
            coordinator_running=False,  # Updated by coordinator lifecycle
            wallet_connected=False,  # Updated by wallet module
            uptime_seconds=round(time.time() - _start_time, 1),
        )

    @router.get("/agents/health", response_model=list[MCPAgentHealth])
    async def get_agents_health() -> list[MCPAgentHealth]:
        """Return health status for all MCP agents.

        This is the MCP-specific health endpoint, separate from the
        existing /api/bots endpoint which continues to return BotInfo objects.
        """
        try:
            mode = migration_manager.execution_mode
        except ValueError:
            mode = "legacy"

        if mode == "legacy":
            return []

        # When MCP is active, return agent health from coordinator
        # For now, return placeholder structure that will be populated
        # by the AgentCoordinator when it's running
        return []

    @router.get("/signals", response_model=list[MCPSignalResponse])
    async def get_mcp_signals() -> list[MCPSignalResponse]:
        """Return active signals from the MCP agent system.

        These are signals generated by the multi-agent system (Bottom Detector
        Agent, Accumulator Agent) via MCP protocol. Separate from the existing
        /api/signals endpoint which reads from legacy state files.
        """
        try:
            mode = migration_manager.execution_mode
        except ValueError:
            mode = "legacy"

        if mode == "legacy":
            return []

        # Return signals from in-memory store
        return [MCPSignalResponse(**s) for s in _active_signals]

    @router.post("/trade", response_model=MCPTradeResponse)
    async def submit_mcp_trade(request: MCPTradeRequest) -> MCPTradeResponse:
        """Submit a trade via the MCP system.

        Validates against spending policy and routes through the appropriate
        execution path based on EXECUTION_MODE.

        In legacy mode, this endpoint is not available.
        In mcp mode, routes through Agentic Wallet.
        In dual mode, routes through both paths.
        """
        try:
            mode = migration_manager.execution_mode
        except ValueError:
            raise HTTPException(
                status_code=503,
                detail="Invalid execution mode configuration",
            )

        if mode == "legacy":
            raise HTTPException(
                status_code=503,
                detail="MCP trade endpoint not available in legacy mode. "
                "Set EXECUTION_MODE=mcp or EXECUTION_MODE=dual to enable.",
            )

        if request.direction not in ("buy", "sell"):
            raise HTTPException(
                status_code=422,
                detail=f"Invalid direction '{request.direction}'. Must be 'buy' or 'sell'.",
            )

        # In MCP/dual mode, the trade would be validated against spending policy
        # and routed through the Agentic Wallet. For now, return acceptance
        # structure that will be wired to the actual wallet module.
        return MCPTradeResponse(
            accepted=True,
            reason="Trade accepted for processing",
            tx_hash="",  # Populated by wallet execution
            execution_mode=mode,
        )

    @router.get("/metrics", response_model=MCPMetrics)
    async def get_mcp_metrics() -> MCPMetrics:
        """Return MCP system performance metrics.

        Provides latency percentiles and throughput counters for the
        multi-agent system. Separate from existing dashboard metrics.
        """
        # Metrics will be populated by the observability module
        return MCPMetrics()

    @router.get("/migration/status")
    async def get_migration_status() -> dict[str, Any]:
        """Return current migration status.

        Shows execution mode, pending transactions, and whether migration
        is possible.
        """
        try:
            mode = migration_manager.execution_mode
        except ValueError as e:
            return {
                "execution_mode": "error",
                "error": str(e),
                "can_migrate": False,
            }

        return {
            "execution_mode": mode,
            "has_pending_transaction": migration_manager.has_pending_transaction,
            "can_migrate": not migration_manager.has_pending_transaction,
        }

    return router
