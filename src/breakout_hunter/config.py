"""Breakout Hunter configuration."""

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class BreakoutHunterConfig:
    """Configuration for the Breakout Hunter bot.

    Defaults are tuned for ETHUSDT 1H paper trading.
    All timing parameters are in seconds; rates are fractions.
    """

    # ── Capital & sizing ────────────────────────────────────────────────
    capital_usd: float = 6_000.0
    trade_size_pct: float = 0.33  # fraction of capital per trade
    fee_pct: float = 0.001  # 0.1% per trade

    # ── Strategy: entry ─────────────────────────────────────────────────
    # Lookback bars to find pivot high
    pivot_lookback: int = 4
    # Volume must exceed this multiple of its moving average
    volume_ma_period: int = 20
    volume_spike_mult: float = 1.5
    # RSI(14) must be above this to confirm momentum
    rsi_period: int = 14
    rsi_entry_threshold: float = 55.0

    # ── Strategy: stop / target ─────────────────────────────────────────
    atr_period: int = 14
    stop_loss_atr_mult: float = 1.0  # patch 2026-06-21: tightened 1.5 → 1.0 (cut loss faster)
    tp1_pct: float = 0.02  # patch 2026-06-21: tightened 3% → 2% (capture profit earlier)
    trailing_atr_mult: float = 1.5  # patch 2026-06-21: tightened 2.0 → 1.5 (lock profit tighter)

    # ── Time limits ─────────────────────────────────────────────────────
    # Auto-close after this many seconds if still open
    max_hold_seconds: int = 48 * 3600  # 48 hours
    # Minimum seconds between the end of one trade and the next entry
    cooldown_seconds: int = 4 * 3600  # 4 hours

    # ── Execution ───────────────────────────────────────────────────────
    sleep_interval: int = 300  # seconds between ticks (5 min for 1H candles)

    # ── Paths ───────────────────────────────────────────────────────────
    state_file: Path = field(
        default_factory=lambda: Path("logs/breakout_hunter_state.json")
    )
    log_dir: Path = field(default_factory=lambda: Path("logs"))