"""Alerts router — GET /api/alerts endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Query

from src.dashboard.backend.models.alert import Alert
from src.dashboard.backend.services.alert_store import AlertStore

router = APIRouter()

# Module-level singleton
_alert_store = AlertStore()


@router.get("/api/alerts", response_model=list[Alert])
async def get_alerts(
    limit: int = Query(default=50, ge=1, le=200, description="Number of alerts to return (1–200)"),
    type: str | None = Query(default=None, description="Filter by alert type (bottom_detected, macro_bottom, rsi_divergence)"),
) -> list[Alert]:
    """Return alert history sorted by timestamp descending.

    - limit: 1–200 (default 50), invalid values return 422
    - type: optional AlertType filter
    - Returns empty array if no alerts found
    """
    return _alert_store.get_alerts(limit=limit, alert_type=type)
