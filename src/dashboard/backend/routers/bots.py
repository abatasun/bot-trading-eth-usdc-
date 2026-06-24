"""Bots router — bot status, lifecycle control, and configuration endpoints."""

import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from src.dashboard.backend.models.bot import BotInfo
from src.dashboard.backend.models.config import ConfigUpdateResult, ParamMeta
from src.dashboard.backend.services.bot_manager import BotManager
from src.dashboard.backend.services.config_manager import ConfigManager

logger = logging.getLogger(__name__)

router = APIRouter()

# Service instances — initialized at module level, can be overridden for testing
_bot_manager = BotManager()
_config_manager = ConfigManager()


def get_bot_manager() -> BotManager:
    """Return the bot manager instance."""
    return _bot_manager


def get_config_manager() -> ConfigManager:
    """Return the config manager instance."""
    return _config_manager


@router.get("/api/bots", response_model=list[BotInfo])
async def get_all_bots() -> list[BotInfo]:
    """Return status for all registered bots."""
    bot_manager = get_bot_manager()
    return await bot_manager.get_all_statuses()


@router.post("/api/bots/{bot_id}/start", response_model=BotInfo)
async def start_bot(bot_id: str) -> BotInfo:
    """Start a bot by its ID.

    Returns:
        200: BotInfo with updated status
        404: bot_id not found
        409: bot already running
        500: subprocess launch failure
    """
    bot_manager = get_bot_manager()
    try:
        return await bot_manager.start_bot(bot_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except OSError as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/api/bots/{bot_id}/stop", response_model=BotInfo)
async def stop_bot(bot_id: str) -> BotInfo:
    """Stop a bot by its ID.

    Returns:
        200: BotInfo with updated status
        404: bot_id not found
        409: bot already stopped
        500: process termination failure
    """
    bot_manager = get_bot_manager()
    try:
        return await bot_manager.stop_bot(bot_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except OSError as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get("/api/bots/{bot_id}/config", response_model=list[ParamMeta])
async def get_bot_config(bot_id: str) -> list[ParamMeta]:
    """Return configuration metadata for a bot.

    Returns:
        200: list of ParamMeta
        404: bot_id not found
    """
    config_manager = get_config_manager()
    try:
        return config_manager.get_config(bot_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.put("/api/bots/{bot_id}/config", response_model=ConfigUpdateResult)
async def update_bot_config(
    bot_id: str, params: dict[str, Any]
) -> ConfigUpdateResult:
    """Update bot configuration parameters.

    Accepts a JSON body with parameter name-value pairs.
    Validates all parameters atomically — all succeed or none are saved.

    Returns:
        200: ConfigUpdateResult with update details
        403: attempted to modify sensitive parameters
        404: bot_id not found
        422: validation errors (type/range)
        500: .env write failure
    """
    config_manager = get_config_manager()
    try:
        return config_manager.update_config(bot_id, params)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except ValueError as e:
        # ValueError carries validation error details as its args
        detail = e.args[0] if e.args else str(e)
        raise HTTPException(status_code=422, detail=detail) from e
    except OSError as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
