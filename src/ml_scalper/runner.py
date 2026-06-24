"""ML Scalper runner: tick loop and continuous execution.

Responsibilities:
- Fetch 5m candles (reuse existing OHLCV infrastructure)
- Compute features
- Run model prediction
- Apply policy
- Execute trade (paper or live)
- Persist state
- Send notifications
- Log everything
"""

from __future__ import annotations

import asyncio
import csv
import logging
import time

import aiohttp
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from src.ml_scalper.config import MLScalpSettings, policy_config_from_settings
from src.ml_scalper.features import FeatureEngine
from src.ml_scalper.model import MLPrediction, MLScalperModel
from src.ml_scalper.policy import (
    MLScalpAction,
    MLScalpDecision,
    MLScalpPolicy,
    MLScalpPolicyState,
    MarketContext,
    commit,
)
from src.ml_scalper.state_store import load_state, save_state
from src.models import Candle

logger = logging.getLogger("ml_scalper.runner")

TRADE_CSV_HEADER = [
    "timestamp", "mode", "action", "reason", "price", "usdc_amount",
    "eth_amount", "fee_usd", "confidence", "p_up", "p_down", "p_neutral",
    "eth_balance", "usdc_balance", "equity_usd",
]


class MLScalperRunner:
    """Orchestrates the ML Scalper bot.

    Usage:
        runner = MLScalperRunner(settings)
        # Single tick:
        result = runner.tick(candles, eth_balance, usdc_balance, eth_price)
        # Continuous:
        runner.run_loop(fetch_candles_fn, get_balances_fn)
    """

    def __init__(self, settings: MLScalpSettings):
        self.settings = settings
        self.shared = settings.get_shared()

        # ── Live mode validation gate ──────────────────────────────────
        # Cegah live mode tanpa validasi walk-forward yang memenuhi kriteria.
        # Set ML_SCALPER_FORCE_LIVE=true di env untuk bypass (emergency only).
        if getattr(settings, "trading_mode", "paper") == "live":
            force = str(getattr(settings, "ml_scalper_force_live", "false")).lower() == "true"
            try:
                from src.ml_scalper.validation_gate import require_live_validation
                require_live_validation(force=force)
            except RuntimeError as e:
                raise RuntimeError(
                    f"{e}\n"
                    f"Untuk bypass (BERBAHAYA): set ML_SCALPER_FORCE_LIVE=true di .env"
                ) from e
            except Exception as e:
                logger.warning("Validation gate error: %s — proceeding anyway", e)

        # Feature engine
        self.feature_engine = FeatureEngine(
            rsi_short=settings.rsi_short,
            rsi_long=settings.rsi_long,
            ema_fast=settings.ema_fast,
            ema_slow=settings.ema_slow,
            vwap_period=settings.vwap_period,
            mom_fast=settings.momentum_fast,
            mom_slow=settings.momentum_slow,
            atr_period=settings.atr_period,
            vol_ma_period=settings.volume_ma_period,
        )

        # Model
        self.model = MLScalperModel(
            model_path=settings.model_path,
            feature_engine=self.feature_engine,
        )

        self.policy = MLScalpPolicy(policy_config_from_settings(settings))

        # State
        loaded = load_state(settings.state_file)
        if loaded is not None:
            self.state, self._paper_eth, self._paper_usdc = loaded
        else:
            self.state = MLScalpPolicyState()
            self._paper_eth = settings.initial_eth
            self._paper_usdc = settings.initial_usdc

        # Notification tracking
        self._last_error_notify_ts: float = 0.0
        self._consecutive_errors: int = 0

    async def tick(
        self,
        candles: List[Candle],
        eth_balance: float,
        usdc_balance: float,
        eth_price: float,
        *,
        rsi_mtf: Optional[dict] = None,
    ) -> MLScalpDecision:
        """Single evaluation cycle.

        Args:
            candles: 5m OHLCV data (minimum 200 bars)
            eth_balance: current ETH balance
            usdc_balance: current USDC balance
            eth_price: current ETH price in USD

        Returns:
            MLScalpDecision with action to take
        """
        now_ts = int(time.time())
        equity_usd = usdc_balance + eth_balance * eth_price

        # Check model is trained
        if not self.model.is_trained():
            logger.warning("Model not trained — skipping tick")
            return MLScalpDecision(reason="model_not_trained")

        # Check minimum data
        if len(candles) < self.settings.min_history_bars:
            logger.warning(
                "Insufficient candles: %d < %d",
                len(candles), self.settings.min_history_bars,
            )
            return MLScalpDecision(reason="insufficient_data")

        # Compute features for latest bar
        feature_row = self.feature_engine.compute_latest(candles)
        if feature_row is None:
            logger.warning("Feature computation failed for latest bar")
            return MLScalpDecision(reason="feature_error")

        # Predict
        prediction = self.model.predict(feature_row)
        if prediction is None:
            logger.warning("Model prediction failed")
            return MLScalpDecision(reason="prediction_error")

        # Compute market context for regime/trend filtering
        import numpy as np
        from src.indicators.technical import (
            atr as compute_atr, bollinger, ema as compute_ema,
        )

        closes_arr = np.array([c.close for c in candles], dtype=float)
        highs_arr = np.array([c.high for c in candles], dtype=float)
        lows_arr = np.array([c.low for c in candles], dtype=float)

        atr_vals = compute_atr(highs_arr, lows_arr, closes_arr, 14)
        ema9_vals = compute_ema(closes_arr, 9)
        ema21_vals = compute_ema(closes_arr, 21)
        ema50_vals = compute_ema(closes_arr, 50)
        bb_lower, bb_mid, bb_upper = bollinger(closes_arr, 20, 2.0)

        mctx = MarketContext()
        idx = len(candles) - 1
        if idx >= 50:
            # ATR expansion
            atr_window = atr_vals[max(0, idx - 50):idx + 1]
            atr_valid = atr_window[~np.isnan(atr_window)]
            if len(atr_valid) > 0 and not np.isnan(atr_vals[idx]):
                median_atr = np.median(atr_valid)
                if median_atr > 0:
                    mctx.atr_expansion = float(atr_vals[idx] / median_atr)

            # Trend strength
            if (not np.isnan(ema9_vals[idx]) and not np.isnan(ema21_vals[idx])
                    and not np.isnan(atr_vals[idx]) and atr_vals[idx] > 0):
                mctx.trend_strength = float(
                    abs(ema9_vals[idx] - ema21_vals[idx]) / atr_vals[idx]
                )

            # Price vs EMA50
            if not np.isnan(ema50_vals[idx]) and ema50_vals[idx] > 0:
                mctx.price_vs_ema50_pct = float(
                    (eth_price - ema50_vals[idx]) / ema50_vals[idx] * 100.0
                )

            # BB width
            if (not np.isnan(bb_upper[idx]) and not np.isnan(bb_lower[idx])
                    and bb_mid[idx] > 0):
                mctx.bb_width = float(
                    (bb_upper[idx] - bb_lower[idx]) / bb_mid[idx] * 100.0
                )

            # Consecutive direction
            if idx >= 5:
                same_dir = 0
                for j in range(idx, max(idx - 5, 0), -1):
                    if j == 0:
                        break
                    if (closes_arr[j] > closes_arr[j - 1]) == (closes_arr[idx] > closes_arr[idx - 1]):
                        same_dir += 1
                    else:
                        break
                mctx.consecutive_dir = float(
                    same_dir * (1 if closes_arr[idx] > closes_arr[idx - 1] else -1)
                )

            # RSI from candles timeframe (for backward compat)
            from src.indicators.technical import rsi as compute_rsi
            rsi_tf = compute_rsi(closes_arr, 14)
            if not np.isnan(rsi_tf[idx]):
                mctx.rsi_1h = float(rsi_tf[idx])

        # Override with multi-TF RSI if provided
        if rsi_mtf:
            mctx.rsi_15m = rsi_mtf.get("15m", mctx.rsi_15m)
            mctx.rsi_1h = rsi_mtf.get("1h", mctx.rsi_1h)
            mctx.rsi_4h = rsi_mtf.get("4h", mctx.rsi_4h)

        # Fetch derivatives signals (free, from Binance Futures)
        deriv_ctx = None
        if not hasattr(self, '_onchain_signals'):
            try:
                from src.ml_scalper.onchain_signals import OnchainSignals
                self._onchain_signals = OnchainSignals(cache_ttl_seconds=120.0)
            except Exception as e:
                logger.debug("OnchainSignals unavailable: %s", e)
        if hasattr(self, '_onchain_signals'):
            try:
                deriv_ctx = await self._onchain_signals.fetch()
                if deriv_ctx and deriv_ctx.fetch_ok:
                    logger.info(
                        "DERIV | OI_1h=%+.2f%% funding=%.4f%% L/S=%.2f taker_buy=%.1f%% "
                        "sentiment=%+.2f contrarian=%+.2f",
                        deriv_ctx.oi_change_1h_pct,
                        deriv_ctx.funding_rate * 100,
                        deriv_ctx.long_short_ratio,
                        deriv_ctx.taker_buy_ratio * 100,
                        deriv_ctx.leverage_sentiment,
                        deriv_ctx.contrarian_signal,
                    )
            except Exception as e:
                logger.debug("Derivatives fetch skipped: %s", e)

        sma_50: Optional[float] = None
        if idx >= 50 and not np.isnan(ema50_vals[idx]):
            sma_50 = float(ema50_vals[idx])

        decision = self.policy.evaluate(
            prediction=prediction,
            state=self.state,
            eth_balance=eth_balance,
            usdc_balance=usdc_balance,
            equity_usd=equity_usd,
            now_ts=now_ts,
            market_ctx=mctx,
            deriv_ctx=deriv_ctx,
            sma_50=sma_50,
        )

        # Log
        self._log_tick(decision, prediction, eth_balance, usdc_balance, equity_usd)

        # Kirim notifikasi tick ke Telegram (setiap jam, termasuk HOLD)
        await self._notify_tick(decision, prediction, eth_balance, usdc_balance, equity_usd, now_ts)

        return decision

    async def execute_decision(
        self,
        decision: MLScalpDecision,
        eth_balance: float,
        usdc_balance: float,
        eth_price: float,
    ) -> None:
        """Execute a trade decision (paper mode: simulate).

        For live mode, this would call the swap executor.
        Currently implements paper mode only.
        """
        if decision.action == MLScalpAction.HOLD:
            return

        post_eth, post_usdc = eth_balance, usdc_balance
        realized_pnl = 0.0
        if self.settings.trading_mode == "paper":
            cost_mult = 1.0 - self.settings.estimated_cost_pct / 100.0
            if decision.action == MLScalpAction.BUY and decision.usdc_amount > 0:
                post_eth += (decision.usdc_amount * cost_mult) / eth_price
                post_usdc -= decision.usdc_amount
                # Track cost basis for realized PnL
                self.state.total_cost_basis += decision.usdc_amount
            elif decision.action == MLScalpAction.SELL and decision.eth_amount > 0:
                post_usdc += decision.eth_amount * eth_price * cost_mult
                post_eth -= decision.eth_amount
                # Realized PnL = proceeds - cost_basis of sold ETH
                if self.state.total_buys > 0 and self.state.total_cost_basis > 0:
                    avg_cost = self.state.total_cost_basis / eth_balance if eth_balance > 0 else 0
                    sold_cost = avg_cost * decision.eth_amount
                    realized_pnl = (decision.eth_amount * eth_price * cost_mult) - sold_cost
                    self.state.total_cost_basis -= sold_cost
                    if self.state.total_cost_basis < 0:
                        self.state.total_cost_basis = 0.0

        commit(decision, self.state, eth_balance=post_eth, min_trade_eth=self.policy.config.min_trade_eth)

        # AUDIT-FIX: loss brake — track wins/losses
        if decision.action == MLScalpAction.SELL and realized_pnl != 0:
            if realized_pnl > 0:
                self.state.record_win()
            else:
                self.state.record_loss()

        equity = post_usdc + post_eth * eth_price
        self._log_trade(decision, post_eth, post_usdc, equity)

        save_state(self.state, self.settings.state_file,
                   paper_eth=post_eth, paper_usdc=post_usdc)
        self._paper_eth = post_eth
        self._paper_usdc = post_usdc

        await self._notify_trade(decision, post_eth, post_usdc, equity)

    def train_model(self, candles: List[Candle]) -> dict:
        """Train or retrain the model on historical data.

        Returns training metrics dict.
        """
        logger.info("Training ML Scalper model on %d candles...", len(candles))
        result = self.model.train(
            candles,
            lookahead_bars=self.settings.lookahead_bars,
            min_move_pct=self.settings.min_move_pct,
            n_folds=self.settings.wf_folds,
        )
        if result.error:
            logger.error("Training failed: %s", result.error)
        else:
            logger.info(
                "Training complete: acc=%.3f f1=%.3f samples=%d",
                result.accuracy, result.f1_macro,
                result.samples_train + result.samples_test,
            )
        return {
            "accuracy": result.accuracy,
            "f1_macro": result.f1_macro,
            "error": result.error,
            "walk_forward_scores": result.walk_forward_scores,
            "feature_importance": result.feature_importance,
        }

    def _log_tick(
        self,
        decision: MLScalpDecision,
        prediction: MLPrediction,
        eth_balance: float,
        usdc_balance: float,
        equity_usd: float,
    ) -> None:
        """Log tick at INFO level."""
        logger.info(
            "TICK | signal=%s conf=%.3f | p_up=%.3f p_down=%.3f | "
            "action=%s | ETH=%.4f USDC=%.2f eq=$%.2f | %s",
            prediction.signal,
            prediction.confidence,
            prediction.probabilities.get("long", 0),
            prediction.probabilities.get("short", 0),
            decision.action.value,
            eth_balance,
            usdc_balance,
            equity_usd,
            decision.reason,
        )

    def _log_trade(
        self,
        decision: MLScalpDecision,
        eth_balance: float,
        usdc_balance: float,
        equity_usd: float,
    ) -> None:
        """Append trade to CSV log."""
        log_path = self.settings.trade_log_file
        log_path.parent.mkdir(parents=True, exist_ok=True)

        write_header = not log_path.exists()

        pred = decision.prediction
        row = {
            "timestamp": datetime.fromtimestamp(
                decision.meta.get("ts", 0), tz=timezone.utc
            ).isoformat(),
            "mode": self.settings.trading_mode,
            "action": decision.action.value,
            "reason": decision.reason,
            "price": f"{decision.meta.get('close', 0):.2f}",
            "usdc_amount": f"{decision.usdc_amount:.2f}",
            "eth_amount": f"{decision.eth_amount:.6f}",
            "fee_usd": "0.00",  # paper mode
            "confidence": f"{decision.confidence:.4f}",
            "p_up": f"{decision.meta.get('p_up', 0):.4f}",
            "p_down": f"{decision.meta.get('p_down', 0):.4f}",
            "p_neutral": f"{decision.meta.get('p_neutral', 0):.4f}",
            "eth_balance": f"{eth_balance:.6f}",
            "usdc_balance": f"{usdc_balance:.2f}",
            "equity_usd": f"{equity_usd:.2f}",
        }

        with open(log_path, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=TRADE_CSV_HEADER)
            if write_header:
                writer.writeheader()
            writer.writerow(row)

    async def _notify_tick(
        self,
        decision: MLScalpDecision,
        prediction: MLPrediction,
        eth_balance: float,
        usdc_balance: float,
        equity_usd: float,
        now_ts: int,
    ) -> None:
        """Kirim notifikasi Telegram per tick — hanya jika ada signal atau action nyata.

        Kirim jika salah satu terpenuhi:
        - signal LONG atau SHORT (bukan NEUTRAL)
        - action BUY atau SELL
        - confidence >= 0.55 (mendekati threshold)
        Skip jika NEUTRAL + HOLD + confidence rendah (tidak informatif).
        """
        if not self.shared.telegram_bot_token or not self.shared.telegram_chat_id:
            return

        signal = prediction.signal
        action = decision.action.value.upper()
        conf = prediction.confidence

        # Filter: skip NEUTRAL HOLD dengan confidence rendah
        is_neutral_hold = (signal == "NEUTRAL" and action == "HOLD")
        is_near_threshold = conf >= 0.55
        has_real_action = action in ("BUY", "SELL")
        has_directional_signal = signal in ("LONG", "SHORT")

        if is_neutral_hold and not is_near_threshold:
            return  # tidak informatif, skip

        try:
            from datetime import datetime, timezone

            action_emoji = {"BUY": "🟢", "SELL": "🔴", "HOLD": "⏸️"}.get(action, "⏸️")
            signal_emoji = {"LONG": "📈", "SHORT": "📉", "NEUTRAL": "➡️"}.get(signal, "➡️")

            p_long = prediction.probabilities.get("long", 0)
            p_short = prediction.probabilities.get("short", 0)
            p_neutral = prediction.probabilities.get("neutral", 0)

            price = prediction.close or decision.meta.get("close", 0)
            initial_usdc = self.settings.initial_usdc
            pnl_pct = (equity_usd - initial_usdc) / initial_usdc * 100.0 if initial_usdc > 0 else 0.0
            pnl_sign = "+" if pnl_pct >= 0 else ""

            time_str = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

            # Label mengapa notifikasi ini dikirim
            if has_real_action:
                trigger = f"🔔 TRADE EXECUTED"
            elif has_directional_signal:
                trigger = f"⚡ Signal Kuat Terdeteksi"
            else:
                trigger = f"📊 Near Threshold (conf={conf:.1%})"

            msg = (
                f"🤖 ML Scalper — {trigger}\n"
                f"🕐 {time_str}\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"{signal_emoji} Signal: {signal}  ({conf:.1%} conf)\n"
                f"   p_long={p_long:.3f}  p_short={p_short:.3f}  p_neu={p_neutral:.3f}\n"
                f"{action_emoji} Action: {action}\n"
                f"   Reason: {decision.reason}\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"💰 Price:  ${price:,.2f}\n"
                f"📊 Equity: ${equity_usd:,.2f} ({pnl_sign}{pnl_pct:.2f}%)\n"
                f"   ETH={eth_balance:.4f}  USDC=${usdc_balance:,.2f}\n"
                f"Mode: {self.settings.trading_mode.upper()}"
            )

            url = f"https://api.telegram.org/bot{self.shared.telegram_bot_token}/sendMessage"
            if not hasattr(self, '_http_session') or self._http_session.closed:
                self._http_session = aiohttp.ClientSession()
            async with self._http_session.post(
                url,
                json={"chat_id": self.shared.telegram_chat_id, "text": msg},
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status >= 400:
                    logger.warning("Telegram tick HTTP %s", resp.status)
        except Exception as e:
            logger.warning("Telegram tick notification failed: %s", e)

    async def _notify_trade(
        self,
        decision: MLScalpDecision,
        eth_balance: float,
        usdc_balance: float,
        equity_usd: float,
    ) -> None:
        """Send Telegram notification for trade."""
        if not self.shared.telegram_bot_token or not self.shared.telegram_chat_id:
            return

        try:
            action_emoji = "🟢" if decision.action == MLScalpAction.BUY else "🔴"
            msg = (
                f"{action_emoji} ML Scalper {decision.action.value.upper()}\n"
                f"Price: ${decision.meta.get('close', 0):.2f}\n"
                f"Confidence: {decision.confidence:.1%}\n"
                f"Amount: {'$' + f'{decision.usdc_amount:.2f}' if decision.usdc_amount > 0 else f'{decision.eth_amount:.4f} ETH'}\n"
                f"Balances: {eth_balance:.4f} ETH / ${usdc_balance:.2f}\n"
                f"Equity: ${equity_usd:.2f}\n"
                f"Mode: {self.settings.trading_mode}"
            )

            url = f"https://api.telegram.org/bot{self.shared.telegram_bot_token}/sendMessage"
            if not hasattr(self, '_http_session') or self._http_session.closed:
                self._http_session = aiohttp.ClientSession()
            async with self._http_session.post(
                url,
                json={"chat_id": self.shared.telegram_chat_id, "text": msg},
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status >= 400:
                    logger.warning("Telegram trade HTTP %s", resp.status)
        except Exception as e:
            logger.warning("Telegram notification failed: %s", e)

    def get_status(self) -> dict:
        """Return current bot status for CLI display."""
        return {
            "mode": self.settings.trading_mode,
            "model_trained": self.model.is_trained(),
            "model_age_hours": (
                (time.time() - self.model.trained_at) / 3600.0
                if self.model.trained_at else None
            ),
            "needs_retrain": self.model.needs_retrain(self.settings.retrain_interval_hours),
            "total_buys": self.state.total_buys,
            "total_sells": self.state.total_sells,
            "emergency_stopped": self.state.emergency_stopped,
            "emergency_reason": self.state.emergency_reason,
            "equity_peak": self.state.equity_peak_usd,
        }
