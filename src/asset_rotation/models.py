"""Data models for the asset rotation bot."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


@dataclass
class AssetStrength:
    symbol: str
    composite_score: float  # 0.0–1.0
    rank: int               # 1=best
    signals: dict[str, float]  # sub-scores: rsi, ema_slope, nday_return, vol_adj
    price: float
    timestamp: int

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "composite_score": self.composite_score,
            "rank": self.rank,
            "signals": self.signals,
            "price": self.price,
            "timestamp": self.timestamp,
        }

    @classmethod
    def from_dict(cls, d: dict) -> AssetStrength:
        return cls(
            symbol=d["symbol"],
            composite_score=d["composite_score"],
            rank=d["rank"],
            signals=d["signals"],
            price=d["price"],
            timestamp=d["timestamp"],
        )


@dataclass
class PortfolioState:
    version: int = 1
    cash_usd: float = 6000.0
    holdings: dict[str, float] = field(default_factory=dict)  # symbol -> amount
    equity_peak_usd: float = 0.0
    entry_prices: dict = field(default_factory=dict)
    last_eval_timestamp: int | None = None
    updated_at: str = ""

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "cash_usd": self.cash_usd,
            "holdings": self.holdings,
            "equity_peak_usd": self.equity_peak_usd,
            "entry_prices": dict(self.entry_prices),
            "last_eval_timestamp": self.last_eval_timestamp,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> PortfolioState:
        return cls(
            version=d.get("version", 1),
            cash_usd=d.get("cash_usd", 6000.0),
            holdings=d.get("holdings", {}),
            equity_peak_usd=d.get("equity_peak_usd", 0.0),
            entry_prices=d.get("entry_prices", {}),
            last_eval_timestamp=d.get("last_eval_timestamp"),
            updated_at=d.get("updated_at", ""),
        )


@dataclass
class RotationDecision:
    action: Literal["HOLD", "ROTATE_IN", "ROTATE_OUT"]
    from_symbol: str = ""
    to_symbol: str = ""
    tranche_amount_usd: float = 0.0
    reason: str = ""
    scores: dict[str, float] = field(default_factory=dict)