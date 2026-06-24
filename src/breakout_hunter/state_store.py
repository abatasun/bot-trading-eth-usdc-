"""State persistence for Breakout Hunter — atomic write."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

logger = logging.getLogger("breakout_hunter.state")

STATE_VERSION = "1.0.0"


def _state_to_dict(state: "BreakoutState") -> dict:
    """Convert BreakoutState to a plain dict for JSON serialization."""
    return {
        "last_buy_ts": state.last_buy_ts,
        "last_sell_ts": state.last_sell_ts,
        "last_buy_price": state.last_buy_price,
        "total_buys": state.total_buys,
        "total_sells": state.total_sells,
        "paper_eth": state.paper_eth,
        "paper_usdc": state.paper_usdc,
        "equity_peak_usd": state.equity_peak_usd,
        "position_entry_price": state.position_entry_price,
        "position_size_eth": state.position_size_eth,
        "position_size_usdc": state.position_size_usdc,
        "position_stop_loss": state.position_stop_loss,
        "position_tp1_price": state.position_tp1_price,
        "position_high_water": state.position_high_water,
        "position_trailing_stop": state.position_trailing_stop,
        "position_tp1_done": state.position_tp1_done,
        "position_opened_at": state.position_opened_at,
    }


def save_state(state: "BreakoutState", path: Path) -> None:
    """Atomically persist state to disk (temp file + replace)."""
    data = {
        "version": STATE_VERSION,
        "updated_at": time.time(),
        **_state_to_dict(state),
    }
    path.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp", prefix="bh_state_")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, str(path))
        logger.debug("State saved to %s", path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_state(path: Path) -> Optional["BreakoutState"]:
    """Load state from file. Returns None if missing or corrupt."""
    if path is None or not path.exists():
        logger.info("No state file at %s — starting fresh", path)
        return None

    try:
        with open(path) as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("Corrupt state %s: %s — starting fresh", path, e)
        return None

    version = data.get("version", "")
    if version != STATE_VERSION:
        logger.warning("State version mismatch: %s vs %s", version, STATE_VERSION)
        return None

    state = BreakoutState(
        last_buy_ts=data.get("last_buy_ts", 0.0),
        last_sell_ts=data.get("last_sell_ts", 0.0),
        last_buy_price=data.get("last_buy_price", 0.0),
        total_buys=data.get("total_buys", 0),
        total_sells=data.get("total_sells", 0),
        paper_eth=data.get("paper_eth", 0.0),
        paper_usdc=data.get("paper_usdc", 0.0),
        equity_peak_usd=data.get("equity_peak_usd", 0.0),
        position_entry_price=data.get("position_entry_price", 0.0),
        position_size_eth=data.get("position_size_eth", 0.0),
        position_size_usdc=data.get("position_size_usdc", 0.0),
        position_stop_loss=data.get("position_stop_loss", 0.0),
        position_tp1_price=data.get("position_tp1_price", 0.0),
        position_high_water=data.get("position_high_water", 0.0),
        position_trailing_stop=data.get("position_trailing_stop", 0.0),
        position_tp1_done=data.get("position_tp1_done", False),
        position_opened_at=data.get("position_opened_at", 0.0),
    )
    logger.info(
        "State loaded: buys=%d sells=%d paper_eth=%.4f paper_usdc=%.2f",
        state.total_buys, state.total_sells,
        state.paper_eth, state.paper_usdc,
    )
    return state


# ------------------------------------------------------------------
# State dataclass
# ------------------------------------------------------------------


def _default_position() -> dict:
    return {
        "entry_price": 0.0,
        "size_eth": 0.0,
        "size_usdc": 0.0,
        "stop_loss": 0.0,
        "tp1_price": 0.0,
        "high_water": 0.0,
        "trailing_stop": 0.0,
        "tp1_done": False,
        "opened_at": 0.0,
    }


class BreakoutState:
    """Persistent state for Breakout Hunter.

    Flat dict for easy JSON serialization.
    """

    def __init__(
        self,
        last_buy_ts: float = 0.0,
        last_sell_ts: float = 0.0,
        last_buy_price: float = 0.0,
        total_buys: int = 0,
        total_sells: int = 0,
        paper_eth: float = 0.0,
        paper_usdc: float = 6000.0,
        equity_peak_usd: float = 6000.0,
        # Position fields
        position_entry_price: float = 0.0,
        position_size_eth: float = 0.0,
        position_size_usdc: float = 0.0,
        position_stop_loss: float = 0.0,
        position_tp1_price: float = 0.0,
        position_high_water: float = 0.0,
        position_trailing_stop: float = 0.0,
        position_tp1_done: bool = False,
        position_opened_at: float = 0.0,
    ) -> None:
        self.last_buy_ts = last_buy_ts
        self.last_sell_ts = last_sell_ts
        self.last_buy_price = last_buy_price
        self.total_buys = total_buys
        self.total_sells = total_sells
        self.paper_eth = paper_eth
        self.paper_usdc = paper_usdc
        self.equity_peak_usd = equity_peak_usd
        self.position_entry_price = position_entry_price
        self.position_size_eth = position_size_eth
        self.position_size_usdc = position_size_usdc
        self.position_stop_loss = position_stop_loss
        self.position_tp1_price = position_tp1_price
        self.position_high_water = position_high_water
        self.position_trailing_stop = position_trailing_stop
        self.position_tp1_done = position_tp1_done
        self.position_opened_at = position_opened_at

    def has_position(self) -> bool:
        return self.position_size_eth > 0

    def to_position(self) -> Optional["Position"]:
        """Reconstruct a Position object from stored fields."""
        if not self.has_position():
            return None
        from src.breakout_hunter.policy import Position
        return Position(
            entry_price=self.position_entry_price,
            size_eth=self.position_size_eth,
            size_usdc=self.position_size_usdc,
            stop_loss=self.position_stop_loss,
            tp1_price=self.position_tp1_price,
            high_water=self.position_high_water,
            trailing_stop=self.position_trailing_stop,
            tp1_done=self.position_tp1_done,
            opened_at=self.position_opened_at,
        )

    @classmethod
    def from_position(cls, pos: "Position") -> "BreakoutState":
        """Create a new state with position fields populated."""
        return cls(
            position_entry_price=pos.entry_price,
            position_size_eth=pos.size_eth,
            position_size_usdc=pos.size_usdc,
            stop_loss=pos.stop_loss,
            tp1_price=pos.tp1_price,
            high_water=pos.high_water,
            trailing_stop=pos.trailing_stop,
            tp1_done=pos.tp1_done,
            position_opened_at=pos.opened_at,
        )