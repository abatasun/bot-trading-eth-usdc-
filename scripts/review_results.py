"""Deep review analysis of ML Scalper backtest results."""
import csv
from collections import defaultdict
from datetime import datetime

# Load tuned trades
trades = []
with open('logs/ml_scalper_backtest_1h_tuned_trades.csv') as f:
    reader = csv.DictReader(f)
    for row in reader:
        trades.append(row)

# Load equity
equity = []
with open('logs/ml_scalper_backtest_1h_tuned_equity.csv') as f:
    reader = csv.DictReader(f)
    for row in reader:
        equity.append(row)

n = len(trades)

# Round-trip analysis
roundtrips = []
open_buys = []
for t in trades:
    if t['action'] == 'buy':
        open_buys.append(t)
    elif t['action'] == 'sell' and open_buys:
        b = open_buys.pop(0)
        pnl = (float(t['price']) - float(b['price'])) / float(b['price']) * 100
        hold_h = (int(t['timestamp']) - int(b['timestamp'])) / 3600
        roundtrips.append({
            'buy_price': float(b['price']),
            'sell_price': float(t['price']),
            'pnl_pct': pnl,
            'hold_hours': hold_h,
            'buy_conf': float(b['confidence']),
            'sell_conf': float(t['confidence']),
            'buy_ts': int(b['timestamp']),
            'sell_ts': int(t['timestamp']),
        })

wins = [r for r in roundtrips if r['pnl_pct'] >= 0]
losses = [r for r in roundtrips if r['pnl_pct'] < 0]

print('=' * 65)
print('  DEEP REVIEW - ML SCALPER BACKTEST (Config A: 0.60/1.2)')
print('=' * 65)

# 1. Trade quality
print()
print('1. TRADE QUALITY')
print('-' * 65)
print(f'  Total round-trips: {len(roundtrips)}')
print(f'  Wins: {len(wins)} ({len(wins)/len(roundtrips)*100:.1f}%%)')
print(f'  Losses: {len(losses)} ({len(losses)/len(roundtrips)*100:.1f}%%)')
avg_win = sum(r['pnl_pct'] for r in wins) / len(wins) if wins else 0
avg_loss = sum(r['pnl_pct'] for r in losses) / len(losses) if losses else 0
print(f'  Avg win:  +{avg_win:.2f}%%')
print(f'  Avg loss: {avg_loss:.2f}%%')
print(f'  Best trade: +{max(r["pnl_pct"] for r in roundtrips):.2f}%%')
print(f'  Worst trade: {min(r["pnl_pct"] for r in roundtrips):.2f}%%')
pnls_sorted = sorted(r['pnl_pct'] for r in roundtrips)
print(f'  Median PnL: {pnls_sorted[len(roundtrips)//2]:.2f}%%')
wl_ratio = avg_win / abs(avg_loss) if avg_loss != 0 else 999
print(f'  Win/Loss ratio: {wl_ratio:.2f}')

# 2. Holding period
print()
print('2. HOLDING PERIOD')
print('-' * 65)
hold_times = [r['hold_hours'] for r in roundtrips]
print(f'  Avg hold: {sum(hold_times)/len(hold_times):.1f} hours')
print(f'  Min hold: {min(hold_times):.1f} hours')
print(f'  Max hold: {max(hold_times):.1f} hours')
print(f'  Median: {sorted(hold_times)[len(hold_times)//2]:.1f} hours')
h_dist = defaultdict(int)
for h in hold_times:
    if h <= 2: h_dist['0-2h'] += 1
    elif h <= 6: h_dist['2-6h'] += 1
    elif h <= 24: h_dist['6-24h'] += 1
    elif h <= 72: h_dist['1-3d'] += 1
    else: h_dist['3d+'] += 1
for k in ['0-2h', '2-6h', '6-24h', '1-3d', '3d+']:
    v = h_dist.get(k, 0)
    pct = v / len(roundtrips) * 100
    print(f'    {k}: {v} trades ({pct:.0f}%%)')

# 3. Monthly performance
print()
print('3. MONTHLY PERFORMANCE')
print('-' * 65)
monthly = defaultdict(lambda: {'trades': 0, 'pnl_sum': 0.0, 'wins': 0, 'losses': 0})
for r in roundtrips:
    month = datetime.utcfromtimestamp(r['buy_ts']).strftime('%Y-%m')
    monthly[month]['trades'] += 1
    monthly[month]['pnl_sum'] += r['pnl_pct']
    if r['pnl_pct'] >= 0:
        monthly[month]['wins'] += 1
    else:
        monthly[month]['losses'] += 1

profit_months = 0
total_months = 0
for month in sorted(monthly.keys()):
    d = monthly[month]
    total_months += 1
    if d['pnl_sum'] > 0:
        profit_months += 1
    wr = d['wins'] / d['trades'] * 100 if d['trades'] > 0 else 0
    bar_len = min(30, int(abs(d['pnl_sum'])))
    bar = '+' * bar_len if d['pnl_sum'] >= 0 else '-' * bar_len
    print(f'  {month}: {d["trades"]:3d} trades, WR={wr:4.0f}%%, PnL={d["pnl_sum"]:+7.1f}%%  {bar}')

