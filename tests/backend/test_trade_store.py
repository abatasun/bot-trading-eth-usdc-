"""Unit tests for the Trade Store service."""

import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.dashboard.backend.services.trade_store import TradeStore, TRADE_FILE_PATTERNS


@pytest.fixture
def tmp_logs(tmp_path: Path) -> Path:
    """Create a temporary logs directory."""
    return tmp_path


@pytest.fixture
def store(tmp_logs: Path) -> TradeStore:
    """Create a TradeStore pointing at the temp logs directory."""
    return TradeStore(logs_dir=tmp_logs)


def _write_csv(path: Path, headers: list[str], rows: list[list[str]]) -> None:
    """Helper to write a CSV file."""
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for row in rows:
            writer.writerow(row)


class TestFileDiscovery:
    """Tests for trade file discovery patterns."""

    def test_discovers_paper_csv(self, tmp_logs: Path, store: TradeStore):
        _write_csv(tmp_logs / "accumulator_paper.csv", ["ts_utc"], [])
        files = store._discover_trade_files()
        assert len(files) == 1
        assert files[0].name == "accumulator_paper.csv"

    def test_discovers_trades_csv(self, tmp_logs: Path, store: TradeStore):
        _write_csv(tmp_logs / "rsi_divergence_trades.csv", ["ts_utc"], [])
        files = store._discover_trade_files()
        assert len(files) == 1
        assert files[0].name == "rsi_divergence_trades.csv"

    def test_discovers_trades_history(self, tmp_logs: Path, store: TradeStore):
        _write_csv(tmp_logs / "trades_history.csv", ["ts_utc"], [])
        files = store._discover_trade_files()
        assert len(files) == 1
        assert files[0].name == "trades_history.csv"

    def test_ignores_non_matching_csv(self, tmp_logs: Path, store: TradeStore):
        _write_csv(tmp_logs / "ab_compare.csv", ["ts_utc"], [])
        _write_csv(tmp_logs / "events.csv", ["ts_utc"], [])
        files = store._discover_trade_files()
        assert len(files) == 0

    def test_discovers_multiple_files(self, tmp_logs: Path, store: TradeStore):
        _write_csv(tmp_logs / "accumulator_paper.csv", ["ts_utc"], [])
        _write_csv(tmp_logs / "swing_paper.csv", ["ts_utc"], [])
        _write_csv(tmp_logs / "rsi_divergence_trades.csv", ["ts_utc"], [])
        _write_csv(tmp_logs / "trades_history.csv", ["ts_utc"], [])
        files = store._discover_trade_files()
        assert len(files) == 4

    def test_empty_directory(self, tmp_logs: Path, store: TradeStore):
        files = store._discover_trade_files()
        assert files == []

    def test_nonexistent_directory(self, tmp_path: Path):
        store = TradeStore(logs_dir=tmp_path / "nonexistent")
        files = store._discover_trade_files()
        assert files == []


class TestBotNameDerivation:
    """Tests for bot name derivation from filename."""

    def test_paper_suffix(self):
        assert TradeStore._derive_bot_name(Path("accumulator_paper.csv")) == "accumulator"

    def test_trades_suffix(self):
        assert TradeStore._derive_bot_name(Path("rsi_divergence_trades.csv")) == "rsi_divergence"

    def test_no_suffix(self):
        assert TradeStore._derive_bot_name(Path("trades_history.csv")) == "trades_history"

    def test_multi_word_paper(self):
        assert TradeStore._derive_bot_name(Path("swing_paper.csv")) == "swing"

    def test_multi_word_trades(self):
        assert TradeStore._derive_bot_name(Path("ml_scalper_backtest_trades.csv")) == "ml_scalper_backtest"


