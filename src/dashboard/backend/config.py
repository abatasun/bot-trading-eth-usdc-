"""Dashboard backend configuration."""

import logging
import sys

from pydantic import field_validator
from pydantic_settings import BaseSettings

logger = logging.getLogger(__name__)


class AppConfig(BaseSettings):
    """Application configuration loaded from environment variables."""

    dashboard_port: int = 8000  # env: DASHBOARD_PORT
    dashboard_cors_origin: str = "http://localhost:3000"  # env: DASHBOARD_CORS_ORIGIN

    model_config = {"env_prefix": ""}

    @field_validator("dashboard_port", mode="before")
    @classmethod
    def validate_port(cls, v: object) -> int:
        """Validate port is an integer in range 1024–65535.

        If invalid, logs the error with the invalid value and valid range,
        then exits with non-zero code.
        """
        # Reject non-integer types (but allow string representations of ints
        # since env vars come in as strings)
        try:
            port = int(v)
        except (TypeError, ValueError):
            logger.error(
                "Invalid DASHBOARD_PORT value '%s': must be an integer in range 1024–65535",
                v,
            )
            sys.exit(1)

        if port < 1024 or port > 65535:
            logger.error(
                "Invalid DASHBOARD_PORT value '%s': must be in range 1024–65535",
                port,
            )
            sys.exit(1)

        return port
