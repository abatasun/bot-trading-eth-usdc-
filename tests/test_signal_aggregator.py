"""Unit tests for SignalAggregator.

Tests cover:
- Successful collection from all adapters
- Timeout handling with last-known-good fallback
- Exclusion of sources with no valid signal
- Proportional weight adjustment for available sources
"""

from __future__ import annotations

import asyncio
import time

import pytest

from src.ai_agent.models import AgentConfig, NormalizedSignal, SignalDirection
from src.ai_agent.signal_aggregator import SignalAggregator, _MAX_SIGNAL_AGE_SEC


# ─── Helpers ──────────────────────────────────────────────────────────────────


class FakeAdapter:
    """Adapter that returns a configurable signal or raises."""

    def __init__(self, source_id: str, signal: NormalizedSignal | None = None, delay: float = 0.0, error: Exception | None = None):
        self.source_id = source_id
        self._signal = signal
        self._delay = delay
        self._error = error

    async def fetch(self) -> NormalizedSignal | None:
        if self._delay > 0:
            await asyncio.sleep(self._delay)
        if self._error:
            raise self._error
        return self._signal


def _make_signal(source: str, direction: SignalDirection = SignalDirection.BULLISH, strength: float = 0.7, ts: int | None = None) -> NormalizedSignal:
    return NormalizedSignal(
        source=source,
        direction=direction,
        strength=strength,
        timeframe="1h",
        timestamp=ts or int(time.time()),
    )


def _make_config(weights: dict[str, float] | None = None) -> AgentConfig:
    if weights is None:
        weights = {
            "regime_detector": 0.20,
            "bottom_detector_multi": 0.20,
            "bottom_detector_macro": 0.10,
            "rsi_divergence": 0.20,
            "ml_classifier": 0.15,
            "price_action": 0.15,
        }
    return AgentConfig(signal_weights=weights)


# ─── Tests ────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_collect_all_successful():
    """All adapters respond successfully — all signals in bundle."""
    adapters = {
        "a": FakeAdapter("a", _make_signal("a")),
        "b": FakeAdapter("b", _make_signal("b")),
    }
    config = _make_config({"a": 0.5, "b": 0.5})
    agg = SignalAggregator(adapters=adapters, config=config)

    bundle = await agg.collect(timeout_sec=2.0)

    assert "a" in bundle.signals
    assert "b" in bundle.signals
    assert bundle.unavailable_sources == []
    assert bundle.signals["a"].available is True
    assert bundle.signals["b"].available is True


@pytest.mark.asyncio
async def test_collect_timeout_uses_fallback():
    """Adapter times out — uses last-known-good if < 1 hour old."""
    now = int(time.time())
    good_signal = _make_signal("slow", ts=now - 600)  # 10 min old

    adapters = {
        "slow": FakeAdapter("slow", delay=10.0),  # will timeout
    }
    config = _make_config({"slow": 1.0})
    agg = SignalAggregator(adapters=adapters, config=config)

    # Seed the cache with a recent signal
    agg._last_known_good["slow"] = good_signal

    bundle = await agg.collect(timeout_sec=0.1)

    assert "slow" in bundle.signals
    assert bundle.signals["slow"].available is False  # marked unavailable
    assert "slow" in bundle.unavailable_sources


@pytest.mark.asyncio
async def test_collect_timeout_no_fallback_excludes():
    """Adapter times out with no cached signal — excluded entirely."""
    adapters = {
        "missing": FakeAdapter("missing", delay=10.0),
    }
    config = _make_config({"missing": 1.0})
    agg = SignalAggregator(adapters=adapters, config=config)

    bundle = await agg.collect(timeout_sec=0.1)

    assert "missing" not in bundle.signals
    assert "missing" in bundle.unavailable_sources


