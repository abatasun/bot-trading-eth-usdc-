"""Signal data models."""

from enum import Enum

from pydantic import BaseModel, Field


class SignalType(str, Enum):
    """Buy or sell signal type."""

    BUY = "buy"
    SELL = "sell"


class Signal(BaseModel):
    """Trading signal extracted from bot state/trade files."""

    timestamp: str  # ISO 8601 UTC
    type: SignalType
    price: float = Field(gt=0)
    bot_source: str
    reason: str = Field(max_length=200)


class BottomSignal(BaseModel):
    """Bottom detector signal with confluence data."""

    timestamp: str  # ISO 8601 UTC
    asset: str
    confluence_score: float
    signals_detail: list[dict]  # individual signal strengths
    alert_fired: bool
