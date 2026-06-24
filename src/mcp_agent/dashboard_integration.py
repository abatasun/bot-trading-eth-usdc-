"""Dashboard Integration — mounts MCP endpoints alongside existing dashboard.

This module provides a function to extend the existing FastAPI dashboard
application with MCP-specific endpoints under /api/mcp/ prefix, while
preserving the existing /api/bots endpoint response structure unchanged.

Usage:
    from src.mcp_agent.dashboard_integration import integrate_mcp_endpoints

    # In dashboard startup:
    app = create_app()
    integrate_mcp_endpoints(app)

The existing batch files (accumulator_run.bat, bottom_detector_macro.bat,
bottom_detector_multi.bat, accumulator_tick.bat, accumulator_status.bat)
continue to work unchanged because:
1. They call Python modules directly (python -m src.accumulator_paper, etc.)
2. The MCP integration only adds new API endpoints, doesn't modify CLI modules
3. EXECUTION_MODE defaults to "legacy" which preserves all existing behavior
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI

from src.mcp_agent.api_router import create_mcp_router
from src.mcp_agent.migration import MigrationManager

logger = logging.getLogger(__name__)


def integrate_mcp_endpoints(
    app: FastAPI,
    migration_manager: MigrationManager | None = None,
) -> FastAPI:
    """Mount MCP endpoints onto an existing FastAPI application.

    Adds /api/mcp/* endpoints alongside the existing /api/bots endpoint
    without modifying its response structure. The existing BotInfo response
    model (bot_id, name, status, uptime_seconds, last_activity, mode,
    error_reason) remains unchanged.

    Args:
        app: The existing FastAPI application (dashboard backend).
        migration_manager: Optional MigrationManager instance.

    Returns:
        The same FastAPI app with MCP router mounted.
    """
    if migration_manager is None:
        migration_manager = MigrationManager()

    # Create and mount the MCP router
    mcp_router = create_mcp_router(migration_manager=migration_manager)
    app.include_router(mcp_router)

    # Store migration manager on app state for access from other components
    app.state.migration_manager = migration_manager

    logger.info(
        "MCP endpoints mounted at /api/mcp/ (execution_mode=%s)",
        _safe_get_mode(migration_manager),
    )

    return app


def _safe_get_mode(mgr: MigrationManager) -> str:
    """Safely get execution mode without raising on invalid config."""
    try:
        return mgr.execution_mode
    except ValueError:
        return "unknown"


def create_mcp_aware_app(config: Any | None = None) -> FastAPI:
    """Create a dashboard app with MCP endpoints pre-integrated.

    This is a convenience function that creates the standard dashboard
    application and adds MCP endpoints. Use this instead of the standard
    create_app() when you want MCP support from startup.

    The /api/bots endpoint continues to return the same BotInfo structure:
    - bot_id: str
    - name: str
    - status: BotStatus (running/stopped/unknown)
    - uptime_seconds: int
    - last_activity: int | None
    - mode: str (paper/live)
    - error_reason: str | None

    New MCP endpoints are added under /api/mcp/:
    - GET  /api/mcp/status          — MCP system status
    - GET  /api/mcp/agents/health   — per-agent health
    - GET  /api/mcp/signals         — active MCP signals
    - POST /api/mcp/trade           — submit trade via MCP
    - GET  /api/mcp/metrics         — performance metrics
    - GET  /api/mcp/migration/status — migration status
    """
    from src.dashboard.backend.main import create_app

    app = create_app(config)
    return integrate_mcp_endpoints(app)
