"""Signals router — GET /api/signals and GET /api/signals/bottom endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from src.dashboard.backend.models.signal import BottomSignal, Signal
from src.dashboard.backend.services.signal_service import SignalService

router = APIRouter()

# Module-level singleton
_signal_service = SignalService()


@router.get("/api/signals", response_model=list[Signal])
async def get_signals(
    from_ts: int | None = Query(
        default=None,
        alias="from",
        description="Start timestamp (Unix seconds, inclusive)",
    ),
    to_ts: int | None = Query(
        default=None,
        alias="to",
        description="End timestamp (Unix seconds, inclusive)",
    ),
) -> list[Signal]:
    """Return buy/sell signals sorted by timestamp descending (max 500).

    - from/to: optional Unix timestamp seconds filter (inclusive)
    - Negative values or from > to return error
    - Returns empty array if no signals found
    """
    # Validate: negative timestamps
    if from_ts is not None and from_ts < 0:
        raise HTTPException(
            status_code=422,
            detail="Parameter 'from' must not be negative",
        )
    if to_ts is not None and to_ts < 0:
        raise HTTPException(
            status_code=422,
            detail="Parameter 'to' must not be negative",
        )

    # Validate: from > to
    if from_ts is not None and to_ts is not None and from_ts > to_ts:
        raise HTTPException(
            status_code=422,
            detail="Parameter 'from' must not be greater than 'to'",
        )

    return _signal_service.get_signals(from_ts=from_ts, to_ts=to_ts)


@router.get("/api/signals/bottom", response_model=list[BottomSignal])
async def get_bottom_signals() -> list[BottomSignal]:
    """Return bottom detector signals with confluence scores.

    Reads from bottom_detector_state_*.json and macro_bottom_state_*.json files.
    """
    return _signal_service.get_bottom_signals()
