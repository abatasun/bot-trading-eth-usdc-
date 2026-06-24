"""Tests for swing_wrapper monitor."""

from __future__ import annotations

import asyncio
import csv
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from src.swing_wrapper.monitor import (
    ALERT_TIMESTAMP_FILE,
    CSV_FILE,
    ProfitMonitor,
    STATE_FILE,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def write_state(tmp: Path, eth: float) -> None:
    (tmp / "logs").mkdir(exist_ok=True)
    (tmp / STATE_FILE).write_text(
        json.dumps({"paper_portfolio": {"eth": eth, "usdc": 5000.0}})
    )


def write_csv(tmp: Path, rows: list[dict]) -> None:
    (tmp / "logs").mkdir(exist_ok=True)
    fieldnames = [
        "ts_utc", "mode", "action", "reason", "price",
        "eth_delta", "usdc_delta", "fee_usd",
        "eth_balance", "usdc_balance", "equity_usd", "tx_hash",
    ]
    with open(tmp / CSV_FILE, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_alert_ts(tmp: Path, ts: float) -> None:
    (tmp / ALERT_TIMESTAMP_FILE).write_text(json.dumps({"ts": ts}))


async def fake_fetch_binance(days: int = 1, interval: str = "1h") -> list:
    """Return a single fake candle with close=3500."""
    class FakeCandle:
        close = 3500.0

    return [FakeCandle()]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_dir():
    with tempfile.TemporaryDirectory() as d:
        yield Path(d)


@pytest.fixture
def monitor(tmp_dir) -> ProfitMonitor:
    return ProfitMonitor(
        telegram_token="token",
        telegram_chat_id="chat",
        bot_dir=tmp_dir,
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_no_position_no_alert(monitor, tmp_dir):
    """No alert when ETH balance is 0."""
    write_state(tmp_dir, eth=0.0)

    result = asyncio.run(monitor.check_and_alert(None))

    assert result["has_position"] is False
    assert result["alert_sent"] is False


def test_5pct_profit_triggers_alert(monitor, tmp_dir):
    """Alert fires when current price is >= 5%% above avg entry."""
    write_state(tmp_dir, eth=1.0)
    # avg entry = 100, current = 110 → 10% profit
    write_csv(tmp_dir, [
        {
            "ts_utc": "1", "mode": "paper", "action": "buy",
            "reason": "", "price": "100", "eth_delta": "1.0",
            "usdc_delta": "-100", "fee_usd": "0.1",
            "eth_balance": "1.0", "usdc_balance": "4900",
            "equity_usd": "5000", "tx_hash": "0x1",
        }
    ])

    mock_session = AsyncMock()
    mock_send = AsyncMock()
    mock_session.post = AsyncMock(return_ctx=mock_send)

    # Patch fetch_binance to return price 110 (10% above entry 100)
    with patch("src.swing_wrapper.monitor.ProfitMonitor._fetch_price", new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = 110.0

        result = asyncio.run(monitor.check_and_alert(mock_session))

    assert result["has_position"] is True
    assert result["avg_entry"] == 100.0
    assert result["current_price"] == 110.0
    assert result["pnl_pct"] == pytest.approx(10.0, rel=0.01)
    assert result["profit_usd"] == pytest.approx(10.0, abs=0.01)
    assert result["suggested_sell_usd"] == pytest.approx(2.5, abs=0.01)
    assert result["alert_sent"] is True


def test_rate_limit_blocks_second_alert(monitor, tmp_dir):
    """A second alert within 4 hours is blocked by rate limiting."""
    write_state(tmp_dir, eth=1.0)
    write_csv(tmp_dir, [
        {
            "ts_utc": "1", "mode": "paper", "action": "buy",
            "reason": "", "price": "100", "eth_delta": "1.0",
            "usdc_delta": "-100", "fee_usd": "0.1",
            "eth_balance": "1.0", "usdc_balance": "4900",
            "equity_usd": "5000", "tx_hash": "0x1",
        }
    ])
    # Last alert was 30 minutes ago
    write_alert_ts(tmp_dir, time.time() - 30 * 60)

    with patch("src.swing_wrapper.monitor.ProfitMonitor._fetch_price", new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = 110.0

        result = asyncio.run(monitor.check_and_alert(None))

    assert result["alert_sent"] is False
    assert result["rate_limited"] is True


def test_avg_entry_computed_correctly(monitor, tmp_dir):
    """Weighted average entry price is computed correctly across multiple buys."""
    write_state(tmp_dir, eth=3.0)
    # 1 ETH @ 100 + 2 ETH @ 200 → avg = (1*100 + 2*200) / 3 = 500/3 ≈ 166.67
    write_csv(tmp_dir, [
        {
            "ts_utc": "1", "mode": "paper", "action": "buy",
            "reason": "", "price": "100", "eth_delta": "1.0",
            "usdc_delta": "-100", "fee_usd": "0.1",
            "eth_balance": "1.0", "usdc_balance": "4900",
            "equity_usd": "5000", "tx_hash": "0x1",
        },
        {
            "ts_utc": "2", "mode": "paper", "action": "buy",
            "reason": "", "price": "200", "eth_delta": "2.0",
            "usdc_delta": "-400", "fee_usd": "0.4",
            "eth_balance": "3.0", "usdc_balance": "4500",
            "equity_usd": "5000", "tx_hash": "0x2",
        },
    ])

    avg = monitor._load_avg_entry()
    assert avg == pytest.approx(166.6667, rel=1e-4)


def test_empty_csv_skips(monitor, tmp_dir):
    """No avg_entry if CSV has no buy rows."""
    write_state(tmp_dir, eth=1.0)
    write_csv(tmp_dir, [
        {
            "ts_utc": "1", "mode": "paper", "action": "sell",
            "reason": "", "price": "120", "eth_delta": "0.5",
            "usdc_delta": "60", "fee_usd": "0.06",
            "eth_balance": "0.5", "usdc_balance": "5060",
            "equity_usd": "5060", "tx_hash": "0x3",
        }
    ])

    result = asyncio.run(monitor.check_and_alert(None))

    assert result["has_position"] is True
    assert result["avg_entry"] is None


def test_missing_files_handled_gracefully(monitor, tmp_dir):
    """Missing state/CSV files return gracefully without crashing."""
    result = asyncio.run(monitor.check_and_alert(None))

    assert result["has_position"] is False
    assert result["alert_sent"] is False