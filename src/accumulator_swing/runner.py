"""Live + paper runner untuk swing-accumulator.

Runner adalah loop async:

1. Ambil candle 1H + 4H terbaru.
2. Panggil ``policy.evaluate`` dengan state persistent.
3. Eksekusi BUY/SELL tergantung mode:
   - ``paper`` : update ``SwingPaperPortfolio`` di-state, log ke CSV.
   - ``live``  : kirim swap via ``UniswapV3Executor`` dengan slippage
                 protection dan retry.
4. Persist state setelah commit (atomic write).
5. Log ke CSV journal yang kompatibel dengan ``infra/csv_logger.py``.

State file & log path bisa di-override via ``RunnerOptions``.

Live mode safety
----------------
- Memerlukan ``PRIVATE_KEY`` di .env.
- Cek chain id Base (8453) sebelum loop dimulai.
- Setiap eksekusi pre-check saldo on-chain (ETH gas + token in).
- Slippage hard-cap dari ``Settings.slippage_bps`` di executor.
- Saat error, tidak commit state — supaya retry bisa dilakukan tick
  berikutnya tanpa skip cooldown.
"""

from __future__ import annotations

import asyncio
import csv
import logging
import signal
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import aiohttp
from filelock import FileLock

from src.accumulator_swing.policy import (
    SwingAction,
    SwingDecision,
    SwingPolicyConfig,
    SwingPolicyState,
    commit,
    evaluate,
)
from src.accumulator_swing.state_store import (
    StoredSwingState,
    SwingPaperPortfolio,
    load_state,
    save_state,
)
from src.backtest.costs import CostModel
from src.config import Settings, TradingMode
from src.data.ohlcv import OHLCVClient, fetch_binance_btc
from src.data.onchain_context import OnchainAggregator, OnchainContext
from src.bottom_detector.bridge import compute_bottom_score, compute_bottom_score_with_funding
from src.data.liquidation_detector import LiquidationContext, detect_liquidation_cascade
from src.data.macro_signals import MacroContext, MacroSignals
from src.data.orderbook_imbalance import OrderbookContext, OrderbookImbalanceDetector
from src.data.regime_detector import MarketRegime, REGIME_PARAMS, detect_regime
from src.execution.web3_client import Web3Stack
from src.infra.telegram import TelegramNotifier

logger = logging.getLogger("swing.runner")


@dataclass
class SwingRunnerOptions:
    state_path: Path
    log_path: Path
    poll_seconds: float
    candle_limit: int
    mode: str  # "paper" | "live"
    start_eth: float = 0.0
    start_usdc: float = 0.0


def _pre_trade_risk_check(
    *,
    state,
    snap,
    is_buy: bool,
    usd_to_spend: float,
    eth_to_sell: float,
    price: float,
    log_path,
    settings,
) -> tuple:
    """Returns (ok, reason). ok=False means skip the trade.

    Checks run for BOTH BUY and SELL:
      1. Daily loss limit (state.policy_state.daily_pnl_usdc <= -settings.swing_max_daily_loss_usd)
      2. Trade frequency (count BUY/SELL rows in log_path from last 7 days; block if > 30)
      3. Gas reserve (snap.eth_balance >= settings.min_eth_for_gas)

    BUY-only: USDC allocation floor (post-trade USDC >= swing_min_usdc_reserve_pct * start_usdc)
    SELL-only: ETH reserve floor (post-trade ETH >= settings.min_eth_reserve)
    """
    import csv as _csv
    from datetime import datetime as _dt, timezone as _tz, timedelta as _td

    # 1. Daily loss
    pnl = getattr(state.policy_state, "daily_pnl_usdc", 0.0)
    if pnl <= -settings.swing_max_daily_loss_usd:
        return False, "daily loss limit breached"

    # 2. Trade frequency
    try:
        cutoff = _dt.now(_tz.utc) - _td(days=7)
        count = 0
        if log_path and Path(log_path).exists():
            with open(log_path, "r", newline="") as f:
                reader = _csv.DictReader(f)
                for row in reader:
                    try:
                        ts_str = row.get("ts_utc", "")
                        ts = _dt.fromisoformat(ts_str)
                        if ts.tzinfo is None:
                            ts = ts.replace(tzinfo=_tz.utc)
                        if ts < cutoff:
                            continue
                        action = row.get("action", "").upper()
                        if action in ("BUY", "SELL"):
                            count += 1
                    except (ValueError, KeyError):
                        continue
        if count > 30:
            return False, "trade frequency too high"
    except Exception:
        pass  # never let log parsing crash the trade

    # 3. Gas reserve
    if snap.eth_balance < settings.min_eth_for_gas:
        return False, "gas reserve too low"

    # 4. BUY-only: USDC allocation floor
    if is_buy:
        post_usdc = snap.usdc_balance - usd_to_spend
        floor = settings.swing_min_usdc_reserve_pct * getattr(state, "start_usdc", 0.0)
        if post_usdc < floor:
            return False, "USDC reserve floor breached"

    # 5. SELL-only: ETH reserve floor
    else:
        post_eth = snap.eth_balance - eth_to_sell
        min_eth_reserve = getattr(settings, "min_eth_reserve", 0.01)
        if post_eth < min_eth_reserve:
            return False, "ETH reserve floor breached"

    return True, ""


