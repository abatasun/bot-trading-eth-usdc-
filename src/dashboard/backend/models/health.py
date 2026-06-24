"""Health check response model."""

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Response model for GET /api/health."""

    status: str = "ok"
    timestamp: str  # ISO 8601 UTC, e.g. "2024-01-15T10:30:00Z"
