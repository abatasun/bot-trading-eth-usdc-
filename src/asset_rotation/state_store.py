"""State persistence for asset rotation bot."""

from __future__ import annotations

import json
from pathlib import Path

STATE_FILE = Path("logs/asset_rotation_state.json")

from .models import PortfolioState


def load_state() -> PortfolioState:
    """Load portfolio state from disk.

    Returns
    -------
    PortfolioState
        The loaded state, or a fresh default state if file doesn't exist.
    """
    if not STATE_FILE.exists():
        return PortfolioState()
    with open(STATE_FILE) as f:
        d = json.load(f)
    return PortfolioState.from_dict(d)


def save_state(state: PortfolioState) -> None:
    """Persist portfolio state to disk.

    Parameters
    ----------
    state : PortfolioState
        The state to save.
    """
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state.to_dict(), f, indent=2)