print(f'\n  Profitable months: {profit_months}/{total_months} ({profit_months/total_months*100:.0f}%%)')

# 4. Confidence analysis
print()
print('4. CONFIDENCE vs WIN RATE')
print('-' * 65)
conf_buckets = defaultdict(lambda: {'wins': 0, 'total': 0, 'pnl_sum': 0.0})
for r in roundtrips:
    conf = r['buy_conf']
    if conf < 0.60: bucket = '<0.60'
    elif conf < 0.65: bucket = '0.60-0.65'
    elif conf < 0.70: bucket = '0.65-0.70'
    elif conf < 0.80: bucket = '0.70-0.80'
    else: bucket = '0.80+'
    conf_buckets[bucket]['total'] += 1
    if r['pnl_pct'] >= 0:
        conf_buckets[bucket]['wins'] += 1
    conf_buckets[bucket]['pnl_sum'] += r['pnl_pct']

for bucket in ['<0.60', '0.60-0.65', '0.65-0.70', '0.70-0.80', '0.80+']:
    d = conf_buckets.get(bucket)
    if d and d['total'] > 0:
        wr = d['wins'] / d['total'] * 100
        avg = d['pnl_sum'] / d['total']
        print(f'  {bucket:12s}: {d["total"]:4d} trades, WR={wr:5.1f}%%, avg_pnl={avg:+.2f}%%')

# 5. Equity curve stats
print()
print('5. EQUITY CURVE STATS')
print('-' * 65)
eq_values = [float(e['equity_usd']) for e in equity if float(e['equity_usd']) > 0]
if eq_values:
    peak = eq_values[0]
    max_dd = 0
    for v in eq_values:
        if v > peak:
            peak = v
        dd = (peak - v) / peak * 100
        if dd > max_dd:
            max_dd = dd

    print(f'  Start equity: ${eq_values[0]:.0f}')
    print(f'  End equity:   ${eq_values[-1]:.0f}')
    print(f'  Peak equity:  ${max(eq_values):.0f}')
    print(f'  Min equity:   ${min(eq_values):.0f}')
    print(f'  Max DD:       {max_dd:.1f}%%')

    # Time underwater
    peak = eq_values[0]
    underwater_5 = 0
    underwater_10 = 0
    for v in eq_values:
        if v > peak:
            peak = v
        dd = (peak - v) / peak * 100
        if dd > 5: underwater_5 += 1
        if dd > 10: underwater_10 += 1
    total_bars = len(eq_values)
    print(f'  Time >5%% DD:  {underwater_5}/{total_bars} bars ({underwater_5/total_bars*100:.0f}%%)')
    print(f'  Time >10%% DD: {underwater_10}/{total_bars} bars ({underwater_10/total_bars*100:.0f}%%)')

# 6. Streak analysis
print()
print('6. STREAK ANALYSIS')
print('-' * 65)
win_streak = 0
loss_streak = 0
max_win_streak = 0
max_loss_streak = 0
for r in roundtrips:
    if r['pnl_pct'] >= 0:
        win_streak += 1
        loss_streak = 0
    else:
        loss_streak += 1
        win_streak = 0
    max_win_streak = max(max_win_streak, win_streak)
    max_loss_streak = max(max_loss_streak, loss_streak)

print(f'  Max win streak:  {max_win_streak}')
print(f'  Max loss streak: {max_loss_streak}')

# Expectancy
total_pnl = sum(r['pnl_pct'] for r in roundtrips)
expectancy = total_pnl / len(roundtrips)
print(f'  Expectancy/trade: {expectancy:+.2f}%%')
print(f'  Total PnL (sum):  {total_pnl:+.1f}%%')

# 7. Risk-adjusted metrics
print()
print('7. RISK-ADJUSTED SUMMARY')
print('-' * 65)
import math
pnl_list = [r['pnl_pct'] for r in roundtrips]
mean_pnl = sum(pnl_list) / len(pnl_list)
var_pnl = sum((p - mean_pnl)**2 for p in pnl_list) / len(pnl_list)
std_pnl = math.sqrt(var_pnl)
calmar = (eq_values[-1]/eq_values[0] - 1) * 100 / max_dd if max_dd > 0 else 0
kelly = (len(wins)/len(roundtrips)) - (len(losses)/len(roundtrips)) / wl_ratio if wl_ratio > 0 else 0
print(f'  Mean PnL/trade: {mean_pnl:+.2f}%%')
print(f'  Std PnL/trade:  {std_pnl:.2f}%%')
print(f'  Calmar ratio:   {calmar:.2f} (return/maxDD)')
print(f'  Kelly fraction:  {kelly:.1f}%%')
print(f'  VERDICT:         {"PROFITABLE" if mean_pnl > 0 and len(wins)/len(roundtrips) > 0.55 else "NEEDS WORK"}')
print()
print('=' * 65)
