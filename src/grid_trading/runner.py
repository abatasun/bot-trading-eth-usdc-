"""Grid trading runner — paper mode with regime-gated auto on/off.

Grid bot hanya aktif saat regime = RANGING (ADX < 20, EMA flat).
Saat regime berubah ke trending (bull/bear), grid bot pause dan
tidak buka posisi baru.

Logic:
1. Setiap tick (5 menit), fetch candle 5m + 4H
2. Detect regime dari 4H
3. Jika RANGING → jalankan grid logic (buy low, sell high)
4. Jika TRENDING → hold, jangan trade
5. Persist state (grid levels, positions)
"""

from __future__ import annotations

import asyncio
import csv
import logging
import math
import os
import signal
import sys
import time
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import aiohttp

from src.backtest.costs import CostModel
from src.config import Settings
from src.data.ohlcv import OHLCVClient
from src.data.regime_detector import MarketRegime, detect_regime
from src.infra.telegram import TelegramNotifier
from src.models import Candle

logger = logging.getLogger("grid.runner")

# AUDIT-FIX: 11 — Move dynamic imports to top level with availability flags
_TOP_DETECTOR_AVAILABLE = False
_BOTTOM_DETECTOR_AVAILABLE = False

try:
    from src.top_detector.shared_state import get_grid_action as _get_top_grid_action, is_state_stale as _is_top_state_stale
    _TOP_DETECTOR_AVAILABLE = True
except Exception:
    pass

try:
    from src.bottom_detector.shared_state import get_grid_action as _get_bottom_grid_action, is_state_stale as _is_bottom_state_stale
    _BOTTOM_DETECTOR_AVAILABLE = True
except Exception:
    pass


@dataclass
class GridLevel:
    """Single grid level."""
    price: float
    side: str  # "buy" or "sell"
    filled: bool = False
    fill_price: float = 0.0
    fill_ts: int = 0


@dataclass
class GridState:
    """Persistent grid state."""
    center_price: float = 0.0
    levels: List[GridLevel] = field(default_factory=list)
    eth_balance: float = 0.0
    usdc_balance: float = 0.0
    start_eth: float = 0.0
    start_usdc: float = 0.0
    total_trades: int = 0
    total_profit_usdc: float = 0.0
    is_active: bool = False
    last_regime: str = ""
    updated_at: str = ""
    # Safety features (fund protection)
    emergency_stopped: bool = False
    emergency_trigger_price: float = 0.0
    # AUDIT-FIX: 8 — Track weighted average cost basis for correct PnL
    eth_total_cost: float = 0.0  # total USDC spent acquiring ETH

    def equity_usd(self, price: float) -> float:
        return self.eth_balance * price + self.usdc_balance


@dataclass
class GridRunnerOptions:
    state_path: Path
    log_path: Path
    poll_seconds: float = 300.0  # 5 minutes
    grid_size_pct: float = 2.0   # Wide config (backtest +177.52%)
    num_grids: int = 6           # Wide config: 6 levels each side
    order_size_pct: float = 0.15  # Wide config: 15% per grid
    start_eth: float = 0.0
    start_usdc: float = 4000.0   # Wide config: $4000 capital
    # Safety parameters (fund protection)
    inventory_cap_pct: float = 60.0  # Max % of equity in ETH (stop buying if exceeded)
    max_at_risk_pct: float = 50.0    # Max % of equity at risk in grid orders
    emergency_stop_pct: float = 15.0  # Deactivate if price drops >X% from center


def _build_grid(center: float, size_pct: float, num: int) -> List[GridLevel]:
    """Build symmetric grid around center price."""
    levels = []
    step = center * size_pct / 100.0
    for i in range(1, num + 1):
        levels.append(GridLevel(price=center - i * step, side="buy"))
        levels.append(GridLevel(price=center + i * step, side="sell"))
    levels.sort(key=lambda l: l.price)
    return levels


def _mirror_level(state: GridState, filled_price: float, side: str, grid_size_pct: float) -> None:
    """After a level fills, mirror it to the opposite side one grid step away."""
    step = filled_price * grid_size_pct / 100.0
    if side == "buy":
        # After buy fills, place sell one step above
        new_price = filled_price + step
        new_side = "sell"
    else:
        # After sell fills, place buy one step below
        new_price = filled_price - step
        new_side = "buy"
    
    # Check if similar level already exists (unfilled)
    for lv in state.levels:
        if lv.side == new_side and not lv.filled and abs(lv.price - new_price) < step * 0.1:
            return  # Level already exists
    
    state.levels.append(GridLevel(price=new_price, side=new_side))
    state.levels.sort(key=lambda l: l.price)
    logger.info("Grid mirrored: new %s level at $%.2f (from %s @ $%.2f)",
                new_side.upper(), new_price, side.upper(), filled_price)


