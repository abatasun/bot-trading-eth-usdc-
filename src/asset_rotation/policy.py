"""Policy evaluation for asset rotation bot — PURE FUNCTION."""

from __future__ import annotations

from .config import ARConfig
from .models import AssetStrength, PortfolioState, RotationDecision


def evaluate(
    scores: dict[str, AssetStrength],
    state: PortfolioState,
    config: ARConfig,
    now_ts: int,
) -> RotationDecision:
    """Evaluate the portfolio and decide on rotation actions.

    Parameters
    ----------
    scores : dict[str, AssetStrength]
        Asset strength scores keyed by symbol.
    state : PortfolioState
        Current portfolio state.
    config : ARConfig
        Configuration object.
    now_ts : int
        Current Unix timestamp in seconds.

    Returns
    -------
    RotationDecision
        The rotation decision to execute.
    """
    if not scores:
        return RotationDecision(action="HOLD", reason="No scores available")

    # Find top asset (rank == 1)
    top_asset = min(scores.values(), key=lambda s: s.rank)
    top_symbol = top_asset.symbol
    top_score = top_asset.composite_score

    # Compute equity
    equity = state.cash_usd
    for sym, amount in state.holdings.items():
        if sym in scores:
            equity += amount * scores[sym].price

    # Check cooldown
    if state.last_eval_timestamp is not None:
        cooldown_seconds = config.cooldown_minutes * 60
        if (now_ts - state.last_eval_timestamp) < cooldown_seconds:
            return RotationDecision(
                action="HOLD",
                reason=f"Cooldown active: {(now_ts - state.last_eval_timestamp):.0f}s elapsed",
                scores={sym: s.composite_score for sym, s in scores.items()},
            )

    # Check emergency drawdown
    if state.equity_peak_usd > 0:
        dd_threshold = state.equity_peak_usd * (1 - config.emergency_dd_pct / 100)
        if equity < dd_threshold:
            return RotationDecision(
                action="HOLD",
                reason=f"Emergency drawdown: equity {equity:.2f} < threshold {dd_threshold:.2f}",
                scores={sym: s.composite_score for sym, s in scores.items()},
            )

    # Find weakest held asset
    held_assets = [sym for sym in state.holdings if sym in scores and state.holdings[sym] > 0]
    weakest_sym = None
    weakest_score = 1.0
    if held_assets:
        for sym in held_assets:
            if scores[sym].composite_score < weakest_score:
                weakest_score = scores[sym].composite_score
                weakest_sym = sym

    # Check if top asset is already overweight
    top_holding_value = state.holdings.get(top_symbol, 0.0) * top_asset.price
    top_weight = top_holding_value / equity if equity > 0 else 0.0

    if top_score >= config.rotation_threshold:
        # Rotation candidate
        if top_symbol in state.holdings and top_weight >= 0.30:  # patch 2026-06-17: 0.20 → 0.30 (less restrictive, avoid stuck)
            return RotationDecision(
                action="HOLD",
                reason=f"Top asset {top_symbol} already overweight at {top_weight:.1%}",
                scores={sym: s.composite_score for sym, s in scores.items()},
            )
        else:
            # ROTATE_IN
            tranche = equity * config.tranche_pct
            return RotationDecision(
                action="ROTATE_IN",
                from_symbol=weakest_sym or "USDC",
                to_symbol=top_symbol,
                tranche_amount_usd=tranche,
                reason=f"Rotate into {top_symbol} (score={top_score:.3f}, rank={top_asset.rank})",
                scores={sym: s.composite_score for sym, s in scores.items()},
            )

    # Check for weak held assets to rotate out
    for sym in held_assets:
        s = scores[sym]
        if s.composite_score < config.exit_threshold and s.rank >= 4:
            holding_value = state.holdings[sym] * s.price
            sell_tranche = holding_value * config.tranche_pct
            return RotationDecision(
                action="ROTATE_OUT",
                from_symbol=sym,
                to_symbol="USDC",
                tranche_amount_usd=sell_tranche,
                reason=f"Rotate out {sym} (score={s.composite_score:.3f}, rank={s.rank})",
                scores={sym: sc.composite_score for sym, sc in scores.items()},
            )

    return RotationDecision(
        action="HOLD",
        reason="No rotation criteria met",
        scores={sym: s.composite_score for sym, s in scores.items()},
    )