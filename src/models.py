"""Domain models."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from uuid import uuid4


class Side(str, Enum):
    BUY = "buy"
    SELL = "sell"


class TradeStatus(str, Enum):
    OPEN = "open"
    CLOSED = "closed"


@dataclass
class Candle:
    ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass
class Position:
    id: str = field(default_factory=lambda: str(uuid4()))
    side: Side = Side.BUY
    entry_price: float = 0.0
    size_eth: float = 0.0
    size_usdc: float = 0.0
    stop_loss: float = 0.0
    take_profit: float = 0.0
    trailing_active: bool = False
    high_water: float = 0.0
    opened_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    status: TradeStatus = TradeStatus.OPEN

    def unrealized_pnl_pct(self, mark: float) -> float:
        if self.entry_price <= 0:
            return 0.0
        return (mark - self.entry_price) / self.entry_price


@dataclass
class Signal:
    should_buy: bool = False
    should_sell: bool = False
    reason: str = ""
    meta: dict = field(default_factory=dict)
    # SL/TP eksplisit dari strategi (mis. ATR-based). Jika None, RiskManager
    # pakai default % dari Settings. Harga absolut (bukan persen).
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None


@dataclass
class AccountSnapshot:
    eth_balance: float
    usdc_balance: float
    eth_price_usd: float
    equity_usd: float
    gas_gwei: Optional[float] = None
