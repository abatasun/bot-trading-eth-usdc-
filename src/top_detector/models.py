"""Core data models for the Altcoin Top Detector.

Defines the shared data structures used across all top detector components:
signal analyzers, confluence scorer, state persistence, and serialization.

Reuses SignalResult from src/bottom_detector/models.py for consistency.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Reuse SignalResult from bottom_detector for codebase consistency
from src.bottom_detector.models import SignalResult  # noqa: F401


@dataclass
class TopDetectorState:
    """Persisted state of the top detector for a single asset."""

    version: int = 1
    last_eval_timestamp: int | None = None
    confluence_score: float = 0.0
    signal_active: dict[str, bool] = field(default_factory=dict)
    is_alert_active: bool = False  # True while score > exit_threshold after crossing entry
    last_notification_ts: int | None = None  # For Telegram dedup
    updated_at: str = ""  # ISO 8601 string


@dataclass
class TopScorerConfig:
    """Weight configuration for the top detector confluence scorer."""

    weight_rsi_overbought: float = 0.25
    weight_ema_overextension: float = 0.25
    weight_funding_rate: float = 0.20
    weight_bearish_divergence: float = 0.15
    weight_bollinger_band: float = 0.15


@dataclass
class ConfluenceResult:
    """Output of the confluence scorer combining all signal strengths."""

    score: float  # 0.0 to 1.0
    status: str  # "ok", "no_data", "zero_weights"
    signal_details: dict[str, object] = field(default_factory=dict)
    effective_weights: dict[str, float] = field(default_factory=dict)
