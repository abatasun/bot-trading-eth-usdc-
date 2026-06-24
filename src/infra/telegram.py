"""Telegram notifications (aiohttp)."""

from __future__ import annotations

import logging
from typing import Optional

import aiohttp

logger = logging.getLogger(__name__)


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str):
        self.token = (token or "").strip()
        self.chat_id = (chat_id or "").strip()
        self._enabled = bool(self.token and self.chat_id)

    async def send(self, session: aiohttp.ClientSession, text: str) -> None:
        if not self._enabled:
            return
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        try:
            async with session.post(
                url,
                json={"chat_id": self.chat_id, "text": text[:4000]},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    logger.warning("Telegram HTTP %s: %s", resp.status, body)
        except Exception as e:
            logger.warning("Telegram send failed: %s", e)

    async def buy(self, session: aiohttp.ClientSession, msg: str) -> None:
        await self.send(session, f"[BUY] {msg}")

    async def sell(self, session: aiohttp.ClientSession, msg: str) -> None:
        await self.send(session, f"[SELL] {msg}")

    async def error(self, session: aiohttp.ClientSession, msg: str) -> None:
        await self.send(session, f"[ERROR] {msg}")

    async def pnl(self, session: aiohttp.ClientSession, msg: str) -> None:
        await self.send(session, f"[P/L] {msg}")

    async def info(self, session: aiohttp.ClientSession, msg: str) -> None:
        await self.send(session, f"[INFO] {msg}")

    async def warn(self, session: aiohttp.ClientSession, msg: str) -> None:
        await self.send(session, f"[WARN] {msg}")
