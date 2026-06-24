"""ML Scalper trading policy: convert predictions to trade decisions.

Logic:
1. Model predicts P(LONG), P(SHORT), P(NEUTRAL)
2. If P(LONG) > confidence_threshold → BUY signal
3. If P(SHORT) > confidence_threshold → SELL signal
4. Regime filter: skip if ATR is spiking (high volatility regime)
5. Trend filter: skip if market is strongly trending (scalper works best in ranging)
6. Cost gate: skip if expected edge < min_edge_vs_cost_mult × cost
7. Cooldown: minimum time between trades
8. Position check: don't buy if already in ETH, don't sell if already in USDC
9. Emergency stop: halt if equity drawdown exceeds threshold
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from src.ml_scalper.model import MLPrediction


class MLScalpAction(str, Enum):
    HOLD = "hold"
    BUY = "buy"
    SELL = "sell"


@dataclass
class MLScalpDecision:
    """Trading decision from ML Scalper policy."""
    action: MLScalpAction = MLScalpAction.HOLD
    reason: str = ""
    usdc_amount: float = 0.0
    eth_amount: float = 0.0
    confidence: float = 0.0
    prediction: Optional[MLPrediction] = None
    meta: dict = field(default_factory=dict)


@dataclass
class MarketContext:
    """Market regime context passed to policy for filtering."""
    atr_expansion: float = 1.0
    trend_strength: float = 0.0
    bb_width_percentile: float = 50.0
    price_vs_ema50_pct: float = 0.0
    bb_width: float = 0.0
    consecutive_dir: float = 0.0
    rsi_15m: float = 50.0
    rsi_1h: float = 50.0
    rsi_4h: float = 50.0


@dataclass
class MLScalpPolicyConfig:
    """Policy configuration."""
    confidence_threshold: float = 0.60
    min_differential: float = 0.10

    buy_tranche_pct: float = 0.25
    sell_tranche_pct: float = 0.25

    cooldown_minutes: float = 60.0

    min_edge_vs_cost_mult: float = 1.2
    estimated_cost_pct: float = 0.10

    max_atr_expansion: float = 2.0
    max_trend_strength: float = 2.5
    max_price_vs_ema50_pct: float = 3.5
    min_bb_width: float = 0.05
    max_consecutive_dir: int = 999

    max_trades_per_day: int = 3
    min_trade_usd: float = 30.0
    min_trade_eth: float = 0.003
    emergency_dd_pct: float = 10.0

    vol_scale_threshold: float = 1.3
    vol_scale_min: float = 0.5

    max_consecutive_losses: int = 3
    loss_brake_cooldown_minutes: float = 60.0

    daily_stop_loss_pct: float = 1.5
    daily_take_profit_pct: float = 1.5

    min_hold_bars: int = 2

    stop_loss_pct: float = 2.5
    take_profit_pct: float = 4.0
    max_hold_hours: float = 36.0
    use_regime_filter: bool = True

    use_derivatives_filter: bool = True
    deriv_contrarian_block: float = 0.45

    # RSI Multi-Timeframe filter (disabled by default)
    # Buy only if ALL TFs RSI < threshold (oversold)
    # Sell only if ALL TFs RSI > threshold (overbought)
    use_rsi_mtf: bool = False
    rsi_mtf_buy_max: float = 95.0   # relaxed X1: 35 → 95
    rsi_mtf_sell_min: float = 5.0   # relaxed X1: 80 → 5


@dataclass
class MLScalpPolicyState:
    """Runtime state for ML Scalp policy."""
    last_buy_ts: Optional[int] = None
    last_sell_ts: Optional[int] = None
    last_buy_bar_ts: Optional[int] = None  # timestamp of candle when last buy happened
    last_buy_price: Optional[float] = None  # entry price for SL/TP tracking
    trades_today_count: int = 0
    trades_today_date: str = ""

    equity_peak_usd: float = 0.0
    emergency_stopped: bool = False
    emergency_reason: str = ""

    total_buys: int = 0
    total_sells: int = 0
    consecutive_losses: int = 0
    total_cost_basis: float = 0.0  # total USDC spent on ETH buys

    daily_start_equity: float = 0.0
    daily_date: str = ""
    daily_stopped: bool = False
    daily_profit_locked: bool = False

    def trades_today(self, now_ts: int) -> int:
        today = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        if today != self.trades_today_date:
            self.trades_today_count = 0
            self.trades_today_date = today
        return self.trades_today_count

    def register_trade(self, now_ts: int) -> None:
        today = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        if today != self.trades_today_date:
            self.trades_today_count = 0
            self.trades_today_date = today
        self.trades_today_count += 1

    def record_loss(self) -> None:
        self.consecutive_losses += 1

    def record_win(self) -> None:
        self.consecutive_losses = 0

    def update_daily(self, equity_usd: float, now_ts: int) -> None:
        today = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        if today != self.daily_date:
            self.daily_date = today
            self.daily_start_equity = equity_usd
            self.daily_stopped = False
            self.daily_profit_locked = False

    def daily_pnl_pct(self, equity_usd: float) -> float:
        if self.daily_start_equity <= 0:
            return 0.0
        return (equity_usd - self.daily_start_equity) / self.daily_start_equity * 100.0


class MLScalpPolicy:
    """Convert ML predictions to trading decisions."""

    def __init__(self, config: Optional[MLScalpPolicyConfig] = None):
        self.config = config or MLScalpPolicyConfig()

    def evaluate(
        self,
        prediction: MLPrediction,
        state: MLScalpPolicyState,
        *,
        eth_balance: float,
        usdc_balance: float,
        equity_usd: float,
        now_ts: int,
        market_ctx: Optional[MarketContext] = None,
        deriv_ctx=None,
        sma_50: Optional[float] = None,
    ) -> MLScalpDecision:
        """Evaluate 3-class prediction and return trading decision."""
        cfg = self.config
        ctx = market_ctx or MarketContext()

        p_long = prediction.probabilities.get("long", 0.0)
        p_short = prediction.probabilities.get("short", 0.0)
        p_neutral = prediction.probabilities.get("neutral", 0.0)
        meta = {
            "ts": now_ts,
            "close": prediction.close,
            "signal": prediction.signal,
            "confidence": prediction.confidence,
            "p_up": p_long,
            "p_down": p_short,
            "p_neutral": p_neutral,
            "atr_expansion": ctx.atr_expansion,
            "trend_strength": ctx.trend_strength,
            "bb_width": ctx.bb_width,
            "consecutive_dir": ctx.consecutive_dir,
        }

        # ── Emergency stop ────────────────────────────────────────
        if equity_usd > state.equity_peak_usd:
            state.equity_peak_usd = equity_usd
        if state.equity_peak_usd > 0 and not state.emergency_stopped:
            dd = (state.equity_peak_usd - equity_usd) / state.equity_peak_usd * 100.0
            if dd >= cfg.emergency_dd_pct:
                state.emergency_stopped = True
                state.emergency_reason = (
                    f"equity drawdown {dd:.1f}% >= {cfg.emergency_dd_pct:.1f}%"
                )
        if state.emergency_stopped:
            return MLScalpDecision(
                action=MLScalpAction.HOLD,
                reason=f"emergency_stop: {state.emergency_reason}",
                meta=meta,
            )

        # ── Daily P&L guard ───────────────────────────────────────
        state.update_daily(equity_usd, now_ts)
        daily_pnl = state.daily_pnl_pct(equity_usd)
        if state.daily_stopped:
            return MLScalpDecision(
                action=MLScalpAction.HOLD,
                reason=f"daily_stopped: pnl={daily_pnl:+.2f}% (daily stop loss hit)",
                meta=meta,
            )
        if daily_pnl <= -cfg.daily_stop_loss_pct:
            state.daily_stopped = True
            return MLScalpDecision(
                action=MLScalpAction.HOLD,
                reason=f"daily_stop_loss: pnl={daily_pnl:+.2f}% <= -{cfg.daily_stop_loss_pct:.1f}%",
                meta=meta,
            )
        if state.daily_profit_locked:
            return MLScalpDecision(
                action=MLScalpAction.HOLD,
                reason=f"daily_profit_lock: pnl={daily_pnl:+.2f}% (target +{cfg.daily_take_profit_pct:.1f}% hit)",
                meta=meta,
            )
        if (
            cfg.daily_take_profit_pct > 0
            and daily_pnl >= cfg.daily_take_profit_pct
        ):
            state.daily_profit_locked = True
            return MLScalpDecision(
                action=MLScalpAction.HOLD,
                reason=f"daily_take_profit: pnl={daily_pnl:+.2f}% >= +{cfg.daily_take_profit_pct:.1f}%",
                meta=meta,
            )

        # ── RSI Multi-Timeframe filter ────────────────────────────
        if cfg.use_rsi_mtf:
            r15, r1h, r4h = ctx.rsi_15m, ctx.rsi_1h, ctx.rsi_4h
            if wants_buy:
                # All TFs must agree: oversold
                worst = max(r15, r1h, r4h)
                if worst > cfg.rsi_mtf_buy_max:
                    return MLScalpDecision(
                        action=MLScalpAction.HOLD,
                        reason=f"rsi_mtf: max RSI({r15:.1f},{r1h:.1f},{r4h:.1f})={worst:.1f} > max {cfg.rsi_mtf_buy_max}",
                        meta=meta,
                    )
            if wants_sell:
                # All TFs must agree: overbought
                worst = min(r15, r1h, r4h)
                if worst < cfg.rsi_mtf_sell_min:
                    return MLScalpDecision(
                        action=MLScalpAction.HOLD,
                        reason=f"rsi_mtf: min RSI({r15:.1f},{r1h:.1f},{r4h:.1f})={worst:.1f} < min {cfg.rsi_mtf_sell_min}",
                        meta=meta,
                    )

        # ── Regime filter: high volatility ────────────────────────
        if ctx.atr_expansion > cfg.max_atr_expansion:
            return MLScalpDecision(
                action=MLScalpAction.HOLD,
                reason=f"regime_filter: atr_expansion={ctx.atr_expansion:.2f} > max {cfg.max_atr_expansion:.1f}",
                meta=meta,
            )

        # ── Trend filter: strong trend ────────────────────────────
        if ctx.trend_strength > cfg.max_trend_strength:
            return MLScalpDecision(
                action=MLScalpAction.HOLD,
                reason=f"trend_filter: strength={ctx.trend_strength:.2f} > max {cfg.max_trend_strength:.1f}",
                meta=meta,
            )

        # ── Volatility squeeze filter ─────────────────────────────
        if ctx.bb_width > 0 and ctx.bb_width < cfg.min_bb_width:
            return MLScalpDecision(
                action=MLScalpAction.HOLD,
                reason=f"squeeze_filter: bb_width={ctx.bb_width:.2f}% < min {cfg.min_bb_width:.1f}%",
                meta=meta,
            )

        # ── Trend run filter ──────────────────────────────────────
        if abs(ctx.consecutive_dir) >= cfg.max_consecutive_dir:
            return MLScalpDecision(
                action=MLScalpAction.HOLD,
                reason=f"trend_run_filter: consec_dir={ctx.consecutive_dir:.0f} >= {cfg.max_consecutive_dir}",
                meta=meta,
            )

        # ── Consecutive loss brake ────────────────────────────────
        if state.consecutive_losses >= cfg.max_consecutive_losses:
            last_trade_ts = max(state.last_buy_ts or 0, state.last_sell_ts or 0)
            if last_trade_ts > 0:
                minutes_since = (now_ts - last_trade_ts) / 60.0
                if minutes_since < cfg.loss_brake_cooldown_minutes:
                    return MLScalpDecision(
                        action=MLScalpAction.HOLD,
                        reason=f"loss_brake: {state.consecutive_losses} consecutive losses, wait {cfg.loss_brake_cooldown_minutes - minutes_since:.0f}m more",
                        meta=meta,
                    )
                state.consecutive_losses = 0

        # ── Daily trade limit ─────────────────────────────────────
        if state.trades_today(now_ts) >= cfg.max_trades_per_day:
            return MLScalpDecision(
                action=MLScalpAction.HOLD,
                reason=f"max_trades_per_day ({cfg.max_trades_per_day})",
                meta=meta,
            )

        # ── FORCED EXIT: Stop-Loss / Take-Profit / Time-based ────
        current_price = prediction.close or 0
        eth_value = eth_balance * current_price
        has_position = (state.last_buy_price is not None 
                        and state.last_buy_price > 0 
                        and eth_value > cfg.min_trade_eth * current_price)

        if has_position:
            entry_price = state.last_buy_price
            pnl_pct = (current_price - entry_price) / entry_price * 100.0

            # Stop-loss: force sell if losing too much
            if pnl_pct <= -cfg.stop_loss_pct:
                sell_eth = eth_balance * cfg.sell_tranche_pct
                return MLScalpDecision(
                    action=MLScalpAction.SELL,
                    reason=f"STOP_LOSS: pnl={pnl_pct:+.1f}% <= -{cfg.stop_loss_pct}% (entry=${entry_price:.0f} now=${current_price:.0f})",
                    confidence=1.0,
                    eth_amount=sell_eth,
                    meta=meta,
                )

            # Take-profit: lock in gains
            if pnl_pct >= cfg.take_profit_pct:
                sell_eth = eth_balance * cfg.sell_tranche_pct
                return MLScalpDecision(
                    action=MLScalpAction.SELL,
                    reason=f"TAKE_PROFIT: pnl={pnl_pct:+.1f}% >= +{cfg.take_profit_pct}% (entry=${entry_price:.0f} now=${current_price:.0f})",
                    confidence=1.0,
                    eth_amount=sell_eth,
                    meta=meta,
                )

            # Time-based exit: force sell if holding too long
            if state.last_buy_bar_ts is not None:
                hours_held = (now_ts - state.last_buy_bar_ts) / 3600.0
                if hours_held >= cfg.max_hold_hours:
                    sell_eth = eth_balance * cfg.sell_tranche_pct
                    return MLScalpDecision(
                        action=MLScalpAction.SELL,
                        reason=f"TIME_EXIT: held {hours_held:.0f}h >= max {cfg.max_hold_hours:.0f}h (pnl={pnl_pct:+.1f}%)",
                        confidence=0.5,
                        eth_amount=sell_eth,
                        meta=meta,
                    )

        # ── Balance guard ─────────────────────────────────────────
        usdc_pct = usdc_balance / equity_usd if equity_usd > 0 else 0.5
        eth_pct = eth_value / equity_usd if equity_usd > 0 else 0.5

        # ── Signal interpretation ─────────────────────────────────
        signal = prediction.signal
        prob = max(p_long, p_short, p_neutral)

        wants_buy = (signal == "LONG" and p_long >= cfg.confidence_threshold)
        wants_sell = (signal == "SHORT" and p_short >= cfg.confidence_threshold)

        if not wants_buy and not wants_sell:
            return MLScalpDecision(
                action=MLScalpAction.HOLD,
                reason=f"no_signal: signal={signal} p_long={p_long:.3f} p_short={p_short:.3f}",
                meta=meta,
            )

        long_diff = p_long - max(p_short, p_neutral)
        short_diff = p_short - max(p_long, p_neutral)
        if wants_buy and long_diff < cfg.min_differential:
            return MLScalpDecision(
                action=MLScalpAction.HOLD,
                reason=f"min_differential: long_diff={long_diff:.3f} < {cfg.min_differential:.2f}",
                meta=meta,
            )
        if wants_sell and short_diff < cfg.min_differential:
            return MLScalpDecision(
                action=MLScalpAction.HOLD,
                reason=f"min_differential: short_diff={short_diff:.3f} < {cfg.min_differential:.2f}",
                meta=meta,
            )

        # ── Cost gate (FIXED: use expected PnL, not raw probability) ──
        # Edge = how much better than coinflip × expected move size
        edge_pct = (prob - 0.50) * cfg.estimated_cost_pct * 10.0  # scale to PnL space
        min_edge = cfg.estimated_cost_pct * cfg.min_edge_vs_cost_mult
        if edge_pct < min_edge:
            return MLScalpDecision(
                action=MLScalpAction.HOLD,
                reason=f"cost_gate: edge {edge_pct:.3f}% < min {min_edge:.3f}%",
                meta=meta,
            )

        # ── Handle BUY ────────────────────────────────────────────
        if wants_buy:
            if ctx.price_vs_ema50_pct > cfg.max_price_vs_ema50_pct:
                return MLScalpDecision(
                    action=MLScalpAction.HOLD,
                    reason=(
                        f"extended_filter_buy: price_vs_ema50={ctx.price_vs_ema50_pct:+.2f}% "
                        f"> max {cfg.max_price_vs_ema50_pct:.1f}%"
                    ),
                    meta=meta,
                )

            if cfg.use_derivatives_filter and deriv_ctx is not None and deriv_ctx.fetch_ok:
                if deriv_ctx.contrarian_signal <= -cfg.deriv_contrarian_block:
                    return MLScalpDecision(
                        action=MLScalpAction.HOLD,
                        reason=(
                            f"deriv_filter_buy: contrarian={deriv_ctx.contrarian_signal:+.2f} "
                            f"(crowd too long)"
                        ),
                        meta=meta,
                    )
                if deriv_ctx.leverage_sentiment < -0.55 and deriv_ctx.taker_buy_ratio < 0.42:
                    return MLScalpDecision(
                        action=MLScalpAction.HOLD,
                        reason="deriv_filter_buy: bearish leverage + weak taker buy",
                        meta=meta,
                    )

            # Regime filter: don't buy in downtrend
            if cfg.use_regime_filter and sma_50 is not None:
                if current_price < sma_50:
                    return MLScalpDecision(
                        action=MLScalpAction.HOLD,
                        reason=f"regime_filter: price=${current_price:.0f} < SMA50=${sma_50:.0f} (downtrend)",
                        meta=meta,
                    )

            # Already in ETH — don't double-buy
            if usdc_pct < 0.30:
                return MLScalpDecision(
                    action=MLScalpAction.HOLD,
                    reason=f"balance_guard_buy: usdc_pct={usdc_pct:.1%} < 30%",
                    meta=meta,
                )

            # Cooldown
            if state.last_buy_ts is not None:
                minutes_since = (now_ts - state.last_buy_ts) / 60.0
                if minutes_since < cfg.cooldown_minutes:
                    return MLScalpDecision(
                        action=MLScalpAction.HOLD,
                        reason=f"buy_cooldown: {minutes_since:.0f}m < {cfg.cooldown_minutes:.0f}m",
                        meta=meta,
                    )

            if usdc_balance < cfg.min_trade_usd:
                return MLScalpDecision(
                    action=MLScalpAction.HOLD,
                    reason=f"insufficient_usdc: {usdc_balance:.2f} < {cfg.min_trade_usd:.2f}",
                    meta=meta,
                )

            vol_scale = 1.0
            if ctx.atr_expansion > cfg.vol_scale_threshold:
                vol_scale = self._vol_scale_factor(ctx, cfg)
            buy_amount = usdc_balance * cfg.buy_tranche_pct * vol_scale
            if buy_amount < cfg.min_trade_usd:
                buy_amount = min(usdc_balance, cfg.min_trade_usd)

            return MLScalpDecision(
                action=MLScalpAction.BUY,
                reason=f"ml_buy: p_long={p_long:.3f} conf={p_long:.3f} vol_scale={vol_scale:.2f}",
                usdc_amount=buy_amount,
                confidence=p_long,
                prediction=prediction,
                meta=meta,
            )

        # ── Handle SELL ───────────────────────────────────────────
        if wants_sell:
            if ctx.price_vs_ema50_pct < -cfg.max_price_vs_ema50_pct:
                return MLScalpDecision(
                    action=MLScalpAction.HOLD,
                    reason=(
                        f"extended_filter_sell: price_vs_ema50={ctx.price_vs_ema50_pct:+.2f}% "
                        f"< -{cfg.max_price_vs_ema50_pct:.1f}%"
                    ),
                    meta=meta,
                )

            if cfg.use_derivatives_filter and deriv_ctx is not None and deriv_ctx.fetch_ok:
                if deriv_ctx.contrarian_signal >= cfg.deriv_contrarian_block:
                    return MLScalpDecision(
                        action=MLScalpAction.HOLD,
                        reason=(
                            f"deriv_filter_sell: contrarian={deriv_ctx.contrarian_signal:+.2f} "
                            f"(crowd too short)"
                        ),
                        meta=meta,
                    )

            # Symmetric balance guard: don't dump all ETH
            if eth_pct < 0.30:
                return MLScalpDecision(
                    action=MLScalpAction.HOLD,
                    reason=f"balance_guard_sell: eth_pct={eth_pct:.1%} < 30%",
                    meta=meta,
                )

            if eth_value < cfg.min_trade_eth * (prediction.close or 1.0):
                return MLScalpDecision(
                    action=MLScalpAction.HOLD,
                    reason=f"insufficient_eth: eth_value={eth_value:.2f}",
                    meta=meta,
                )

            # Minimum holding period: must hold at least N bars after buy
            if state.last_buy_bar_ts is not None:
                bars_held = (now_ts - state.last_buy_bar_ts) / 300.0  # 5m bar intervals
                if bars_held < cfg.min_hold_bars:
                    return MLScalpDecision(
                        action=MLScalpAction.HOLD,
                        reason=f"hold_period: held {bars_held:.0f} bars < min {cfg.min_hold_bars}",
                        meta=meta,
                    )

            if state.last_sell_ts is not None:
                minutes_since = (now_ts - state.last_sell_ts) / 60.0
                if minutes_since < cfg.cooldown_minutes:
                    return MLScalpDecision(
                        action=MLScalpAction.HOLD,
                        reason=f"sell_cooldown: {minutes_since:.0f}m < {cfg.cooldown_minutes:.0f}m",
                        meta=meta,
                    )

            eth_amount = eth_balance * cfg.sell_tranche_pct
            if eth_amount < cfg.min_trade_eth:
                eth_amount = min(eth_balance, cfg.min_trade_eth)

            return MLScalpDecision(
                action=MLScalpAction.SELL,
                reason=f"ml_sell: p_short={p_short:.3f} conf={p_short:.3f}",
                eth_amount=eth_amount,
                confidence=p_short,
                prediction=prediction,
                meta=meta,
            )

        return MLScalpDecision(action=MLScalpAction.HOLD, reason="unreachable", meta=meta)

    @staticmethod
    def _vol_scale_factor(ctx: MarketContext, cfg: MLScalpPolicyConfig) -> float:
        if ctx.atr_expansion <= cfg.vol_scale_threshold:
            return 1.0
        if ctx.atr_expansion >= cfg.max_atr_expansion:
            return cfg.vol_scale_min
        range_atr = cfg.max_atr_expansion - cfg.vol_scale_threshold
        if range_atr <= 0:
            return 1.0
        progress = (ctx.atr_expansion - cfg.vol_scale_threshold) / range_atr
        return 1.0 - progress * (1.0 - cfg.vol_scale_min)


def commit(decision: MLScalpDecision, state: MLScalpPolicyState, eth_balance: float = 0.0, min_trade_eth: float = 0.0) -> None:
    """Update state after decision is executed."""
    import time

    now_ts = decision.meta.get("ts") or int(time.time())
    entry_price = decision.meta.get("close", 0)
    if decision.action == MLScalpAction.BUY:
        state.last_buy_ts = now_ts
        state.last_buy_bar_ts = now_ts  # track for holding period
        state.last_buy_price = entry_price  # track for SL/TP
        state.total_buys += 1
        state.register_trade(now_ts)
    elif decision.action == MLScalpAction.SELL:
        state.last_sell_ts = now_ts
        # AUDIT-FIX: only clear position tracking if ETH balance is exhausted
        if eth_balance <= min_trade_eth:
            state.last_buy_price = None
            state.last_buy_bar_ts = None
        state.total_sells += 1
        state.register_trade(now_ts)
