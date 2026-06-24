"""Trade history models."""

from pydantic import BaseModel


class Trade(BaseModel):
    """Single trade record from CSV logs."""

    timestamp: str  # ISO 8601 UTC
    bot_name: str
    action: str  # "buy" or "sell"
    price: float
    amount: float
    total_value: float  # price × amount