def _log_action(
    log_path: Path,
    *,
    ts_utc: str,
    mode: str,
    action: str,
    reason: str,
    price: float,
    eth_delta: float,
    usdc_delta: float,
    fee_usd: float,
    eth_balance: float,
    usdc_balance: float,
    equity_usd: float,
    tx_hash: str = "",
) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = log_path.with_suffix(log_path.suffix + ".lock")
    with FileLock(str(lock_path)):
        new_file = not log_path.exists()
        with log_path.open("a", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            if new_file:
                w.writerow([
                    "ts_utc", "mode", "action", "reason", "price",
                    "eth_delta", "usdc_delta", "fee_usd",
                    "eth_balance", "usdc_balance", "equity_usd", "tx_hash",
                ])
            w.writerow([
                ts_utc, mode, action, reason, f"{price:.4f}",
                f"{eth_delta:+.8f}", f"{usdc_delta:+.4f}", f"{fee_usd:.4f}",
                f"{eth_balance:.8f}", f"{usdc_balance:.4f}", f"{equity_usd:.4f}",
                tx_hash,
            ])


async def _exec_paper(
    decision: SwingDecision,
    portfolio: SwingPaperPortfolio,
    price: float,
    costs: CostModel,
    log_path: Path,
    tg: Optional[TelegramNotifier] = None,
    session: Optional[aiohttp.ClientSession] = None,
) -> bool:
    """Eksekusi decision di paper portfolio. Return True jika berhasil."""
    ts_utc = datetime.fromtimestamp(decision.meta.get("ts", 0), tz=timezone.utc).isoformat(
        timespec="seconds"
    ) if decision.meta.get("ts") else datetime.now(timezone.utc).isoformat(timespec="seconds")

    if decision.action == SwingAction.SELL:
        eth_to_sell = decision.eth_amount
        if eth_to_sell <= 0 or portfolio.eth < eth_to_sell:
            logger.warning("Skip SELL: ETH paper tidak cukup (%.6f < %.6f).",
                           portfolio.eth, eth_to_sell)
            return False
        proceeds = costs.sell_usdc_out(eth_to_sell, price)
        gas = costs.gas_usd_per_swap
        if proceeds <= gas:
            logger.warning("Skip SELL: proceeds %.2f <= gas %.2f.", proceeds, gas)
            return False
        fee_usd = max(0.0, eth_to_sell * price - proceeds) + gas
        portfolio.eth -= eth_to_sell
        portfolio.usdc += proceeds - gas
        logger.info(
            "[PAPER] SELL %.6f ETH @ $%.2f | proceeds $%.2f | fee $%.2f | balance %.6f ETH + $%.2f",
            eth_to_sell, price, proceeds, fee_usd, portfolio.eth, portfolio.usdc,
        )
        _log_action(
            log_path,
            ts_utc=ts_utc, mode="paper", action="SELL", reason=decision.reason,
            price=price, eth_delta=-eth_to_sell, usdc_delta=proceeds - gas,
            fee_usd=fee_usd, eth_balance=portfolio.eth,
            usdc_balance=portfolio.usdc,
            equity_usd=portfolio.equity_usd(price),
        )
        if tg and session:
            await tg.sell(
                session,
                f"[PAPER] {eth_to_sell:.4f} ETH @ ${price:.2f}\n"
                f"+${proceeds-gas:.2f} USDC | balance {portfolio.eth:.4f} ETH + ${portfolio.usdc:.2f}\n"
                f"reason: {decision.reason[:120]}"
            )
        return True

    if decision.action == SwingAction.BUY:
        usd_to_spend = decision.usdc_amount
        gas = costs.gas_usd_per_swap
        if usd_to_spend <= 0 or portfolio.usdc < usd_to_spend + gas:
            logger.warning("Skip BUY: USDC paper tidak cukup (%.2f < %.2f).",
                           portfolio.usdc, usd_to_spend + gas)
            return False
        eth_out = costs.buy_eth_out(usd_to_spend, price)
        if eth_out <= 0:
            return False
        fee_usd = max(0.0, usd_to_spend - eth_out * price) + gas
        portfolio.usdc -= (usd_to_spend + gas)
        portfolio.eth += eth_out
        logger.info(
            "[PAPER] BUY $%.2f -> %.6f ETH @ $%.2f | fee $%.2f | balance %.6f ETH + $%.2f",
            usd_to_spend, eth_out, price, fee_usd, portfolio.eth, portfolio.usdc,
        )
        _log_action(
            log_path,
            ts_utc=ts_utc, mode="paper", action="BUY", reason=decision.reason,
            price=price, eth_delta=eth_out, usdc_delta=-usd_to_spend,
            fee_usd=fee_usd, eth_balance=portfolio.eth,
            usdc_balance=portfolio.usdc,
            equity_usd=portfolio.equity_usd(price),
        )
        if tg and session:
            await tg.buy(
                session,
                f"[PAPER] ${usd_to_spend:.2f} -> {eth_out:.4f} ETH @ ${price:.2f}\n"
                f"balance {portfolio.eth:.4f} ETH + ${portfolio.usdc:.2f}\n"
                f"reason: {decision.reason[:120]}"
            )
        return True

    return False


async def _exec_live(
    decision: SwingDecision,
    web3_stack: Web3Stack,
    settings: Settings,
    price: float,
    log_path: Path,
    state: Optional["StoredSwingState"] = None,
    tg: Optional[TelegramNotifier] = None,
    session: Optional[aiohttp.ClientSession] = None,
) -> bool:
    """Eksekusi decision via on-chain swap. Return True jika tx confirmed."""
    from src.execution.uniswap_v3 import UniswapV3Executor

    if not web3_stack.account:
        logger.error("LIVE mode butuh PRIVATE_KEY")
        return False

    executor = UniswapV3Executor(web3_stack.w3, settings, web3_stack.account)
    snap = await web3_stack.snapshot(price)
    ts_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")

    if decision.action == SwingAction.SELL:
        eth_to_sell = decision.eth_amount
        if eth_to_sell <= 0:
            return False
        if snap.eth_balance < eth_to_sell * 1.001:  # buffer 0.1% untuk gas
            logger.warning("Skip LIVE SELL: ETH on-chain %.6f < requested %.6f",
                           snap.eth_balance, eth_to_sell)
            return False
        if state is not None:
            risk_ok, risk_reason = _pre_trade_risk_check(
                state=state, snap=snap, is_buy=False,
                usd_to_spend=0.0, eth_to_sell=eth_to_sell,
                price=price, log_path=log_path, settings=settings,
            )
            if not risk_ok:
                logger.warning("Skip LIVE SELL: risk check failed: %s", risk_reason)
                if tg and session:
                    await tg.warn(session, f"SELL blocked by risk check: {risk_reason}")
                return False
        try:
            tx_hash = await executor.swap_eth_to_usdc(eth_to_sell, price)
        except Exception as e:
            logger.exception("LIVE SELL failed: %s", e)
            if tg and session:
                await tg.error(session, f"LIVE SELL failed: {e}")
            return False
        # Refresh saldo setelah swap
        new_snap = await web3_stack.snapshot(price)
        eth_delta = new_snap.eth_balance - snap.eth_balance
        usdc_delta = new_snap.usdc_balance - snap.usdc_balance
        if state is not None:
            # AUDIT-FIX: update realized daily PnL
            _today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            if state.policy_state.last_pnl_reset_date != _today_utc:
                state.policy_state.daily_pnl_usdc = 0.0
                state.policy_state.last_pnl_reset_date = _today_utc
            state.policy_state.daily_pnl_usdc += usdc_delta + eth_delta * price
        logger.info(
            "[LIVE] SELL %.6f ETH @ $%.2f | tx=%s | eth_delta=%+.6f usdc_delta=%+.2f",
            eth_to_sell, price, tx_hash, eth_delta, usdc_delta,
        )
        _log_action(
            log_path,
            ts_utc=ts_utc, mode="live", action="SELL", reason=decision.reason,
            price=price, eth_delta=eth_delta, usdc_delta=usdc_delta,
            fee_usd=max(0.0, eth_to_sell * price - usdc_delta),
            eth_balance=new_snap.eth_balance,
            usdc_balance=new_snap.usdc_balance,
            equity_usd=new_snap.equity_usd,
            tx_hash=tx_hash,
        )
        if tg and session:
            await tg.sell(
                session,
                f"[LIVE] {eth_to_sell:.4f} ETH @ ${price:.2f}\n"
                f"USDC delta: ${usdc_delta:+.2f}\n"
                f"balance: {new_snap.eth_balance:.4f} ETH + ${new_snap.usdc_balance:.2f}\n"
                f"tx: {tx_hash[:14]}...\n"
                f"reason: {decision.reason[:100]}"
            )
        return True

    if decision.action == SwingAction.BUY:
        usd_to_spend = decision.usdc_amount
        if usd_to_spend <= 0:
            return False
        if snap.usdc_balance < usd_to_spend * 1.005:
            logger.warning("Skip LIVE BUY: USDC on-chain $%.2f < requested $%.2f",
                           snap.usdc_balance, usd_to_spend)
            return False
        if state is not None:
            risk_ok, risk_reason = _pre_trade_risk_check(
                state=state, snap=snap, is_buy=True,
                usd_to_spend=usd_to_spend, eth_to_sell=0.0,
                price=price, log_path=log_path, settings=settings,
            )
            if not risk_ok:
                logger.warning("Skip LIVE BUY: risk check failed: %s", risk_reason)
                if tg and session:
                    await tg.warn(session, f"BUY blocked by risk check: {risk_reason}")
                return False
        try:
            tx_hash = await executor.swap_usdc_to_eth(usd_to_spend, price)
        except Exception as e:
            logger.exception("LIVE BUY failed: %s", e)
            if tg and session:
                await tg.error(session, f"LIVE BUY failed: {e}")
            return False
        new_snap = await web3_stack.snapshot(price)
        eth_delta = new_snap.eth_balance - snap.eth_balance
        usdc_delta = new_snap.usdc_balance - snap.usdc_balance
        if state is not None:
            # AUDIT-FIX: update realized daily PnL
            _today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            if state.policy_state.last_pnl_reset_date != _today_utc:
                state.policy_state.daily_pnl_usdc = 0.0
                state.policy_state.last_pnl_reset_date = _today_utc
            state.policy_state.daily_pnl_usdc += usdc_delta + eth_delta * price
        logger.info(
            "[LIVE] BUY $%.2f @ $%.2f | tx=%s | eth_delta=%+.6f usdc_delta=%+.2f",
            usd_to_spend, price, tx_hash, eth_delta, usdc_delta,
        )
        _log_action(
            log_path,
            ts_utc=ts_utc, mode="live", action="BUY", reason=decision.reason,
            price=price, eth_delta=eth_delta, usdc_delta=usdc_delta,
            fee_usd=max(0.0, usd_to_spend - eth_delta * price),
            eth_balance=new_snap.eth_balance,
            usdc_balance=new_snap.usdc_balance,
            equity_usd=new_snap.equity_usd,
            tx_hash=tx_hash,
        )
        if tg and session:
            await tg.buy(
                session,
                f"[LIVE] ${usd_to_spend:.2f} -> {eth_delta:+.4f} ETH @ ${price:.2f}\n"
                f"balance: {new_snap.eth_balance:.4f} ETH + ${new_snap.usdc_balance:.2f}\n"
                f"tx: {tx_hash[:14]}...\n"
                f"reason: {decision.reason[:100]}"
            )
        return True

    return False


async def _tick(
    session: aiohttp.ClientSession,
    settings: Settings,
    cfg: SwingPolicyConfig,
    state: StoredSwingState,
    costs: CostModel,
    opts: SwingRunnerOptions,
    web3_stack: Optional[Web3Stack] = None,
    tg: Optional[TelegramNotifier] = None,
    onchain_agg: Optional[OnchainAggregator] = None,
) -> None:
    client = OHLCVClient(
        session,
        settings.pool_address,
        settings.ohlcv_provider,
        settings.dexscreener_pair_url,
    )
    candles_1h = await client.get("1h", limit=opts.candle_limit)
    candles_4h = await client.get("4h", limit=max(220, opts.candle_limit // 4))
    if not candles_1h or not candles_4h:
        logger.warning("Tidak dapat candle 1H/4H.")
        return

    # Optional: fetch BTC untuk cross-pair signals (kalau policy butuh).
    btc_candles_1h = None
    if cfg.btc_block_sell_overbought:
        try:
            btc_tf = cfg.btc_timeframe if cfg.btc_timeframe in ("1h", "4h") else "1h"
            # BTC limit: 250 cukup untuk RSI14 + buffer di either timeframe
            btc_candles_1h = await fetch_binance_btc(session, btc_tf, limit=250)
            if not btc_candles_1h:
                logger.warning("BTC fetch returned empty; cross-pair filter skipped this tick.")
        except Exception as e:
            logger.warning("BTC fetch failed (%s); cross-pair filter skipped this tick.", e)
            btc_candles_1h = None

    price = float(candles_1h[-1].close)

    # Init / refresh portfolio
    if opts.mode == "paper":
        if state.paper_portfolio is None:
            state.paper_portfolio = SwingPaperPortfolio(
                eth=opts.start_eth,
                usdc=opts.start_usdc,
                start_eth=opts.start_eth,
                start_usdc=opts.start_usdc,
            )
            logger.info("Init paper portfolio: %.6f ETH + $%.0f USDC",
                        opts.start_eth, opts.start_usdc)
        eth = state.paper_portfolio.eth
        usdc = state.paper_portfolio.usdc
        equity = state.paper_portfolio.equity_usd(price)
    else:
        # Live: ambil dari on-chain
        if web3_stack is None:
            raise RuntimeError("web3_stack required for live mode")
        snap = await web3_stack.snapshot(price)
        eth, usdc, equity = snap.eth_balance, snap.usdc_balance, snap.equity_usd

    # ── Fetch on-chain context (whale, price, liquidity) ──────────────
    onchain_ctx: Optional[OnchainContext] = None
    if onchain_agg is not None:
        try:
            onchain_ctx = await onchain_agg.fetch(reference_price=price)
            # Whale alert: notify via Telegram if significant whale activity
            if (
                onchain_ctx and onchain_ctx.whale.fetch_ok
                and tg and tg._enabled
                and abs(onchain_ctx.whale.whale_sentiment) >= 0.4
            ):
                direction = "BULLISH 🐋📈" if onchain_ctx.whale.whale_sentiment > 0 else "BEARISH 🐋📉"
                await tg.info(
                    session,
                    f"Whale Alert {direction}\n"
                    f"Sentiment: {onchain_ctx.whale.whale_sentiment:+.2f}\n"
                    f"Transfers: {onchain_ctx.whale.whale_transfers_count}\n"
                    f"Volume: ${onchain_ctx.whale.total_whale_volume_usd:,.0f}\n"
                    f"WETH flow: {onchain_ctx.whale.weth_net_flow_to_pool:+.4f}\n"
                    f"USDC flow: ${onchain_ctx.whale.usdc_net_flow_to_pool:+,.0f}",
                )
        except Exception as e:
            logger.warning("On-chain context fetch failed (non-fatal): %s", e)
            onchain_ctx = None

    # ── Compute bottom detector score ─────────────────────────────────
    bottom_score: Optional[float] = None
    try:
        bottom_score = await compute_bottom_score_with_funding(candles_4h)
        if bottom_score and bottom_score > 0.2:
            logger.info("Bottom score: %.3f (with funding rate)", bottom_score)
    except Exception as e:
        logger.debug("Bottom score computation failed (non-fatal): %s", e)

    # ── Regime detection & adaptive parameters ────────────────────────
    regime = detect_regime(candles_4h)
    if regime and regime.value != getattr(state, "_last_regime", None):
        logger.info("Regime changed: %s → %s", getattr(state, "_last_regime", "?"), regime.value)
        state._last_regime = regime.value  # type: ignore[attr-defined]
        if tg and tg._enabled:
            await tg.info(
                session,
                f"📊 Regime: {regime.value.upper()}\n"
                f"Parameters auto-adjusted.",
            )

    # Apply regime-adaptive parameters (override cfg for this tick)
    effective_cfg = cfg
    if regime and regime in REGIME_PARAMS:
        from dataclasses import replace as _replace
        regime_overrides = REGIME_PARAMS[regime]
        effective_cfg = _replace(cfg, **regime_overrides)

    # ── Liquidation cascade detection ─────────────────────────────────
    liq_cascade = LiquidationContext()
    try:
        # Get derivatives data for OI/funding (reuse from OnchainSignals if available)
        from src.ml_scalper.onchain_signals import OnchainSignals
        deriv = OnchainSignals(cache_ttl_seconds=60)
        deriv_ctx = await deriv.fetch()
        if deriv_ctx.fetch_ok:
            liq_cascade = detect_liquidation_cascade(
                candles_1h,
                oi_change_1h_pct=deriv_ctx.oi_change_1h_pct,
                funding_rate=deriv_ctx.funding_rate,
                prev_funding_rate=deriv_ctx.funding_rate,  # approx
            )
            if liq_cascade.cascade_detected and tg and tg._enabled:
                await tg.info(
                    session,
                    f"🚨 LIQUIDATION CASCADE detected!\n"
                    f"Score: {liq_cascade.cascade_score:.2f}\n"
                    f"OI drop: {liq_cascade.oi_drop_pct:+.1f}%\n"
                    f"Price drop: {liq_cascade.price_drop_1h_pct:+.1f}%\n"
                    f"Volume spike: {liq_cascade.volume_spike:.1f}x\n"
                    f"→ Potential bottom forming!",
                )
    except Exception as e:
        logger.debug("Liquidation detection failed (non-fatal): %s", e)

    # ── Orderbook imbalance ───────────────────────────────────────────
    orderbook: Optional[OrderbookContext] = None
    try:
        ob_detector = OrderbookImbalanceDetector()
        orderbook = await ob_detector.fetch()
        if orderbook and orderbook.fetch_ok and orderbook.bid_wall_detected:
            logger.info("Bid wall detected at $%.2f (imbalance=%+.2f)",
                        orderbook.wall_price, orderbook.imbalance)
    except Exception as e:
        logger.debug("Orderbook fetch failed (non-fatal): %s", e)

    # ── Boost buy signal if cascade + bid wall ────────────────────────
    # If liquidation cascade AND bid wall → very strong bottom signal
    if liq_cascade.cascade_detected and bottom_score is not None:
        bottom_score = min(1.0, bottom_score + 0.3)
    if orderbook and orderbook.fetch_ok and orderbook.imbalance > 0.3 and bottom_score is not None:
        bottom_score = min(1.0, bottom_score + 0.15)

    # ── Macro signals (Fear & Greed, ETH/BTC, Futures basis) ──────────
    macro: Optional[MacroContext] = None
    try:
        macro_fetcher = MacroSignals(cache_ttl=300)
        macro = await macro_fetcher.fetch()
        if macro and macro.fetch_ok:
            # Boost bottom_score if macro is very fearful
            if macro.fear_greed_signal > 0.5 and bottom_score is not None:
                bottom_score = min(1.0, bottom_score + 0.2)
            # Log significant macro signals
            if abs(macro.macro_bullish_score) > 0.3:
                logger.info(
                    "Macro: F&G=%d(%s) ETH/BTC_dev=%+.1f%% basis=%+.3f%% → bullish=%.2f",
                    macro.fear_greed_value, macro.fear_greed_label,
                    macro.eth_btc_deviation_pct, macro.futures_basis_pct,
                    macro.macro_bullish_score,
                )
    except Exception as e:
        logger.debug("Macro signals failed (non-fatal): %s", e)

    decision = evaluate(
        candles_1h, candles_4h, state.policy_state, effective_cfg,
        eth_balance=eth, usdc_balance=usdc, equity_usd=equity,
        btc_candles_1h=btc_candles_1h,
        onchain_context=onchain_ctx,
        bottom_score=bottom_score,
    )

    executed = False
    if decision.action != SwingAction.HOLD:
        if opts.mode == "paper":
            executed = await _exec_paper(
                decision, state.paper_portfolio, price, costs, opts.log_path,
                tg=tg, session=session,
            )
        else:
            executed = await _exec_live(
                decision, web3_stack, settings, price, opts.log_path,
                state=state,
                tg=tg, session=session,
            )
        if executed:
            commit(decision, state.policy_state)

    # Notif emergency-stop sekali saat baru saja terpicu (bisa beda dari decision)
    if state.policy_state.emergency_stopped and tg:
        # Ini idempotent-ish; Telegram-nya tetap batched per tick saja
        # supaya kita tidak spam — kirim sekali per session.
        if not getattr(state.policy_state, "_emergency_notified", False):
            await tg.error(
                session,
                f"EMERGENCY STOP: {state.policy_state.emergency_reason}\n"
                f"Bot tidak akan trade sampai state di-reset manual.",
            )
            # Tag in-memory marker — tidak perlu persist (notif sekali per restart sudah cukup)
            state.policy_state._emergency_notified = True  # type: ignore[attr-defined]

    save_state(opts.state_path, state)

    # ── RSI proximity alert (Telegram) ────────────────────────────────
    # Notify when RSI approaches buy/sell thresholds so user is aware
    rsi_val = decision.meta.get("rsi")
    if tg and tg._enabled and rsi_val is not None and not executed:
        # Near buy zone: RSI between threshold and threshold+5
        if cfg.buy_rsi_max < rsi_val <= cfg.buy_rsi_max + 5:
            if not getattr(state, "_rsi_near_buy_notified", False):
                await tg.info(
                    session,
                    f"⚡ RSI mendekati BUY zone\n"
                    f"RSI: {rsi_val:.1f} (threshold: {cfg.buy_rsi_max:.0f})\n"
                    f"Price: ${price:.2f}\n"
                    f"Bottom score: {bottom_score:.2f}" if bottom_score else
                    f"⚡ RSI mendekati BUY zone\n"
                    f"RSI: {rsi_val:.1f} (threshold: {cfg.buy_rsi_max:.0f})\n"
                    f"Price: ${price:.2f}",
                )
                state._rsi_near_buy_notified = True  # type: ignore[attr-defined]
        else:
            state._rsi_near_buy_notified = False  # type: ignore[attr-defined]

        # Near sell zone: RSI between threshold-5 and threshold
        if cfg.sell_rsi_min - 5 <= rsi_val < cfg.sell_rsi_min:
            if not getattr(state, "_rsi_near_sell_notified", False):
                await tg.info(
                    session,
                    f"⚡ RSI mendekati SELL zone\n"
                    f"RSI: {rsi_val:.1f} (threshold: {cfg.sell_rsi_min:.0f})\n"
                    f"Price: ${price:.2f}",
                )
                state._rsi_near_sell_notified = True  # type: ignore[attr-defined]
        else:
            state._rsi_near_sell_notified = False  # type: ignore[attr-defined]

    bal_eth, bal_usdc = (
        (state.paper_portfolio.eth, state.paper_portfolio.usdc)
        if state.paper_portfolio else (eth, usdc)
    )
    logger.info(
        "tick | px=$%.2f | %-25s | %s ETH=%.6f USDC=$%.2f equity=$%.2f",
        price,
        decision.reason[:25],
        "EXEC" if executed else "----",
        bal_eth, bal_usdc, bal_eth * price + bal_usdc,
    )


async def run_loop(
    settings: Settings,
    cfg: SwingPolicyConfig,
    opts: SwingRunnerOptions,
) -> None:
    costs = CostModel.from_settings(settings)
    state = load_state(opts.state_path) or StoredSwingState(mode=opts.mode)
    if state.mode != opts.mode:
        logger.warning(
            "State file mode=%r tapi runner diminta %r. Pakai requested mode.",
            state.mode, opts.mode,
        )
        state.mode = opts.mode

    tg = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    if tg._enabled:
        logger.info("Telegram notifications enabled.")
    else:
        logger.info("Telegram notifications disabled (token/chat_id kosong).")

    web3_stack: Optional[Web3Stack] = None
    onchain_agg: Optional[OnchainAggregator] = None
    if opts.mode == "live":
        web3_stack = Web3Stack(settings)
        if not web3_stack.account:
            raise RuntimeError("LIVE mode memerlukan PRIVATE_KEY di .env")
        if not await web3_stack.chain_ok():
            raise RuntimeError("RPC chain id bukan Base (8453)")
        logger.info("LIVE mode: wallet=%s chain=Base ✓", web3_stack.account.address)
        # Initialize on-chain data aggregator (whale, price, liquidity)
        onchain_agg = OnchainAggregator(
            web3_stack.w3,
            settings.pool_address,
            whale_threshold_eth=getattr(settings, "onchain_whale_threshold_eth", 5.0),
            whale_threshold_usdc=getattr(settings, "onchain_whale_threshold_usdc", 10_000.0),
        )
        logger.info("On-chain data sources enabled (whale, price, liquidity)")
    else:
        # Patch 2026-06-17 v2: re-enable on-chain aggregator di paper mode
        # Sekarang ada cache 5 menit di OnchainAggregator, jadi RPC calls
        # hanya 1x per 5 menit (bukan tiap tick). Alchemy 429 risk minimal.
        try:
            # Patch v3: pakai Web3Stack (failover-aware) bukan AsyncWeb3 langsung
            from src.execution.web3_client import Web3Stack
            _w3_stack = Web3Stack(settings)
            onchain_agg = OnchainAggregator(_w3_stack.w3, settings.pool_address)
            logger.info("On-chain data enabled for paper mode (5min cache + failover)")
        except Exception as e:
            logger.info("On-chain data unavailable in paper mode: %s", e)
            onchain_agg = None

    logger.info(
        "Swing accumulator dimulai mode=%s | poll=%ss | state=%s | log=%s",
        opts.mode, opts.poll_seconds, opts.state_path, opts.log_path,
    )

    stop = asyncio.Event()

    def _ask_stop(*_):
        logger.info("Sinyal stop diterima — keluar setelah tick selesai.")
        stop.set()

    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        with suppress(NotImplementedError):
            loop.add_signal_handler(sig, _ask_stop)

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        if tg._enabled:
            await tg.info(
                session,
                f"Swing accumulator started (mode={opts.mode}, poll={opts.poll_seconds:.0f}s)",
            )
        while not stop.is_set():
            try:
                await _tick(session, settings, cfg, state, costs, opts, web3_stack, tg=tg, onchain_agg=onchain_agg)
            except Exception as e:  # noqa: BLE001
                logger.exception("Tick error: %s", e)
                if tg._enabled:
                    await tg.error(session, f"Tick error: {e}")
            try:
                await asyncio.wait_for(stop.wait(), timeout=opts.poll_seconds)
            except asyncio.TimeoutError:
                pass

    logger.info("Loop berhenti — saving state terakhir.")
    save_state(opts.state_path, state)
    if tg._enabled:
        async with aiohttp.ClientSession() as s:
            await tg.info(s, "Swing accumulator stopped.")