@pytest.mark.asyncio
async def test_collect_stale_fallback_excluded():
    """Cached signal older than 1 hour is not used as fallback."""
    now = int(time.time())
    stale_signal = _make_signal("stale", ts=now - _MAX_SIGNAL_AGE_SEC - 100)

    adapters = {
        "stale": FakeAdapter("stale", delay=10.0),
    }
    config = _make_config({"stale": 1.0})
    agg = SignalAggregator(adapters=adapters, config=config)
    agg._last_known_good["stale"] = stale_signal

    bundle = await agg.collect(timeout_sec=0.1)

    assert "stale" not in bundle.signals
    assert "stale" in bundle.unavailable_sources


@pytest.mark.asyncio
async def test_collect_adapter_error_uses_fallback():
    """Adapter raises an exception — falls back to cached signal."""
    now = int(time.time())
    good_signal = _make_signal("err", ts=now - 300)

    adapters = {
        "err": FakeAdapter("err", error=RuntimeError("boom")),
    }
    config = _make_config({"err": 1.0})
    agg = SignalAggregator(adapters=adapters, config=config)
    agg._last_known_good["err"] = good_signal

    bundle = await agg.collect(timeout_sec=2.0)

    assert "err" in bundle.signals
    assert bundle.signals["err"].available is False
    assert "err" in bundle.unavailable_sources


@pytest.mark.asyncio
async def test_collect_adapter_returns_none_uses_fallback():
    """Adapter returns None — treated as failure, uses fallback."""
    now = int(time.time())
    good_signal = _make_signal("none_src", ts=now - 100)

    adapters = {
        "none_src": FakeAdapter("none_src", signal=None),
    }
    config = _make_config({"none_src": 1.0})
    agg = SignalAggregator(adapters=adapters, config=config)
    agg._last_known_good["none_src"] = good_signal

    bundle = await agg.collect(timeout_sec=2.0)

    assert "none_src" in bundle.signals
    assert bundle.signals["none_src"].available is False


@pytest.mark.asyncio
async def test_get_adjusted_weights_all_available():
    """All sources available — weights unchanged (already sum to 1.0)."""
    adapters = {
        "a": FakeAdapter("a", _make_signal("a")),
        "b": FakeAdapter("b", _make_signal("b")),
    }
    config = _make_config({"a": 0.6, "b": 0.4})
    agg = SignalAggregator(adapters=adapters, config=config)

    bundle = await agg.collect(timeout_sec=2.0)
    weights = agg.get_adjusted_weights(bundle)

    assert abs(weights["a"] - 0.6) < 0.001
    assert abs(weights["b"] - 0.4) < 0.001
    assert abs(sum(weights.values()) - 1.0) < 0.001


@pytest.mark.asyncio
async def test_get_adjusted_weights_one_excluded():
    """One source excluded — remaining weights proportionally adjusted."""
    adapters = {
        "a": FakeAdapter("a", _make_signal("a")),
        "b": FakeAdapter("b", _make_signal("b")),
        "c": FakeAdapter("c", delay=10.0),  # will timeout
    }
    config = _make_config({"a": 0.4, "b": 0.4, "c": 0.2})
    agg = SignalAggregator(adapters=adapters, config=config)

    bundle = await agg.collect(timeout_sec=0.1)

    # c is excluded (no fallback)
    assert "c" not in bundle.signals

    weights = agg.get_adjusted_weights(bundle)
    assert "c" not in weights
    assert abs(sum(weights.values()) - 1.0) < 0.001
    # a and b should be 0.4/0.8 = 0.5 each
    assert abs(weights["a"] - 0.5) < 0.001
    assert abs(weights["b"] - 0.5) < 0.001


@pytest.mark.asyncio
async def test_successful_fetch_updates_cache():
    """Successful fetch updates the last-known-good cache."""
    signal = _make_signal("cached")
    adapters = {
        "cached": FakeAdapter("cached", signal=signal),
    }
    config = _make_config({"cached": 1.0})
    agg = SignalAggregator(adapters=adapters, config=config)

    assert "cached" not in agg._last_known_good

    await agg.collect(timeout_sec=2.0)

    assert "cached" in agg._last_known_good
    assert agg._last_known_good["cached"] is signal
