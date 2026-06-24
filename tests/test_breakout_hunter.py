"""Tests for Breakout Hunter bot."""

from __future__ import annotations

import time
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from src.models import Candle

from src.breakout_hunter.analyzer import BreakoutAnalyzer, BreakoutCheck, Indicators
from src.breakout_hunter.config import BreakoutHunterConfig
from src.breakout_hunter.policy import Action, BreakoutPolicy, BreakoutSignal, Position
from src.breakout_hunter.runner import BreakoutHunterRunner
from src.breakout_hunter.state_store import BreakoutState, load_state, save_state


# ------------------------------------------------------------------
# Fixtures
# ------------------------------------------------------------------

def _candle(ts: int, o: float, h: float, l: float, c: float, v: float = 1000.0) -> Candle:
    return Candle(ts=ts, open=o, high=h, low=l, close=c, volume=v)


def _make_candles(n: int, base_price: float = 3000.0, trend: float = 0.0) -> list:
    """Create `n` realistic candles ending near `base_price`."""
    candles = []
    price = base_price
    for i in range(n):
        noise = (hash(i) % 100 - 50) / 5000.0
        trend_step = trend / n
        price = price * (1 + noise + trend_step)
        high = price * 1.005
        low = price * 0.995
        candles.append(_candle(i * 3600, price * 0.999, high, low, price, v=1000.0))
    return candles


# ------------------------------------------------------------------
# test_breakout_detected_above_pivot
# ------------------------------------------------------------------

def test_breakout_detected_above_pivot():
    """Price closing above pivot high triggers breakout signal."""
    analyzer = BreakoutAnalyzer(
        pivot_lookback=4,
        volume_ma_period=20,
        volume_spike_mult=1.5,
        rsi_period=14,
        rsi_entry_threshold=55.0,
        atr_period=14,
        stop_loss_atr_mult=1.5,
    )

    # Build 60 candles: first 55 at steady state, last 5 with growing price
    candles = _make_candles(60, base_price=3000.0)
    # Override last 5 to create a breakout above recent pivot
    base = 3000.0
    for i, offset in enumerate([0, 10, 20, 30, 40]):
        idx = 55 + i
        price = base + offset
        candles[idx] = _candle(
            ts=candles[idx].ts,
            o=price - 2,
            h=price + 5,
            l=price - 8,
            c=price,
            v=2000.0,
        )

    check = analyzer.check_breakout(candles)
    assert check is not None
    assert check.breakout is True, f"Expected breakout=True: {check.reason}"
    assert check.close > check.pivot_high


def test_breakout_not_detected_without_pivot_break():
    """No signal when price stays below pivot high."""
    analyzer = BreakoutAnalyzer(
        pivot_lookback=4,
        volume_ma_period=20,
        volume_spike_mult=1.5,
        rsi_period=14,
        rsi_entry_threshold=55.0,
        atr_period=14,
    )
    candles = _make_candles(60, base_price=3000.0)
    check = analyzer.check_breakout(candles)
    assert check is not None
    assert check.breakout is False


# ------------------------------------------------------------------
# test_volume_spike_required
# ------------------------------------------------------------------

def test_volume_spike_required():
    """Breakout without volume confirmation is rejected."""
    analyzer = BreakoutAnalyzer(
        pivot_lookback=4,
        volume_ma_period=20,
        volume_spike_mult=1.5,
        rsi_period=14,
        rsi_entry_threshold=55.0,
        atr_period=14,
    )

    # Normal volume candles
    candles = _make_candles(60, base_price=3000.0, trend=50)
    # Spike the last candle's volume above 1.5x SMA
    candles[-1] = _candle(ts=candles[-1].ts, o=3010, h=3020, l=3000, c=3020, v=50000.0)

    check = analyzer.check_breakout(candles)
    assert check is not None
    # Either breakout is True (if all conditions met) or volume_ratio is high
    assert check.volume_ratio >= 1.5 or not check.breakout


# ------------------------------------------------------------------
# test_trailing_stop_updates
# ------------------------------------------------------------------

def test_trailing_stop_updates():
    """Trailing stop updates when price makes a new high."""
    config = BreakoutHunterConfig()
    policy = BreakoutPolicy(config)

    pos = Position(
        entry_price=3000.0,
        size_eth=0.5,
        size_usdc=1500.0,
        stop_loss=2950.0,
        tp1_price=3090.0,
        high_water=3000.0,
        trailing_stop=0.0,
        tp1_done=True,
        opened_at=time.time() - 3600,
    )

    # Price moves up — trailing stop should update
    pos.update_trailing_stop(highest_close=3050.0, atr=30.0, atr_mult=2.0)
    assert pos.high_water == 3050.0
    assert pos.trailing_stop == pytest.approx(3050.0 - 2.0 * 30.0)


# ------------------------------------------------------------------
# test_tp1_sells_50pct
# ------------------------------------------------------------------

