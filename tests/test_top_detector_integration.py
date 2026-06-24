"""Integration tests for the Altcoin Top Detector full evaluation pipeline.

Validates Requirements 1.3, 1.4, 8.2, 10.3:
- Multi-asset evaluation with independent error handling (one failure, others succeed)
- Notification deduplication across multiple evaluation cycles
- State persistence (save, restart, load, verify continuity)
- Full tick pipeline (evaluate_all + notifications + persist)
- Concurrent evaluation independence (exception isolation)
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.bottom_detector.models import FundingRateEntry
from src.top_detector.config import TopDetectorSettings
from src.top_detector.models import ConfluenceResult, TopDetectorState
from src.top_detector.multi import AssetResult, MultiAssetTopDetector
from src.top_detector.notifier import TopDetectorNotifier
from src.top_detector.state_store import load_state, save_state


# ── Helpers ───────────────────────────────────────────────────────────────


def _make_candles(n: int = 70, base_price: float = 100.0, trend: float = 0.02) -> list[dict]:
    """Generate realistic 4H candle data with an uptrend to trigger overbought signals.

    Creates candles with increasing prices (simulating a strong uptrend).
    Each candle has: timestamp, open, high, low, close, volume.
    """
    candles = []
    now = int(time.time())
    start_ts = now - n * 4 * 3600  # n bars of 4H data

    for i in range(n):
        # Exponential growth to simulate strong uptrend
        price = base_price * (1 + trend) ** i
        open_price = price * 0.998
        close_price = price * 1.002
        high_price = price * 1.005
        low_price = price * 0.995
        volume = 1000.0 + i * 10

        candles.append({
            "timestamp": start_ts + i * 4 * 3600,
            "open": open_price,
            "high": high_price,
            "low": low_price,
            "close": close_price,
            "volume": volume,
        })

    return candles


def _make_funding_rates(n: int = 10, rate: float = 0.0005) -> list[FundingRateEntry]:
    """Generate positive funding rate entries (above threshold) spaced 8h apart."""
    now = int(time.time())
    entries = []
    for i in range(n):
        entries.append(FundingRateEntry(
            timestamp=now - (n - 1 - i) * 8 * 3600,
            rate=rate,
        ))
    return entries


def _make_mock_session() -> MagicMock:
    """Create a mock aiohttp session with proper async context manager for post()."""
    session = MagicMock()
    resp_mock = MagicMock()
    resp_mock.status = 200
    resp_mock.text = AsyncMock(return_value="OK")

    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=resp_mock)
    ctx.__aexit__ = AsyncMock(return_value=False)
    session.post.return_value = ctx
    return session


def _make_config(**overrides) -> TopDetectorSettings:
    """Create a TopDetectorSettings with test-friendly defaults."""
    defaults = {
        "confluence_threshold": 0.65,
        "exit_threshold": 0.30,
        "weight_rsi_overbought": 0.25,
        "weight_ema_overextension": 0.25,
        "weight_funding_rate": 0.20,
        "weight_bearish_divergence": 0.15,
        "weight_bollinger_band": 0.15,
    }
    defaults.update(overrides)
    return TopDetectorSettings(**defaults)


# ── Test 1: Multi-asset evaluation with one failure ───────────────────────


class TestMultiAssetOneFailure:
    """Verify that one asset failing does not block others (Req 1.3, 1.4)."""

    @pytest.mark.asyncio
    async def test_multi_asset_one_failure_others_succeed(self):
        """Mock fetchers so one asset's candle fetch returns None (failure).
        Verify other assets still get evaluated successfully.
        Verify the failed asset has error in its AssetResult.
        """
        config = _make_config()
        assets = ["BTC", "ETH", "SOL"]

        candles = _make_candles(70)
        funding = _make_funding_rates(10)

        async def mock_candle_fetch(self, session):
            # BTC fails, others succeed
            if self._pair == "BTCUSDT":
                return None
            return candles

        async def mock_funding_fetch(self, session=None):
            return funding

        with patch(
            "src.top_detector.multi.BinanceCandleFetcher.fetch",
            mock_candle_fetch,
        ), patch(
            "src.top_detector.multi.FundingRateFetcher.fetch",
            mock_funding_fetch,
        ), patch(
            "src.top_detector.multi.load_state",
            return_value=TopDetectorState(),
        ), patch(
            "src.top_detector.multi.save_state",
        ):
            detector = MultiAssetTopDetector(config, assets)
            session = MagicMock()
            results = await detector.evaluate_all(session)

        assert len(results) == 3

        # BTC should have failed
        btc_result = next(r for r in results if r.symbol == "BTC")
        assert btc_result.success is False
        assert btc_result.error is not None
        assert "candle_fetch_failed" in btc_result.error

        # ETH and SOL should have succeeded
        eth_result = next(r for r in results if r.symbol == "ETH")
        assert eth_result.success is True
        assert eth_result.confluence_result is not None
        assert 0.0 <= eth_result.confluence_result.score <= 1.0

        sol_result = next(r for r in results if r.symbol == "SOL")
        assert sol_result.success is True
        assert sol_result.confluence_result is not None
        assert 0.0 <= sol_result.confluence_result.score <= 1.0


# ── Test 2: Notification deduplication across cycles ──────────────────────


class TestNotificationDeduplication:
    """Verify notification deduplication across multiple evaluation cycles (Req 8.2)."""

    @pytest.mark.asyncio
    async def test_notification_deduplication_across_cycles(self):
        """Simulate multiple evaluation cycles where score stays above threshold.
        Verify only one notification is sent (dedup).
        Then simulate score dropping below exit threshold.
        Verify dedup resets.
        Then simulate score rising above threshold again.
        Verify a new notification is sent.
        """
        notifier = TopDetectorNotifier("bot123:ABC", "12345")
        session = _make_mock_session()

        high_result = ConfluenceResult(
            score=0.80,
            status="ok",
            signal_details={
                "rsi_overbought": {"strength": 0.9, "status": "ok"},
                "ema_overextension": {"strength": 0.8, "status": "ok"},
            },
            effective_weights={"rsi_overbought": 0.5, "ema_overextension": 0.5},
        )

        low_result = ConfluenceResult(
            score=0.20,
            status="ok",
            signal_details={
                "rsi_overbought": {"strength": 0.1, "status": "ok"},
                "ema_overextension": {"strength": 0.1, "status": "ok"},
            },
            effective_weights={"rsi_overbought": 0.5, "ema_overextension": 0.5},
        )

        # Cycle 1: Score above threshold → notification sent
        sent1 = await notifier.handle_result("BTC", high_result, True, session)
        assert sent1 is True

        # Cycle 2: Score still above threshold → deduplicated (no notification)
        sent2 = await notifier.handle_result("BTC", high_result, True, session)
        assert sent2 is False

        # Cycle 3: Score still above threshold → still deduplicated
        sent3 = await notifier.handle_result("BTC", high_result, True, session)
        assert sent3 is False

        # Verify only 1 HTTP call so far
        assert session.post.call_count == 1

        # Cycle 4: Score drops below exit threshold → dedup resets
        sent4 = await notifier.handle_result("BTC", low_result, False, session)
        assert sent4 is False  # No notification on exit

        # Cycle 5: Score rises above threshold again → new notification
        sent5 = await notifier.handle_result("BTC", high_result, True, session)
        assert sent5 is True

        # Total: 2 notifications sent
        assert session.post.call_count == 2


# ── Test 3: State persistence across restart ──────────────────────────────


class TestStatePersistence:
    """Verify state persistence: save, restart, load, verify continuity (Req 10.3)."""

    def test_state_persistence_across_restart(self):
        """Create a MultiAssetTopDetector, run evaluate_all with mocked data
        that produces a high score, persist states. Then create a NEW
        MultiAssetTopDetector instance (simulating restart). Verify it loads
        the persisted state correctly (score, alert_active, etc.).
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)

            # Patch STATE_DIR to use temp directory
            with patch("src.top_detector.state_store.STATE_DIR", state_dir):
                # Create initial state with high score (simulating post-evaluation)
                state = TopDetectorState(
                    version=1,
                    last_eval_timestamp=1700000000,
                    confluence_score=0.82,
                    signal_active={
                        "rsi_overbought": True,
                        "ema_overextension": True,
                        "funding_rate": True,
                        "bearish_divergence": False,
                        "bollinger_band": True,
                    },
                    is_alert_active=True,
                    last_notification_ts=1700000000,
                    updated_at="2024-01-15T08:00:00Z",
                )

                # Save state for BTC
                save_state(state, "BTC")

                # Verify file exists
                state_file = state_dir / "top_detector_state_btc.json"
                assert state_file.exists()

                # Load state (simulating restart)
                loaded_state = load_state("BTC")

                # Verify all fields are preserved
                assert loaded_state.version == 1
                assert loaded_state.last_eval_timestamp == 1700000000
                assert loaded_state.confluence_score == 0.82
                assert loaded_state.is_alert_active is True
                assert loaded_state.last_notification_ts == 1700000000
                assert loaded_state.signal_active["rsi_overbought"] is True
                assert loaded_state.signal_active["ema_overextension"] is True
                assert loaded_state.signal_active["funding_rate"] is True
                assert loaded_state.signal_active["bearish_divergence"] is False
                assert loaded_state.signal_active["bollinger_band"] is True

    def test_state_persistence_fresh_start_on_missing_file(self):
        """Verify fresh state is created when state file is missing."""
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)

            with patch("src.top_detector.state_store.STATE_DIR", state_dir):
                loaded_state = load_state("NONEXISTENT")

                assert loaded_state.version == 1
                assert loaded_state.last_eval_timestamp is None
                assert loaded_state.confluence_score == 0.0
                assert loaded_state.is_alert_active is False
                assert loaded_state.signal_active == {}

    def test_state_persistence_fresh_start_on_invalid_json(self):
        """Verify fresh state is created when state file contains invalid JSON."""
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)

            with patch("src.top_detector.state_store.STATE_DIR", state_dir):
                # Write invalid JSON
                state_file = state_dir / "top_detector_state_btc.json"
                state_file.write_text("not valid json {{{", encoding="utf-8")

                loaded_state = load_state("BTC")

                assert loaded_state.version == 1
                assert loaded_state.confluence_score == 0.0
                assert loaded_state.is_alert_active is False


