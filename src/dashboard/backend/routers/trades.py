"""Trades router — GET /api/trades endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Query

from src.dashboard.backend.models.trade import Trade
from src.dashboard.backend.services.trade_store import TradeStore

router = APIRouter()

# Module-level singleton
_trade_store = TradeStore()


@router.get("/api/trades", response_model=list[Trade])
async def get_trades(
    limit: int = Query(default=50, ge=1, le=500, description="Number of trades to return (1–500)"),
    bot: str | None = Query(default=None, description="Filter by bot name"),
) -> list[Trade]:
    """Return trade history sorted by timestamp descending.

    - limit: 1–500 (default 50), invalid values return 422
    - bot: optional bot name filter
    - Returns empty array if no trades found
    """
    return _trade_store.get_trades(limit=limit, bot=bot)
