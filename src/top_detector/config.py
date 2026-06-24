"""Top Detector configuration via pydantic-settings.

Reads all top-detector parameters from environment variables with the
``TOP_`` prefix (e.g. ``TOP_CONFLUENCE_THRESHOLD``, ``TOP_WEIGHT_RSI_OVERBOUGHT``).
Values in the ``.env`` file are used as defaults; actual environment variables
take precedence.
"""

from __future__ import annotations

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class TopDetectorSettings(BaseSettings):
    """Configuration for the Altcoin Top Detector.

    All fields are read from environment variables with the ``TOP_`` prefix
    and fall back to the ``.env`` file. Validators enforce threshold ordering,
    weight constraints, and asset list validity at construction time.
    """

    model_config = SettingsConfigDict(
        env_prefix="TOP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Thresholds ────────────────────────────────────────────────────
    confluence_threshold: float = Field(default=0.45, ge=0.1, le=0.95)
    exit_threshold: float = Field(default=0.25, ge=0.05, le=0.9)

    # ── Tiered action thresholds ──────────────────────────────────────
    # Grid bot: react at caution level (more sensitive)
    # Swing bot: react at warning/critical level (higher accuracy)
    tier_caution: float = Field(default=0.45, ge=0.1, le=0.95)
    tier_warning: float = Field(default=0.50, ge=0.1, le=0.95)
    tier_critical: float = Field(default=0.55, ge=0.1, le=0.95)

    # ── Signal weights ────────────────────────────────────────────────
    weight_rsi_overbought: float = Field(default=0.25, ge=0.0, le=1.0)
    weight_ema_overextension: float = Field(default=0.25, ge=0.0, le=1.0)
    weight_funding_rate: float = Field(default=0.20, ge=0.0, le=1.0)
    weight_bearish_divergence: float = Field(default=0.15, ge=0.0, le=1.0)
    weight_bollinger_band: float = Field(default=0.15, ge=0.0, le=1.0)

    # ── RSI overbought params ─────────────────────────────────────────
    rsi_threshold_4h: float = Field(default=70.0, ge=50.0, le=100.0)
    rsi_threshold_daily: float = Field(default=75.0, ge=50.0, le=100.0)
    rsi_threshold_weekly: float = Field(default=80.0, ge=50.0, le=100.0)

    # ── EMA overextension params ──────────────────────────────────────
    ema_min_threshold_pct: float = Field(default=8.0, ge=1.0, le=50.0)
    ema_max_threshold_pct: float = Field(default=20.0, ge=2.0, le=100.0)

    # ── Funding rate params ───────────────────────────────────────────
    fund_threshold: float = Field(default=0.0001)
    fund_extreme_rate: float = Field(default=0.001)
    fund_staleness_hours: float = Field(default=9.0, gt=0.0)

    # ── Bearish divergence params ─────────────────────────────────────
    divergence_pivot_lookback: int = Field(default=5, ge=2, le=20)
    divergence_window: int = Field(default=20, ge=5, le=100)
    divergence_max_rsi_decline: float = Field(default=15.0, ge=1.0, le=50.0)

    # ── Bollinger Band params ─────────────────────────────────────────
    bb_period: int = Field(default=20, ge=5, le=100)
    bb_std_multiplier: float = Field(default=2.0, ge=1.0, le=4.0)
    bb_breach_scale: float = Field(default=0.5, ge=0.1, le=2.0)

    # ── Asset list ────────────────────────────────────────────────────
    multi_assets: str = Field(default="")  # TOP_MULTI_ASSETS, comma-separated

    # ── Validators ────────────────────────────────────────────────────

    @model_validator(mode="after")
    def _validate_thresholds(self) -> "TopDetectorSettings":
        """Exit threshold must be strictly less than confluence threshold."""
        if self.exit_threshold >= self.confluence_threshold:
            raise ValueError(
                f"exit_threshold ({self.exit_threshold}) must be strictly less than "
                f"confluence_threshold ({self.confluence_threshold})"
            )
        return self

    @model_validator(mode="after")
    def _validate_weights(self) -> "TopDetectorSettings":
        """All weights must be non-negative and at least one must be > 0."""
        weights = [
            self.weight_rsi_overbought,
            self.weight_ema_overextension,
            self.weight_funding_rate,
            self.weight_bearish_divergence,
            self.weight_bollinger_band,
        ]
        if any(w < 0 for w in weights):
            raise ValueError("All signal weights must be non-negative")
        if sum(weights) == 0:
            raise ValueError(
                "At least one signal weight must be greater than zero"
            )
        return self

    @model_validator(mode="after")
    def _validate_multi_assets(self) -> "TopDetectorSettings":
        """Validate that each symbol in multi_assets is alphanumeric."""
        if not self.multi_assets.strip():
            return self
        symbols = [s.strip() for s in self.multi_assets.split(",")]
        for symbol in symbols:
            if not symbol:
                continue
            if not symbol.isalnum():
                raise ValueError(
                    f"Invalid symbol in multi_assets: '{symbol}' "
                    f"(must be alphanumeric)"
                )
        return self

    def get_asset_list(self) -> list[str]:
        """Parse multi_assets into a list of uppercase symbols.

        Returns the default asset list if multi_assets is empty.
        """
        default_assets = [
            "ETH", "BTC", "SOL", "XRP", "DOGE",
            "XLM", "AVAX", "NEAR", "SUI", "LTC", "TRX",
        ]
        if not self.multi_assets.strip():
            return default_assets
        symbols = [s.strip().upper() for s in self.multi_assets.split(",") if s.strip()]
        return symbols

    def get_alert_tier(self, score: float) -> str:
        """Determine the alert tier based on confluence score.

        Returns
        -------
        str
            One of: "none", "caution", "warning", "critical"

            - "none": score below all thresholds, no action needed
            - "caution": grid bot should shrink range / reduce size
            - "warning": swing bot should stop new longs / take partial profit
            - "critical": both bots should stop / close positions
        """
        if score >= self.tier_critical:
            return "critical"
        elif score >= self.tier_warning:
            return "warning"
        elif score >= self.tier_caution:
            return "caution"
        return "none"

    def get_grid_action(self, score: float) -> str:
        """Get recommended action for grid bot based on score.

        Returns
        -------
        str
            - "normal": continue grid as usual
            - "shrink": reduce grid range by 30%, lower buy amounts
            - "pause": stop grid, don't place new buy orders
            - "stop": stop grid entirely, move to stablecoin
        """
        tier = self.get_alert_tier(score)
        if tier == "critical":
            return "stop"
        elif tier == "warning":
            return "pause"
        elif tier == "caution":
            return "shrink"
        return "normal"

    def get_swing_action(self, score: float) -> str:
        """Get recommended action for swing bot based on score.

        Returns
        -------
        str
            - "normal": continue swing trading as usual
            - "no_new_longs": don't open new long positions
            - "take_profit": take profit on 50% of positions
            - "close_all": close all long positions
        """
        tier = self.get_alert_tier(score)
        if tier == "critical":
            return "close_all"
        elif tier == "warning":
            return "take_profit"
        elif tier == "caution":
            return "no_new_longs"
        return "normal"
