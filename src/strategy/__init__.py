"""Strategy factory.

Memilih strategi yang dipakai berdasarkan ``Settings.strategy``:

- ``"pullback"`` : ``PullbackTrendStrategy`` (default, perilaku eksisting).
- ``"breakout"`` : ``DonchianBreakoutATR``.

Semua strategi mengikuti kontrak yang sama:

    .evaluate(candles_1h, candles_4h, gas_gwei) -> Signal

Signal opsional bisa membawa ``stop_loss`` dan ``take_profit`` absolut
yang akan dipakai oleh ``RiskManager.open_long`` (mis. ATR-based).
"""

from __future__ import annotations

from typing import Protocol, List

from src.config import Settings
from src.models import Candle, Signal
from src.strategy.bb_meanrev import BollingerMeanReversion
from src.strategy.breakout_atr import DonchianBreakoutATR
from src.strategy.eth_usdc_pullback import PullbackTrendStrategy
from src.strategy.regime_gated import RegimeGatedStrategy
from src.strategy.rsi_ema_scalper import RsiEmaScalperStrategy


class StrategyProtocol(Protocol):
    def evaluate(
        self,
        candles_1h: List[Candle],
        candles_4h: List[Candle],
        gas_gwei: float | None,
    ) -> Signal: ...


def _make_inner(name: str, settings: Settings):
    if name == "breakout":
        return DonchianBreakoutATR(settings)
    if name == "pullback":
        return PullbackTrendStrategy(settings)
    if name == "bb_meanrev":
        return BollingerMeanReversion(settings)
    if name == "rsi_ema_scalper":
        return RsiEmaScalperStrategy(settings)
    raise ValueError(f"Unknown inner strategy: {name!r}")


def make_strategy(settings: Settings) -> StrategyProtocol:
    name = (settings.strategy or "pullback").lower()
    if name in ("breakout", "pullback", "bb_meanrev", "rsi_ema_scalper"):
        return _make_inner(name, settings)
    if name == "regime_gated":
        inner_name = (settings.regime_inner_strategy or "breakout").lower()
        return RegimeGatedStrategy(settings, _make_inner(inner_name, settings))
    raise ValueError(f"Unknown strategy: {settings.strategy!r}")


__all__ = [
    "StrategyProtocol",
    "make_strategy",
    "PullbackTrendStrategy",
    "DonchianBreakoutATR",
    "BollingerMeanReversion",
    "RegimeGatedStrategy",
    "RsiEmaScalperStrategy",
]
