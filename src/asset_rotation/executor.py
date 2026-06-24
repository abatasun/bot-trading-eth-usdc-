"""Executor for asset rotation bot — PURE FUNCTION."""

from __future__ import annotations

import csv
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import ARConfig
from .models import PortfolioState, RotationDecision

logger = logging.getLogger(__name__)

# Patch 2026-06-21: trade history logging
TRADES_LOG = Path("logs") / "asset_rotation_trades.csv"
TRADES_HEADERS = [
    "timestamp_utc", "action", "from_symbol", "to_symbol",
    "from_qty", "to_qty", "from_price", "to_price",
    "from_value_usd", "to_value_usd", "fee_usd",
    "cash_after", "equity_after",
]


def _log_trade(
    action, from_symbol, to_symbol,
    from_qty, to_qty, from_price, to_price,
    from_value, to_value, fee,
    cash_after, equity_after,
):
    """Append trade ke CSV log untuk audit trail."""
    try:
        TRADES_LOG.parent.mkdir(parents=True, exist_ok=True)
        new_file = not TRADES_LOG.exists()
        with TRADES_LOG.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new_file:
                w.writerow(TRADES_HEADERS)
            w.writerow([
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
                action, from_symbol, to_symbol,
                f"{from_qty:.6f}", f"{to_qty:.6f}",
                f"{from_price:.6f}", f"{to_price:.6f}",
                f"{from_value:.2f}", f"{to_value:.2f}", f"{fee:.2f}",
                f"{cash_after:.2f}", f"{equity_after:.2f}",
            ])
    except Exception as e:
        logging.getLogger(__name__).warning(f"Trade log failed: {e}")


