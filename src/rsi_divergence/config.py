"""RSI Divergence Bot configuration via pydantic-settings.

Reads strategy-specific parameters from environment variables with the
``RSI_DIV_`` prefix (e.g. ``RSI_DIV_RSI_PERIOD``). Shared infrastructure
variables (RPC_HTTP_URL, PRIVATE_KEY, TELEGRAM_*) are read without prefix
from the same ``.env`` file.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.config import TradingMode


class RsiDivSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RSI_DIV_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
    )

    # ── Strategy parameters ───────────────────────────────────────────
    rsi_period: int = Field(default=14, ge=2, le=100)
    lookback_days: int = Field(default=5, ge=1, le=30)
    pivot_bars: int = Field(default=5, ge=1, le=50)
    slippage_bps: int = Field(default=50, ge=1, le=500)
    gas_limit_eth: float = Field(default=0.0005, ge=0.0001, le=0.01)
    min_eth_for_gas: float = Field(default=0.005, ge=0.001, le=0.1)
    cooldown_minutes: int = Field(default=30, ge=5, le=1440)
    pivot_min_separation: int = Field(default=20, ge=5, le=200)
    pivot_max_temporal_gap: int = Field(default=50, ge=10, le=500)

    # ── Trend filter ──────────────────────────────────────────────────
    trend_filter_enabled: bool = Field(default=False)
    trend_ema_fast: int = Field(default=50, ge=5, le=200)
    trend_ema_slow: int = Field(default=200, ge=20, le=500)

    # ── Volume filter ─────────────────────────────────────────────────
    volume_filter_enabled: bool = Field(default=False)
    volume_spike_min: float = Field(default=1.5, ge=1.0, le=5.0)

    # ── AI Agent regime filter ────────────────────────────────────────
    ai_regime_filter_enabled: bool = Field(default=False)
    ai_use_market_data: bool = Field(default=False)
    ai_min_confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    ai_allow_bullish_regimes: str = Field(
        default="TRENDING_UP,VOLATILE,SIDEWAYS"
    )
    ai_allow_bearish_regimes: str = Field(
        default="TRENDING_DOWN,VOLATILE,SIDEWAYS"
    )

    # ── Mode ──────────────────────────────────────────────────────────
    trading_mode: TradingMode = Field(default=TradingMode.PAPER)

    # ── Paper mode ────────────────────────────────────────────────────
    paper_initial_eth: float = Field(default=0.0, ge=0.0)
    paper_initial_usdc: float = Field(default=10000.0, ge=0.0)

    # ── State file ────────────────────────────────────────────────────
    state_file: Path = Path("logs/rsi_divergence_state.json")

    # ── Shared config (no RSI_DIV_ prefix) ────────────────────────────
    # These read from the root env vars (e.g. RPC_HTTP_URL, PRIVATE_KEY)
    # by using validation_alias to bypass the env_prefix.
    rpc_http_url: str = Field(
        default="https://mainnet.base.org",
        validation_alias=AliasChoices("RPC_HTTP_URL", "rpc_http_url"),
    )
    private_key: str = Field(
        default="",
        validation_alias=AliasChoices("PRIVATE_KEY", "private_key"),
    )
    pool_address: str = Field(
        default="",
        validation_alias=AliasChoices("POOL_ADDRESS", "pool_address"),
    )
    telegram_bot_token: str = Field(
        default="",
        validation_alias=AliasChoices("TELEGRAM_BOT_TOKEN", "telegram_bot_token"),
    )
    telegram_chat_id: str = Field(
        default="",
        validation_alias=AliasChoices("TELEGRAM_CHAT_ID", "telegram_chat_id"),
    )

    # ── Validators ────────────────────────────────────────────────────

    @model_validator(mode="after")
    def _validate_live_mode(self) -> "RsiDivSettings":
        """Require PRIVATE_KEY when trading_mode is LIVE."""
        if self.trading_mode == TradingMode.LIVE:
            if not self.private_key:
                raise ValueError(
                    "PRIVATE_KEY is required for live trading mode"
                )
        return self

    # ── Computed properties ───────────────────────────────────────────

    @property
    def lookback_candles(self) -> int:
        """Number of 5-minute candles in the lookback window.

        288 candles per day (24h × 60min / 5min).
        """
        return self.lookback_days * 288