def _log_trade(log_path: Path, **kwargs) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not log_path.exists() or log_path.stat().st_size == 0
    with log_path.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["ts_utc", "action", "price", "amount", "usdc_delta",
                        "eth_balance", "usdc_balance", "equity_usd", "profit"])
        w.writerow([
            kwargs.get("ts_utc", ""),
            kwargs.get("action", ""),
            f"{kwargs.get('price', 0):.4f}",
            f"{kwargs.get('amount', 0):.6f}",
            f"{kwargs.get('usdc_delta', 0):+.2f}",
            f"{kwargs.get('eth_balance', 0):.6f}",
            f"{kwargs.get('usdc_balance', 0):.2f}",
            f"{kwargs.get('equity_usd', 0):.2f}",
            f"{kwargs.get('profit', 0):+.4f}",
        ])


def _save_state(path: Path, state: GridState) -> None:
    import json
    path.parent.mkdir(parents=True, exist_ok=True)
    state.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    data = {
        "center_price": state.center_price,
        "eth_balance": state.eth_balance,
        "usdc_balance": state.usdc_balance,
        "start_eth": state.start_eth,
        "start_usdc": state.start_usdc,
        "total_trades": state.total_trades,
        "total_profit_usdc": state.total_profit_usdc,
        "is_active": state.is_active,
        "last_regime": state.last_regime,
        "updated_at": state.updated_at,
        "emergency_stopped": state.emergency_stopped,
        "emergency_trigger_price": state.emergency_trigger_price,
        "eth_total_cost": state.eth_total_cost,
        "levels": [
            {"price": l.price, "side": l.side, "filled": l.filled,
             "fill_price": l.fill_price, "fill_ts": l.fill_ts}
            for l in state.levels
        ],
    }
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _load_state(path: Path) -> Optional[GridState]:
    import json
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        state = GridState(
            center_price=data.get("center_price", 0),
            eth_balance=data.get("eth_balance", 0),
            usdc_balance=data.get("usdc_balance", 0),
            start_eth=data.get("start_eth", 0),
            start_usdc=data.get("start_usdc", 0),
            total_trades=data.get("total_trades", 0),
            total_profit_usdc=data.get("total_profit_usdc", 0),
            is_active=data.get("is_active", False),
            last_regime=data.get("last_regime", ""),
            updated_at=data.get("updated_at", ""),
            emergency_stopped=data.get("emergency_stopped", False),
            emergency_trigger_price=data.get("emergency_trigger_price", 0.0),
        )
        for lv in data.get("levels", []):
            state.levels.append(GridLevel(
                price=lv["price"], side=lv["side"], filled=lv.get("filled", False),
                fill_price=lv.get("fill_price", 0), fill_ts=lv.get("fill_ts", 0),
            ))
        return state
    except Exception:
        return None


