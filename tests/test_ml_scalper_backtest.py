"""Tests for ML Scalper walk-forward backtest."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from src.ml_scalper.backtest import (
    BacktestConfig,
    BacktestResult,
    BacktestTrade,
    _compute_sharpe,
    _compute_trade_metrics,
    _execute_buy,
    _execute_sell,
    _max_drawdown,
    run_backtest,
)
from src.models import Candle


# ── Helpers ────────────────────────────────────────────────────────────────────


def _make_candles(n: int = 500, base_price: float = 2500.0, seed: int = 42) -> list:
    """Generate synthetic 5m candles."""
    rng = np.random.default_rng(seed)
    candles = []
    price = base_price
    ts = 1_700_000_000

    for i in range(n):
        ret = rng.normal(0.0001, 0.003)
        price = max(price * (1 + ret), 1.0)
        high = price * (1 + abs(rng.normal(0, 0.002)))
        low = price * (1 - abs(rng.normal(0, 0.002)))
        open_ = price * (1 + rng.normal(0, 0.001))
        vol = rng.uniform(100, 5000)
        candles.append(Candle(
            ts=ts + i * 300,
            open=open_,
            high=max(high, open_, price),
            low=min(low, open_, price),
            close=price,
            volume=vol,
        ))
    return candles


# ── Unit tests: execution helpers ─────────────────────────────────────────────


class TestExecuteBuy:
    def test_basic_buy(self):
        new_usdc, new_eth, fee = _execute_buy(
            usdc_amount=1000.0,
            price=2500.0,
            usdc_balance=5000.0,
            eth_balance=0.0,
            fee_pct=0.05,
            slippage_pct=0.05,
        )
        assert new_usdc == pytest.approx(4000.0)
        assert fee == pytest.approx(1.0)  # 0.1% of 1000
        # ETH received = (1000 - 1) / 2500
        assert new_eth == pytest.approx(999.0 / 2500.0)

    def test_fee_deducted_from_eth(self):
        """Fee reduces ETH received, not USDC deducted."""
        _, new_eth, fee = _execute_buy(
            usdc_amount=500.0,
            price=1000.0,
            usdc_balance=1000.0,
            eth_balance=0.0,
            fee_pct=0.1,
            slippage_pct=0.1,
        )
        # fee = 500 * 0.002 = 1.0
        # eth = (500 - 1) / 1000 = 0.499
        assert fee == pytest.approx(1.0)
        assert new_eth == pytest.approx(0.499)


class TestExecuteSell:
    def test_basic_sell_with_profit(self):
        new_usdc, new_eth, fee, pnl = _execute_sell(
            eth_amount=0.5,
            price=2500.0,
            usdc_balance=0.0,
            eth_balance=0.5,
            fee_pct=0.05,
            slippage_pct=0.05,
            avg_cost_basis=2000.0,
        )
        assert new_eth == pytest.approx(0.0)
        assert fee > 0
        # PnL = (2500 - 2000) / 2000 * 100 = 25%
        assert pnl == pytest.approx(25.0)

    def test_sell_with_loss(self):
        _, _, _, pnl = _execute_sell(
            eth_amount=0.33,
            price=2700.0,
            usdc_balance=0.0,
            eth_balance=0.33,
            fee_pct=0.05,
            slippage_pct=0.05,
            avg_cost_basis=3000.0,
        )
        assert pnl == pytest.approx(-10.0)

    def test_sell_without_prior_buy(self):
        _, _, _, pnl = _execute_sell(
            eth_amount=0.1,
            price=2500.0,
            usdc_balance=0.0,
            eth_balance=0.1,
            fee_pct=0.05,
            slippage_pct=0.05,
            avg_cost_basis=0.0,
        )
        assert pnl is None


# ── Unit tests: statistics helpers ────────────────────────────────────────────


class TestMaxDrawdown:
    def test_no_drawdown(self):
        curve = [100.0, 110.0, 120.0, 130.0]
        assert _max_drawdown(curve) == pytest.approx(0.0)

    def test_simple_drawdown(self):
        # Peak 120, drops to 90 → 25% drawdown
        curve = [100.0, 120.0, 90.0, 95.0]
        assert _max_drawdown(curve) == pytest.approx(25.0)

    def test_empty_curve(self):
        assert _max_drawdown([]) == 0.0

    def test_single_point(self):
        assert _max_drawdown([100.0]) == 0.0

    def test_multiple_drawdowns_returns_max(self):
        # First drawdown: 100→80 = 20%, second: 120→90 = 25%
        curve = [100.0, 80.0, 120.0, 90.0]
        assert _max_drawdown(curve) == pytest.approx(25.0)


class TestComputeSharpe:
    def test_insufficient_data(self):
        assert _compute_sharpe([100.0] * 100) == 0.0

    def test_flat_returns_zero_sharpe(self):
        # Flat equity → zero std → zero Sharpe
        curve = [100.0] * (288 * 10)
        assert _compute_sharpe(curve) == 0.0

    def test_positive_returns_positive_sharpe(self):
        # Equity dengan noise yang cukup agar std > 0
        rng = np.random.default_rng(42)
        curve = [100.0]
        for _ in range(288 * 30):
            # Slight upward drift + noise
            curve.append(curve[-1] * (1 + rng.normal(0.0005, 0.005)))
        sharpe = _compute_sharpe(curve)
        # Dengan drift positif dan noise, Sharpe harus > 0
        assert sharpe > 0


class TestComputeTradeMetrics:
    def test_empty_trades(self):
        win_rate, avg_pnl, pf = _compute_trade_metrics([])
        assert win_rate == 0.0
        assert avg_pnl == 0.0
        assert pf == 0.0

    def test_all_wins(self):
        trades = [
            BacktestTrade(0, "buy", 100.0),
            BacktestTrade(1, "sell", 110.0),
            BacktestTrade(2, "buy", 110.0),
            BacktestTrade(3, "sell", 120.0),
        ]
        win_rate, avg_pnl, pf = _compute_trade_metrics(trades)
        assert win_rate == 100.0
        assert avg_pnl > 0
        assert pf > 1.0

    def test_all_losses(self):
        trades = [
            BacktestTrade(0, "buy", 100.0),
            BacktestTrade(1, "sell", 90.0),
        ]
        win_rate, avg_pnl, pf = _compute_trade_metrics(trades)
        assert win_rate == 0.0
        assert avg_pnl < 0

    def test_mixed_win_loss(self):
        trades = [
            BacktestTrade(0, "buy", 100.0),
            BacktestTrade(1, "sell", 110.0),   # +10%
            BacktestTrade(2, "buy", 110.0),
            BacktestTrade(3, "sell", 99.0),    # -10%
        ]
        win_rate, avg_pnl, pf = _compute_trade_metrics(trades)
        assert win_rate == pytest.approx(50.0)

    def test_sell_without_buy_ignored(self):
        """Sell without prior buy should not count as a round-trip."""
        trades = [
            BacktestTrade(0, "sell", 100.0),  # no prior buy
            BacktestTrade(1, "buy", 100.0),
            BacktestTrade(2, "sell", 110.0),  # valid round-trip
        ]
        win_rate, avg_pnl, pf = _compute_trade_metrics(trades)
        assert win_rate == 100.0  # only 1 valid round-trip, and it's a win

    def test_multiple_buys_uses_last(self):
        """Multiple buys before a sell: use the most recent buy."""
        trades = [
            BacktestTrade(0, "buy", 100.0),
            BacktestTrade(1, "buy", 120.0),   # second buy at higher price
            BacktestTrade(2, "sell", 110.0),  # sell at 110 → loss vs 120
        ]
        win_rate, avg_pnl, pf = _compute_trade_metrics(trades)
        # PnL = (110 - 120) / 120 * 100 = -8.33%
        assert win_rate == 0.0
        assert avg_pnl < 0


# ── Integration test: run_backtest ─────────────────────────────────────────────


class TestRunBacktest:
    def test_insufficient_data_returns_error(self):
        candles = _make_candles(100)
        result = run_backtest(candles)
        assert result.error != ""
        assert "Insufficient data" in result.error

    def test_returns_backtest_result(self):
        """Backtest with enough data should return a valid result."""
        # Need train_window + test_window + 200 bars minimum
        # Use small windows for speed
        candles = _make_candles(n=5000, seed=99)
        config = BacktestConfig(
            train_window_bars=3000,
            test_window_bars=1000,
            lookahead_bars=6,
            min_move_pct=0.3,
        )
        result = run_backtest(candles, config)

        assert result.error == ""
        assert isinstance(result, BacktestResult)
        assert result.initial_equity_usd == pytest.approx(10000.0)
        assert result.final_equity_usd > 0

    def test_equity_curve_populated(self):
        candles = _make_candles(n=5000, seed=77)
        config = BacktestConfig(
            train_window_bars=3000,
            test_window_bars=1000,
        )
        result = run_backtest(candles, config)
        assert result.error == ""
        # Equity curve should have points from the test window
        assert len(result.equity_curve) > 0
        # All equity values should be positive
        for pt in result.equity_curve:
            assert pt.equity_usd > 0

    def test_fold_returns_populated(self):
        candles = _make_candles(n=5000, seed=55)
        config = BacktestConfig(
            train_window_bars=3000,
            test_window_bars=1000,
        )
        result = run_backtest(candles, config)
        assert result.error == ""
        assert len(result.fold_returns) >= 1
        assert len(result.fold_trade_counts) == len(result.fold_returns)

    def test_buy_sell_counts_consistent(self):
        candles = _make_candles(n=5000, seed=33)
        config = BacktestConfig(
            train_window_bars=3000,
            test_window_bars=1000,
        )
        result = run_backtest(candles, config)
        assert result.error == ""
        assert result.buy_count + result.sell_count == result.total_trades

    def test_summary_string(self):
        candles = _make_candles(n=5000, seed=11)
        config = BacktestConfig(
            train_window_bars=3000,
            test_window_bars=1000,
        )
        result = run_backtest(candles, config)
        summary = result.summary()
        assert "ML SCALPER BACKTEST RESULTS" in summary
        assert "Total Return" in summary
        assert "Max Drawdown" in summary

    def test_export_equity_csv(self, tmp_path: Path):
        candles = _make_candles(n=5000, seed=22)
        config = BacktestConfig(
            train_window_bars=3000,
            test_window_bars=1000,
        )
        result = run_backtest(candles, config)
        assert result.error == ""

        csv_path = tmp_path / "equity.csv"
        result.export_equity_csv(csv_path)
        assert csv_path.exists()

        import csv
        with open(csv_path) as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == len(result.equity_curve)
        if rows:
            assert "equity_usd" in rows[0]
            assert "price" in rows[0]

    def test_export_trades_csv(self, tmp_path: Path):
        candles = _make_candles(n=5000, seed=44)
        config = BacktestConfig(
            train_window_bars=3000,
            test_window_bars=1000,
        )
        result = run_backtest(candles, config)
        assert result.error == ""

        csv_path = tmp_path / "trades.csv"
        result.export_trades_csv(csv_path)
        assert csv_path.exists()

        import csv
        with open(csv_path) as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == result.total_trades

    def test_no_negative_balances(self):
        """Balances should never go negative during backtest."""
        candles = _make_candles(n=5000, seed=66)
        config = BacktestConfig(
            train_window_bars=3000,
            test_window_bars=1000,
        )
        result = run_backtest(candles, config)
        assert result.error == ""

        for pt in result.equity_curve:
            assert pt.usdc_balance >= -0.01  # allow tiny float error
            assert pt.eth_balance >= -0.0001
