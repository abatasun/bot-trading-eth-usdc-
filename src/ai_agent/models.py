"""Shared data models for the Trading Decision Agent.

Defines all enums, dataclasses, and configuration models used across
the agent's components: signal aggregation, composite scoring,
decision generation, position sizing, and performance tracking.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


# ─── Enums ────────────────────────────────────────────────────────────────────


class SignalDirection(str, Enum):
    """Direction of a trading signal."""

    BULLISH = "bullish"
    BEARISH = "bearish"
    NEUTRAL = "neutral"


class TradeAction(str, Enum):
    """Possible trading actions."""

    BUY = "buy"
    SELL = "sell"
    HOLD = "hold"


# ─── Signal Models ────────────────────────────────────────────────────────────


@dataclass
class NormalizedSignal:
    """Standardized signal from any source.

    Every signal adapter converts its raw output into this format
    so the composite scorer can process all sources uniformly.
    """

    source: str  # e.g., "regime_detector"
    direction: SignalDirection  # bullish/bearish/neutral
    strength: float  # 0.0 to 1.0
    timeframe: str  # e.g., "1h", "4h"
    timestamp: int  # UTC epoch seconds
    raw_data: dict = field(default_factory=dict)
    available: bool = True


@dataclass
class SignalBundle:
    """Collection of all signals for one evaluation cycle."""

    signals: dict[str, NormalizedSignal]  # source_id -> signal
    collected_at: int  # UTC epoch seconds
    unavailable_sources: list[str] = field(default_factory=list)


# ─── Score Models ─────────────────────────────────────────────────────────────


@dataclass
class ScoreResult:
    """Result of composite score calculation with breakdown.

    Stores the final score plus every intermediate adjustment
    for full transparency and logging.
    """

    composite_score: float  # -1.0 to +1.0
    raw_weighted_sum: float  # before adjustments
    confluence_bonus: float  # 0.0 or multiplier applied
    regime_bias: float  # -0.1, 0, or +0.1
    conflict_penalty: float  # 0.0 or reduction applied
    per_source_contribution: dict[str, float] = field(default_factory=dict)


# ─── Position Sizing Models ───────────────────────────────────────────────────


@dataclass
class SizeResult:
    """Result of position size calculation."""

    recommended_pct: float  # percentage of available balance
    recommended_usd: float  # absolute USD value
    base_pct: float  # before adjustments
    regime_adjustment: float  # multiplier applied
    exposure_adjustment: float  # multiplier applied
    capped: bool = False  # True if hit absolute max
    too_small: bool = False  # True if below minimum


# ─── Decision Models ──────────────────────────────────────────────────────────


@dataclass
class DecisionOutput:
    """Final trading decision output.

    Written to logs/ai_agent_decision.json each evaluation cycle.
    """

    action: TradeAction
    confidence: float  # 0.0 to 1.0 (abs of composite_score)
    composite_score: float  # -1.0 to +1.0 (raw)
    recommended_size: float  # percentage of available balance
    recommended_size_usd: float  # absolute USD value
    reasoning: str  # human-readable, max 500 chars
    timestamp: int  # UTC epoch seconds
    decision_id: str  # unique identifier
    suppressed_by: Optional[str] = None  # "cooldown", "no_position", etc.


# ─── Portfolio Models ─────────────────────────────────────────────────────────


@dataclass
class PortfolioSnapshot:
    """Current portfolio state for decision-making."""

    eth_balance: float
    usdc_balance: float
    eth_price_usd: float
    total_value_usd: float
    exposure_pct: float  # ETH value / total value * 100


# ─── Performance Models ───────────────────────────────────────────────────────


@dataclass
class TradeOutcome:
    """24h outcome of a recorded decision."""

    decision_id: str
    price_at_decision: float
    price_after_24h: float
    pct_change: float
    unrealized_pnl_usd: float
    profitable: bool  # price moved in predicted direction


@dataclass
class PerformanceSummary:
    """Performance metrics for the agent."""

    total_decisions: int
    buy_count: int
    sell_count: int
    hold_count: int
    overall_hit_rate: float
    hit_rate_per_source: dict[str, float]
    avg_confidence_winners: float
    avg_confidence_losers: float
    best_source: str
    worst_source: str


# ─── Agent State ──────────────────────────────────────────────────────────────


@dataclass
class AgentState:
    """Runtime state of the agent."""

    last_buy_ts: Optional[int] = None
    last_sell_ts: Optional[int] = None
    last_decision: Optional[DecisionOutput] = None
    consecutive_unavailable_cycles: int = 0
    evaluation_count: int = 0
    started_at: Optional[int] = None


# ─── Configuration ────────────────────────────────────────────────────────────


@dataclass
class AgentConfig:
    """All configurable parameters for the Trading Decision Agent.

    Validation rules:
    - signal_weights values must sum to 1.0 (±0.01)
    - buy_threshold and sell_threshold must be in [0.0, 1.0]
    - cooldown periods must be non-negative
    """

    # Signal weights (must sum to 1.0)
    signal_weights: dict[str, float] = field(default_factory=lambda: {
        "regime_detector": 0.20,
        "bottom_detector_multi": 0.20,
        "bottom_detector_macro": 0.10,
        "rsi_divergence": 0.20,
        "ml_classifier": 0.15,
        "price_action": 0.15,
    })

    # Confidence thresholds
    buy_threshold: float = 0.6
    sell_threshold: float = 0.6

    # Cooldown periods (seconds)
    buy_cooldown_sec: int = 3600  # 1 hour
    sell_cooldown_sec: int = 7200  # 2 hours

    # Position sizing
    min_size_pct: float = 5.0  # at threshold
    max_size_pct: float = 25.0  # at confidence 1.0
    absolute_max_pct: float = 30.0  # hard cap
    min_trade_usd: float = 10.0  # minimum trade value

    # Regime adjustments
    volatile_size_reduction: float = 0.30  # reduce by 30%
    trending_up_buy_boost: float = 0.20  # increase by 20%

    # Confluence
    confluence_bonus_pct: float = 0.20  # 20% boost

    # Exposure rebalancing
    high_exposure_threshold: float = 70.0
    low_exposure_threshold: float = 30.0
    high_exposure_buy_reduction: float = 0.50
    high_exposure_sell_boost: float = 0.25
    low_exposure_buy_boost: float = 0.25
    low_exposure_sell_reduction: float = 0.50

    # Evaluation
    eval_interval_sec: int = 900  # 15 minutes

    # Performance learning
    weight_reduction_threshold: float = 0.40  # hit rate below 40%
    weight_boost_threshold: float = 0.60  # hit rate above 60%
    weight_reduction_factor: float = 0.50  # reduce by 50%
    weight_boost_factor: float = 0.25  # increase by 25%
    max_weight_multiplier: float = 2.0  # cap at 2x base

    def __post_init__(self) -> None:
        """Validate configuration on creation."""
        self.validate()

    def validate(self) -> None:
        """Validate all configuration values.

        Raises:
            ValueError: If any validation rule is violated.
        """
        # Weights must sum to 1.0 (±0.01)
        weight_sum = sum(self.signal_weights.values())
        if abs(weight_sum - 1.0) > 0.01:
            raise ValueError(
                f"signal_weights must sum to 1.0 (±0.01), got {weight_sum:.4f}"
            )

        # Thresholds must be in [0.0, 1.0]
        if not (0.0 <= self.buy_threshold <= 1.0):
            raise ValueError(
                f"buy_threshold must be in [0.0, 1.0], got {self.buy_threshold}"
            )
        if not (0.0 <= self.sell_threshold <= 1.0):
            raise ValueError(
                f"sell_threshold must be in [0.0, 1.0], got {self.sell_threshold}"
            )

        # Cooldowns must be non-negative
        if self.buy_cooldown_sec < 0:
            raise ValueError(
                f"buy_cooldown_sec must be non-negative, got {self.buy_cooldown_sec}"
            )
        if self.sell_cooldown_sec < 0:
            raise ValueError(
                f"sell_cooldown_sec must be non-negative, got {self.sell_cooldown_sec}"
            )
