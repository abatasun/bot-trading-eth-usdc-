"""PnL router — GET /api/pnl endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Query

from src.dashboard.backend.models.pnl import PnLResponse
from src.dashboard.backend.services.trade_store import TradeStore

router = APIRouter()

# Module-level singleton
_trade_store = TradeStore()


@router.get("/api/pnl", response_model=PnLResponse)
async def get_pnl(
    days: int = Query(default=7, ge=1, le=90, description="Number of days for daily P/L (1–90)"),
) -> PnLResponse:
    """Return daily and weekly P/L data.

    - days: 1–90 (default 7), invalid values return 422
    - Returns data_available=false if no trade CSV files found
    """
    return _trade_store.get_pnl(days=days)
