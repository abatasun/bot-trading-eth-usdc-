"""Breakout Hunter trading policy — position management and exit decisions."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from src.models import Candle

from src.breakout_hunter.analyzer import BreakoutAnalyzer, BreakoutCheck
from src.breakout_hunter.config import BreakoutHunterConfig


class Action(str, Enum):
    NONE = "none"
    BUY = "buy"
    SELL_TP1 = "sell_tp1"  # partial take-profit (50 %)
    SELL_TRAILING = "sell_trailing"  # trailing stop close
    SELL_TIMEOUT = "sell_timeout"  # max hold reached


@dataclass
class BreakoutSignal:
    """An actionable signal returned by the policy."""

    action: Action
    reason: str
    # For BUY:
    entry_price: Optional[float] = None
    stop_loss: Optional[float] = None
    # For SELL_TP1:
    tp1_price: Optional[float] = None
    # For trailing stop update (internal state, no action):
    new_high_water: Optional[float] = None


@dataclass
class Position:
    """Paper position held by the bot."""

    entry_price: float
    size_eth: float
    size_usdc: float
    stop_loss: float
    tp1_price: float  # +3% from entry
    high_water: float  # highest close since entry
    trailing_stop: float  # highest_close - 2*ATR
    tp1_done: bool = False
    opened_at: float = field(default_factory=time.time)  # unix seconds

    def update_trailing_stop(self, highest_close: float, atr: float, atr_mult: float) -> None:
        """Update high-water mark and trailing stop after a new high."""
        if highest_close > self.high_water:
            self.high_water = highest_close
            self.trailing_stop = highest_close - atr_mult * atr

    def unrealized_pnl_usd(self, mark: float) -> float:
        return (mark - self.entry_price) * self.size_eth


class BreakoutPolicy:
    """Trading policy for the Breakout Hunter.

    Responsible for:
    - Deciding whether to enter a trade given a breakout signal.
    - Managing an open position (update trailing stop, check exits).
    - Enforcing cooldown between trades.
    """

    def __init__(self, config: BreakoutHunterConfig) -> None:
        self.config = config
        self.analyzer = BreakoutAnalyzer(
            pivot_lookback=config.pivot_lookback,
            volume_ma_period=config.volume_ma_period,
            volume_spike_mult=config.volume_spike_mult,
            rsi_period=config.rsi_period,
            rsi_entry_threshold=config.rsi_entry_threshold,
            atr_period=config.atr_period,
            stop_loss_atr_mult=config.stop_loss_atr_mult,
        )
        self.position: Optional[Position] = None
        self._last_sell_ts: float = 0.0  # unix seconds of last sell

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def evaluate(
        self, candles: List[Candle], position: Optional[Position]
    ) -> BreakoutSignal:
        """Evaluate the market and return the next action.

        If a position is open, check for exits.
        Otherwise check for a new entry signal.
        """
        if position is not None:
            return self._check_exits(candles, position)
        return self._check_entry(candles)

    def cooldown_ok(self, now: float) -> bool:
        """Return True if enough time has passed since the last sell."""
        elapsed = now - self._last_sell_ts
        return elapsed >= self.config.cooldown_seconds

    def record_sell(self, ts: float) -> None:
        """Called after a sell to start the cooldown timer."""
        self._last_sell_ts = ts

    # ------------------------------------------------------------------
    # Entry
    # ------------------------------------------------------------------

    def _check_entry(self, candles: List[Candle]) -> BreakoutSignal:
        check = self.analyzer.check_breakout(candles)
        if check is None:
            return BreakoutSignal(action=Action.NONE, reason="insufficient_bars")

        if not check.breakout:
            return BreakoutSignal(action=Action.NONE, reason=check.reason)

        now = time.time()
        if not self.cooldown_ok(now):
            elapsed = now - self._last_sell_ts
            remaining = self.config.cooldown_seconds - elapsed
            return BreakoutSignal(
                action=Action.NONE,
                reason=f"cooldown_active({remaining/3600:.1f}h_remaining)",
            )

        entry_price = check.close
        atr = check.atr
        stop_loss = entry_price - self.config.stop_loss_atr_mult * atr
        tp1_price = entry_price * (1.0 + self.config.tp1_pct)

        return BreakoutSignal(
            action=Action.BUY,
            reason=check.reason,
            entry_price=entry_price,
            stop_loss=stop_loss,
            tp1_price=tp1_price,
        )

    # ------------------------------------------------------------------
    # Exit
    # ------------------------------------------------------------------

    def _check_exits(
        self, candles: List[Candle], position: Position
    ) -> BreakoutSignal:
        current = candles[-1]
        now = time.time()
        ind = self.analyzer.compute_indicators(candles)
        atr = ind.atr if ind else position.high_water * 0.02  # fallback

        # Update high-water and trailing stop
        if current.close > position.high_water:
            position.update_trailing_stop(
                current.close, atr, self.config.trailing_atr_mult
            )

        # 1. Stop loss
        if current.close <= position.stop_loss:
            return BreakoutSignal(
                action=Action.SELL_TRAILING,
                reason=f"stop_loss hit ({position.stop_loss:.4f})",
            )

        # 2. TP1 — +3% → sell 50%
        if not position.tp1_done and current.close >= position.tp1_price:
            return BreakoutSignal(
                action=Action.SELL_TP1,
                reason=f"tp1 reached ({position.tp1_price:.4f})",
            )

        # 3. Trailing stop (after TP1)
        if position.tp1_done and current.close <= position.trailing_stop:
            return BreakoutSignal(
                action=Action.SELL_TRAILING,
                reason=f"trailing_stop hit ({position.trailing_stop:.4f})",
            )

        # 4. Max hold timeout
        hold_seconds = now - position.opened_at
        if hold_seconds >= self.config.max_hold_seconds:
            return BreakoutSignal(
                action=Action.SELL_TIMEOUT,
                reason=f"max_hold reached ({hold_seconds/3600:.1f}h)",
            )

        return BreakoutSignal(
            action=Action.NONE,
            reason="position_held",
        )