class TestGetTrades:
    """Tests for get_trades method."""

    def test_returns_empty_when_no_files(self, store: TradeStore):
        trades = store.get_trades()
        assert trades == []

    def test_parses_accumulator_format(self, tmp_logs: Path, store: TradeStore):
        _write_csv(
            tmp_logs / "accumulator_paper.csv",
            ["ts_utc", "mode", "reason", "price", "usd_in", "eth_out", "fee_usd", "eth_balance", "usdc_balance"],
            [["2026-05-14T18:19:17+00:00", "paper", "weekly_dca", "2312.8357", "200.0000", "0.08617233", "0.8976", "0.08617233", "6099.8000"]],
        )
        trades = store.get_trades()
        assert len(trades) == 1
        t = trades[0]
        assert t.bot_name == "accumulator"
        assert t.action == "buy"
        assert t.price == pytest.approx(2312.8357)
        assert t.amount == pytest.approx(0.08617233)
        assert t.total_value == pytest.approx(2312.8357 * 0.08617233)

    def test_parses_swing_format(self, tmp_logs: Path, store: TradeStore):
        _write_csv(
            tmp_logs / "swing_paper.csv",
            ["ts_utc", "mode", "action", "reason", "price", "eth_delta", "usdc_delta", "fee_usd", "eth_balance", "usdc_balance", "equity_usd", "tx_hash"],
            [["2026-05-18T03:00:00+00:00", "paper", "BUY", "reaccum", "2119.3600", "+0.28211692", "-600.0000", "2.2927", "0.78211692", "1399.8000", "3057.3873", ""]],
        )
        trades = store.get_trades()
        assert len(trades) == 1
        t = trades[0]
        assert t.bot_name == "swing"
        assert t.action == "buy"
        assert t.amount == pytest.approx(0.28211692)

    def test_parses_rsi_divergence_trades_format(self, tmp_logs: Path, store: TradeStore):
        _write_csv(
            tmp_logs / "rsi_divergence_trades.csv",
            ["timestamp", "mode", "action", "reason", "price", "eth_amount", "usdc_amount", "fee_usd", "eth_balance", "usdc_balance"],
            [["2026-05-23T14:00:05+00:00", "paper", "BUY", "bullish_divergence", "2060.4830", "4.85323092", "10000.0000", "0.0000", "0.00000000", "0.0000"]],
        )
        trades = store.get_trades()
        assert len(trades) == 1
        t = trades[0]
        assert t.bot_name == "rsi_divergence"
        assert t.action == "buy"
        assert t.amount == pytest.approx(4.85323092)

    def test_sorted_descending_by_timestamp(self, tmp_logs: Path, store: TradeStore):
        _write_csv(
            tmp_logs / "accumulator_paper.csv",
            ["ts_utc", "mode", "reason", "price", "usd_in", "eth_out", "fee_usd", "eth_balance", "usdc_balance"],
            [
                ["2026-05-14T18:19:17+00:00", "paper", "dca", "2312.83", "200", "0.086", "0.9", "0.086", "6099"],
                ["2026-05-17T00:25:41+00:00", "paper", "dca", "2182.74", "200", "0.091", "0.9", "0.091", "2945"],
                ["2026-05-18T00:00:00+00:00", "paper", "drawdown", "2114.55", "500", "0.235", "1.9", "0.326", "2445"],
            ],
        )
        trades = store.get_trades()
        assert len(trades) == 3
        # Should be descending
        assert trades[0].timestamp > trades[1].timestamp
        assert trades[1].timestamp > trades[2].timestamp

    def test_limit_parameter(self, tmp_logs: Path, store: TradeStore):
        rows = [
            [f"2026-05-{14+i:02d}T00:00:00+00:00", "paper", "dca", "2000", "200", "0.1", "0.9", "0.1", "5000"]
            for i in range(10)
        ]
        _write_csv(
            tmp_logs / "accumulator_paper.csv",
            ["ts_utc", "mode", "reason", "price", "usd_in", "eth_out", "fee_usd", "eth_balance", "usdc_balance"],
            rows,
        )
        trades = store.get_trades(limit=3)
        assert len(trades) == 3

    def test_bot_filter(self, tmp_logs: Path, store: TradeStore):
        _write_csv(
            tmp_logs / "accumulator_paper.csv",
            ["ts_utc", "mode", "reason", "price", "usd_in", "eth_out", "fee_usd", "eth_balance", "usdc_balance"],
            [["2026-05-14T18:19:17+00:00", "paper", "dca", "2312.83", "200", "0.086", "0.9", "0.086", "6099"]],
        )
        _write_csv(
            tmp_logs / "swing_paper.csv",
            ["ts_utc", "mode", "action", "reason", "price", "eth_delta", "usdc_delta", "fee_usd", "eth_balance", "usdc_balance", "equity_usd", "tx_hash"],
            [["2026-05-18T03:00:00+00:00", "paper", "BUY", "reaccum", "2119.36", "+0.282", "-600", "2.29", "0.782", "1399", "3057", ""]],
        )
        # Filter by accumulator
        trades = store.get_trades(bot="accumulator")
        assert len(trades) == 1
        assert trades[0].bot_name == "accumulator"

        # Filter by swing
        trades = store.get_trades(bot="swing")
        assert len(trades) == 1
        assert trades[0].bot_name == "swing"

        # Filter by nonexistent bot
        trades = store.get_trades(bot="nonexistent")
        assert trades == []

    def test_skips_malformed_rows(self, tmp_logs: Path, store: TradeStore):
        _write_csv(
            tmp_logs / "accumulator_paper.csv",
            ["ts_utc", "mode", "reason", "price", "usd_in", "eth_out", "fee_usd", "eth_balance", "usdc_balance"],
            [
                ["2026-05-14T18:19:17+00:00", "paper", "dca", "2312.83", "200", "0.086", "0.9", "0.086", "6099"],
                ["invalid_ts", "paper", "dca", "bad_price", "200", "0.086", "0.9", "0.086", "6099"],
                ["2026-05-15T00:00:00+00:00", "paper", "dca", "2200", "200", "0.09", "0.9", "0.09", "5899"],
            ],
        )
        trades = store.get_trades()
        assert len(trades) == 2

    def test_total_value_equals_price_times_amount(self, tmp_logs: Path, store: TradeStore):
        _write_csv(
            tmp_logs / "accumulator_paper.csv",
            ["ts_utc", "mode", "reason", "price", "usd_in", "eth_out", "fee_usd", "eth_balance", "usdc_balance"],
            [["2026-05-14T18:19:17+00:00", "paper", "dca", "2500.50", "200", "0.12345", "0.9", "0.12345", "6099"]],
        )
        trades = store.get_trades()
        assert len(trades) == 1
        assert trades[0].total_value == pytest.approx(2500.50 * 0.12345)

    def test_handles_empty_csv(self, tmp_logs: Path, store: TradeStore):
        _write_csv(
            tmp_logs / "accumulator_paper.csv",
            ["ts_utc", "mode", "reason", "price", "usd_in", "eth_out", "fee_usd", "eth_balance", "usdc_balance"],
            [],
        )
        trades = store.get_trades()
        assert trades == []

    def test_unix_timestamp_format(self, tmp_logs: Path, store: TradeStore):
        """Test parsing of Unix timestamp (integer seconds) format."""
        _write_csv(
            tmp_logs / "ml_scalper_backtest_trades.csv",
            ["timestamp", "action", "price", "usdc", "eth", "fee", "confidence"],
            [["1774838700", "buy", "2037.34", "2000.00", "0.980691", "2.0000", "0.6515"]],
        )
        trades = store.get_trades()
        assert len(trades) == 1
        assert trades[0].bot_name == "ml_scalper_backtest"
        assert trades[0].action == "buy"
        assert trades[0].price == pytest.approx(2037.34)
        assert trades[0].amount == pytest.approx(0.980691)


