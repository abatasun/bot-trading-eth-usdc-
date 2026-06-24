"""Candlestick data models."""

from enum import Enum

from pydantic import BaseModel


class CandleInterval(str, Enum):
    """Supported candlestick intervals."""

    M1 = "1m"
    M5 = "5m"
    M15 = "15m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"


class Candle(BaseModel):
    """Single OHLCV candlestick data point."""

    timestamp: int  # Unix milliseconds
    open: float
    high: float
    low: float
    close: float
    volume: float
