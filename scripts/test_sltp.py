"""Test SL/TP/Time/Regime fix vs previous config."""
import sys, logging, csv
sys.path.insert(0, '.')
logging.basicConfig(level=logging.WARNING)

from src.models import Candle
from src.ml_scalper.backtest import run_backtest, BacktestConfig
from pathlib import Path

# Load 1h data
candles = []
with open('data/eth_1h.csv') as f:
    reader = csv.DictReader(f)
    for row in reader:
        candles.append(Candle(
            ts=int(row['ts']), open=float(row['open']),
            high=float(row['high']), low=float(row['low']),
            close=float(row['close']), volume=float(row.get('volume', 1000)),
        ))

print(f'Data: {len(candles)} bars')
total_days = (candles[-1].ts - candles[0].ts) / 86400

# Config WITH SL/TP/Time/Regime (NEW)
print('\n--- Running: WITH SL/TP/Time/Regime ---')
cfg_new = BacktestConfig(
    train_window_bars=4000, test_window_bars=500,
    lookahead_bars=4, min_move_pct=0.50,
    confidence_threshold=0.60, cooldown_minutes=60,
    max_trades_per_day=3, min_edge_vs_cost_mult=1.2,
    min_hold_bars=2, initial_usdc=6000.0,
    # NEW
    stop_loss_pct=8.0,
    take_profit_pct=15.0,
    max_hold_hours=120.0,
    use_regime_filter=True,
)
r_new = run_backtest(candles, cfg_new)

# Count exit types
sl_exits = sum(1 for t in r_new.trades if 'STOP_LOSS' in getattr(t, 'reason', ''))
tp_exits = sum(1 for t in r_new.trades if 'TAKE_PROFIT' in getattr(t, 'reason', ''))
time_exits = sum(1 for t in r_new.trades if 'TIME_EXIT' in getattr(t, 'reason', ''))
regime_blocks = 0  # can't easily count from trades

pos_folds_new = sum(1 for f in r_new.fold_returns if f > 0)

# Summary
print()
print('=' * 80)
print('COMPARISON: BEFORE vs AFTER SL/TP/Time/Regime')
print('=' * 80)
hdr = f"{'Metric':<25} {'Before (no SL/TP)':>20} {'After (with SL/TP)':>20} {'Change':>12}"
print(hdr)
print('-' * 80)

metrics = [
    ('Return', '+45.1%', f'{r_new.total_return_pct:+.1f}%', ''),
    ('Total Trades', '441', f'{r_new.total_trades}', ''),
    ('Win Rate', '70.4%', f'{r_new.win_rate:.1f}%', ''),
    ('Profit Factor', '2.96', f'{r_new.profit_factor:.2f}', ''),
    ('Sharpe', '0.53', f'{r_new.sharpe_ratio:.2f}', ''),
    ('Max Drawdown', '47.9%', f'{r_new.max_drawdown_pct:.1f}%', ''),
    ('Avg Confidence', '0.679', f'{r_new.avg_confidence:.3f}', ''),
    ('Trades/day', '0.30', f'{r_new.total_trades/total_days:.2f}', ''),
    ('Pos Folds', '31/54', f'{pos_folds_new}/{len(r_new.fold_returns)}', ''),
    ('Final Equity', '$8,624', f'${r_new.equity_curve[-1].equity_usd:.0f}' if r_new.equity_curve else 'N/A', ''),
]

for name, before, after, change in metrics:
    print(f'{name:<25} {before:>20} {after:>20}')

# Fold analysis
print()
print('FOLD RETURNS:')
for i, ret in enumerate(r_new.fold_returns):
    trades_in_fold = r_new.fold_trade_counts[i] if i < len(r_new.fold_trade_counts) else 0
    bar = '+' * min(20, max(0, int(ret))) if ret >= 0 else '-' * min(20, int(abs(ret)))
    print(f'  Fold {i+1:2d}: {ret:+7.1f}% ({trades_in_fold:2d} trades) {bar}')

mean_fold = sum(r_new.fold_returns) / len(r_new.fold_returns)
pos_pct = pos_folds_new / len(r_new.fold_returns) * 100
print(f'\n  Mean: {mean_fold:+.2f}%  Positive: {pos_folds_new}/{len(r_new.fold_returns)} ({pos_pct:.0f}%)')

# Export
r_new.export_trades_csv(Path('logs/ml_scalper_backtest_1h_v2_trades.csv'))
r_new.export_equity_csv(Path('logs/ml_scalper_backtest_1h_v2_equity.csv'))
print(f'\nExported to logs/ml_scalper_backtest_1h_v2_*')