class TestGetPnl:
    """Tests for get_pnl method."""

    def test_returns_data_unavailable_when_no_files(self, store: TradeStore):
        result = store.get_pnl()
        assert result.data_available is False
        assert result.daily_pnl == []
        assert result.weekly_pnl.pnl_usd == 0.0

    def test_returns_data_unavailable_when_no_equity_columns(self, tmp_logs: Path, store: TradeStore):
        """Files without eth_balance/usdc_balance should not produce equity records."""
        _write_csv(
            tmp_logs / "trades_history.csv",
            ["ts_utc", "action", "position_id", "side", "price", "size_eth", "pnl_usd", "reason", "extra"],
            [["2026-05-14T18:19:17+00:00", "buy", "1", "long", "2312.83", "0.1", "0", "test", ""]],
        )
        result = store.get_pnl()
        assert result.data_available is False

    def test_equity_formula(self, tmp_logs: Path, store: TradeStore):
        """Equity = (eth_balance × price) + usdc_balance."""
        now = datetime.now(timezone.utc)
        ts = now.strftime("%Y-%m-%dT%H:%M:%S+00:00")
        _write_csv(
            tmp_logs / "accumulator_paper.csv",
            ["ts_utc", "mode", "reason", "price", "usd_in", "eth_out", "fee_usd", "eth_balance", "usdc_balance"],
            [[ts, "paper", "dca", "2000.00", "200", "0.1", "0.9", "1.5", "3000.00"]],
        )
        result = store.get_pnl(days=1)
        assert result.data_available is True
        # equity = 1.5 * 2000 + 3000 = 6000
        today_pnl = [p for p in result.daily_pnl if p.date == now.strftime("%Y-%m-%d")]
        assert len(today_pnl) == 1
        assert today_pnl[0].equity_start == pytest.approx(6000.0)
        assert today_pnl[0].equity_end == pytest.approx(6000.0)
        assert today_pnl[0].pnl_usd == pytest.approx(0.0)

    def test_daily_pnl_calculation(self, tmp_logs: Path, store: TradeStore):
        """Daily P/L = equity_end - equity_start for the day."""
        now = datetime.now(timezone.utc)
        today_str = now.strftime("%Y-%m-%d")
        ts_morning = f"{today_str}T01:00:00+00:00"
        ts_evening = f"{today_str}T20:00:00+00:00"

        _write_csv(
            tmp_logs / "accumulator_paper.csv",
            ["ts_utc", "mode", "reason", "price", "usd_in", "eth_out", "fee_usd", "eth_balance", "usdc_balance"],
            [
                [ts_morning, "paper", "dca", "2000.00", "200", "0.1", "0.9", "1.0", "3000.00"],
                [ts_evening, "paper", "dca", "2100.00", "200", "0.1", "0.9", "1.1", "2800.00"],
            ],
        )
        result = store.get_pnl(days=1)
        assert result.data_available is True
        today_pnl = [p for p in result.daily_pnl if p.date == today_str]
        assert len(today_pnl) == 1
        # Morning equity: 1.0 * 2000 + 3000 = 5000
        # Evening equity: 1.1 * 2100 + 2800 = 5110
        assert today_pnl[0].equity_start == pytest.approx(5000.0)
        assert today_pnl[0].equity_end == pytest.approx(5110.0)
        assert today_pnl[0].pnl_usd == pytest.approx(110.0)

    def test_missing_day_carries_forward(self, tmp_logs: Path, store: TradeStore):
        """Days with no records should have P/L = 0 and carry forward last equity."""
        now = datetime.now(timezone.utc)
        two_days_ago = now - timedelta(days=2)
        ts = two_days_ago.strftime("%Y-%m-%dT12:00:00+00:00")

        _write_csv(
            tmp_logs / "accumulator_paper.csv",
            ["ts_utc", "mode", "reason", "price", "usd_in", "eth_out", "fee_usd", "eth_balance", "usdc_balance"],
            [[ts, "paper", "dca", "2000.00", "200", "0.1", "0.9", "1.0", "3000.00"]],
        )
        result = store.get_pnl(days=3)
        assert result.data_available is True
        assert len(result.daily_pnl) == 3

        # The day with data
        day_with_data = two_days_ago.strftime("%Y-%m-%d")
        # Days without data (yesterday and today)
        yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
        today = now.strftime("%Y-%m-%d")

        pnl_map = {p.date: p for p in result.daily_pnl}
        # equity = 1.0 * 2000 + 3000 = 5000
        assert pnl_map[day_with_data].equity_end == pytest.approx(5000.0)
        # Missing days carry forward
        assert pnl_map[yesterday].pnl_usd == pytest.approx(0.0)
        assert pnl_map[yesterday].equity_start == pytest.approx(5000.0)
        assert pnl_map[today].pnl_usd == pytest.approx(0.0)
        assert pnl_map[today].equity_start == pytest.approx(5000.0)

    def test_weekly_pnl(self, tmp_logs: Path, store: TradeStore):
        """Weekly P/L from Monday 00:00 UTC to latest record."""
        now = datetime.now(timezone.utc)
        # Create a record for today
        ts = now.strftime("%Y-%m-%dT%H:%M:%S+00:00")
        _write_csv(
            tmp_logs / "accumulator_paper.csv",
            ["ts_utc", "mode", "reason", "price", "usd_in", "eth_out", "fee_usd", "eth_balance", "usdc_balance"],
            [[ts, "paper", "dca", "2000.00", "200", "0.1", "0.9", "1.0", "3000.00"]],
        )
        result = store.get_pnl(days=7)
        assert result.data_available is True
        # Weekly P/L should have a start_date (Monday of this week)
        assert result.weekly_pnl.start_date != ""

    def test_days_parameter_limits_output(self, tmp_logs: Path, store: TradeStore):
        """The days parameter should limit the number of daily entries."""
        now = datetime.now(timezone.utc)
        ts = now.strftime("%Y-%m-%dT12:00:00+00:00")
        _write_csv(
            tmp_logs / "accumulator_paper.csv",
            ["ts_utc", "mode", "reason", "price", "usd_in", "eth_out", "fee_usd", "eth_balance", "usdc_balance"],
            [[ts, "paper", "dca", "2000.00", "200", "0.1", "0.9", "1.0", "3000.00"]],
        )
        result = store.get_pnl(days=3)
        assert len(result.daily_pnl) == 3

        result = store.get_pnl(days=1)
        assert len(result.daily_pnl) == 1
