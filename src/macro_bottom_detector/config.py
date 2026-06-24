"""Macro Bottom Detector configuration via pydantic-settings.

Reads all macro-detector parameters from environment variables with the
``MACRO_`` prefix (e.g. ``MACRO_CONFLUENCE_THRESHOLD``, ``MACRO_WEIGHT_MA200``).
Values in the ``.env`` file are used as defaults; actual environment variables
take precedence.
"""

from __future__ import annotations

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class MacroConfig(BaseSettings):
    """Configuration for the Macro Bottom Detector.

    All fields are read from environment variables with the ``MACRO_`` prefix
    and fall back to the ``.env`` file. Validators enforce weight constraints,
    threshold ordering, and range constraints at construction time.
    """

    model_config = SettingsConfigDict(
        env_prefix="MACRO_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Asset list ────────────────────────────────────────────────────
    assets: str = Field(
        default="ETH,BTC,SOL,XRP,DOGE,XLM,AVAX,NEAR,SUI,LTC,TRX"
    )

    # ── Confluence threshold ──────────────────────────────────────────
    confluence_threshold: float = Field(default=0.60, ge=0.1, le=0.95)

    # ── Signal weights ────────────────────────────────────────────────
    weight_ma200: float = Field(default=0.25, ge=0.0)
    weight_weekly_rsi: float = Field(default=0.25, ge=0.0)
    weight_volatility: float = Field(default=0.15, ge=0.0)
    weight_funding: float = Field(default=0.15, ge=0.0)
    weight_ath_drawdown: float = Field(default=0.20, ge=0.0)

    # ── MA200 analyzer params ─────────────────────────────────────────
    ma200_max_distance: float = Field(default=0.40, gt=0.0)

    # ── Weekly RSI analyzer params ────────────────────────────────────
    weekly_rsi_threshold: float = Field(default=30.0, gt=0.0, lt=100.0)
    weekly_rsi_extreme: float = Field(default=15.0, gt=0.0, lt=100.0)

    # ── Volatility compression params ─────────────────────────────────
    vol_percentile_threshold: float = Field(default=0.20, gt=0.0, le=1.0)

    # ── Funding trend params ──────────────────────────────────────────
    funding_threshold: float = Field(default=-0.0001)
    funding_extreme: float = Field(default=-0.001)

    # ── ATH drawdown params ───────────────────────────────────────────
    ath_drawdown_min: float = Field(default=0.50, ge=0.0, le=1.0)
    ath_drawdown_max: float = Field(default=0.85, ge=0.0, le=1.0)

    # ── Alert cooldown ────────────────────────────────────────────────
    alert_cooldown_days: int = Field(default=30, ge=1)

    # ── Validators ────────────────────────────────────────────────────

    @model_validator(mode="after")
    def _validate_weights(self) -> "MacroConfig":
        """All weights must be non-negative and at least one > 0."""
        weights = [
            self.weight_ma200,
            self.weight_weekly_rsi,
            self.weight_volatility,
            self.weight_funding,
            self.weight_ath_drawdown,
        ]
        if any(w < 0 for w in weights):
            raise ValueError("All signal weights must be non-negative")
        if sum(weights) == 0:
            raise ValueError(
                "At least one signal weight must be greater than zero"
            )
        return self

    @model_validator(mode="after")
    def _validate_ath_drawdown_range(self) -> "MacroConfig":
        """ath_drawdown_max must be > ath_drawdown_min."""
        if self.ath_drawdown_max <= self.ath_drawdown_min:
            raise ValueError(
                f"ath_drawdown_max ({self.ath_drawdown_max}) must be greater than "
                f"ath_drawdown_min ({self.ath_drawdown_min})"
            )
        return self

    @model_validator(mode="after")
    def _validate_weekly_rsi_range(self) -> "MacroConfig":
        """weekly_rsi_extreme must be < weekly_rsi_threshold."""
        if self.weekly_rsi_extreme >= self.weekly_rsi_threshold:
            raise ValueError(
                f"weekly_rsi_extreme ({self.weekly_rsi_extreme}) must be less than "
                f"weekly_rsi_threshold ({self.weekly_rsi_threshold})"
            )
        return self

    @model_validator(mode="after")
    def _validate_funding_range(self) -> "MacroConfig":
        """funding_extreme must be < funding_threshold."""
        if self.funding_extreme >= self.funding_threshold:
            raise ValueError(
                f"funding_extreme ({self.funding_extreme}) must be less than "
                f"funding_threshold ({self.funding_threshold})"
            )
        return self

    def parse_assets(self) -> list[str]:
        """Parse the assets string into a validated list of uppercase symbols.

        Splits the comma-separated ``assets`` field, strips whitespace,
        uppercases each token, and validates that each symbol contains only
        alphanumeric characters.

        Returns
        -------
        list[str]
            Validated list of uppercase asset symbols.

        Raises
        ------
        ValueError
            If any symbol contains non-alphanumeric characters.
        """
        tokens = self.assets.split(",")
        symbols = [t.strip().upper() for t in tokens if t.strip()]
        for symbol in symbols:
            if not symbol.isalnum():
                raise ValueError(
                    f"Invalid symbol '{symbol}' — must contain only "
                    f"alphanumeric characters"
                )
        return symbols
