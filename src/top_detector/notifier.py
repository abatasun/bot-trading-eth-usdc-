"""Telegram notification logic for the Top Detector.

Sends a Telegram alert when the confluence score crosses above the entry
threshold (from below). Deduplicates per-asset: no additional notifications
while the score remains above threshold. Resets when score drops below exit.

Operates gracefully without notifications if Telegram credentials are missing
(logs a warning at startup). On send failure: logs a warning and continues
operation without retry.
"""

from __future__ import annotations

import logging
import os

import aiohttp

from src.top_detector.models import ConfluenceResult

logger = logging.getLogger(__name__)


class TopDetectorNotifier:
    """Per-asset Telegram notification with deduplication for the Top Detector.

    Sends alert on threshold crossing (is_alert_active becomes True),
    resets dedup when is_alert_active becomes False (score dropped below exit).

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
        self._notified: dict[str, bool] = {}  # symbol → has been notified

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
    def from_env(cls) -> "TopDetectorNotifier":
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

    def reset(self, symbol: str) -> None:
        """Reset deduplication flag for an asset (score dropped below exit)."""
        self._notified[symbol] = False

    async def handle_result(
        self,
        symbol: str,
        result: ConfluenceResult,
        is_alert_active: bool,
        session: aiohttp.ClientSession,
    ) -> bool:
        """Handle notification for a single asset result.

        Sends notification on threshold crossing (dedup per asset).
        Resets dedup when is_alert_active becomes False.

        Parameters
        ----------
        symbol : str
            Asset ticker (e.g., "BTC", "SOL").
        result : ConfluenceResult
            The confluence result for this asset.
        is_alert_active : bool
            Whether the asset's score is above the entry threshold.
        session : aiohttp.ClientSession
            HTTP session for sending the Telegram message.

        Returns
        -------
        bool
            True if a notification was sent, False otherwise.
        """
        if not self._enabled:
            return False

        if is_alert_active:
            # Only send if not already notified for this symbol
            if not self._notified.get(symbol, False):
                message = self._format_message(symbol, result)
                sent = await self._send(message, session)
                if sent:
                    self._notified[symbol] = True
                return sent
        else:
            # Score dropped below exit threshold — reset dedup
            self.reset(symbol)

        return False

    def _format_message(self, symbol: str, result: ConfluenceResult) -> str:
        """Format notification message with asset symbol, tier, and actions.

        Includes: asset symbol, Confluence_Score (3 decimal places),
        alert tier, recommended actions for grid/swing bots,
        contributing signal names with strengths.
        """
        from src.top_detector.config import TopDetectorSettings

        settings = TopDetectorSettings()
        tier = settings.get_alert_tier(result.score)
        grid_action = settings.get_grid_action(result.score)
        swing_action = settings.get_swing_action(result.score)

        # Tier emoji and label
        tier_display = {
            "caution": "\u26a0\ufe0f CAUTION",
            "warning": "\U0001f7e0 WARNING",
            "critical": "\U0001f534 CRITICAL",
            "none": "\u2139\ufe0f INFO",
        }

        # Grid action display
        grid_display = {
            "normal": "\u2705 Continue as usual",
            "shrink": "\U0001f4c9 Shrink grid range 30%",
            "pause": "\u23f8\ufe0f Pause grid (no new buys)",
            "stop": "\U0001f6d1 STOP grid, move to stablecoin",
        }

        # Swing action display
        swing_display = {
            "normal": "\u2705 Continue as usual",
            "no_new_longs": "\u270b No new long positions",
            "take_profit": "\U0001f4b0 Take profit 50%",
            "close_all": "\U0001f6d1 CLOSE all longs",
        }

        lines = [
            f"\U0001f534 TOP DETECTOR \u2014 {tier_display.get(tier, tier.upper())}",
            "",
            f"Asset: {symbol.upper()}",
            f"Confluence Score: {result.score:.3f}",
            f"Alert Tier: {tier.upper()}",
            "",
            "\U0001f4cb Recommended Actions:",
            f"  Grid Bot: {grid_display.get(grid_action, grid_action)}",
            f"  Swing Bot: {swing_display.get(swing_action, swing_action)}",
            "",
            "Contributing Signals:",
        ]

        # List signals with their strengths from signal_details
        for signal_name, detail in sorted(result.signal_details.items()):
            if isinstance(detail, dict):
                strength = detail.get("strength", 0.0)
            else:
                strength = float(detail)
            if strength > 0.0:
                lines.append(f"  \u2022 {signal_name}: {strength:.3f}")

        lines.append("")
        lines.append(f"Action: POTENTIAL TOP ({tier.upper()})")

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
                        "Top detector Telegram notification failed HTTP %s: %s",
                        resp.status,
                        body[:200],
                    )
                    return False
                return True
        except Exception as e:
            logger.warning(
                "Top detector Telegram notification send failed: %s", e
            )
            return False
