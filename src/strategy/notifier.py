"""Telegram notifier for strategy bots running through main.py."""
from __future__ import annotations

import logging

import aiohttp

from src.infra.telegram import TelegramNotifier

logger = logging.getLogger(__name__)


class StrategyNotifier(TelegramNotifier):
    """Notifier for strategy entry/exit via main.py."""

    def __init__(self) -> None:
        super().__init__(tag="Strategy")

    async def notify_trade(
        self,
        session: aiohttp.ClientSession,
        action: str,
        symbol: str,
        price: float,
        reason: str,
        pnl_usd: float | None = None,
    ) -> bool:
        key = f"{action}:{symbol}:{price:.2f}"
        pnl_str = f"P&L: ${pnl_usd:+.2f}" if pnl_usd is not None else ""
        msg = (
            "📊 Strategy Alert\n"
            f"Action: {action}\n"
            f"Symbol: {symbol}\n"
            f"Price: ${price:,.2f}\n"
            f"Reason: {reason}\n"
            f"{pnl_str}"
        )
        return await self.send_once(session, key, msg)
