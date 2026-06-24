"""Telegram notification logic for the Macro Bottom Detector.

Sends a Telegram alert when a macro bottom is detected for an asset
(confluence score meets threshold and cooldown has elapsed). Operates
gracefully without notifications if Telegram credentials are missing
(logs a warning at startup).

On send failure: logs a warning and continues operation without retry.

Message format is distinct from the 4H bottom detector alerts, using
"📊 MACRO BOTTOM DETECTED" prefix instead of "🟢 BOTTOM DETECTOR".
"""

from __future__ import annotations

import logging
import os

import aiohttp

from src.macro_bottom_detector.models import MacroConfluenceResult

logger = logging.getLogger(__name__)


class MacroNotifier:
    """Sends Telegram alerts for macro bottom detections.

    Formats messages distinctly from 4H bottom detector alerts
    (uses 📊 MACRO BOTTOM prefix instead of 🟢 BOTTOM DETECTOR).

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

        # Log warning at startup if credentials are missing
        if not self._token:
            logger.warning(
                "Macro notifications disabled: TELEGRAM_BOT_TOKEN not configured"
            )
        elif not self._chat_id:
            logger.warning(
                "Macro notifications disabled: TELEGRAM_CHAT_ID not configured"
            )

    @classmethod
    def from_env(cls) -> "MacroNotifier":
        """Create a notifier using environment variables.

        Reads TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID from the environment.
        Loads .env file if python-dotenv is available.
        """
        try:
            from dotenv import load_dotenv
            load_dotenv()
        except ImportError:
            pass
        return cls(
            bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", ""),
            chat_id=os.environ.get("TELEGRAM_CHAT_ID", ""),
        )

    @property
    def enabled(self) -> bool:
        """Whether Telegram notifications are enabled (credentials present)."""
        return self._enabled

    async def send_macro_alert(
        self,
        symbol: str,
        confluence: MacroConfluenceResult,
        session: aiohttp.ClientSession,
    ) -> bool:
        """Send a macro bottom alert for the given asset.

        Parameters
        ----------
        symbol : str
            The asset symbol (e.g. "ETH", "BTC").
        confluence : MacroConfluenceResult
            The confluence result containing score and signal details.
        session : aiohttp.ClientSession
            HTTP session for sending the Telegram message.

        Returns
        -------
        bool
            True if the notification was sent successfully, False if
            disabled or send failure.
        """
        if not self._enabled:
            return False

        message = self._format_macro_alert(symbol, confluence)
        return await self._send(message, session)

    def _format_macro_alert(
        self, symbol: str, confluence: MacroConfluenceResult
    ) -> str:
        """Format macro alert distinctly from 4H alerts.

        Uses the 📊 MACRO BOTTOM DETECTED format with signal strengths
        and Daily/Weekly timeframe indicator.
        """
        lines = [
            "📊 MACRO BOTTOM DETECTED",
            "",
            f"Asset: {symbol.upper()}",
            f"Macro Score: {confluence.score:.3f}",
            "",
            "Signal Strengths:",
        ]

        # Signal order for consistent output
        signal_order = [
            "ma200_distance",
            "weekly_rsi",
            "volatility_compression",
            "funding_trend",
            "ath_drawdown",
        ]

        for name in signal_order:
            if name in confluence.signal_strengths:
                available = confluence.signal_available.get(name, False)
                strength = confluence.signal_strengths[name]
                status = f"{strength:.3f}" if available else "N/A"
                lines.append(f"  • {name}: {status}")

        lines.append("")
        lines.append("⏰ Timeframe: Daily/Weekly (Macro)")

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
                        "Macro Telegram notification failed HTTP %s: %s",
                        resp.status,
                        body[:200],
                    )
                    return False
                return True
        except Exception as e:
            logger.warning(
                "Macro Telegram notification send failed: %s", e
            )
            return False
