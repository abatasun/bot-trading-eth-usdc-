"""Telegram notifier for Asset Rotation bot."""
from __future__ import annotations

import logging

import aiohttp

from src.notifications.notifier import TelegramNotifier
from .models import PortfolioState, RotationDecision

logger = logging.getLogger(__name__)


class AssetRotationNotifier(TelegramNotifier):
    """Notifier for asset rotation trades."""

    def __init__(self) -> None:
        super().__init__(tag="AssetRotation")

    async def notify_trade(
        self,
        session: aiohttp.ClientSession,
        decision: RotationDecision,
        state: PortfolioState,
        equity: float,
    ) -> bool:
        if decision.action == "HOLD":
            return False
        key = f"{decision.action}:{decision.from_symbol}:{decision.to_symbol}"
        msg_parts = [
            "🔄 Asset Rotation Alert",
            f"Action: {decision.action}",
            f"From: {decision.from_symbol or "USDC"}",
            f"To: {decision.to_symbol}",
            f"Tranche: ${decision.tranche_amount_usd:,.2f}",
            f"Equity: ${equity:,.2f}",
            f"Cash: ${state.cash_usd:,.2f}",
            f"Holdings: {state.holdings}",
            f"Reason: {decision.reason}",
        ]
        return await self.send_once(session, key, chr(10).join(msg_parts))