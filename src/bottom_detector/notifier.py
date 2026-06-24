"""Telegram notification logic for the Bottom Detector.

Sends a Telegram alert when the confluence score crosses above the entry
threshold (from below). Deduplicates: no additional notifications while
the score remains above threshold. Operates gracefully without notifications
if Telegram credentials are missing (logs a warning at startup).

On send failure: logs a warning and continues operation without retry.
"""

from __future__ import annotations

import logging
import os

import aiohttp

from src.bottom_detector.models import ConfluenceResult

logger = logging.getLogger(__name__)


class BottomDetectorNotifier:
    """Manages Telegram notifications for bottom detector threshold crossings.

    Parameters
    ----------
    bot_token : str | None
        Telegram bot token. If None or empty, notifications are disabled.
    chat_id : str | None
        Telegram chat ID. If None or empty, notifications are disabled.
    """

    def __init__(
        self,
        bot_token: str | None = None,
        chat_id: str | None = None,
    ) -> None:
        self._token = (bot_token or "").strip()
        self._chat_id = (chat_id or "").strip()
        self._enabled = bool(self._token and self._chat_id)
        self._notified = False  # True while score remains above threshold (dedup)

        # Log warning at startup if credentials are missing
        if not self._token:
            logger.warning(
                "Telegram notifications disabled: TELEGRAM_BOT_TOKEN not configured"
            )
        elif not self._chat_id:
            logger.warning(
                "Telegram notifications disabled: TELEGRAM_CHAT_ID not configured"
            )

    @classmethod
    def from_env(cls) -> "BottomDetectorNotifier":
        """Create a notifier using environment variables.

        Reads TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID from the environment.
        """
        return cls(
            bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", ""),
            chat_id=os.environ.get("TELEGRAM_CHAT_ID", ""),
        )

    @property
    def enabled(self) -> bool:
        """Whether Telegram notifications are enabled (credentials present)."""
        return self._enabled

    @property
    def notified(self) -> bool:
        """Whether a notification has been sent for the current threshold crossing."""
        return self._notified

    def reset(self) -> None:
        """Reset the deduplication flag (score dropped below threshold)."""
        self._notified = False

    async def notify_threshold_crossing(
        self,
        result: ConfluenceResult,
        session: aiohttp.ClientSession,
    ) -> bool:
        """Send a notification if this is a new threshold crossing.

        Should be called when the score rises above entry_threshold from below.
        Deduplicates: will not send again while score remains above threshold.

        Parameters
        ----------
        result : ConfluenceResult
            The confluence result that triggered the crossing.
        session : aiohttp.ClientSession
            HTTP session for sending the Telegram message.

        Returns
        -------
        bool
            True if a notification was sent, False if skipped (disabled,
            already notified, or send failure).
        """
        # Skip if notifications are disabled
        if not self._enabled:
            return False

        # Deduplicate: don't send if already notified for this crossing
        if self._notified:
            return False

        # Format and send the message
        message = self._format_message(result)
        sent = await self._send(message, session)

        if sent:
            self._notified = True

        return sent

    def _format_message(self, result: ConfluenceResult) -> str:
        """Format the notification message.

        Includes: Confluence_Score (3 decimal places), contributing signal
        names with strengths, and action "BUY".
        """
        lines = [
            "🟢 BOTTOM DETECTOR — BUY Signal",
            "",
            f"Confluence Score: {result.score:.3f}",
            "",
            "Contributing Signals:",
        ]

        # List signals with their strengths (only available ones with strength > 0)
        for signal_name, strength in sorted(result.signal_strengths.items()):
            is_available = result.signal_available.get(signal_name, False)
            if is_available and strength > 0.0:
                lines.append(f"  • {signal_name}: {strength:.3f}")

        lines.append("")
        lines.append("Action: BUY")

        return "\n".join(lines)

    async def _send(self, text: str, session: aiohttp.ClientSession) -> bool:
        """Send a message via Telegram Bot API.

        On failure: logs a warning and returns False. No retry.

        Parameters
        ----------
        text : str
            Message text to send.
        session : aiohttp.ClientSession
            HTTP session for the request.

        Returns
        -------
        bool
            True if sent successfully, False on any failure.
        """
        url = f"https://api.telegram.org/bot{self._token}/sendMessage"
        try:
            async with session.post(
                url,
                json={"chat_id": self._chat_id, "text": text[:4000]},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    logger.warning(
                        "Bottom detector Telegram notification failed HTTP %s: %s",
                        resp.status,
                        body[:200],
                    )
                    return False
                return True
        except Exception as e:
            logger.warning(
                "Bottom detector Telegram notification send failed: %s", e
            )
            return False
