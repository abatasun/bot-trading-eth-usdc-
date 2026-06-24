"""Tests for dashboard backend configuration (AppConfig)."""

import os
import subprocess
import sys
from unittest.mock import patch

import pytest

from src.dashboard.backend.config import AppConfig


class TestAppConfigDefaults:
    """Test default configuration values."""

    def test_default_port(self):
        """Default port should be 8000."""
        config = AppConfig()
        assert config.dashboard_port == 8000

    def test_default_cors_origin(self):
        """Default CORS origin should be http://localhost:3000."""
        config = AppConfig()
        assert config.dashboard_cors_origin == "http://localhost:3000"


class TestPortValidation:
    """Test port validation logic."""

    def test_valid_port_minimum(self):
        """Port 1024 (minimum) should be accepted."""
        config = AppConfig(dashboard_port=1024)
        assert config.dashboard_port == 1024

    def test_valid_port_maximum(self):
        """Port 65535 (maximum) should be accepted."""
        config = AppConfig(dashboard_port=65535)
        assert config.dashboard_port == 65535

    def test_valid_port_typical(self):
        """Typical port values should be accepted."""
        config = AppConfig(dashboard_port=3000)
        assert config.dashboard_port == 3000

    def test_port_below_range_exits(self):
        """Port below 1024 should cause sys.exit(1)."""
        with pytest.raises(SystemExit) as exc_info:
            AppConfig(dashboard_port=1023)
        assert exc_info.value.code == 1

    def test_port_zero_exits(self):
        """Port 0 should cause sys.exit(1)."""
        with pytest.raises(SystemExit) as exc_info:
            AppConfig(dashboard_port=0)
        assert exc_info.value.code == 1

    def test_port_above_range_exits(self):
        """Port above 65535 should cause sys.exit(1)."""
        with pytest.raises(SystemExit) as exc_info:
            AppConfig(dashboard_port=65536)
        assert exc_info.value.code == 1

    def test_port_negative_exits(self):
        """Negative port should cause sys.exit(1)."""
        with pytest.raises(SystemExit) as exc_info:
            AppConfig(dashboard_port=-1)
        assert exc_info.value.code == 1

    def test_port_string_integer_accepted(self):
        """String representation of valid integer should be accepted (env var behavior)."""
        config = AppConfig(dashboard_port="8080")
        assert config.dashboard_port == 8080

    def test_port_non_numeric_string_exits(self):
        """Non-numeric string should cause sys.exit(1)."""
        with pytest.raises(SystemExit) as exc_info:
            AppConfig(dashboard_port="abc")
        assert exc_info.value.code == 1

    def test_port_float_string_exits(self):
        """Float string should cause sys.exit(1)."""
        with pytest.raises(SystemExit) as exc_info:
            AppConfig(dashboard_port="8000.5")
        assert exc_info.value.code == 1


class TestEnvironmentVariables:
    """Test environment variable support."""

    def test_dashboard_port_env_var(self, monkeypatch):
        """DASHBOARD_PORT env var should set the port."""
        monkeypatch.setenv("DASHBOARD_PORT", "9000")
        config = AppConfig()
        assert config.dashboard_port == 9000

    def test_dashboard_cors_origin_env_var(self, monkeypatch):
        """DASHBOARD_CORS_ORIGIN env var should set the CORS origin."""
        monkeypatch.setenv("DASHBOARD_CORS_ORIGIN", "http://localhost:5173")
        config = AppConfig()
        assert config.dashboard_cors_origin == "http://localhost:5173"

    def test_invalid_port_env_var_exits(self, monkeypatch):
        """Invalid DASHBOARD_PORT env var should cause sys.exit(1)."""
        monkeypatch.setenv("DASHBOARD_PORT", "not_a_number")
        with pytest.raises(SystemExit) as exc_info:
            AppConfig()
        assert exc_info.value.code == 1


class TestCreateApp:
    """Test FastAPI application creation."""

    def test_create_app_default_config(self):
        """create_app with default config should return a FastAPI app."""
        from src.dashboard.backend.main import create_app

        app = create_app()
        assert app.title == "Trading Dashboard API"

    def test_create_app_custom_config(self):
        """create_app with custom config should use the provided config."""
        from src.dashboard.backend.main import create_app

        config = AppConfig(dashboard_port=9000, dashboard_cors_origin="http://example.com")
        app = create_app(config)
        assert app.title == "Trading Dashboard API"

    def test_cors_middleware_configured(self):
        """CORS middleware should be configured with the correct origin."""
        from src.dashboard.backend.main import create_app

        config = AppConfig(dashboard_cors_origin="http://myapp.local:4000")
        app = create_app(config)

        # Check that CORSMiddleware is in the middleware stack
        middleware_classes = [m.cls.__name__ for m in app.user_middleware]
        assert "CORSMiddleware" in middleware_classes

    def test_cors_allows_configured_methods(self):
        """CORS should allow GET, POST, PUT, DELETE, OPTIONS methods."""
        from src.dashboard.backend.main import create_app

        config = AppConfig()
        app = create_app(config)

        # Find the CORS middleware config
        cors_middleware = None
        for m in app.user_middleware:
            if m.cls.__name__ == "CORSMiddleware":
                cors_middleware = m
                break

        assert cors_middleware is not None
        expected_methods = ["GET", "POST", "PUT", "DELETE", "OPTIONS"]
        assert cors_middleware.kwargs["allow_methods"] == expected_methods