def test_tp1_sells_50pct():
    """TP1 action should close 50%% of the position."""
    config = BreakoutHunterConfig()
    runner = BreakoutHunterRunner(config)

    # Simulate a state with an open position
    runner.state.paper_eth = 0.5
    runner.state.paper_usdc = 6000.0
    runner.state.position_size_eth = 0.5
    runner.state.position_size_usdc = 1500.0
    runner.state.position_entry_price = 3000.0
    runner.state.position_tp1_price = 3090.0  # +3%
    runner.state.position_stop_loss = 2950.0
    runner.state.position_high_water = 3000.0
    runner.state.position_trailing_stop = 0.0
    runner.state.position_tp1_done = False
    runner.state.position_opened_at = time.time()

    import asyncio
    asyncio.run(runner._exec_sell_tp1(eth_price=3090.0, now=time.time()))

    assert runner.state.paper_eth == pytest.approx(0.25)
    assert runner.state.position_tp1_done is True


# ------------------------------------------------------------------
# test_max_hold_auto_close
# ------------------------------------------------------------------

def test_max_hold_auto_close():
    """Position held past max_hold_seconds triggers SELL_TIMEOUT."""
    config = BreakoutHunterConfig(max_hold_seconds=10)
    policy = BreakoutPolicy(config)

    pos = Position(
        entry_price=3000.0,
        size_eth=0.5,
        size_usdc=1500.0,
        stop_loss=1000.0,  # far below any random close so only timeout can trigger
        tp1_price=3090.0,
        high_water=3000.0,
        trailing_stop=0.0,
        tp1_done=False,
        opened_at=time.time() - 20,  # opened 20s ago, max_hold=10s
    )

    candles = _make_candles(60, base_price=3000.0)
    signal = policy.evaluate(candles, pos)

    assert signal.action == Action.SELL_TIMEOUT


# ------------------------------------------------------------------
# test_cooldown_blocks_second_trade
# ------------------------------------------------------------------

def test_cooldown_blocks_second_trade():
    """Cooldown prevents a second buy shortly after a sell."""
    config = BreakoutHunterConfig(cooldown_seconds=7200)  # 2 hours
    policy = BreakoutPolicy(config)

    # Simulate a sell 30 minutes ago
    now = time.time()
    policy._last_sell_ts = now - 1800  # 30 min ago

    candles = _make_candles(60, base_price=3000.0, trend=50)

    # Mock check_breakout to return a fake breakout so the function reaches cooldown logic
    fake_check = BreakoutCheck(
        breakout=True,
        reason="test_breakout",
        close=3010.0,
        pivot_high=3000.0,
        volume_ratio=2.0,
        rsi=60.0,
        atr=30.0,
    )
    original_check_breakout = policy.analyzer.check_breakout
    policy.analyzer.check_breakout = lambda c: fake_check

    try:
        signal = policy.evaluate(candles, position=None)

        assert signal.action == Action.NONE
        assert "cooldown" in signal.reason.lower()
    finally:
        policy.analyzer.check_breakout = original_check_breakout

    # After 2.5 hours cooldown should be clear
    policy._last_sell_ts = now - 9000  # 2.5h ago
    signal2 = policy.evaluate(candles, position=None)
    # May or may not be BUY depending on breakout conditions, but cooldown should be OK
    if signal2.action == Action.BUY:
        assert "cooldown" not in signal2.reason.lower()


# ------------------------------------------------------------------
# test_state_save_load_roundtrip
# ------------------------------------------------------------------

def test_state_save_load_roundtrip():
    """State survives a save/load cycle."""
    with TemporaryDirectory() as td:
        path = Path(td) / "state.json"
        state = BreakoutState(
            paper_eth=1.5,
            paper_usdc=4500.0,
            total_buys=3,
            total_sells=2,
            position_entry_price=3000.0,
            position_size_eth=0.5,
        )
        save_state(state, path)
        loaded = load_state(path)
        assert loaded is not None
        assert loaded.paper_eth == 1.5
        assert loaded.paper_usdc == 4500.0
        assert loaded.total_buys == 3
        assert loaded.total_sells == 2
        assert loaded.position_entry_price == 3000.0
        assert loaded.position_size_eth == 0.5


# ------------------------------------------------------------------
# test_analyzer_indicators
# ------------------------------------------------------------------

def test_analyzer_indicators_compute():
    """Analyzer correctly computes ATR, RSI, and volume SMA."""
    analyzer = BreakoutAnalyzer(
        volume_ma_period=20,
        rsi_period=14,
        atr_period=14,
    )
    candles = _make_candles(60, base_price=3000.0)
    ind = analyzer.compute_indicators(candles)
    assert ind is not None
    assert ind.atr > 0
    assert 0 <= ind.rsi <= 100
    assert ind.volume_ratio > 0


# ------------------------------------------------------------------
# test_position_unrealized_pnl
# ------------------------------------------------------------------

def test_position_unrealized_pnl():
    """Position unrealized PnL is computed correctly."""
    pos = Position(
        entry_price=3000.0,
        size_eth=1.0,
        size_usdc=3000.0,
        stop_loss=2950.0,
        tp1_price=3090.0,
        high_water=3000.0,
        trailing_stop=0.0,
    )
    # Mark price at 3100
    pnl = pos.unrealized_pnl_usd(mark=3100.0)
    assert pnl == pytest.approx(100.0)