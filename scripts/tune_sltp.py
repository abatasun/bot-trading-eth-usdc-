"""Fine-tune SL/TP levels to find optimal balance."""
import sys, logging, csv
sys.path.insert(0, '.')
logging.basicConfig(level=logging.WARNING)

from src.models import Candle
from src.ml_scalper.backtest import run_backtest, BacktestConfig
from pathlib import Path

candles = []
with open('data/eth_1h.csv') as f:
    reader = csv.DictReader(f)
    for row in reader:
        candles.append(Candle(
            ts=int(row['ts']), open=float(row['open']),
            high=float(row['high']), low=float(row['low']),
            close=float(row['close']), volume=float(row.get('volume', 1000)),
        ))

total_days = (candles[-1].ts - candles[0].ts) / 86400

configs = [
    ('A: SL=8  TP=15 (current)', 8.0, 15.0, 120.0),
    ('B: SL=12 TP=20',           12.0, 20.0, 120.0),
    ('C: SL=10 TP=25',           10.0, 25.0, 168.0),
    ('D: SL=15 TP=30 hold=7d',   15.0, 30.0, 168.0),
]

print(f'Data: {len(candles)} bars ({total_days:.0f} days)')
results = []

for name, sl, tp, max_hold in configs:
    print(f'\n--- {name} ---')
    cfg = BacktestConfig(
        train_window_bars=4000, test_window_bars=500,
        lookahead_bars=4, min_move_pct=0.50,
        confidence_threshold=0.60, cooldown_minutes=60,
        max_trades_per_day=3, min_edge_vs_cost_mult=1.2,
        min_hold_bars=2, initial_usdc=6000.0,
        stop_loss_pct=sl, take_profit_pct=tp,
        max_hold_hours=max_hold, use_regime_filter=True,
    )
    r = run_backtest(candles, cfg)
    pos_folds = sum(1 for f in r.fold_returns if f > 0)
    results.append((name, r, pos_folds))
    
    eq_final = r.equity_curve[-1].equity_usd if r.equity_curve else 0
    print(f'  Ret={r.total_return_pct:+.1f}% T={r.total_trades} WR={r.win_rate:.0f}% '
          f'PF={r.profit_factor:.2f} Sh={r.sharpe_ratio:.2f} DD={r.max_drawdown_pct:.1f}% '
          f'Eq=${eq_final:.0f} PF={pos_folds}/{len(r.fold_returns)}')

# Summary table
print('\n' + '=' * 90)
print('SUMMARY: SL/TP TUNING')
print('=' * 90)
hdr = f"{'Config':<28} {'Ret':>7} {'Trades':>7} {'WR':>5} {'PF':>6} {'Sharpe':>7} {'MaxDD':>7} {'Eq$':>7} {'PosFld':>8}"
print(hdr)
print('-' * 90)

# Reference: no SL/TP
print(f"{'No SL/TP (baseline)':<28} {'45.1%':>7} {'441':>7} {'70%':>5} {'2.96':>6} {'0.53':>7} {'47.9%':>7} {'$8624':>7} {'31/54':>8}")

for name, r, pf in results:
    eq = r.equity_curve[-1].equity_usd if r.equity_curve else 0
    ret = f"{r.total_return_pct:+.1f}%"
    wr = f"{r.win_rate:.0f}%"
    print(f"{name:<28} {ret:>7} {r.total_trades:>7} {wr:>5} {r.profit_factor:>6.2f} {r.sharpe_ratio:>7.2f} {r.max_drawdown_pct:>6.1f}% {f'${eq:.0f}':>7} {f'{pf}/{len(r.fold_returns)}':>8}")

# Best calmar (return/DD)
best_idx = max(range(len(results)), key=lambda i: results[i][1].total_return_pct / max(results[i][1].max_drawdown_pct, 1))
print(f'\nBest risk-adjusted: {results[best_idx][0]}')

# Export best
best_r = results[best_idx][1]
best_r.export_trades_csv(Path('logs/ml_scalper_backtest_1h_final_trades.csv'))
best_r.export_equity_csv(Path('logs/ml_scalper_backtest_1h_final_equity.csv'))
