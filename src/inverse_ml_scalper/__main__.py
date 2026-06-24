"""Standalone Inverse ML Scalper — runs independently from original ML Scalper."""
import asyncio
import os
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp

# Isolate data paths via env vars before importing ml_scalper modules
os.environ.setdefault("ML_SCALP_STATE_FILE", "logs/inverse_ml_state.json")
os.environ.setdefault("ML_SCALP_TRADE_LOG_FILE", "logs/inverse_ml_trades.csv")
os.environ.setdefault("ML_SCALP_PAPER_LOG_FILE", "logs/inverse_ml_paper.log")

# Module-level EMA200 deviation (updated each tick)
_ema200_pct: float = 0.0


def _ema(values, period):
    if len(values) < period:
        return sum(values) / len(values)
    k = 2 / (period + 1)
    ema = sum(values[:period]) / period
    for v in values[period:]:
        ema = v * k + ema * (1 - k)
    return ema


def _compute_ema200(candles):
    global _ema200_pct
    closes = [c.close for c in candles]
    ema200 = _ema(closes, 200)
    _ema200_pct = (closes[-1] / ema200 - 1) * 100

# Monkey-patch MLScalpPolicy.evaluate to add inverse logic WITHOUT modifying source files
from src.ml_scalper import policy as _pol

_original_evaluate = _pol.MLScalpPolicy.evaluate


def _inverse_evaluate(self, prediction, state, **kwargs):
    """Patch ABC (2026-06-16): RSI filter + take profit untuk kurangi loss.

    Patch A: BUY hanya jika RSI < 70 (jangan beli saat overbought)
    Patch B: SELL hanya jika RSI > 30 (jangan jual saat oversold)
    Patch C: Take profit saat price >= avg_cost_basis * 1.02 (+2% dari avg buy)
    """
    usdc_balance = kwargs.get("usdc_balance", 0.0)
    eth_balance = kwargs.get("eth_balance", 0.0)
    signal = prediction.signal
    price = prediction.close
    ctx = kwargs.get("market_ctx")

    # Get RSI dari market_ctx (1H timeframe)
    rsi = 50.0
    if ctx is not None:
        rsi = getattr(ctx, "rsi_1h", 50.0)

    # ==== Patch C: Take Profit ====
    # Jika punya ETH dan harga >= avg_buy * 1.02, take profit
    if eth_balance > 0.003 and state.total_cost_basis > 0:
        avg_buy_price = state.total_cost_basis / eth_balance
        if price >= avg_buy_price * 1.02:
            return _pol.MLScalpDecision(
                action=_pol.MLScalpAction.SELL,
                reason=f"TAKE-PROFIT +{(price/avg_buy_price - 1)*100:.2f}% (target +2%)",
                eth_amount=eth_balance * 0.25,
                confidence=1.0,
                prediction=prediction,
                meta={"mode": "take_profit", "patch": "ABC"},
            )

    # ==== Patch A: BUY hanya jika RSI < 70 ====
    if usdc_balance >= 30 and rsi < 70:
        confidence = 0.7 if signal == "LONG" else 0.5
        return _pol.MLScalpDecision(
            action=_pol.MLScalpAction.BUY,
            reason=f"RSI-FILTERED BUY (RSI={rsi:.1f}, signal={signal})",
            usdc_amount=usdc_balance * 0.25,
            confidence=confidence,
            prediction=prediction,
            meta={"mode": "rsi_filtered_buy", "patch": "ABC"},
        )

    # ==== Patch B: SELL hanya jika RSI > 30 ====
    if eth_balance >= 0.003 and rsi > 30:
        confidence = 0.7 if signal == "SHORT" else 0.5
        return _pol.MLScalpDecision(
            action=_pol.MLScalpAction.SELL,
            reason=f"RSI-FILTERED SELL (RSI={rsi:.1f}, signal={signal})",
            eth_amount=eth_balance * 0.25,
            confidence=confidence,
            prediction=prediction,
            meta={"mode": "rsi_filtered_sell", "patch": "ABC"},
        )

    # RSI 30-70 = netral → HOLD (no trade)
    return _pol.MLScalpDecision(
        action=_pol.MLScalpAction.HOLD,
        reason=f"RSI {rsi:.1f} in netral zone (30-70) - no trade",
        confidence=0.5,
        prediction=prediction,
        meta={"mode": "hold_rsi_neutral", "patch": "ABC"},
    )



