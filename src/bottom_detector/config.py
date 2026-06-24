"""Bottom Detector configuration via pydantic-settings.

Reads all bottom-detector parameters from environment variables with the
``BOTTOM_`` prefix (e.g. ``BOTTOM_CONFLUENCE_THRESHOLD``, ``BOTTOM_WEIGHT_VOLUME``).
Values in the ``.env`` file are used as defaults; actual environment variables
take precedence.
"""

from __future__ import annotations

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class BottomDetectorSettings(BaseSettings):
    """Configuration for the Multi-Signal Bottom Detector.

    All fields are read from environment variables with the ``BOTTOM_`` prefix
    and fall back to the ``.env`` file. Validators enforce threshold ordering
    and weight constraints at construction time.
    """

    model_config = SettingsConfigDict(
        env_prefix="BOTTOM_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Thresholds ────────────────────────────────────────────────────
    confluence_threshold: float = Field(default=0.65, ge=0.1, le=0.95)
    exit_threshold: float = Field(default=0.30, ge=0.05, le=0.9)

    # ── Signal weights ────────────────────────────────────────────────
    weight_volume: float = Field(default=0.25, ge=0.0, le=1.0)
    weight_mtf_rsi: float = Field(default=0.35, ge=0.0, le=1.0)
    weight_funding_rate: float = Field(default=0.20, ge=0.0, le=1.0)
    weight_exchange_flow: float = Field(default=0.20, ge=0.0, le=1.0)

    # ── Volume analyzer params ────────────────────────────────────────
    vol_ma_period: int = Field(default=20, ge=1)
    vol_range_period: int = Field(default=100, ge=1)
    vol_threshold: float = Field(default=2.0, ge=1.0, le=10.0)
    vol_max_ratio: float = Field(default=5.0, ge=1.0, le=20.0)
    vol_price_percentile_max: float = Field(default=0.25, ge=0.0, le=1.0)

    # ── Funding rate analyzer params ──────────────────────────────────
    fund_threshold: float = Field(default=-0.0001)
    fund_extreme_rate: float = Field(default=-0.001)
    fund_staleness_hours: float = Field(default=9.0, gt=0.0)

    # ── Exchange flow analyzer params ─────────────────────────────────
    flow_threshold_eth: float = Field(default=10_000.0, ge=0.0)
    flow_max_outflow_eth: float = Field(default=50_000.0, ge=0.0)
    flow_staleness_hours: float = Field(default=25.0, gt=0.0)

    # ── MTF RSI analyzer params ───────────────────────────────────────
    mtf_alignment_window_days: int = Field(default=3, ge=1)

    # ── Integration params ────────────────────────────────────────────
    shallow_tranche_pct: float = Field(default=0.20, ge=0.0, le=1.0)
    flow_api: str = Field(default="")

    # ── Validators ────────────────────────────────────────────────────

    @model_validator(mode="after")
    def _validate_thresholds(self) -> "BottomDetectorSettings":
        """Exit threshold must be strictly less than confluence threshold."""
        if self.exit_threshold >= self.confluence_threshold:
            raise ValueError(
                f"exit_threshold ({self.exit_threshold}) must be strictly less than "
                f"confluence_threshold ({self.confluence_threshold})"
            )
        return self

    @model_validator(mode="after")
    def _validate_weights(self) -> "BottomDetectorSettings":
        """All weights must be non-negative and at least one must be > 0."""
        weights = [
            self.weight_volume,
            self.weight_mtf_rsi,
            self.weight_funding_rate,
            self.weight_exchange_flow,
        ]
        if any(w < 0 for w in weights):
            raise ValueError("All signal weights must be non-negative")
        if sum(weights) == 0:
            raise ValueError(
                "At least one signal weight must be greater than zero"
            )
        return self
