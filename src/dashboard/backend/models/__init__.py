"""Dashboard backend Pydantic models."""

from src.dashboard.backend.models.alert import Alert, AlertSeverity, AlertType
from src.dashboard.backend.models.bot import BotInfo, BotStatus
from src.dashboard.backend.models.candle import Candle, CandleInterval
from src.dashboard.backend.models.config import ConfigUpdateResult, ParamMeta
from src.dashboard.backend.models.errors import ErrorResponse, FileError
from src.dashboard.backend.models.health import HealthResponse
from src.dashboard.backend.models.pnl import DailyPnL, PnLResponse, WeeklyPnL
from src.dashboard.backend.models.signal import BottomSignal, Signal, SignalType
from src.dashboard.backend.models.trade import Trade

__all__ = [
    # Health
    "HealthResponse",
    # Errors
    "ErrorResponse",
    "FileError",
    # Candle
    "Candle",
    "CandleInterval",
    # Bot
    "BotStatus",
    "BotInfo",
    # Trade
    "Trade",
    # P/L
    "DailyPnL",
    "WeeklyPnL",
    "PnLResponse",
    # Alert
    "Alert",
    "AlertSeverity",
    "AlertType",
    # Signal
    "Signal",
    "SignalType",
    "BottomSignal",
    # Config
    "ParamMeta",
    "ConfigUpdateResult",
]
