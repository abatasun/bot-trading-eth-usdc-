"""Breakout Hunter Bot — trend-following breakout strategy on ETHUSDT 1H.

Paper mode only. Buys when price breaks above recent pivot high with
volume confirmation and RSI momentum. Exits via trailing stop + partial
take-profit.
"""

from src.breakout_hunter.config import BreakoutHunterConfig
from src.breakout_hunter.analyzer import BreakoutAnalyzer
from src.breakout_hunter.policy import BreakoutPolicy, BreakoutSignal
from src.breakout_hunter.runner import BreakoutHunterRunner
from src.breakout_hunter.state_store import BreakoutState, load_state, save_state

__all__ = [
    "BreakoutHunterConfig",
    "BreakoutAnalyzer",
    "BreakoutPolicy",
    "BreakoutSignal",
    "BreakoutHunterRunner",
    "BreakoutState",
    "load_state",
    "save_state",
]