_pol.MLScalpPolicy.evaluate = _inverse_evaluate

from src.infra.telegram import TelegramNotifier
from src.ml_scalper.config import load_ml_scalp_settings
from src.ml_scalper.runner import MLScalperRunner
from src.ml_scalper.state_store import save_state
from src.ml_scalper_cli import fetch_binance, load_candles_from_csv
from src.ml_scalper.policy import MLScalpAction, commit as _ml_commit


def main() -> int:
    settings = load_ml_scalp_settings()
    settings.trading_mode = "paper"
    settings.state_file = Path(os.environ["ML_SCALP_STATE_FILE"])
    settings.trade_log_file = Path(os.environ["ML_SCALP_TRADE_LOG_FILE"])
    settings.paper_log_file = Path(os.environ["ML_SCALP_PAPER_LOG_FILE"])

    # Initialize Telegram notifier
    try:
        from src.config import Settings as GlobalSettings
        gs = GlobalSettings()
        tg = TelegramNotifier(
            getattr(gs, "telegram_bot_token", ""),
            getattr(gs, "telegram_chat_id", ""),
        )
    except Exception:
        tg = TelegramNotifier("", "")

    runner = MLScalperRunner(settings)

    # Train model if needed (reuses original training logic)
    if not runner.model.is_trained() or runner.model.needs_retrain(
        settings.retrain_interval_hours
    ):
        print("[Inverse ML] Training model...")
        data_path = Path("data/eth_1h.csv")
        if data_path.exists():
            candles = load_candles_from_csv(data_path)
        else:
            candles = asyncio.run(fetch_binance(days=200))
        result = runner.train_model(candles)
        if result.get("error"):
            print(f"ERROR training: {result['error']}")
            return 1
        print(
            f"  Model trained: acc={result['accuracy']:.3f} f1={result['f1_macro']:.3f}"
        )
    else:
        print(
            f"[Inverse ML] Model ready (age: {(time.time()-runner.model.trained_at)/3600:.1f}h)"
        )

    # Fresh paper balances
    paper_usdc = runner._paper_usdc or settings.initial_usdc
    paper_eth = runner._paper_eth or settings.initial_eth

    # Patch 2026-06-16: kalau ETH lama tidak punya cost basis, set ke break-even
    # (ETH dianggap dibeli di harga sekarang). Tanpa ini, take-profit akan fire
    # phantom profit dari ETH "free" (cost basis = 0).
    if paper_eth > 0 and runner.state.total_cost_basis == 0:
        runner.state.total_cost_basis = paper_eth * eth_price
        print(f"[INIT] Cost basis di-set = ${runner.state.total_cost_basis:.2f} (avg @ ${eth_price:.2f})")

    tick_count = 0
    trade_count = 0
    running = True

    def _sigint(sig, frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, _sigint)

    # Single persistent event loop — avoids "event loop is closed" errors from
    # repeated asyncio.run() calls inside the while loop.
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    # Reuse one aiohttp session for all Telegram notifications inside the loop
    async def _make_session():
        return aiohttp.ClientSession()

    session = loop.run_until_complete(_make_session())

    print("\n[Inverse ML] Starting inverse paper trading loop (Ctrl+C to stop)...\n")

    while running:
        try:
            tick_count += 1
            now = datetime.now(timezone.utc)

            # Fetch recent 1h candles (10 days)
            candles = loop.run_until_complete(fetch_binance(days=10))
            _compute_ema200(candles)
            if len(candles) < 200:
                print(f"[{now:%H:%M}] WARNING: Only {len(candles)} candles, skipping")
                time.sleep(300)
                continue

            eth_price = candles[-1].close
            equity = paper_usdc + paper_eth * eth_price

            # Reset emergency on first tick
            if tick_count == 1:
                runner.state.equity_peak_usd = max(
                    runner.state.equity_peak_usd, equity
                )
                runner.state.emergency_stopped = False
                runner.state.emergency_reason = ""

            # Run tick with inverse policy already applied via monkey-patch
            decision = loop.run_until_complete(
                runner.tick(candles, paper_eth, paper_usdc, eth_price)
            )

            # Execute BUY
            if decision.action == MLScalpAction.BUY:
                usdc_spend = min(decision.usdc_amount, paper_usdc)
                if usdc_spend >= settings.min_trade_usd:
                    fee = usdc_spend * 0.001
                    eth_bought = (usdc_spend - fee) / eth_price
                    paper_usdc -= usdc_spend
                    paper_eth += eth_bought
                    runner.state.total_cost_basis += usdc_spend + fee
                    trade_count += 1
                    save_state(
                        runner.state,
                        settings.state_file,
                        paper_eth=paper_eth,
                        paper_usdc=paper_usdc,
                    )
                    _ml_commit(decision, runner.state)
                    inv_equity = paper_usdc + paper_eth * eth_price
                    msg = (
                        f"⚡ Inverse ML — BUY\n"
                        f"ETH: ${eth_price:,.2f}\n"
                        f"Size: ${usdc_spend:,.2f} -> {eth_bought:.4f} ETH\n"
                        f"Reason: {decision.reason}\n"
                        f"Equity: ${inv_equity:,.2f}"
                    )
                    try:
                        loop.run_until_complete(tg.send(session, msg))
                    except Exception as e:
                        print(f"[Telegram skip] {e}")
                    print(
                        f"  [INV BUY]  ${usdc_spend:.0f} -> {eth_bought:.4f} ETH "
                        f"@ ${eth_price:.0f} ({decision.reason})"
                    )

            # Execute SELL
            elif decision.action == MLScalpAction.SELL:
                eth_sell = min(decision.eth_amount, paper_eth)
                if eth_sell >= settings.min_trade_eth:
                    usdc_got = eth_sell * eth_price
                    fee = usdc_got * 0.001
                    paper_usdc += usdc_got - fee
                    # Kurangi cost basis proportional to ETH sold (pakai paper_eth, bukan eth_balance)
                    if paper_eth > 0:
                        cost_per_eth = runner.state.total_cost_basis / paper_eth
                        runner.state.total_cost_basis -= cost_per_eth * eth_sell
                        if runner.state.total_cost_basis < 0:
                            runner.state.total_cost_basis = 0.0
                    paper_eth -= eth_sell
                    trade_count += 1
                    save_state(
                        runner.state,
                        settings.state_file,
                        paper_eth=paper_eth,
                        paper_usdc=paper_usdc,
                    )
                    _ml_commit(decision, runner.state, eth_balance=paper_eth)
                    inv_equity = paper_usdc + paper_eth * eth_price
                    msg = (
                        f"⚡ Inverse ML — SELL\n"
                        f"ETH: ${eth_price:,.2f}\n"
                        f"Size: {eth_sell:.4f} ETH -> ${usdc_got:,.2f}\n"
                        f"Reason: {decision.reason}\n"
                        f"Equity: ${inv_equity:,.2f}"
                    )
                    try:
                        loop.run_until_complete(tg.send(session, msg))
                    except Exception as e:
                        print(f"[Telegram skip] {e}")
                    print(
                        f"  [INV SELL] {eth_sell:.4f} ETH -> ${usdc_got:.0f} "
                        f"@ ${eth_price:.0f} ({decision.reason})"
                    )

            # Status line
            new_equity = paper_usdc + paper_eth * eth_price
            # Patch 2026-06-16: gunakan daily_start_equity (real baseline) bukan settings.initial_usdc
            baseline = runner.state.daily_start_equity if runner.state.daily_start_equity > 0 else settings.initial_usdc
            pnl_pct = (
                (new_equity - baseline) / baseline * 100
            )
            print(
                f"[{now:%Y-%m-%d %H:%M}] tick #{tick_count} | "
                f"ETH=${eth_price:.0f} | {paper_eth:.4f} ETH + ${paper_usdc:.0f} USDC | "
                f"Equity=${new_equity:.0f} ({pnl_pct:+.2f}%) | "
                f"Action={decision.action.value} | Trades={trade_count}"
            )

            # Auto-retrain if needed
            if runner.model.needs_retrain(settings.retrain_interval_hours):
                train_candles = loop.run_until_complete(fetch_binance(days=200))
                runner.train_model(train_candles)

            time.sleep(300)
        except Exception as e:
            print(f"ERROR: {e}")
            time.sleep(60)

    # Clean up persistent session and event loop
    async def _close_session(s):
        await s.close()

    loop.run_until_complete(_close_session(session))
    loop.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
