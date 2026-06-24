"""ML Scalper configuration via pydantic-settings."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class MLScalpSettings(BaseSettings):
    """Configuration for ML Scalper bot.

    Semua env var pakai prefix ML_SCALP_ kecuali shared config.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_prefix="ML_SCALP_",
        env_ignore_empty=True,
    )

    # ── Mode ──────────────────────────────────────────────────────────
    trading_mode: Literal["paper", "live"] = "paper"

    # ── Model parameters ──────────────────────────────────────────────
    # Lookahead: berapa bar ke depan untuk label (4 bar × 1h = 4 jam)
    lookahead_bars: int = Field(default=4, ge=2, le=24)
    # Minimum price move % untuk dianggap "signal" (label threshold)
    min_move_pct: float = Field(default=0.50, ge=0.05, le=3.0)
    # Confidence threshold: hanya trade kalau P(signal) > ini
    confidence_threshold: float = Field(default=0.65, ge=0.15, le=0.95)
    # Min selisih P(signal) vs kelas lain (kurangi false positive)
    min_differential: float = Field(default=0.15, ge=0.05, le=0.40)

    # ── Feature parameters ────────────────────────────────────────────
    rsi_short: int = Field(default=7, ge=2, le=50)
    rsi_long: int = Field(default=14, ge=5, le=50)
    ema_fast: int = Field(default=9, ge=3, le=50)
    ema_slow: int = Field(default=21, ge=10, le=100)
    vwap_period: int = Field(default=20, ge=5, le=100)
    momentum_fast: int = Field(default=5, ge=2, le=20)
    momentum_slow: int = Field(default=10, ge=5, le=50)
    atr_period: int = Field(default=14, ge=5, le=50)
    volume_ma_period: int = Field(default=20, ge=5, le=100)
    # Minimum bars needed for feature computation
    min_history_bars: int = Field(default=200, ge=100, le=500)

    # ── Trading parameters ────────────────────────────────────────────
    # Tranche sizing
    buy_tranche_pct: float = Field(default=0.25, ge=0.05, le=0.50)
    sell_tranche_pct: float = Field(default=0.25, ge=0.05, le=0.50)
    # Cooldown between trades (minutes) — 1h candles: min 60min
    cooldown_minutes: float = Field(default=60.0, ge=5.0, le=480.0)
    # Max trades per day — quality over quantity on 1h
    max_trades_per_day: int = Field(default=4, ge=1, le=10000)
    # Cost gate: skip if expected edge < cost × this multiplier
    min_edge_vs_cost_mult: float = Field(default=1.0, ge=1.0, le=5.0)
    # Estimated round-trip cost (fee + slippage)
    estimated_cost_pct: float = Field(default=0.10, ge=0.01, le=1.0)

    # ── Regime & Trend Filters ────────────────────────────────────────
    # Skip when ATR expansion exceeds this (high volatility regime)
    max_atr_expansion: float = Field(default=1.5, ge=1.2, le=5.0)
    # Skip when trend strength exceeds this (strong trend, scalper less effective)
    max_trend_strength: float = Field(default=1.8, ge=1.0, le=5.0)
    # Skip when price is too far from EMA50 (extended/overextended market)
    max_price_vs_ema50_pct: float = Field(default=3.5, ge=1.0, le=10.0)

    # ── Risk parameters ───────────────────────────────────────────────
    initial_usdc: float = Field(default=6000.0, ge=100.0, le=100000.0)
    initial_eth: float = Field(default=0.0, ge=0.0, le=100.0)
    min_trade_usd: float = Field(default=30.0, ge=5.0, le=500.0)
    min_trade_eth: float = Field(default=0.003, ge=0.001, le=0.1)
    emergency_dd_pct: float = Field(default=10.0, ge=5.0, le=50.0)

    # ── Model training ────────────────────────────────────────────────
    # Walk-forward: berapa fold
    wf_folds: int = Field(default=5, ge=3, le=10)
    # Minimum samples untuk training
    min_train_samples: int = Field(default=5000, ge=1000, le=50000)
    # Retrain interval (hours)
    retrain_interval_hours: float = Field(default=168.0, ge=24.0, le=720.0)  # 1 week

    # ── Holding period ────────────────────────────────────────────────
    # Minimum bars to hold before allowing sell (prevent instant flip)
    min_hold_bars: int = Field(default=2, ge=1, le=12)  # 2h minimum hold

    # ── Per-trade risk management (1h scalper: tight exits) ───────────
    stop_loss_pct: float = Field(default=2.5, ge=0.5, le=30.0)
    take_profit_pct: float = Field(default=4.0, ge=0.5, le=50.0)
    max_hold_hours: float = Field(default=36.0, ge=4.0, le=720.0)
    use_regime_filter: bool = True  # don't buy when price < SMA50

    # ── Daily P&L guards ────────────────────────────────────────────────
    daily_stop_loss_pct: float = Field(default=1.5, ge=0.5, le=10.0)
    daily_take_profit_pct: float = Field(default=1.5, ge=0.0, le=20.0)

    # ── Derivatives filters (Binance futures, free) ─────────────────────
    use_derivatives_filter: bool = True
    deriv_contrarian_block: float = Field(default=0.45, ge=0.2, le=1.0)

    # ── Paths ─────────────────────────────────────────────────────────
    model_path: Path = Path("logs/ml_scalper_model.pkl")
    state_file: Path = Path("logs/ml_scalper_state.json")
    trade_log_file: Path = Path("logs/ml_scalper_trades.csv")
    paper_log_file: Path = Path("logs/ml_scalper_paper.csv")

    # ── Shared config (no prefix) ────────────────────────────────────
    # These are read without the ML_SCALP_ prefix from .env
    class SharedConfig(BaseSettings):
        model_config = SettingsConfigDict(
            env_file=".env",
            env_file_encoding="utf-8",
            extra="ignore",
            env_ignore_empty=True,
        )
        rpc_http_url: str = "https://mainnet.base.org"
        private_key: str = ""
        pool_address: str = "0xd0b53D9277642d899DF5C87A3966A349A798F224"
        telegram_bot_token: str = ""
        telegram_chat_id: str = ""
        min_eth_for_gas: float = 0.005
        binance_api_key: str = ""
        binance_api_secret: str = ""

    @model_validator(mode="after")
    def _validate_live_mode(self) -> "MLScalpSettings":
        if self.trading_mode == "live":
            shared = self.SharedConfig()
            if not shared.binance_api_key or not shared.binance_api_secret:
                raise ValueError(
                    "BINANCE_API_KEY and BINANCE_API_SECRET are required when "
                    "ML_SCALP_TRADING_MODE=live"
                )
        return self

    def get_shared(self) -> "MLScalpSettings.SharedConfig":
        """Load shared config (RPC, keys, telegram)."""
        return self.SharedConfig()