async def _tick(
    session: aiohttp.ClientSession,
    settings: Settings,
    state: GridState,
    costs: CostModel,
    opts: GridRunnerOptions,
    tg: Optional[TelegramNotifier] = None,
) -> None:
    """Single grid tick: check regime, execute grid fills."""
    client = OHLCVClient(
        session, settings.pool_address,
        settings.ohlcv_provider, settings.dexscreener_pair_url,
    )

    # Fetch 5m for current price + 4H for regime
    candles_5m = await client.get("5m", limit=50)
    candles_4h = await client.get("4h", limit=220)

    if not candles_5m or not candles_4h:
        logger.warning("Cannot fetch candles")
        return

    price = float(candles_5m[-1].close)
    # AUDIT-FIX: 14 — Validate price
    if not math.isfinite(price) or price <= 0:
        logger.critical("Invalid price %s, skipping tick", price)
        return

    # Detect regime
    regime = detect_regime(candles_4h)
    regime_str = regime.value if regime else "unknown"

    # Regime changed? (just log + update state)
    if regime_str != state.last_regime:
        logger.info("Grid regime: %s → %s", state.last_regime or "?", regime_str)
        state.last_regime = regime_str

    # Patch 2026-06-16 (v2 — bugfix): activation block DIPINDAHKAN keluar dari
    # regime-change check, supaya aktivasi jalan setiap tick (tidak hanya saat
    # regime berubah). Patch v1 salah taruh di dalam if regime_str != state.last_regime,
    # jadi kalau regime sudah weak_bear dan tetap weak_bear, activation tidak dipanggil.
    if regime in (MarketRegime.RANGING, MarketRegime.WEAK_BEAR):
        if not state.is_active:
            # Activate grid
            state.is_active = True
            state.center_price = price
            state.levels = _build_grid(price, opts.grid_size_pct, opts.num_grids)
            logger.info("GRID ACTIVATED at $%.2f (%d levels)", price, len(state.levels))
            if tg and tg._enabled:
                await tg.info(session,
                    f"📊 Grid Bot ACTIVATED\n"
                    f"Regime: {regime_str}\n"
                    f"Center: ${price:.2f}\n"
                    f"Grid: {opts.grid_size_pct}% × {opts.num_grids} levels")
    else:
        if state.is_active:
            # Deactivate grid (trending market)
            state.is_active = False
            logger.info("GRID PAUSED (regime=%s)", regime_str)
            if tg and tg._enabled:
                await tg.info(session,
                    f"⏸️ Grid Bot PAUSED\n"
                    f"Regime: {regime_str}\n"
                    f"Trades so far: {state.total_trades}\n"
                    f"Profit: ${state.total_profit_usdc:+.2f}")

    # If not active, just log and return
    if not state.is_active:
        logger.debug("Grid inactive (regime=%s) | px=$%.2f", regime_str, price)
        _save_state(opts.state_path, state)
        return

    # ── Top detector shared state check ───────────────────────────────
    # Read top detector warnings and react: shrink/pause/stop grid.
    _top_grid_action: str = "normal"
    if _TOP_DETECTOR_AVAILABLE:
        _top_grid_action = _get_top_grid_action("ETH")
        if _is_top_state_stale(max_age_minutes=30):
            logger.debug(
                "Top detector state stale (>30 min) — proceeding without top filter"
            )
            _top_grid_action = "normal"

        if _top_grid_action == "stop":
            # Critical: deactivate grid entirely
            if state.is_active:
                state.is_active = False
                logger.info(
                    "GRID STOPPED by top detector (critical top signal)"
                )
                if tg and tg._enabled:
                    await tg.info(session,
                        f"🛑 Grid Bot STOPPED by Top Detector\n"
                        f"Top signal: CRITICAL\n"
                        f"Action: Grid deactivated, no new orders\n"
                        f"Trades: {state.total_trades} | Profit: ${state.total_profit_usdc:+.2f}")
            _save_state(opts.state_path, state)
            return

        if _top_grid_action == "pause":
            # Warning: don't execute any new buys this tick
            logger.info(
                "Grid BUY paused by top detector (warning top signal)"
            )

    elif not _TOP_DETECTOR_AVAILABLE:
        logger.debug("Top detector shared state unavailable for grid")

    # ── Bottom detector shared state check ────────────────────────────
    # Read bottom detector signals: if strong bottom detected, consider
    # activating grid even if regime paused it (bottom = good time to grid).
    _bottom_grid_action: str = "normal"
    if _BOTTOM_DETECTOR_AVAILABLE:
        _bottom_grid_action = _get_bottom_grid_action("ETH")
        if _is_bottom_state_stale(max_age_minutes=30):
            logger.debug(
                "Bottom detector state stale (>30 min) — ignoring bottom signal for grid"
            )
            _bottom_grid_action = "normal"

        if _bottom_grid_action == "activate":
            # Strong bottom: if grid is paused due to regime, consider activating
            if not state.is_active:
                state.is_active = True
                state.center_price = price
                state.levels = _build_grid(price, opts.grid_size_pct, opts.num_grids)
                logger.info(
                    "GRID ACTIVATED by bottom detector (strong bottom signal) at $%.2f",
                    price,
                )
                if tg and tg._enabled:
                    await tg.info(session,
                        f"📊 Grid Bot ACTIVATED by Bottom Detector\n"
                        f"Signal: STRONG BOTTOM\n"
                        f"Center: ${price:.2f}\n"
                        f"Grid: {opts.grid_size_pct}% × {opts.num_grids} levels")
        elif _bottom_grid_action == "expand":
            logger.info(
                "Bottom detector: expand — bottom signal confirms grid is safe"
            )

    elif not _BOTTOM_DETECTOR_AVAILABLE:
        logger.debug("Bottom detector shared state unavailable for grid")

    # Check if price moved too far from center (rebalance)
    dist_from_center = abs(price - state.center_price) / state.center_price * 100
    if dist_from_center > 5.0:
        # Rebalance: rebuild grid around new price
        state.center_price = price
        state.levels = _build_grid(price, opts.grid_size_pct, opts.num_grids)
        logger.info("Grid REBALANCED at $%.2f (moved %.1f%% from center)", price, dist_from_center)

    # ── SAFETY CHECKS (fund protection) ───────────────────────────────────
    equity = state.equity_usd(price)
    
    # 1. Emergency stop check: if already triggered, don't trade
    if state.emergency_stopped:
        logger.warning("Grid EMERGENCY STOPPED at $%.2f (triggered at $%.2f) | NO TRADING",
                       price, state.emergency_trigger_price)
        _save_state(opts.state_path, state)
        return
    
    # AUDIT-FIX: 4,1 — Defensive guard + bidirectional emergency stop
    if state.center_price <= 0:
        logger.critical("Invalid center_price %.2f, deactivating grid", state.center_price)
        state.is_active = False
        _save_state(opts.state_path, state)
        return
    # Bidirectional emergency stop (upside + downside)
    if state.is_active:
        price_deviation_pct = abs(price - state.center_price) / state.center_price * 100
        if price_deviation_pct > opts.emergency_stop_pct:
            state.emergency_stopped = True
            state.emergency_trigger_price = price
            state.is_active = False
            logger.critical(
                "GRID EMERGENCY STOP triggered! Price moved %.1f%% from center ($%.2f → $%.2f). "
                "Grid deactivated. Manual intervention required.",
                price_deviation_pct, state.center_price, price
            )
            if tg and tg._enabled:
                await tg.info(session,
                    f"🚨 GRID EMERGENCY STOP\n"
                    f"Price moved {price_deviation_pct:.1f}% from center\n"
                    f"{state.center_price:.2f} → {price:.2f}\n"
                    f"Grid DEACTIVATED. Manual reset required.")
            _save_state(opts.state_path, state)
            return
    
    # Execute grid fills
    order_size_usd = equity * opts.order_size_pct
    ts_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
    executed_this_tick = 0

    for level in state.levels:
        if level.filled:
            continue

        # AUDIT-FIX: 8 — Recompute inventory cap inside loop after each trade
        equity = state.equity_usd(price)
        eth_pct_of_equity = (state.eth_balance * price / equity * 100) if equity > 0 else 0
        inventory_cap_hit = eth_pct_of_equity > opts.inventory_cap_pct

        if level.side == "buy" and price <= level.price:
            # Top detector: block buys if paused or shrink (only allow sells)
            if _top_grid_action in ("pause", "shrink"):
                logger.debug(
                    "Grid BUY blocked at $%.2f (top detector: %s)",
                    level.price, _top_grid_action,
                )
                continue
            
            # AUDIT-FIX: 8 — Inventory cap check inside loop
            if inventory_cap_hit:
                logger.debug(
                    "Grid BUY blocked at $%.2f (inventory cap: %.1f%% ETH)",
                    level.price, eth_pct_of_equity,
                )
                continue
            


            # Price hit buy level
            if state.usdc_balance >= order_size_usd:
                eth_amount = costs.buy_eth_out(order_size_usd, price)
                if eth_amount > 0:
                    gas = costs.gas_usd_per_swap
                    state.usdc_balance -= (order_size_usd + gas)
                    state.eth_balance += eth_amount
                    # AUDIT-FIX: 8 — Track cost basis
                    state.eth_total_cost += order_size_usd + gas
                    level.filled = True
                    level.fill_price = price
                    level.fill_ts = int(time.time())
                    state.total_trades += 1
                    executed_this_tick += 1
                    _log_trade(opts.log_path, ts_utc=ts_utc, action="BUY",
                               price=price, amount=eth_amount,
                               usdc_delta=-order_size_usd,
                               eth_balance=state.eth_balance,
                               usdc_balance=state.usdc_balance,
                               equity_usd=state.equity_usd(price), profit=0)
                    logger.info("[GRID] BUY %.4f ETH @ $%.2f (level $%.2f)",
                                eth_amount, price, level.price)
                    # Replenish: mirror buy to sell one step above
                    _mirror_level(state, price, "buy", opts.grid_size_pct)

        elif level.side == "sell" and price >= level.price:
            # SAFETY: Top detector 'shrink' blocks sells to prevent inventory distribution
            if _top_grid_action == "shrink":
                logger.debug(
                    "Grid SELL blocked at $%.2f (top detector: shrink - reducing exposure)",
                    level.price,
                )
                continue
            
            # Price hit sell level — sell ETH we bought at lower levels
            eth_to_sell = order_size_usd / price
            if state.eth_balance >= eth_to_sell:
                proceeds = costs.sell_usdc_out(eth_to_sell, price)
                gas = costs.gas_usd_per_swap
                if proceeds > gas:
                    # AUDIT-FIX: 5 — Weighted average cost basis for realized PnL
                    if state.eth_balance > 0:
                        cost_basis = state.eth_total_cost / state.eth_balance
                    else:
                        cost_basis = price
                    profit = (price - cost_basis) * eth_to_sell
                    # Reduce total cost proportionally
                    state.eth_total_cost -= cost_basis * eth_to_sell
                    if state.eth_total_cost < 0:
                        state.eth_total_cost = 0.0

                    state.eth_balance -= eth_to_sell
                    state.usdc_balance += proceeds - gas
                    level.filled = True
                    level.fill_price = price
                    level.fill_ts = int(time.time())
                    state.total_trades += 1
                    state.total_profit_usdc += profit
                    executed_this_tick += 1
                    _log_trade(opts.log_path, ts_utc=ts_utc, action="SELL",
                               price=price, amount=eth_to_sell,
                               usdc_delta=proceeds - gas,
                               eth_balance=state.eth_balance,
                               usdc_balance=state.usdc_balance,
                               equity_usd=state.equity_usd(price), profit=profit)
                    logger.info("[GRID] SELL %.4f ETH @ $%.2f (profit $%.2f)",
                                eth_to_sell, price, profit)
                    # Replenish: mirror sell to buy one step below
                    _mirror_level(state, price, "sell", opts.grid_size_pct)

    if executed_this_tick > 0 and tg and tg._enabled:
        await tg.info(session,
            f"📊 Grid: {executed_this_tick} fills | "
            f"total={state.total_trades} | profit=${state.total_profit_usdc:+.2f}\n"
            f"Balance: {state.eth_balance:.4f} ETH + ${state.usdc_balance:.2f}")

    _save_state(opts.state_path, state)
    logger.info(
        "grid | px=$%.2f | regime=%s | active=%s | trades=%d | profit=$%.2f",
        price, regime_str, state.is_active, state.total_trades, state.total_profit_usdc,
    )


