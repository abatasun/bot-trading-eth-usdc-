"""Candles router — Historical candlestick data endpoint."""

from fastapi import APIRouter, Query, Response
from fastapi.responses import JSONResponse

from src.dashboard.backend.models.candle import Candle, CandleInterval
from src.dashboard.backend.services.price_service import get_price_service

router = APIRouter()

# Valid interval values for error messages
VALID_INTERVALS = [interval.value for interval in CandleInterval]


@router.get("/api/candles", response_model=None)
async def get_candles(
    response: Response,
    interval: str = Query(default="1h"),
    limit: int = Query(default=200),
) -> list[dict] | JSONResponse:
    """Return historical candlestick data for ETH/USDC.

    Args:
        interval: Candle interval (1m, 5m, 15m, 1h, 4h, 1d). Default: 1h.
        limit: Number of candles to return (1-1000). Default: 200.

    Returns:
        List of candle objects sorted by timestamp ascending.
    """
    # Validate interval
    if interval not in VALID_INTERVALS:
        return JSONResponse(
            status_code=422,
            content={
                "error": f"Invalid interval '{interval}'. Valid intervals: {', '.join(VALID_INTERVALS)}"
            },
        )

    # Validate limit
    if not isinstance(limit, int) or limit < 1 or limit > 1000:
        return JSONResponse(
            status_code=422,
            content={
                "error": f"Invalid limit '{limit}'. Valid range: 1\u20131000."
            },
        )

    price_service = get_price_service()

    # Check if Binance is disconnected and no cache available
    if not price_service.binance_connected and not price_service.cache_available:
        return JSONResponse(
            status_code=503,
            content={
                "error": "Candle data not available. Binance is unreachable and no cached data exists."
            },
        )

    # Get cached candles
    candles = await price_service.get_cached_candles(interval, limit)

    # Add stale header if Binance is disconnected but cache has data
    if not price_service.binance_connected and price_service.cache_available:
        response.headers["X-Data-Stale"] = "true"

    return [candle.model_dump() for candle in candles]
