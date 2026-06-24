"""CLI for ML Scalper bot (1h timeframe).

Usage:
    python -m src.ml_scalper_cli train [--days 200] [--data-file path.csv]
    python -m src.ml_scalper_cli tick [paper|live]
    python -m src.ml_scalper_cli run [paper|live]
    python -m src.ml_scalper_cli status
    python -m src.ml_scalper_cli backtest [--days 365] [--data-file path.csv]
    python -m src.ml_scalper_cli validate [--data-file path.csv]
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import logging
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

import numpy as np


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def load_candles_from_csv(path: Path) -> List:
    """Load candles from CSV file."""
    from src.models import Candle

    candles = []
    with open(path) as f:
        reader = csv.DictReader(f)
        for row in reader:
            ts_key = 'ts' if 'ts' in row else 'timestamp'
            candles.append(Candle(
                ts=int(float(row[ts_key])),
                open=float(row['open']),
                high=float(row['high']),
                low=float(row['low']),
                close=float(row['close']),
                volume=float(row.get('volume', 1000)),
            ))
    return candles


async def fetch_binance(days: int = 200, interval: str = "1h") -> List:
    """Fetch 1h candles from Binance for training/paper trading."""
    from src.models import Candle
    import aiohttp

    symbol = "ETHUSDT"
    interval = interval
    limit = 1000
    end_ts = int(time.time() * 1000)
    start_ts = end_ts - days * 24 * 3600 * 1000

    all_candles = []
    current_start = start_ts

    print(f"Fetching {days} days of {interval} ETHUSDT data from Binance...")

    async with aiohttp.ClientSession() as session:
        while current_start < end_ts:
            url = (
                f"https://api.binance.com/api/v3/klines"
                f"?symbol={symbol}&interval={interval}&limit={limit}"
                f"&startTime={current_start}&endTime={end_ts}"
            )
            async with session.get(url) as resp:
                if resp.status != 200:
                    print(f"Binance API error: {resp.status}")
                    break
                data = await resp.json()

            if not data:
                break

            for row in data:
                candles_ts = int(row[0]) // 1000
                c = Candle(
                    ts=candles_ts,
                    open=float(row[1]),
                    high=float(row[2]),
                    low=float(row[3]),
                    close=float(row[4]),
                    volume=float(row[5]),
                )
                if c.high >= c.low > 0 and c.close > 0:
                    all_candles.append(c)

            last_ts_ms = int(data[-1][0])
            current_start = last_ts_ms + 1
            await asyncio.sleep(0.2)

            if len(all_candles) % 2000 == 0 and all_candles:
                print(f"  ... {len(all_candles)} candles fetched")

    print(f"Total: {len(all_candles)} candles ({days} days)")
    return all_candles


def cmd_train(args: argparse.Namespace) -> int:
    """Train the ML model."""
    from src.ml_scalper.config import load_ml_scalp_settings
    from src.ml_scalper.runner import MLScalperRunner

    settings = load_ml_scalp_settings()

    # Fetch data
    if args.data_file:
        candles = load_candles_from_csv(Path(args.data_file))
    else:
        candles = asyncio.run(fetch_binance(days=args.days))

    # 210 days × 24h = 5040 candles minimum
    # Binance may return slightly fewer due to gaps — accept ≥ 4500
    if len(candles) < 4500:
        print(f"ERROR: Need at least 4500 candles, got {len(candles)}")
        print(f"  Try: python -m src.ml_scalper_cli train --days 210")
        return 1

    print(f"\nTraining on {len(candles)} candles...")
    print(f"  Lookahead: {settings.lookahead_bars} bars ({settings.lookahead_bars} hours)")
    print(f"  Min move: {settings.min_move_pct}%")
    print(f"  Walk-forward folds: {settings.wf_folds}")
    print()

    runner = MLScalperRunner(settings)
    result = runner.train_model(candles)

    if result.get("error"):
        print(f"ERROR: {result['error']}")
        return 1

    print("=" * 60)
    print("TRAINING RESULTS")
    print("=" * 60)
    print(f"  Accuracy:    {result['accuracy']:.3f}")
    print(f"  F1 (macro):  {result['f1_macro']:.3f}")
    print()

    if result.get("walk_forward_scores"):
        print("  Walk-Forward F1 scores:")
        for i, score in enumerate(result["walk_forward_scores"]):
            print(f"    Fold {i+1}: {score:.3f}")
        print(f"    Mean:   {np.mean(result['walk_forward_scores']):.3f}")
    print()

    if result.get("feature_importance"):
        print("  Top 10 Feature Importance:")
        sorted_fi = sorted(
            result["feature_importance"].items(), key=lambda x: x[1], reverse=True
        )
        for name, imp in sorted_fi[:10]:
            print(f"    {name:25s} {imp:.0f}")

    print()
    print(f"Model saved to: {settings.model_path}")
    return 0


def cmd_tick(args: argparse.Namespace) -> int:
    """Single evaluation cycle."""
    from src.ml_scalper.config import load_ml_scalp_settings
    from src.ml_scalper.runner import MLScalperRunner

    settings = load_ml_scalp_settings()
    if args.mode:
        settings.trading_mode = args.mode

    runner = MLScalperRunner(settings)

    if not runner.model.is_trained():
        print("ERROR: Model not trained. Run 'train' first.")
        return 1

    # Fetch recent 1h candles (10 days = 240 bars, enough for features)
    candles = asyncio.run(fetch_binance(days=10))
    if len(candles) < 200:
        print(f"ERROR: Insufficient data: {len(candles)} candles")
        return 1

    eth_balance = runner._paper_eth
    usdc_balance = runner._paper_usdc
    eth_price = candles[-1].close

    decision = asyncio.run(runner.tick(candles, eth_balance, usdc_balance, eth_price))

    print(f"Action: {decision.action.value}")
    print(f"Reason: {decision.reason}")
    if decision.action.value != "hold":
        print(f"Confidence: {decision.confidence:.3f}")
        if decision.usdc_amount > 0:
            print(f"USDC amount: ${decision.usdc_amount:.2f}")
        if decision.eth_amount > 0:
            print(f"ETH amount: {decision.eth_amount:.6f}")

        # Execute in paper mode
        runner.execute_decision(decision, eth_balance, usdc_balance, eth_price)
        print("Trade logged.")

    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """Display current bot status."""
    from src.ml_scalper.config import load_ml_scalp_settings
    from src.ml_scalper.runner import MLScalperRunner

    settings = load_ml_scalp_settings()
    runner = MLScalperRunner(settings)
    status = runner.get_status()

    print("=" * 50)
    print("ML SCALPER STATUS")
    print("=" * 50)
    print(f"  Mode:            {status['mode']}")
    print(f"  Model trained:   {'Yes' if status['model_trained'] else 'No'}")
    if status['model_age_hours'] is not None:
        print(f"  Model age:       {status['model_age_hours']:.1f} hours")
    print(f"  Needs retrain:   {'Yes' if status['needs_retrain'] else 'No'}")
    print(f"  Total buys:      {status['total_buys']}")
    print(f"  Total sells:     {status['total_sells']}")
    print(f"  Equity peak:     ${status['equity_peak']:.2f}")
    if status['emergency_stopped']:
        print(f"  ⚠️  EMERGENCY STOP: {status['emergency_reason']}")
    print("=" * 50)
    return 0


def cmd_backtest(args: argparse.Namespace) -> int:
    """Run walk-forward backtest."""
    from src.ml_scalper.backtest import BacktestConfig, run_backtest
    from src.ml_scalper.config import load_ml_scalp_settings

    settings = load_ml_scalp_settings()

    # Load data
    if args.data_file:
        candles = load_candles_from_csv(Path(args.data_file))
    else:
        candles = asyncio.run(fetch_binance(days=args.days))

    if len(candles) < 3000:
        print(f"WARNING: Only {len(candles)} candles. Recommend >= 4500 (6+ months of 1h data).")
        if len(candles) < 2000:
            print("ERROR: Need at least 2000 1h candles for meaningful backtest.")
            return 1

    config = BacktestConfig(
        lookahead_bars=settings.lookahead_bars,
        min_move_pct=settings.min_move_pct,
        confidence_threshold=settings.confidence_threshold,
        cooldown_minutes=settings.cooldown_minutes,
        max_trades_per_day=settings.max_trades_per_day,
        min_edge_vs_cost_mult=settings.min_edge_vs_cost_mult,
        buy_tranche_pct=settings.buy_tranche_pct,
        sell_tranche_pct=settings.sell_tranche_pct,
        initial_usdc=10000.0,
        train_window_bars=min(20000, len(candles) // 3),
        test_window_bars=min(4000, len(candles) // 6),
    )

    print(f"Running backtest on {len(candles)} candles...")
    print(f"  Train window: {config.train_window_bars} bars")
    print(f"  Test window:  {config.test_window_bars} bars")
    print()

    result = run_backtest(candles, config)
    print(result.summary())

    # Save trades to CSV
    if result.trades:
        out_path = Path("logs/ml_scalper_backtest_trades.csv")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["timestamp", "action", "price", "usdc", "eth", "fee", "confidence"])
            for t in result.trades:
                writer.writerow([
                    t.timestamp, t.action, f"{t.price:.2f}",
                    f"{t.usdc_amount:.2f}", f"{t.eth_amount:.6f}",
                    f"{t.fee_usd:.4f}", f"{t.confidence:.4f}",
                ])
        print(f"\nTrades saved to: {out_path}")

    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Continuous paper trading loop — evaluates every hour."""
    from src.ml_scalper.config import load_ml_scalp_settings
    from src.ml_scalper.runner import MLScalperRunner
    from src.ml_scalper.state_store import save_state

    settings = load_ml_scalp_settings()
    settings.trading_mode = args.mode if hasattr(args, 'mode') and args.mode else 'paper'

    print("=" * 60)
    print(f"  ML SCALPER — {settings.trading_mode.upper()} MODE")
    print(f"  Timeframe: 1H | Confidence: {settings.confidence_threshold}")
    print(f"  Cooldown: {settings.cooldown_minutes}min | Max trades/day: {settings.max_trades_per_day}")
    print("=" * 60)

    # Step 1: Train model if needed
    runner = MLScalperRunner(settings)

    if not runner.model.is_trained() or runner.model.needs_retrain(settings.retrain_interval_hours):
        print("\n[1/2] Training model...")
        # Try local CSV first, then Binance
        data_path = Path('data/eth_1h.csv')
        if data_path.exists():
            print(f"  Using local data: {data_path}")
            candles = load_candles_from_csv(data_path)
        else:
            print("  Fetching from Binance (200 days)...")
            candles = asyncio.run(fetch_binance(days=200))

        result = runner.train_model(candles)
        if result.get('error'):
            print(f"ERROR training: {result['error']}")
            return 1
        print(f"  Model trained: acc={result['accuracy']:.3f} f1={result['f1_macro']:.3f}")
    else:
        print(f"\n[1/2] Model already trained (age: {(time.time()-runner.model.trained_at)/3600:.1f}h)")

    # Step 2: Paper trading loop
    print("\n[2/2] Starting paper trading loop (Ctrl+C to stop)...")
    print()

    # Paper balance — load dari state jika ada, else mulai fresh
    paper_usdc = runner._paper_usdc
    paper_eth = runner._paper_eth

    # Kalau ini sesi baru (state kosong), pakai initial dari config
    if runner.state.total_buys == 0 and runner.state.total_sells == 0:
        paper_usdc = settings.initial_usdc
        paper_eth = settings.initial_eth
        print(f"  Fresh start: ${paper_usdc:.2f} USDC, {paper_eth:.4f} ETH")
    elif paper_usdc == 0.0 and paper_eth == 0.0:
        # State ada tapi balance belum tersimpan (state file lama sebelum fix)
        # Reset ke initial dan clear emergency stop agar tidak terkunci
        paper_usdc = settings.initial_usdc
        paper_eth = settings.initial_eth
        runner.state.emergency_stopped = False
        runner.state.emergency_reason = ""
        runner.state.equity_peak_usd = paper_usdc  # set peak ke starting equity
        runner.state.daily_start_equity = paper_usdc
        print(f"  Balance not in state (old format) — reset to initial: "
              f"${paper_usdc:.2f} USDC, {paper_eth:.4f} ETH")
    else:
        # Resume normal dari state tersimpan
        # Pastikan equity_peak tidak lebih besar dari actual equity saat ini
        # (mencegah false emergency stop)
        eth_price_est = settings.initial_usdc  # placeholder, akan diupdate di tick pertama
        runner.state.emergency_stopped = False  # clear sementara, akan dievaluasi ulang di tick
        runner.state.emergency_reason = ""
        print(f"  Resumed: ${paper_usdc:.2f} USDC, {paper_eth:.4f} ETH "
              f"(buys={runner.state.total_buys}, sells={runner.state.total_sells})")
    tick_count = 0
    trade_count = 0

    # Graceful shutdown
    running = True
    def handle_sigint(sig, frame):
        nonlocal running
        print("\n\nShutting down gracefully...")
        running = False
    signal.signal(signal.SIGINT, handle_sigint)

    while running:
        try:
            tick_count += 1
            now = datetime.now(timezone.utc)

            # Fetch recent 1h candles (10 days)
            candles = asyncio.run(fetch_binance(days=10))
            if len(candles) < 200:
                print(f"[{now:%H:%M}] WARNING: Only {len(candles)} candles, skipping")
                time.sleep(300)
                continue

            eth_price = candles[-1].close
            equity = paper_usdc + paper_eth * eth_price

            # Tick pertama: sesuaikan equity_peak agar tidak false emergency stop
            if tick_count == 1:
                actual_equity = paper_usdc + paper_eth * eth_price
                if runner.state.equity_peak_usd > actual_equity * 1.5 or runner.state.equity_peak_usd == 0:
                    runner.state.equity_peak_usd = actual_equity
                    runner.state.emergency_stopped = False
                    runner.state.emergency_reason = ""

            # Run tick
            decision = asyncio.run(runner.tick(candles, paper_eth, paper_usdc, eth_price))

            # Execute paper trade
            from src.ml_scalper.policy import MLScalpAction, commit

            if decision.action == MLScalpAction.BUY:
                usdc_spend = min(decision.usdc_amount, paper_usdc)
                if usdc_spend >= settings.min_trade_usd:
                    fee = usdc_spend * 0.001  # 0.1%
                    eth_bought = (usdc_spend - fee) / eth_price
                    paper_usdc -= usdc_spend
                    paper_eth += eth_bought
                    trade_count += 1
                    commit(decision, runner.state)
                    save_state(runner.state, settings.state_file,
                               paper_eth=paper_eth, paper_usdc=paper_usdc)
                    runner._log_trade(decision, paper_eth, paper_usdc, equity)
                    print(f"  [BUY]  ${usdc_spend:.0f} -> {eth_bought:.4f} ETH @ ${eth_price:.0f} (conf={decision.confidence:.2f})")

            elif decision.action == MLScalpAction.SELL:
                eth_sell = min(decision.eth_amount, paper_eth)
                if eth_sell >= settings.min_trade_eth:
                    usdc_got = eth_sell * eth_price
                    fee = usdc_got * 0.001
                    paper_usdc += usdc_got - fee
                    paper_eth -= eth_sell
                    trade_count += 1
                    commit(decision, runner.state)
                    save_state(runner.state, settings.state_file,
                               paper_eth=paper_eth, paper_usdc=paper_usdc)
                    runner._log_trade(decision, paper_eth, paper_usdc, equity)
                    print(f"  [SELL] {eth_sell:.4f} ETH -> ${usdc_got:.0f} @ ${eth_price:.0f} (conf={decision.confidence:.2f})")

            # Status line
            new_equity = paper_usdc + paper_eth * eth_price
            pnl_pct = (new_equity - settings.initial_usdc) / settings.initial_usdc * 100
            print(
                f"[{now:%Y-%m-%d %H:%M}] tick #{tick_count} | "
                f"ETH=${eth_price:.0f} | {paper_eth:.4f} ETH + ${paper_usdc:.0f} USDC | "
                f"Equity=${new_equity:.0f} ({pnl_pct:+.2f}%) | "
                f"Action={decision.action.value} | Trades={trade_count}"
            )

            # Auto-retrain if needed
            if runner.model.needs_retrain(settings.retrain_interval_hours):
                print("\n  Auto-retraining model...")
                data_path = Path('data/eth_1h.csv')
                train_candles = load_candles_from_csv(data_path) if data_path.exists() else candles
                runner.train_model(train_candles)
                print("  Retrain complete.\n")

            # Wait until next hour
            # Calculate seconds until next hour mark + 5 min buffer
            now_ts = time.time()
            next_hour = ((int(now_ts) // 3600) + 1) * 3600 + 300  # next hour + 5min
            wait_secs = max(60, next_hour - now_ts)
            print(f"  Next tick in {wait_secs/60:.0f} minutes...")
            
            # Sleep in chunks for responsive Ctrl+C
            sleep_end = time.time() + wait_secs
            while running and time.time() < sleep_end:
                time.sleep(min(10, sleep_end - time.time()))

        except KeyboardInterrupt:
            break
        except Exception as e:
            print(f"\n  ERROR: {e}")
            logging.exception("Tick error")
            time.sleep(60)  # wait 1 min on error

    # Final summary
    print("\n" + "=" * 60)
    print("  PAPER TRADING SESSION SUMMARY")
    print("=" * 60)
    final_equity = paper_usdc + paper_eth * eth_price if 'eth_price' in dir() else 0
    print(f"  Ticks: {tick_count}")
    print(f"  Trades: {trade_count}")
    print(f"  Final: {paper_eth:.4f} ETH + ${paper_usdc:.0f} USDC")
    print(f"  Equity: ${final_equity:.0f}")
    print("=" * 60)
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    """Jalankan backtest dan validasi hasilnya untuk live mode.

    Menampilkan laporan PASS/FAIL untuk setiap kriteria:
    - % fold positif >= 70%
    - Total return > 0%
    - Max drawdown <= 30%
    - Minimum 20 trades
    - Sharpe ratio >= 0.3
    """
    from src.ml_scalper.backtest import BacktestConfig, run_backtest
    from src.ml_scalper.config import load_ml_scalp_settings
    from src.ml_scalper.validation_gate import ValidationCriteria, check_live_ready

    print("=" * 64)
    print("  ML SCALPER — LIVE MODE VALIDATION")
    print("=" * 64)
    print()

    settings = load_ml_scalp_settings()

    # Fetch data
    print(f"Fetching {args.days} hari data 1h dari Binance...")
    if args.data_file:
        candles = load_candles_from_csv(Path(args.data_file))
    else:
        candles = asyncio.run(fetch_binance(days=args.days))

    if len(candles) < 3000:
        print(f"ERROR: Data tidak cukup ({len(candles)} candles, perlu >= 3000)")
        return 1

    print(f"Data: {len(candles)} candles ({args.days} hari)")
    print()

    # Jalankan backtest
    config = BacktestConfig(
        lookahead_bars=settings.lookahead_bars,
        min_move_pct=settings.min_move_pct,
        confidence_threshold=settings.confidence_threshold,
        cooldown_minutes=settings.cooldown_minutes,
        max_trades_per_day=settings.max_trades_per_day,
        min_edge_vs_cost_mult=settings.min_edge_vs_cost_mult,
        buy_tranche_pct=settings.buy_tranche_pct,
        sell_tranche_pct=settings.sell_tranche_pct,
        initial_usdc=10000.0,
        train_window_bars=min(20000, len(candles) // 3),
        test_window_bars=min(4000, len(candles) // 6),
    )

    print("Menjalankan walk-forward backtest...")
    result = run_backtest(candles, config)

    if result.error:
        print(f"ERROR backtest: {result.error}")
        return 1

    # Ringkasan backtest
    print(result.summary())
    print()

    # Validasi
    criteria = ValidationCriteria(
        min_positive_folds_pct=getattr(args, "min_positive_folds", 0.70),
        max_drawdown_pct=getattr(args, "max_drawdown", 30.0),
        min_sharpe_ratio=getattr(args, "min_sharpe", 0.3),
        min_total_trades=getattr(args, "min_trades", 20),
    )
    report = check_live_ready(result, criteria=criteria)
    report.print_report()

    if report.passed:
        print("\n✅ Hasil validasi disimpan ke data/ml_scalper_validation.json")
        print("   ML Scalper sekarang diizinkan untuk live mode.")
        return 0
    else:
        print("\n❌ Validasi gagal. Perbaiki strategi sebelum live mode.")
        return 1



def main() -> int:
    parser = argparse.ArgumentParser(
        description="ML Scalper Bot — LightGBM-based scalping strategy"
    )
    parser.add_argument(
        "--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"]
    )

    subparsers = parser.add_subparsers(dest="command")

    # train
    p_train = subparsers.add_parser("train", help="Train the ML model")
    p_train.add_argument("--days", type=int, default=200, help="Days of 1h data to fetch")
    p_train.add_argument("--data-file", type=str, help="CSV file with candle data")

    # paper/live tick
    p_tick = subparsers.add_parser("tick", help="Single evaluation cycle")
    p_tick.add_argument("mode", nargs="?", default="paper", choices=["paper", "live"])

    # paper/live run
    p_run = subparsers.add_parser("run", help="Continuous trading loop")
    p_run.add_argument("mode", nargs="?", default="paper", choices=["paper", "live"])
    p_run.add_argument("--yes", action="store_true", help="Skip live mode confirmation")

    # status
    subparsers.add_parser("status", help="Show bot status")

    # backtest
    p_bt = subparsers.add_parser("backtest", help="Walk-forward backtest")
    p_bt.add_argument("--days", type=int, default=365, help="Days of 1h data")
    p_bt.add_argument("--data-file", type=str, help="CSV file with candle data")

    # validate — jalankan backtest + validation gate untuk live mode
    p_val = subparsers.add_parser(
        "validate",
        help="Validasi walk-forward untuk live mode (WAJIB sebelum live)",
    )
    p_val.add_argument("--days", type=int, default=365, help="Days of 1h data untuk backtest")
    p_val.add_argument("--data-file", type=str, help="CSV file dengan candle data")
    p_val.add_argument("--min-positive-folds", type=float, default=0.70,
                       help="Minimum fraksi fold positif (default: 0.70)")
    p_val.add_argument("--max-drawdown", type=float, default=30.0,
                       help="Maximum drawdown yang diizinkan (default: 30.0 persen)")
    p_val.add_argument("--min-sharpe", type=float, default=0.3,
                       help="Minimum Sharpe ratio (default: 0.3)")
    p_val.add_argument("--min-trades", type=int, default=20,
                       help="Minimum total trades (default: 20)")

    args = parser.parse_args()
    setup_logging(args.log_level)

    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "train":
        return cmd_train(args)
    elif args.command == "tick":
        return cmd_tick(args)
    elif args.command == "run":
        return cmd_run(args)
    elif args.command == "status":
        return cmd_status(args)
    elif args.command == "backtest":
        return cmd_backtest(args)
    elif args.command == "validate":
        return cmd_validate(args)
    else:
        parser.print_help()
        return 0


if __name__ == "__main__":
    sys.exit(main())