async def run_loop(settings: Settings, opts: GridRunnerOptions) -> None:
    """Main grid trading loop."""
    # AUDIT-FIX: 13 — Clamp minimum poll interval
    if opts.poll_seconds < 10.0:
        logger.info("Poll interval %.1fs clamped to minimum 10s", opts.poll_seconds)
        opts.poll_seconds = 10.0

    costs = CostModel.from_settings(settings)
    state = _load_state(opts.state_path) or GridState(
        eth_balance=opts.start_eth,
        usdc_balance=opts.start_usdc,
        start_eth=opts.start_eth,
        start_usdc=opts.start_usdc,
    )

    tg = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)

    logger.info(
        "Grid bot dimulai | poll=%ss | grid=%s%% × %d | state=%s",
        opts.poll_seconds, opts.grid_size_pct, opts.num_grids, opts.state_path,
    )

    stop = asyncio.Event()

    def _ask_stop(*_):
        stop.set()

    loop = asyncio.get_running_loop()
    # AUDIT-FIX: 13 — Windows fallback
    if sys.platform == "win32":
        signal.signal(signal.SIGINT, lambda s, f: _ask_stop())
    else:
        for sig_name in ("SIGINT", "SIGTERM"):
            sig = getattr(signal, sig_name, None)
            if sig is None:
                continue
            with suppress(NotImplementedError):
                loop.add_signal_handler(sig, _ask_stop)

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        if tg._enabled:
            await tg.info(session, f"Grid bot started (regime-gated, poll={opts.poll_seconds:.0f}s)")
        while not stop.is_set():
            try:
                await _tick(session, settings, state, costs, opts, tg=tg)
            except Exception as e:
                logger.exception("Grid tick error: %s", e)
            try:
                await asyncio.wait_for(stop.wait(), timeout=opts.poll_seconds)
            except asyncio.TimeoutError:
                pass

    _save_state(opts.state_path, state)
    logger.info("Grid bot stopped. Trades=%d Profit=$%.2f",
                state.total_trades, state.total_profit_usdc)
