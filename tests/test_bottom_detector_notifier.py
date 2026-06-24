"""Tests for Bottom Detector Telegram notifier.

Validates Requirements 11.2, 11.3, 11.4, 11.6:
- Notify on threshold crossing (score rises above entry_threshold from below)
- Include: Confluence_Score (3 decimal places), contributing signal names with strengths, action "BUY"
- Deduplicate: no additional notifications while score remains above threshold
- Graceful degradation: operate without notifications if credentials missing
- On send failure: log warning, continue operation, no retry
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.bottom_detector.models import ConfluenceResult
from src.bottom_detector.notifier import BottomDetectorNotifier


def _make_session(status: int = 200, text: str = "OK") -> MagicMock:
    """Create a mock aiohttp session with proper async context manager for post().

    aiohttp's session.post() returns a context manager (not a coroutine),
    so we use MagicMock for the session and post, with an AsyncMock for
    __aenter__/__aexit__.
    """
    session = MagicMock()
    resp_mock = MagicMock()
    resp_mock.status = status
    resp_mock.text = AsyncMock(return_value=text)

    # aiohttp uses `async with session.post(...) as resp:`
    # session.post() returns a context manager object directly
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=resp_mock)
    ctx.__aexit__ = AsyncMock(return_value=False)
    session.post.return_value = ctx
    return session


# ── Fixtures ──────────────────────────────────────────────────────────────


@pytest.fixture
def sample_result() -> ConfluenceResult:
    """A sample ConfluenceResult above threshold."""
    return ConfluenceResult(
        score=0.723,
        status="ok",
        signal_strengths={
            "volume": 0.850,
            "mtf_rsi": 0.600,
            "funding_rate": 0.0,
            "exchange_flow": 0.450,
        },
        signal_available={
            "volume": True,
            "mtf_rsi": True,
            "funding_rate": False,
            "exchange_flow": True,
        },
        effective_weights={
            "volume": 0.3125,
            "mtf_rsi": 0.4375,
            "exchange_flow": 0.25,
        },
        excluded_signals=["funding_rate"],
        timestamp=1700000000,
    )


# ── Test: Constructor and credential handling ─────────────────────────────


class TestNotifierInit:
    """Verify notifier initialization and credential handling."""

    def test_enabled_with_valid_credentials(self):
        notifier = BottomDetectorNotifier("bot123:ABC", "12345")
        assert notifier.enabled is True

    def test_disabled_when_token_empty(self):
        notifier = BottomDetectorNotifier("", "12345")
        assert notifier.enabled is False

    def test_disabled_when_chat_id_empty(self):
        notifier = BottomDetectorNotifier("bot123:ABC", "")
        assert notifier.enabled is False

    def test_disabled_when_both_empty(self):
        notifier = BottomDetectorNotifier("", "")
        assert notifier.enabled is False

    def test_disabled_when_token_none(self):
        notifier = BottomDetectorNotifier(None, "12345")
        assert notifier.enabled is False

    def test_disabled_when_chat_id_none(self):
        notifier = BottomDetectorNotifier("bot123:ABC", None)
        assert notifier.enabled is False

    def test_disabled_when_whitespace_only(self):
        notifier = BottomDetectorNotifier("  ", "  ")
        assert notifier.enabled is False

    def test_logs_warning_when_token_missing(self, caplog):
        with caplog.at_level(logging.WARNING):
            BottomDetectorNotifier("", "12345")
        assert "TELEGRAM_BOT_TOKEN" in caplog.text

    def test_logs_warning_when_chat_id_missing(self, caplog):
        with caplog.at_level(logging.WARNING):
            BottomDetectorNotifier("bot123:ABC", "")
        assert "TELEGRAM_CHAT_ID" in caplog.text

    def test_no_warning_when_both_present(self, caplog):
        with caplog.at_level(logging.WARNING):
            BottomDetectorNotifier("bot123:ABC", "12345")
        assert caplog.text == ""

    def test_from_env(self):
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "tok", "TELEGRAM_CHAT_ID": "cid"}):
            notifier = BottomDetectorNotifier.from_env()
        assert notifier.enabled is True

    def test_from_env_missing(self):
        with patch.dict("os.environ", {}, clear=True):
            notifier = BottomDetectorNotifier.from_env()
        assert notifier.enabled is False


# ── Test: Deduplication ───────────────────────────────────────────────────


class TestDeduplication:
    """Verify notification deduplication logic."""

    @pytest.mark.asyncio
    async def test_first_crossing_sends_notification(self, sample_result):
        notifier = BottomDetectorNotifier("bot123:ABC", "12345")
        session = _make_session(status=200)

        sent = await notifier.notify_threshold_crossing(sample_result, session)
        assert sent is True
        assert notifier.notified is True

    @pytest.mark.asyncio
    async def test_second_crossing_is_deduplicated(self, sample_result):
        notifier = BottomDetectorNotifier("bot123:ABC", "12345")
        session = _make_session(status=200)

        # First call sends
        await notifier.notify_threshold_crossing(sample_result, session)
        # Second call is deduplicated
        sent = await notifier.notify_threshold_crossing(sample_result, session)
        assert sent is False
        # Only one HTTP call was made
        assert session.post.call_count == 1

    @pytest.mark.asyncio
    async def test_reset_allows_new_notification(self, sample_result):
        notifier = BottomDetectorNotifier("bot123:ABC", "12345")
        session = _make_session(status=200)

        # First crossing
        await notifier.notify_threshold_crossing(sample_result, session)
        assert notifier.notified is True

        # Reset (score dropped below threshold)
        notifier.reset()
        assert notifier.notified is False

        # New crossing sends again
        sent = await notifier.notify_threshold_crossing(sample_result, session)
        assert sent is True
        assert session.post.call_count == 2


# ── Test: Graceful degradation ────────────────────────────────────────────


class TestGracefulDegradation:
    """Verify notifier operates without notifications when credentials missing."""

    @pytest.mark.asyncio
    async def test_no_send_when_disabled(self, sample_result):
        notifier = BottomDetectorNotifier("", "")
        session = AsyncMock()

        sent = await notifier.notify_threshold_crossing(sample_result, session)
        assert sent is False
        session.post.assert_not_called()

    @pytest.mark.asyncio
    async def test_notified_stays_false_when_disabled(self, sample_result):
        notifier = BottomDetectorNotifier("", "")
        session = AsyncMock()

        await notifier.notify_threshold_crossing(sample_result, session)
        assert notifier.notified is False


# ── Test: Message formatting ──────────────────────────────────────────────


class TestMessageFormatting:
    """Verify notification message content."""

    def test_message_contains_score_3dp(self, sample_result):
        notifier = BottomDetectorNotifier("bot123:ABC", "12345")
        msg = notifier._format_message(sample_result)
        assert "0.723" in msg

    def test_message_contains_buy_action(self, sample_result):
        notifier = BottomDetectorNotifier("bot123:ABC", "12345")
        msg = notifier._format_message(sample_result)
        assert "BUY" in msg

    def test_message_contains_contributing_signals(self, sample_result):
        notifier = BottomDetectorNotifier("bot123:ABC", "12345")
        msg = notifier._format_message(sample_result)
        # Available signals with strength > 0 should be listed
        assert "volume" in msg
        assert "0.850" in msg
        assert "mtf_rsi" in msg
        assert "0.600" in msg
        assert "exchange_flow" in msg
        assert "0.450" in msg

    def test_message_excludes_unavailable_signals(self, sample_result):
        notifier = BottomDetectorNotifier("bot123:ABC", "12345")
        msg = notifier._format_message(sample_result)
        # funding_rate is unavailable, should not appear as a contributing signal
        assert "funding_rate" not in msg

    def test_message_excludes_zero_strength_signals(self):
        result = ConfluenceResult(
            score=0.500,
            status="ok",
            signal_strengths={"volume": 0.8, "mtf_rsi": 0.0, "funding_rate": 0.5, "exchange_flow": 0.0},
            signal_available={"volume": True, "mtf_rsi": True, "funding_rate": True, "exchange_flow": True},
            effective_weights={"volume": 0.25, "mtf_rsi": 0.35, "funding_rate": 0.20, "exchange_flow": 0.20},
            excluded_signals=[],
            timestamp=1700000000,
        )
        notifier = BottomDetectorNotifier("bot123:ABC", "12345")
        msg = notifier._format_message(result)
        # Only volume and funding_rate have strength > 0
        assert "volume" in msg
        assert "funding_rate" in msg
        # mtf_rsi and exchange_flow have 0.0 strength
        assert "mtf_rsi" not in msg
        assert "exchange_flow" not in msg


# ── Test: Send failure handling ───────────────────────────────────────────


class TestSendFailure:
    """Verify behavior on send failure: log warning, continue, no retry."""

    @pytest.mark.asyncio
    async def test_http_error_logs_warning(self, sample_result, caplog):
        notifier = BottomDetectorNotifier("bot123:ABC", "12345")
        session = _make_session(status=403, text="Forbidden")

        with caplog.at_level(logging.WARNING):
            sent = await notifier.notify_threshold_crossing(sample_result, session)

        assert sent is False
        assert "403" in caplog.text

    @pytest.mark.asyncio
    async def test_network_error_logs_warning(self, sample_result, caplog):
        notifier = BottomDetectorNotifier("bot123:ABC", "12345")
        session = MagicMock()
        session.post.side_effect = Exception("Connection refused")

        with caplog.at_level(logging.WARNING):
            sent = await notifier.notify_threshold_crossing(sample_result, session)

        assert sent is False
        assert "Connection refused" in caplog.text

    @pytest.mark.asyncio
    async def test_send_failure_does_not_set_notified(self, sample_result):
        """On failure, notified stays False so next attempt can retry."""
        notifier = BottomDetectorNotifier("bot123:ABC", "12345")
        session = _make_session(status=500, text="Internal Server Error")

        await notifier.notify_threshold_crossing(sample_result, session)
        assert notifier.notified is False

    @pytest.mark.asyncio
    async def test_no_retry_on_failure(self, sample_result):
        notifier = BottomDetectorNotifier("bot123:ABC", "12345")
        session = MagicMock()
        session.post.side_effect = Exception("timeout")

        await notifier.notify_threshold_crossing(sample_result, session)
        # Only one attempt, no retry
        assert session.post.call_count == 1