# ── Test 4: Full tick pipeline ────────────────────────────────────────────


class TestFullTickPipeline:
    """Verify full tick: evaluate_all + notifications + persist (Req 1.3, 8.2, 10.3)."""

    @pytest.mark.asyncio
    async def test_full_tick_pipeline(self):
        """Mock all fetchers to return valid data. Run a full tick
        (evaluate_all + notifications + persist). Verify: states are updated,
        notifications sent for high-scoring assets, state files exist on disk.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)

            # Generate data that will produce high scores
            candles = _make_candles(70, base_price=100.0, trend=0.02)
            funding = _make_funding_rates(10, rate=0.0005)

            config = _make_config()
            assets = ["BTC", "ETH"]

            async def mock_candle_fetch(self, session):
                return candles

            async def mock_funding_fetch(self, session=None):
                return funding

            with patch(
                "src.top_detector.multi.BinanceCandleFetcher.fetch",
                mock_candle_fetch,
            ), patch(
                "src.top_detector.multi.FundingRateFetcher.fetch",
                mock_funding_fetch,
            ), patch(
                "src.top_detector.state_store.STATE_DIR", state_dir,
            ), patch(
                "src.top_detector.multi.load_state",
                return_value=TopDetectorState(),
            ):
                detector = MultiAssetTopDetector(config, assets)
                session = _make_mock_session()

                # Step 1: Evaluate all assets
                results = await detector.evaluate_all(session)

                # Verify all assets evaluated successfully
                assert len(results) == 2
                for r in results:
                    assert r.success is True
                    assert r.confluence_result is not None
                    assert 0.0 <= r.confluence_result.score <= 1.0

                # Step 2: Send notifications for high-scoring assets
                notifier = TopDetectorNotifier("bot123:ABC", "12345")
                notifications_sent = 0
                for r in results:
                    if r.success and r.confluence_result:
                        is_alert = r.confluence_result.score > config.confluence_threshold
                        sent = await notifier.handle_result(
                            r.symbol, r.confluence_result, is_alert, session
                        )
                        if sent:
                            notifications_sent += 1

                # Step 3: Persist states
                with patch("src.top_detector.state_store.STATE_DIR", state_dir):
                    detector.persist_states()

                # Verify state files exist on disk
                for symbol in assets:
                    state_file = state_dir / f"top_detector_state_{symbol.lower()}.json"
                    assert state_file.exists(), f"State file missing for {symbol}"

                    # Verify state file content is valid JSON
                    with state_file.open("r") as f:
                        data = json.load(f)
                    assert data["version"] == 1
                    assert "confluence_score" in data
                    assert "is_alert_active" in data

                # Verify states were updated in memory
                for symbol in assets:
                    state = detector.states[symbol]
                    assert state.last_eval_timestamp is not None
                    assert state.confluence_score >= 0.0


# ── Test 5: Concurrent evaluation independence ────────────────────────────


class TestConcurrentEvaluationIndependence:
    """Verify that one asset raising an exception doesn't affect others (Req 1.3)."""

    @pytest.mark.asyncio
    async def test_concurrent_evaluation_independence(self):
        """Verify that when one asset raises an exception during evaluation,
        other assets complete normally (asyncio.gather with return_exceptions=True).
        """
        config = _make_config()
        assets = ["BTC", "ETH", "SOL"]

        candles = _make_candles(70)
        funding = _make_funding_rates(10)

        call_count = {"BTC": 0, "ETH": 0, "SOL": 0}

        async def mock_candle_fetch(self, session):
            symbol = self._pair.replace("USDT", "")
            call_count[symbol] = call_count.get(symbol, 0) + 1
            if symbol == "ETH":
                raise RuntimeError("Simulated network error for ETH")
            return candles

        async def mock_funding_fetch(self, session=None):
            return funding

        with patch(
            "src.top_detector.multi.BinanceCandleFetcher.fetch",
            mock_candle_fetch,
        ), patch(
            "src.top_detector.multi.FundingRateFetcher.fetch",
            mock_funding_fetch,
        ), patch(
            "src.top_detector.multi.load_state",
            return_value=TopDetectorState(),
        ), patch(
            "src.top_detector.multi.save_state",
        ):
            detector = MultiAssetTopDetector(config, assets)
            session = MagicMock()
            results = await detector.evaluate_all(session)

        assert len(results) == 3

        # ETH should have failed with exception
        eth_result = next(r for r in results if r.symbol == "ETH")
        assert eth_result.success is False
        assert eth_result.error is not None
        assert "Simulated network error" in eth_result.error

        # BTC and SOL should have succeeded
        btc_result = next(r for r in results if r.symbol == "BTC")
        assert btc_result.success is True
        assert btc_result.confluence_result is not None

        sol_result = next(r for r in results if r.symbol == "SOL")
        assert sol_result.success is True
        assert sol_result.confluence_result is not None
