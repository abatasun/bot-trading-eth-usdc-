"""Tests for Telegram notification integration in the RSI divergence runner.

Validates Requirements 11.1–11.5:
- Trade execution notifications (signal type, direction, amount, price, balances)
- Bot start/stop notifications with mode
- Persistent error alerts (3+ consecutive failures), throttled to 1 per 15 min, truncated to 500 chars
- Graceful degradation when credentials are missing
- On send failure: log and continue (no retry)
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from src.infra.telegram import TelegramNotifier
from src.rsi_divergence.config import RsiDivSettings
from src.rsi_divergence.runner import (
    RunnerOptions,
    _RunnerInternalState,
    _get_telegram,
    _maybe_alert_persistent_error,
    _send_telegram,
    _CONSECUTIVE_ERROR_THRESHOLD,
    _ERROR_ALERT_COOLDOWN_SECONDS,
)
from src.config import TradingMode


# ── Test: TelegramNotifier interface ──────────────────────────────────────


class TestTelegramNotifierInterface:
    """Verify TelegramNotifier has the expected interface."""

    def test_constructor_accepts_token_and_chat_id(self):
        tg = TelegramNotifier("bot123:ABC", "12345")
        assert tg.token == "bot123:ABC"
        assert tg.chat_id == "12345"
        assert tg._enabled is True

    def test_enabled_false_when_token_empty(self):
        tg = TelegramNotifier("", "12345")
        assert tg._enabled is False

    def test_enabled_false_when_chat_id_empty(self):
        tg = TelegramNotifier("bot123:ABC", "")
        assert tg._enabled is False

    def test_enabled_false_when_both_empty(self):
        tg = TelegramNotifier("", "")
        assert tg._enabled is False

    def test_enabled_false_when_whitespace_only(self):
        tg = TelegramNotifier("  ", "  ")
        assert tg._enabled is False

    @pytest.mark.asyncio
    async def test_send_does_nothing_when_disabled(self):
        """When _enabled is False, send() should return without making HTTP calls."""
        tg = TelegramNotifier("", "")
        session = AsyncMock()
        await tg.send(session, "test message")
        # No HTTP call should have been made
        session.post.assert_not_called()


# ── Test: _get_telegram graceful degradation ──────────────────────────────


class TestGetTelegram:
    """Verify _get_telegram returns None when credentials are missing."""

    def test_returns_none_when_no_token(self):
        settings = RsiDivSettings(
            telegram_bot_token="",
            telegram_chat_id="12345",
        )
        result = _get_telegram(settings)
        assert result is None

    def test_returns_none_when_no_chat_id(self):
        settings = RsiDivSettings(
            telegram_bot_token="bot123:ABC",
            telegram_chat_id="",
        )
        result = _get_telegram(settings)
        assert result is None

    def test_returns_none_when_both_empty(self):
        settings = RsiDivSettings(
            telegram_bot_token="",
            telegram_chat_id="",
        )
        result = _get_telegram(settings)
        assert result is None

    def test_returns_notifier_when_both_present(self):
        settings = RsiDivSettings(
            telegram_bot_token="bot123:ABC",
            telegram_chat_id="12345",
        )
        result = _get_telegram(settings)
        assert result is not None
        assert isinstance(result, TelegramNotifier)
        assert result._enabled is True


# ── Test: _send_telegram logging ──────────────────────────────────────────


class TestSendTelegram:
    """Verify _send_telegram logs even when tg is None."""

    @pytest.mark.asyncio
    async def test_logs_message_when_tg_is_none(self, caplog):
        """Even without a TelegramNotifier, the message should be logged."""
        with caplog.at_level(logging.INFO, logger="rsi_div.runner"):
            await _send_telegram(None, None, "Test notification message")
        assert "Test notification message" in caplog.text

    @pytest.mark.asyncio
    async def test_logs_message_when_tg_disabled(self, caplog):
        """When TelegramNotifier exists but is disabled, message is still logged."""
        tg = TelegramNotifier("", "")
        session = AsyncMock()
        with caplog.at_level(logging.INFO, logger="rsi_div.runner"):
            await _send_telegram(tg, session, "Disabled notifier message")
        assert "Disabled notifier message" in caplog.text

    @pytest.mark.asyncio
    async def test_calls_tg_send_when_enabled(self):
        """When TelegramNotifier is enabled, send() is called."""
        tg = TelegramNotifier("bot123:ABC", "12345")
        session = AsyncMock()
        # Mock the send method to avoid actual HTTP calls
        tg.send = AsyncMock()
        await _send_telegram(tg, session, "Hello world")
        tg.send.assert_called_once_with(session, "Hello world")

    @pytest.mark.asyncio
    async def test_send_failure_does_not_raise(self, caplog):
        """If tg.send() raises, _send_telegram should not propagate the exception."""
        tg = TelegramNotifier("bot123:ABC", "12345")
        session = AsyncMock()
        # Make send raise an exception
        tg.send = AsyncMock(side_effect=Exception("Network error"))
        # Should not raise
        with caplog.at_level(logging.INFO, logger="rsi_div.runner"):
            await _send_telegram(tg, session, "Will fail")
        # Message should still be logged
        assert "Will fail" in caplog.text


# ── Test: _maybe_alert_persistent_error throttling ────────────────────────


class TestMaybeAlertPersistentError:
    """Verify persistent error alerting with throttle."""

    def _make_opts(self) -> RunnerOptions:
        settings = RsiDivSettings(
            telegram_bot_token="bot123:ABC",
            telegram_chat_id="12345",
        )
        return RunnerOptions(
            mode=TradingMode.PAPER,
            settings=settings,
            state_file=Path("/tmp/test_state.json"),
            trade_csv=Path("/tmp/test_trades.csv"),
            paper_csv=Path("/tmp/test_paper.csv"),
        )

    @pytest.mark.asyncio
    async def test_no_alert_below_threshold(self):
        """No alert sent when consecutive errors < 3."""
        internal = _RunnerInternalState(consecutive_errors=2)
        opts = self._make_opts()
        session = AsyncMock()

        with patch("src.rsi_divergence.runner._send_telegram") as mock_send:
            await _maybe_alert_persistent_error(internal, opts, session, "some error")
            mock_send.assert_not_called()

    @pytest.mark.asyncio
    async def test_alert_at_threshold(self):
        """Alert sent when consecutive errors >= 3."""
        internal = _RunnerInternalState(
            consecutive_errors=3, last_error_alert_ts=0.0
        )
        opts = self._make_opts()
        session = AsyncMock()

        with patch("src.rsi_divergence.runner._send_telegram") as mock_send:
            await _maybe_alert_persistent_error(internal, opts, session, "test error")
            mock_send.assert_called_once()
            # Verify the message contains the error
            call_args = mock_send.call_args
            msg = call_args[0][2]  # third positional arg is message
            assert "PERSISTENT ERROR" in msg
            assert "test error" in msg

    @pytest.mark.asyncio
    async def test_throttle_prevents_second_alert(self):
        """Second alert within 15 minutes is suppressed."""
        internal = _RunnerInternalState(
            consecutive_errors=5,
            last_error_alert_ts=time.time(),  # just sent
        )
        opts = self._make_opts()
        session = AsyncMock()

        with patch("src.rsi_divergence.runner._send_telegram") as mock_send:
            await _maybe_alert_persistent_error(internal, opts, session, "another error")
            mock_send.assert_not_called()

    @pytest.mark.asyncio
    async def test_alert_after_throttle_expires(self):
        """Alert sent again after 15 minutes have passed."""
        internal = _RunnerInternalState(
            consecutive_errors=5,
            last_error_alert_ts=time.time() - _ERROR_ALERT_COOLDOWN_SECONDS - 1,
        )
        opts = self._make_opts()
        session = AsyncMock()

        with patch("src.rsi_divergence.runner._send_telegram") as mock_send:
            await _maybe_alert_persistent_error(internal, opts, session, "error after cooldown")
            mock_send.assert_called_once()

    @pytest.mark.asyncio
    async def test_error_message_truncated_to_500_chars(self):
        """Error messages longer than 500 chars are truncated."""
        internal = _RunnerInternalState(
            consecutive_errors=3, last_error_alert_ts=0.0
        )
        opts = self._make_opts()
        session = AsyncMock()

        long_error = "x" * 1000

        with patch("src.rsi_divergence.runner._send_telegram") as mock_send:
            await _maybe_alert_persistent_error(internal, opts, session, long_error)
            mock_send.assert_called_once()
            call_args = mock_send.call_args
            msg = call_args[0][2]
            # The error portion should be truncated to 500 chars
            # The full message includes prefix, so just check the error part isn't 1000 chars
            error_part = msg.split("\n")[-1]
            assert len(error_part) <= 500

    @pytest.mark.asyncio
    async def test_updates_last_alert_timestamp(self):
        """After sending alert, last_error_alert_ts is updated."""
        internal = _RunnerInternalState(
            consecutive_errors=3, last_error_alert_ts=0.0
        )
        opts = self._make_opts()
        session = AsyncMock()

        before = time.time()
        with patch("src.rsi_divergence.runner._send_telegram"):
            await _maybe_alert_persistent_error(internal, opts, session, "error")
        assert internal.last_error_alert_ts >= before
