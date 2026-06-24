"""Tests for Swing runner pre-trade risk check."""
from __future__ import annotations

import csv as _csv
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.accumulator_swing.runner import _pre_trade_risk_check


def _make_state(pnl=0.0, reset_date="", start_usdc=6000.0):
    policy_state = SimpleNamespace(daily_pnl_usdc=pnl, last_pnl_reset_date=reset_date)
    return SimpleNamespace(policy_state=policy_state, start_usdc=start_usdc)


def _make_snap(eth=0.5, usdc=4000.0):
    return SimpleNamespace(eth_balance=eth, usdc_balance=usdc)


def _make_settings(**overrides):
    s = SimpleNamespace(
        swing_max_daily_loss_usd=200.0,
        swing_min_usdc_reserve_pct=0.10,
        min_eth_for_gas=0.005,
        min_eth_reserve=0.01,
    )
    for k, v in overrides.items():
        setattr(s, k, v)
    return s


def test_daily_loss_blocks_trade():
    state = _make_state(pnl=-300.0)
    snap = _make_snap()
    s = _make_settings()
    ok, reason = _pre_trade_risk_check(
        state=state, snap=snap, is_buy=True,
        usd_to_spend=100.0, eth_to_sell=0.0,
        price=1700.0, log_path=None, settings=s,
    )
    assert ok is False
    assert "daily loss" in reason.lower()


def test_usdc_floor_blocks_buy_when_below():
    state = _make_state(start_usdc=6000.0)
    snap = _make_snap(usdc=700.0)
    s = _make_settings(swing_min_usdc_reserve_pct=0.10)
    ok, reason = _pre_trade_risk_check(
        state=state, snap=snap, is_buy=True,
        usd_to_spend=500.0, eth_to_sell=0.0,
        price=1700.0, log_path=None, settings=s,
    )
    assert ok is False
    assert "usdc" in reason.lower()


def test_usdc_floor_skipped_on_sell():
    state = _make_state(start_usdc=6000.0)
    snap = _make_snap(usdc=100.0)  # would block BUY
    s = _make_settings()
    ok, reason = _pre_trade_risk_check(
        state=state, snap=snap, is_buy=False,
        usd_to_spend=0.0, eth_to_sell=0.01,
        price=1700.0, log_path=None, settings=s,
    )
    assert ok is True, f"expected pass, got: {reason}"


def test_eth_floor_blocks_sell():
    state = _make_state()
    snap = _make_snap(eth=0.005)
    s = _make_settings(min_eth_reserve=0.01)
    ok, reason = _pre_trade_risk_check(
        state=state, snap=snap, is_buy=False,
        usd_to_spend=0.0, eth_to_sell=0.001,
        price=1700.0, log_path=None, settings=s,
    )
    assert ok is False
    assert "eth" in reason.lower()


def test_trade_frequency_blocks_overflow(tmp_path):
    log = tmp_path / "swing.csv"
    now = datetime.now(timezone.utc)
    with open(log, "w", newline="") as f:
        w = _csv.writer(f)
        w.writerow(["ts_utc", "action", "price"])
        for i in range(31):
            ts = (now - timedelta(days=1)).isoformat()
            w.writerow([ts, "BUY", "1700"])
    state = _make_state()
    snap = _make_snap()
    s = _make_settings()
    ok, reason = _pre_trade_risk_check(
        state=state, snap=snap, is_buy=True,
        usd_to_spend=100.0, eth_to_sell=0.0,
        price=1700.0, log_path=log, settings=s,
    )
    assert ok is False
    assert "frequency" in reason.lower()


def test_allows_normal_trade():
    state = _make_state()
    snap = _make_snap()
    s = _make_settings()
    ok, reason = _pre_trade_risk_check(
        state=state, snap=snap, is_buy=True,
        usd_to_spend=100.0, eth_to_sell=0.0,
        price=1700.0, log_path=None, settings=s,
    )
    assert ok is True
