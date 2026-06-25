"""Tune ML Scalper backtest parameters for 1h timeframe."""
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

# Test configurations: (name, confidence, cost_mult, cooldown_min, max_trades_day)
configs = [
    ('A: conf=0.60 cost=1.2', 0.60, 1.2, 60, 3),
    ('B: conf=0.58 cost=1.0', 0.58, 1.0, 60, 4),
    ('C: conf=0.55 cost=1.2', 0.55, 1.2, 45, 5),
]

results = []
for name, conf, cost_mult, cooldown, max_trades in configs:
    print(f'\n--- Running {name} ---')
    cfg = BacktestConfig(
        train_window_bars=4000, test_window_bars=500,
        lookahead_bars=4, min_move_pct=0.50,
        confidence_threshold=conf, cooldown_minutes=cooldown,
        max_trades_per_day=max_trades, min_edge_vs_cost_mult=cost_mult,
        min_hold_bars=2, initial_usdc=6000.0,
    )
    r = run_backtest(candles, cfg)
    
    trade_days = len(set(t.timestamp // 86400 for t in r.trades)) if r.trades else 0
    pos_folds = sum(1 for f in r.fold_returns if f > 0)
    
    results.append((name, r, trade_days, pos_folds))
    print(f'  Return: {r.total_return_pct:+.1f}% | Trades: {r.total_trades} | '
          f'Win: {r.win_rate:.1f}% | PF: {r.profit_factor:.2f} | '
          f'Sharpe: {r.sharpe_ratio:.2f} | DD: {r.max_drawdown_pct:.1f}% | '
          f'Trades/day: {r.total_trades/total_days:.2f} | '
          f'Days active: {trade_days}/{int(total_days)} | '
          f'Pos folds: {pos_folds}/{len(r.fold_returns)}')

# Summary
print()
print('=' * 80)
print('COMPARISON TABLE')
print('=' * 80)
header = f"{'Config':<28} {'Return':>8} {'Trades':>7} {'T/day':>6} {'Win%':>6} {'PF':>6} {'Sharpe':>7} {'DD%':>6} {'Conf':>6}"
print(header)
print('-' * 80)
print(f"{'Current (0.65/1.5)':<28} {'32.3%':>8} {'297':>7} {'0.28':>6} {'66.7':>6} {'2.14':>6} {'0.45':>7} {'50.7':>6} {'0.706':>6}")

for name, r, td, pf in results:
    ret = f"{r.total_return_pct:+.1f}%"
    tpd = f"{r.total_trades/total_days:.2f}"
    print(f"{name:<28} {ret:>8} {r.total_trades:>7} {tpd:>6} {r.win_rate:>6.1f} {r.profit_factor:>6.2f} {r.sharpe_ratio:>7.2f} {r.max_drawdown_pct:>6.1f} {r.avg_confidence:>6.3f}")

# Export best risk-adjusted
best_idx = max(range(len(results)), key=lambda i: results[i][1].total_return_pct / max(results[i][1].max_drawdown_pct, 1))
best_name, best_r, _, _ = results[best_idx]
print(f'\nBest risk-adjusted: {best_name}')
best_r.export_trades_csv(Path('logs/ml_scalper_backtest_1h_tuned_trades.csv'))
best_r.export_equity_csv(Path('logs/ml_scalper_backtest_1h_tuned_equity.csv'))
print('Exported to logs/ml_scalper_backtest_1h_tuned_*')
