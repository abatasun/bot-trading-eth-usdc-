"""Core data models for the Multi-Signal Bottom Detector.

Defines the shared data structures used across all bottom detector components:
signal analyzers, confluence scorer, state persistence, and serialization.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class SignalResult:
    """Standardized result returned by each signal analyzer.

    Every analyzer (volume, MTF RSI, funding rate, exchange flow) returns
    a SignalResult so the confluence scorer can treat them uniformly.
    """

    signal_type: str  # "volume", "mtf_rsi", "funding_rate", "exchange_flow"
    strength: float  # 0.0 to 1.0
    available: bool  # True if signal could be computed
    status: str  # "ok", "insufficient_data", "unavailable", "flat_market", etc.
    timestamp: int  # Unix timestamp of evaluation
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass
class FundingRateEntry:
    """A single funding rate data point."""

    timestamp: int  # Unix timestamp
    rate: float  # e.g., -0.0001 = -0.01%


@dataclass
class FlowEntry:
    """A single exchange net-flow data point."""

    timestamp: int  # Unix timestamp
    net_flow: float  # Positive = inflow, negative = outflow (ETH)


@dataclass
class ConfluenceResult:
    """Output of the confluence scorer combining all signal strengths."""

    score: float  # 0.0 to 1.0
    status: str  # "ok", "no_data", "zero_weights"
    signal_strengths: dict[str, float] = field(default_factory=dict)
    signal_available: dict[str, bool] = field(default_factory=dict)
    effective_weights: dict[str, float] = field(default_factory=dict)
    excluded_signals: list[str] = field(default_factory=list)
    timestamp: int = 0


@dataclass
class DetectorState:
    """Persisted state of the bottom detector between evaluation cycles."""

    last_eval_timestamp: int | None = None
    confluence_score: float = 0.0
    signal_active: dict[str, bool] = field(default_factory=dict)
    is_buy_active: bool = False  # True while score > exit_threshold after crossing entry
    last_buy_recommendation_ts: int | None = None
    last_notification_ts: int | None = None  # For Telegram dedup


@dataclass
class ScorerConfig:
    """Weight configuration for the confluence scorer."""

    weight_volume: float = 0.25
    weight_mtf_rsi: float = 0.35
    weight_funding_rate: float = 0.20
    weight_exchange_flow: float = 0.20
