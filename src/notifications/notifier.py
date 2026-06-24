"""Shared Telegram notifier base for all bots.

Reads TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID from environment.
Gracefully disables if credentials missing.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

import aiohttp

logger = logging.getLogger(__name__)


class TelegramNotifier:
    """Generic Telegram notifier for bots."""

    def __init__(
        self,
        bot_token: str | None = None,
        chat_id: str | None = None,
        tag: str = "Bot",
    ) -> None:
        self._token = (bot_token or os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
        self._chat_id = (chat_id or os.environ.get("TELEGRAM_CHAT_ID", "")).strip()
        self._enabled = bool(self._token and self._chat_id)
        self.tag = tag
        self._notified: set[str] = set()

        if not self._enabled:
            logger.warning("%s: Telegram notifications disabled", tag)

    @classmethod
    def from_env(cls, tag: str = "Bot") -> "TelegramNotifier":
        return cls(tag=tag)

    @property
    def enabled(self) -> bool:
        return self._enabled

    def reset(self, key: str) -> None:
        self._notified.discard(key)

    async def send(
        self,
        session: aiohttp.ClientSession,
        message: str,
    ) -> bool:
        if not self._enabled:
            return False
        url = f"https://api.telegram.org/bot{self._token}/sendMessage"
        try:
            async with session.post(
                url,
                json={"chat_id": self._chat_id, "text": message[:4000]},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    logger.warning("Telegram send failed: %s", body)
                    return False
                return True
        except Exception:
            logger.exception("Telegram send exception")
            return False

    async def send_once(
        self,
        session: aiohttp.ClientSession,
        key: str,
        message: str,
    ) -> bool:
        if key in self._notified:
            return False
        sent = await self.send(session, message)
        if sent:
            self._notified.add(key)
        return sent