def load_ml_scalp_settings() -> MLScalpSettings:
    """Load ML Scalper settings from environment."""
    return MLScalpSettings()


def policy_config_from_settings(settings: MLScalpSettings):
    """Build MLScalpPolicyConfig from settings (single source of truth)."""
    from src.ml_scalper.policy import MLScalpPolicyConfig

    return MLScalpPolicyConfig(
        confidence_threshold=settings.confidence_threshold,
        min_differential=settings.min_differential,
        buy_tranche_pct=settings.buy_tranche_pct,
        sell_tranche_pct=settings.sell_tranche_pct,
        cooldown_minutes=settings.cooldown_minutes,
        max_trades_per_day=settings.max_trades_per_day,
        min_edge_vs_cost_mult=settings.min_edge_vs_cost_mult,
        estimated_cost_pct=settings.estimated_cost_pct,
        min_trade_usd=settings.min_trade_usd,
        min_trade_eth=settings.min_trade_eth,
        emergency_dd_pct=settings.emergency_dd_pct,
        max_atr_expansion=settings.max_atr_expansion,
        max_trend_strength=settings.max_trend_strength,
        max_price_vs_ema50_pct=settings.max_price_vs_ema50_pct,
        min_hold_bars=settings.min_hold_bars,
        stop_loss_pct=settings.stop_loss_pct,
        take_profit_pct=settings.take_profit_pct,
        max_hold_hours=settings.max_hold_hours,
        use_regime_filter=settings.use_regime_filter,
        daily_stop_loss_pct=settings.daily_stop_loss_pct,
        daily_take_profit_pct=settings.daily_take_profit_pct,
        use_derivatives_filter=settings.use_derivatives_filter,
        deriv_contrarian_block=settings.deriv_contrarian_block,
    )
