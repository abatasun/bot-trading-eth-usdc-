"""Health check router."""

from datetime import datetime, timezone

from fastapi import APIRouter

from src.dashboard.backend.models.health import HealthResponse

router = APIRouter()


@router.get("/api/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """Return health status with current UTC timestamp in ISO 8601 format."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return HealthResponse(status="ok", timestamp=now)