def execute(
    decision: RotationDecision,
    state: PortfolioState,
    prices: dict[str, float],
    config: ARConfig,
) -> PortfolioState:
    """Execute a rotation decision and return updated portfolio state.

    Parameters
    ----------
    decision : RotationDecision
        The rotation decision to execute.
    state : PortfolioState
        Current portfolio state.
    prices : dict[str, float]
        Current prices keyed by symbol.
    config : ARConfig
        Configuration object.

    Returns
    -------
    PortfolioState
        Updated portfolio state.
    """
    new_state = PortfolioState(
        version=state.version + 1,
        cash_usd=state.cash_usd,
        holdings=dict(state.holdings),
        equity_peak_usd=state.equity_peak_usd,
        last_eval_timestamp=state.last_eval_timestamp,
        updated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )

    # Compute equity
    equity = new_state.cash_usd
    for sym, amount in new_state.holdings.items():
        price = prices.get(sym, 0.0)
        equity += amount * price

    # Patch 2026-06-22: SL protection - exit if holding drops 10% below entry
    # INDEPENDENT dari rotation logic - rotation handles relative scores,
    # ini handle absolute price drop untuk protection dari catastrophic loss.
    SL_PCT = 0.10
    sl_triggered = []
    for sym, qty in list(new_state.holdings.items()):
        entry_price = state.entry_prices.get(sym)
        current_price = prices.get(sym, 0)
        if entry_price and current_price and current_price <= entry_price * (1 - SL_PCT):
            sell_value = qty * current_price * (1 - config.estimated_cost_pct / 100.0)
            new_state.holdings.pop(sym)
            new_state.entry_prices.pop(sym, None)
            new_state.cash_usd += sell_value
            sl_triggered.append(sym)
            logger.warning(
                "SL triggered for %s: entry=$%.2f current=$%.2f (%.1f%% loss) - sold %.6f for $%.2f",
                sym, entry_price, current_price,
                (current_price / entry_price - 1) * 100,
                qty, sell_value,
            )

    if sl_triggered:
        # SL triggered BEFORE rotation logic runs, skip rotation this tick
        return new_state

    if decision.action == "ROTATE_IN":
        # Patch 2026-06-22: cap tranche at available cash
        # Tanpa ini, tranche (25% of equity) selalu > cash karena cash kecil
        # Padahal alts dalam holdings bernilai besar, sehingga cost selalu insufficient
        tranche = min(decision.tranche_amount_usd, new_state.cash_usd * 0.95)
        to_symbol = decision.to_symbol
        from_symbol = decision.from_symbol
        cost_pct = config.estimated_cost_pct / 100.0

        # Sell from_symbol if it's held, otherwise use cash
        if from_symbol != "USDC" and from_symbol in new_state.holdings and new_state.holdings[from_symbol] > 0:
            # Sell 25% of the from_symbol holding
            from_price = prices.get(from_symbol, 0.0)
            if from_price <= 0:
                raise ValueError(f"Missing price for {from_symbol}")
            from_amount = new_state.holdings[from_symbol]
            sell_amount = from_amount * config.tranche_pct
            sell_proceeds = sell_amount * from_price * (1 - cost_pct)
            new_state.holdings[from_symbol] -= sell_amount
            if new_state.holdings[from_symbol] < 1e-9:
                del new_state.holdings[from_symbol]
            new_state.cash_usd += sell_proceeds
        elif from_symbol == "USDC":
            # Use cash directly
            pass
        else:
            # from_symbol not held, use cash
            pass

        # Buy to_symbol
        to_price = prices.get(to_symbol, 0.0)
        if to_price <= 0:
            raise ValueError(f"Missing price for {to_symbol}")

        cost = tranche * (1 - cost_pct)
        if cost > new_state.cash_usd:
            # Patch 2026-06-17: jangan crash, log warning dan skip trade
            # Equity (cash+holdings) bisa lebih besar dari cash karena ada alt coins
            # Tranche dihitung dari equity, tapi cost pakai cash. Jika cash < tranche,
            # kita skip trade ini dan HOLD.
            logger.warning(
                "ROTATE_IN skipped: insufficient cash (need %.2f, have %.2f) — holding USDC",
                cost, new_state.cash_usd,
            )
            return new_state
        buy_amount = cost / to_price
        new_state.cash_usd -= cost
        old_qty = new_state.holdings.get(to_symbol, 0.0)
        new_state.holdings[to_symbol] = old_qty + buy_amount
        # Patch 2026-06-21: track weighted-average entry price
        old_avg = new_state.entry_prices.get(to_symbol)
        if old_avg is not None and old_qty > 0:
            # Weighted average: (old_qty * old_price + new_qty * new_price) / total
            new_state.entry_prices[to_symbol] = (
                old_qty * old_avg + buy_amount * to_price
            ) / (old_qty + buy_amount)
        else:
            # First buy for this asset
            new_state.entry_prices[to_symbol] = to_price

        # Patch 2026-06-21: log trade ini ke CSV
        buy_value = buy_amount * to_price
        fee_paid = cost - buy_value
        equity_now = new_state.cash_usd + sum(
            qty * prices.get(s, 0) for s, qty in new_state.holdings.items()
        )
        from_qty_used = sell_amount if (from_symbol != "USDC" and from_symbol in state.holdings) else 0.0
        from_value_used = from_qty_used * prices.get(from_symbol, 0) if from_symbol != "USDC" else 0.0
        _log_trade(
            "ROTATE_IN", from_symbol, to_symbol,
            from_qty_used, buy_amount,
            prices.get(from_symbol, 0) if from_symbol != "USDC" else 0.0,
            to_price,
            from_value_used, buy_value, fee_paid,
            new_state.cash_usd, equity_now,
        )

    elif decision.action == "ROTATE_OUT":
        from_symbol = decision.from_symbol
        if from_symbol not in new_state.holdings or new_state.holdings[from_symbol] <= 0:
            # Nothing to sell, just return
            return new_state

        from_price = prices.get(from_symbol, 0.0)
        if from_price <= 0:
            raise ValueError(f"Missing price for {from_symbol}")

        cost_pct = config.estimated_cost_pct / 100.0
        from_amount = new_state.holdings[from_symbol]
        sell_amount = from_amount * config.tranche_pct
        proceeds = sell_amount * from_price * (1 - cost_pct)

        new_state.holdings[from_symbol] -= sell_amount
        if new_state.holdings[from_symbol] < 1e-9:
            del new_state.holdings[from_symbol]
            # Patch 2026-06-21: cleanup entry_price saat posisi habis
            new_state.entry_prices.pop(from_symbol, None)
        new_state.cash_usd += proceeds

        # Patch 2026-06-21: log trade ini ke CSV
        sell_value = sell_amount * from_price
        fee_paid = sell_value - proceeds
        equity_now = new_state.cash_usd + sum(
            qty * prices.get(s, 0) for s, qty in new_state.holdings.items()
        )
        _log_trade(
            "ROTATE_OUT", from_symbol, "USDC",
            sell_amount, 0.0,
            from_price, 0.0,
            sell_value, 0.0, fee_paid,
            new_state.cash_usd, equity_now,
        )

    # Update equity peak
    equity = new_state.cash_usd
    for sym, amount in new_state.holdings.items():
        price = prices.get(sym, 0.0)
        equity += amount * price

    if equity > new_state.equity_peak_usd:
        new_state.equity_peak_usd = equity

    # Patch 2026-06-21: update last_eval_timestamp ke current Unix timestamp
    # Sebelumnya hanya copy dari state (yang null = null terus)
    new_state.last_eval_timestamp = int(time.time())

    return new_state