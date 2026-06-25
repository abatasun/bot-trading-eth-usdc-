"""Compare legacy vs improved ML Scalper policy on 1h data (quick)."""
import csv
import logging
import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.WARNING)

from src.models import Candle
from src.ml_scalper.backtest import BacktestConfig, run_backtest

DATA = Path("data/eth_1h.csv")


def load_candles() -> list:
    candles = []
    with open(DATA) as f:
        for row in csv.DictReader(f):
            candles.append(
                Candle(
                    ts=int(row["ts"]),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row.get("volume", 1000)),
                )
            )
    return candles


def run(name: str, **kw) -> None:
    candles = load_candles()
    cfg = BacktestConfig(
        train_window_bars=3500,
        test_window_bars=800,
        wf_folds=3,
        initial_usdc=6000.0,
        **kw,
    )
    r = run_backtest(candles, cfg)
    print(
        f"{name:22s} | ret={r.total_return_pct:+6.2f}% | trades={r.total_trades:4d} | "
        f"win={r.win_rate:5.1f}% | PF={r.profit_factor:4.2f} | DD={r.max_drawdown_pct:5.1f}% | "
        f"Sharpe={r.sharpe_ratio:5.2f}"
    )


if __name__ == "__main__":
    if not DATA.exists():
        print(f"Missing {DATA}")
        raise SystemExit(1)

    n = len(load_candles())
    print(f"Data: {n} bars\n")

    run(
        "LEGACY params",
        confidence_threshold=0.60,
        max_trades_per_day=3,
        min_edge_vs_cost_mult=1.2,
        stop_loss_pct=15.0,
        take_profit_pct=30.0,
        max_hold_hours=168.0,
        min_differential=0.10,
        daily_stop_loss_pct=2.0,
        daily_take_profit_pct=0.0,
    )

    run(
        "IMPROVED v2",
        confidence_threshold=0.58,
        max_trades_per_day=4,
        min_edge_vs_cost_mult=1.0,
        stop_loss_pct=2.5,
        take_profit_pct=4.0,
        max_hold_hours=36.0,
        min_differential=0.12,
        daily_stop_loss_pct=1.5,
        daily_take_profit_pct=1.5,
    )
