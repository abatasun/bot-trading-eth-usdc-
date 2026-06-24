"""Profit/Loss data models."""

from pydantic import BaseModel


class DailyPnL(BaseModel):
    """P/L data for a single day."""

    date: str  # YYYY-MM-DD
    pnl_usd: float
    equity_start: float
    equity_end: float


class WeeklyPnL(BaseModel):
    """P/L data for the current week."""

    pnl_usd: float
    equity_start: float
    equity_end: float
    start_date: str
    end_date: str


class PnLResponse(BaseModel):
    """Response model for GET /api/pnl."""

    daily_pnl: list[DailyPnL]
    weekly_pnl: WeeklyPnL
    data_available: bool
