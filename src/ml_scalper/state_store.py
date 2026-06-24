"""State persistence for ML Scalper bot.

Atomic write (temp file + replace) to prevent corruption.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Optional

from src.ml_scalper.policy import MLScalpPolicyState

logger = logging.getLogger("ml_scalper.state")

STATE_VERSION = "1.1.0"


def save_state(state: MLScalpPolicyState, path: Path, *, paper_eth: float = 0.0, paper_usdc: float = 0.0) -> None:
    """Persist state atomically (write temp → replace)."""
    data = {
        "version": STATE_VERSION,
        "updated_at": time.time(),
        "last_buy_ts": state.last_buy_ts,
        "last_sell_ts": state.last_sell_ts,
        "last_buy_bar_ts": state.last_buy_bar_ts,
        "last_buy_price": state.last_buy_price,
        "trades_today_count": state.trades_today_count,
        "trades_today_date": state.trades_today_date,
        "equity_peak_usd": state.equity_peak_usd,
        "emergency_stopped": state.emergency_stopped,
        "emergency_reason": state.emergency_reason,
        "total_buys": state.total_buys,
        "total_sells": state.total_sells,
        "consecutive_losses": state.consecutive_losses,
        # Daily P&L tracking
        "daily_start_equity": state.daily_start_equity,
        "daily_date": state.daily_date,
        "daily_stopped": state.daily_stopped,
        "daily_profit_locked": state.daily_profit_locked,
        # Paper portfolio balances — persist across restarts
        "paper_eth": paper_eth,
        "paper_usdc": paper_usdc,
        # Realized PnL tracking
        "total_cost_basis": getattr(state, "total_cost_basis", 0.0),
    }

    path.parent.mkdir(parents=True, exist_ok=True)

    # Atomic write
    fd, tmp_path = tempfile.mkstemp(
        dir=str(path.parent), suffix=".tmp", prefix="ml_scalp_state_"
    )
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp_path, str(path))
    except Exception:
        # Clean up temp file on error
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise

    logger.debug("State saved to %s", path)


def load_state(path: Path) -> Optional[tuple]:
    """Load state from file. Returns (MLScalpPolicyState, paper_eth, paper_usdc) or None.

    Returns None if file missing/corrupt — caller should start fresh.
    """
    if not path.exists():
        logger.info("No state file found at %s — starting fresh", path)
        return None

    try:
        with open(path) as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("Corrupt state file %s: %s — starting fresh", path, e)
        return None

    # Version check — accept both old and new version
    version = data.get("version", "")
    if version not in (STATE_VERSION, "1.0.0"):
        logger.warning(
            "State version mismatch: got %s, expected %s — starting fresh",
            version,
            STATE_VERSION,
        )
        return None

    # Gap detection
    updated_at = data.get("updated_at", 0)
    gap_seconds = time.time() - updated_at
    if gap_seconds > 600:  # 10 minutes
        logger.warning(
            "State gap detected: %.1f minutes since last update",
            gap_seconds / 60.0,
        )

    state = MLScalpPolicyState(
        last_buy_ts=data.get("last_buy_ts"),
        last_sell_ts=data.get("last_sell_ts"),
        last_buy_bar_ts=data.get("last_buy_bar_ts"),
        last_buy_price=data.get("last_buy_price"),
        trades_today_count=data.get("trades_today_count", 0),
        trades_today_date=data.get("trades_today_date", ""),
        equity_peak_usd=data.get("equity_peak_usd", 0.0),
        emergency_stopped=data.get("emergency_stopped", False),
        emergency_reason=data.get("emergency_reason", ""),
        total_buys=data.get("total_buys", 0),
        total_sells=data.get("total_sells", 0),
        consecutive_losses=data.get("consecutive_losses", 0),
        daily_start_equity=data.get("daily_start_equity", 0.0),
        daily_date=data.get("daily_date", ""),
        daily_stopped=data.get("daily_stopped", False),
        daily_profit_locked=data.get("daily_profit_locked", False),
    )
    # Load optional fields with defaults for backward compatibility
    state.total_cost_basis = data.get("total_cost_basis", 0.0)


    paper_eth = data.get("paper_eth", 0.0)
    paper_usdc = data.get("paper_usdc", 0.0)

    logger.info(
        "State loaded: buys=%d sells=%d peak=$%.0f daily_pnl=%.2f%% | "
        "paper_eth=%.4f paper_usdc=$%.2f",
        state.total_buys, state.total_sells, state.equity_peak_usd,
        state.daily_pnl_pct(state.daily_start_equity),
        paper_eth, paper_usdc,
    )
    return state, paper_eth, paper_usdc
