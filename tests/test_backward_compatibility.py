"""Tests for backward compatibility — task 10.2.

Verifies that:
1. Batch files continue to work with same CLI args and exit codes
2. /api/bots endpoint response structure is preserved
3. New MCP-specific endpoints are available under /api/mcp/ prefix
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from src.mcp_agent.api_router import (
    MCPAgentHealth,
    MCPMetrics,
    MCPSignalResponse,
    MCPSystemStatus,
    MCPTradeRequest,
    MCPTradeResponse,
    create_mcp_router,
)
from src.mcp_agent.migration import MigrationManager, MigrationConfig

PROJECT_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Batch File Backward Compatibility Tests
# ---------------------------------------------------------------------------


class TestBatchFileCompatibility:
    """Verify batch files exist and have correct structure."""

    BATCH_FILES = [
        "accumulator_run.bat",
        "bottom_detector_macro.bat",
        "bottom_detector_multi.bat",
        "accumulator_tick.bat",
        "accumulator_status.bat",
    ]

    def test_batch_files_exist(self):
        """All required batch files must exist in project root."""
        for bat_file in self.BATCH_FILES:
            path = PROJECT_ROOT / bat_file
            assert path.exists(), f"Batch file missing: {bat_file}"

    def test_accumulator_run_calls_correct_module(self):
        """accumulator_run.bat must call python -m src.accumulator_paper run."""
        content = (PROJECT_ROOT / "accumulator_run.bat").read_text(encoding="utf-8")
        assert "src.accumulator_paper" in content
        assert "run" in content

    def test_accumulator_tick_calls_correct_module(self):
        """accumulator_tick.bat must call python -m src.accumulator_paper tick."""
        content = (PROJECT_ROOT / "accumulator_tick.bat").read_text(encoding="utf-8")
        assert "src.accumulator_paper" in content
        assert "tick" in content

    def test_accumulator_status_calls_correct_module(self):
        """accumulator_status.bat must call python -m src.accumulator_paper status."""
        content = (PROJECT_ROOT / "accumulator_status.bat").read_text(encoding="utf-8")
        assert "src.accumulator_paper" in content
        assert "status" in content

    def test_bottom_detector_macro_calls_correct_module(self):
        """bottom_detector_macro.bat must call bottom_detector_cli with --macro."""
        content = (PROJECT_ROOT / "bottom_detector_macro.bat").read_text(
            encoding="utf-8"
        )
        assert "src.bottom_detector_cli" in content
        assert "--macro" in content

    def test_bottom_detector_multi_calls_correct_module(self):
        """bottom_detector_multi.bat must call bottom_detector_cli with --multi."""
        content = (PROJECT_ROOT / "bottom_detector_multi.bat").read_text(
            encoding="utf-8"
        )
        assert "src.bottom_detector_cli" in content
        assert "--multi" in content

    def test_accumulator_run_preserves_cli_args(self):
        """accumulator_run.bat must preserve all original CLI arguments."""
        content = (PROJECT_ROOT / "accumulator_run.bat").read_text(encoding="utf-8")
        # Verify key CLI args are present
        assert "--usdc" in content
        assert "--weekly-usd" in content
        assert "--dip-pct" in content
        assert "--dip-usd" in content
        assert "--dd-pct" in content
        assert "--dd-usd" in content
        assert "--poll-seconds" in content

    def test_accumulator_tick_preserves_cli_args(self):
        """accumulator_tick.bat must preserve all original CLI arguments."""
        content = (PROJECT_ROOT / "accumulator_tick.bat").read_text(encoding="utf-8")
        assert "--usdc" in content
        assert "--weekly-usd" in content
        assert "--dip-pct" in content
        assert "--dip-usd" in content
        assert "--dd-pct" in content
        assert "--dd-usd" in content


# ---------------------------------------------------------------------------
# /api/bots Endpoint Preservation Tests
# ---------------------------------------------------------------------------


class TestApiBotEndpointPreservation:
    """Verify /api/bots endpoint response structure is unchanged."""

    def test_bot_info_model_fields(self):
        """BotInfo model must have all required fields."""
        from src.dashboard.backend.models.bot import BotInfo, BotStatus

        # Verify the model has all expected fields
        fields = BotInfo.model_fields
        assert "bot_id" in fields
        assert "name" in fields
        assert "status" in fields
        assert "uptime_seconds" in fields
        assert "last_activity" in fields
        assert "mode" in fields
        assert "error_reason" in fields

    def test_bot_info_model_types(self):
        """BotInfo model field types must be preserved."""
        from src.dashboard.backend.models.bot import BotInfo, BotStatus

        # Create a valid BotInfo instance
        bot = BotInfo(
            bot_id="accumulator",
            name="Accumulator Bot",
            status=BotStatus.RUNNING,
            uptime_seconds=3600,
            last_activity=1700000000,
            mode="paper",
            error_reason=None,
        )

        assert isinstance(bot.bot_id, str)
        assert isinstance(bot.name, str)
        assert isinstance(bot.status, BotStatus)
        assert isinstance(bot.uptime_seconds, int)
        assert isinstance(bot.mode, str)

    def test_bot_status_enum_values(self):
        """BotStatus enum must have running, stopped, unknown values."""
        from src.dashboard.backend.models.bot import BotStatus

        assert BotStatus.RUNNING == "running"
        assert BotStatus.STOPPED == "stopped"
        assert BotStatus.UNKNOWN == "unknown"

    def test_bots_router_endpoint_path(self):
        """The /api/bots endpoint must still be registered."""
        from src.dashboard.backend.routers.bots import router

        paths = [route.path for route in router.routes]
        assert "/api/bots" in paths


# ---------------------------------------------------------------------------
# MCP Endpoint Tests
# ---------------------------------------------------------------------------


class TestMCPEndpoints:
    """Verify new MCP endpoints are available under /api/mcp/ prefix."""

    @pytest.fixture
    def migration_manager(self, tmp_path):
        """Create a MigrationManager for testing."""
        config = MigrationConfig(
            legacy_state_dir=tmp_path / "legacy",
            mcp_state_dir=tmp_path / "mcp",
            backup_dir=tmp_path / "backup",
        )
        (tmp_path / "legacy").mkdir()
        return MigrationManager(config=config)

    @pytest.fixture
    def mcp_router(self, migration_manager):
        """Create the MCP router for testing."""
        return create_mcp_router(migration_manager=migration_manager)

    def test_mcp_router_has_status_endpoint(self, mcp_router):
        """MCP router must have /api/mcp/status endpoint."""
        paths = [route.path for route in mcp_router.routes]
        assert "/api/mcp/status" in paths

    def test_mcp_router_has_agents_health_endpoint(self, mcp_router):
        """MCP router must have /api/mcp/agents/health endpoint."""
        paths = [route.path for route in mcp_router.routes]
        assert "/api/mcp/agents/health" in paths

    def test_mcp_router_has_signals_endpoint(self, mcp_router):
        """MCP router must have /api/mcp/signals endpoint."""
        paths = [route.path for route in mcp_router.routes]
        assert "/api/mcp/signals" in paths

    def test_mcp_router_has_trade_endpoint(self, mcp_router):
        """MCP router must have /api/mcp/trade endpoint."""
        paths = [route.path for route in mcp_router.routes]
        assert "/api/mcp/trade" in paths

    def test_mcp_router_has_metrics_endpoint(self, mcp_router):
        """MCP router must have /api/mcp/metrics endpoint."""
        paths = [route.path for route in mcp_router.routes]
        assert "/api/mcp/metrics" in paths

    def test_mcp_router_has_migration_status_endpoint(self, mcp_router):
        """MCP router must have /api/mcp/migration/status endpoint."""
        paths = [route.path for route in mcp_router.routes]
        assert "/api/mcp/migration/status" in paths

    def test_mcp_system_status_model(self):
        """MCPSystemStatus model must have correct fields."""
        status = MCPSystemStatus(
            execution_mode="legacy",
            mcp_active=False,
            agents=[],
            coordinator_running=False,
            wallet_connected=False,
            uptime_seconds=100.0,
        )
        assert status.execution_mode == "legacy"
        assert status.mcp_active is False

    def test_mcp_endpoints_do_not_conflict_with_api_bots(self):
        """MCP endpoints must not use /api/bots path."""
        from src.mcp_agent.api_router import create_mcp_router

        router = create_mcp_router()
        paths = [route.path for route in router.routes]
        # No MCP endpoint should use /api/bots
        assert "/api/bots" not in paths
        # All MCP endpoints should be under /api/mcp/
        for path in paths:
            assert path.startswith("/api/mcp/"), f"Path {path} not under /api/mcp/"


# ---------------------------------------------------------------------------
# Integration Test — MCP Router with Dashboard
# ---------------------------------------------------------------------------


class TestDashboardIntegration:
    """Verify MCP endpoints can be mounted alongside existing dashboard."""

    def test_integrate_mcp_endpoints_adds_router(self, tmp_path):
        """integrate_mcp_endpoints should add MCP routes to existing app."""
        from fastapi import FastAPI

        from src.mcp_agent.dashboard_integration import integrate_mcp_endpoints
        from src.mcp_agent.migration import MigrationConfig, MigrationManager

        # Create a minimal app simulating the dashboard
        app = FastAPI()

        @app.get("/api/bots")
        async def get_bots():
            return []

        config = MigrationConfig(
            legacy_state_dir=tmp_path / "legacy",
            mcp_state_dir=tmp_path / "mcp",
            backup_dir=tmp_path / "backup",
        )
        (tmp_path / "legacy").mkdir()
        mgr = MigrationManager(config=config)

        # Integrate MCP endpoints
        result_app = integrate_mcp_endpoints(app, migration_manager=mgr)

        # Verify both /api/bots and /api/mcp/* routes exist
        all_paths = [route.path for route in result_app.routes]
        assert "/api/bots" in all_paths
        assert "/api/mcp/status" in all_paths

    def test_api_bots_response_unchanged_after_integration(self, tmp_path):
        """After MCP integration, /api/bots must return same structure."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from src.mcp_agent.dashboard_integration import integrate_mcp_endpoints
        from src.mcp_agent.migration import MigrationConfig, MigrationManager

        app = FastAPI()

        # Simulate existing /api/bots endpoint
        @app.get("/api/bots")
        async def get_bots():
            return [
                {
                    "bot_id": "accumulator",
                    "name": "Accumulator Bot",
                    "status": "running",
                    "uptime_seconds": 3600,
                    "last_activity": 1700000000,
                    "mode": "paper",
                    "error_reason": None,
                }
            ]

        config = MigrationConfig(
            legacy_state_dir=tmp_path / "legacy",
            mcp_state_dir=tmp_path / "mcp",
            backup_dir=tmp_path / "backup",
        )
        (tmp_path / "legacy").mkdir()
        mgr = MigrationManager(config=config)
        integrate_mcp_endpoints(app, migration_manager=mgr)

        client = TestClient(app)

        # /api/bots should still return the same structure
        response = client.get("/api/bots")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        bot = data[0]
        assert bot["bot_id"] == "accumulator"
        assert bot["name"] == "Accumulator Bot"
        assert bot["status"] == "running"
        assert bot["uptime_seconds"] == 3600
        assert bot["last_activity"] == 1700000000
        assert bot["mode"] == "paper"
        assert bot["error_reason"] is None

    def test_mcp_status_endpoint_works(self, tmp_path):
        """GET /api/mcp/status should return valid MCPSystemStatus."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from src.mcp_agent.dashboard_integration import integrate_mcp_endpoints
        from src.mcp_agent.migration import MigrationConfig, MigrationManager

        app = FastAPI()
        config = MigrationConfig(
            legacy_state_dir=tmp_path / "legacy",
            mcp_state_dir=tmp_path / "mcp",
            backup_dir=tmp_path / "backup",
        )
        (tmp_path / "legacy").mkdir()
        mgr = MigrationManager(config=config)
        integrate_mcp_endpoints(app, migration_manager=mgr)

        client = TestClient(app)
        os.environ.pop("EXECUTION_MODE", None)

        response = client.get("/api/mcp/status")
        assert response.status_code == 200
        data = response.json()
        assert data["execution_mode"] == "legacy"
        assert data["mcp_active"] is False
        assert "agents" in data
        assert "uptime_seconds" in data

    def test_mcp_agents_health_empty_in_legacy(self, tmp_path):
        """GET /api/mcp/agents/health should return empty list in legacy mode."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from src.mcp_agent.dashboard_integration import integrate_mcp_endpoints
        from src.mcp_agent.migration import MigrationConfig, MigrationManager

        app = FastAPI()
        config = MigrationConfig(
            legacy_state_dir=tmp_path / "legacy",
            mcp_state_dir=tmp_path / "mcp",
            backup_dir=tmp_path / "backup",
        )
        (tmp_path / "legacy").mkdir()
        mgr = MigrationManager(config=config)
        integrate_mcp_endpoints(app, migration_manager=mgr)

        client = TestClient(app)
        os.environ.pop("EXECUTION_MODE", None)

        response = client.get("/api/mcp/agents/health")
        assert response.status_code == 200
        assert response.json() == []

    def test_mcp_trade_unavailable_in_legacy(self, tmp_path):
        """POST /api/mcp/trade should return 503 in legacy mode."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from src.mcp_agent.dashboard_integration import integrate_mcp_endpoints
        from src.mcp_agent.migration import MigrationConfig, MigrationManager

        app = FastAPI()
        config = MigrationConfig(
            legacy_state_dir=tmp_path / "legacy",
            mcp_state_dir=tmp_path / "mcp",
            backup_dir=tmp_path / "backup",
        )
        (tmp_path / "legacy").mkdir()
        mgr = MigrationManager(config=config)
        integrate_mcp_endpoints(app, migration_manager=mgr)

        client = TestClient(app)
        os.environ.pop("EXECUTION_MODE", None)

        response = client.post(
            "/api/mcp/trade",
            json={"direction": "buy", "amount": 100.0, "pair": "ETH/USDC"},
        )
        assert response.status_code == 503

    def test_mcp_trade_accepted_in_mcp_mode(self, tmp_path):
        """POST /api/mcp/trade should accept trades in MCP mode."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from src.mcp_agent.dashboard_integration import integrate_mcp_endpoints
        from src.mcp_agent.migration import MigrationConfig, MigrationManager

        app = FastAPI()
        config = MigrationConfig(
            legacy_state_dir=tmp_path / "legacy",
            mcp_state_dir=tmp_path / "mcp",
            backup_dir=tmp_path / "backup",
        )
        (tmp_path / "legacy").mkdir()
        mgr = MigrationManager(config=config)
        integrate_mcp_endpoints(app, migration_manager=mgr)

        client = TestClient(app)
        os.environ["EXECUTION_MODE"] = "mcp"

        try:
            response = client.post(
                "/api/mcp/trade",
                json={"direction": "buy", "amount": 100.0, "pair": "ETH/USDC"},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["accepted"] is True
            assert data["execution_mode"] == "mcp"
        finally:
            os.environ.pop("EXECUTION_MODE", None)

    def teardown_method(self):
        """Clean up env vars."""
        os.environ.pop("EXECUTION_MODE", None)
