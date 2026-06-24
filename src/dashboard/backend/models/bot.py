"""Bot status and info models."""

from enum import Enum

from pydantic import BaseModel


class BotStatus(str, Enum):
    """Possible bot process statuses."""

    RUNNING = "running"
    STOPPED = "stopped"
    UNKNOWN = "unknown"


class BotInfo(BaseModel):
    """Full bot information returned by GET /api/bots."""

    bot_id: str
    name: str
    status: BotStatus
    uptime_seconds: int = 0
    last_activity: int | None = None  # UTC epoch seconds
    mode: str  # "paper" or "live"
    error_reason: str | None = None
