"""Configuration for the asset rotation bot."""

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field


class ARConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AR_", env_file=".env", extra="ignore")
    rotation_threshold: float = Field(default=0.55, ge=0.1, le=0.95)
    exit_threshold: float = Field(default=0.30, ge=0.05, le=0.90)
    tranche_pct: float = Field(default=0.25, ge=0.05, le=0.50)
    assets: str = "ETH,BTC,SOL,XRP,DOGE,XLM,AVAX,NEAR,SUI,LTC,TRX"
    interval: str = "4h"
    lookback_bars: int = 200
    rsi_period: int = 14
    ema_period: int = 50
    atr_period: int = 14
    nday_lookback: int = 48
    cooldown_minutes: float = 60.0
    min_move_pct: float = 0.5
    estimated_cost_pct: float = 0.10
    initial_cash: float = 6000.0
    min_trade_usd: float = 30.0
    emergency_dd_pct: float = 10.0
    max_trades_per_day: int = 4