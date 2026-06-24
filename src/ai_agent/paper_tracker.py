"""Paper Trading Tracker for the AI Agent.

Simulates trades based on agent decisions without real execution.
Tracks virtual portfolio, P&L, and performance metrics.

Outputs:
- logs/ai_agent_paper.csv — trade history
- logs/ai_agent_paper_state.json — current virtual portfolio state
"""

from __future__ import annotations

import csv
import json
import logging
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from src.ai_agent.models import DecisionOutput, TradeAction

logger = logging.getLogger("ai_agent.paper_tracker")

_PAPER_CSV_PATH = Path("logs/ai_agent_paper.csv")
_PAPER_STATE_PATH = Path("logs/ai_agent_paper_state.json")

_CSV_HEADER = [
    "timestamp",
    "action",
    "eth_price",
    "trade_size_pct",
    "trade_size_usd",
    "eth_amount",
    "confidence",
    "composite_score",
    "reasoning",
    "eth_balance_after",
    "usdc_balance_after",
    "portfolio_value_usd",
    "pnl_usd",
    "pnl_pct",
]


@dataclass
class PaperState:
    """Virtual portfolio state for paper trading."""

    # Starting capital
    initial_usdc: float = 1000.0

    # Current balances
    eth_balance: float = 0.0
    usdc_balance: float = 1000.0

    # Tracking
    total_trades: int = 0
    total_buys: int = 0
    total_sells: int = 0
    total_fees_usd: float = 0.0  # simulated swap fees (0.05%)

    # P&L
    peak_value_usd: float = 1000.0
    max_drawdown_pct: float = 0.0

    # Timestamps
    started_at: int = 0
    last_trade_ts: int = 0

    def portfolio_value(self, eth_price: float) -> float:
        """Calculate total portfolio value in USD."""
        return self.eth_balance * eth_price + self.usdc_balance

    def pnl_usd(self, eth_price: float) -> float:
        """Calculate unrealized P&L in USD."""
        return self.portfolio_value(eth_price) - self.initial_usdc

    def pnl_pct(self, eth_price: float) -> float:
        """Calculate P&L as percentage."""
        if self.initial_usdc <= 0:
            return 0.0
        return (self.pnl_usd(eth_price) / self.initial_usdc) * 100


class PaperTracker:
    """Track virtual trades from AI Agent decisions.

    Simulates a portfolio starting with a configurable USDC amount.
    Every buy/sell decision is "executed" virtually with:
    - 0.05% swap fee (Uniswap V3 Base pool fee)
    - No slippage (ideal execution)

    Usage:
        tracker = PaperTracker(initial_usdc=1000.0)
        tracker.process_decision(decision, eth_price=2500.0)
        print(tracker.summary(eth_price=2500.0))
    """

    def __init__(self, initial_usdc: float = 1000.0):
        """Initialize paper tracker.

        Args:
            initial_usdc: Starting virtual USDC balance.
        """
        self._state = self._load_state(initial_usdc)
        self._ensure_csv()

    def process_decision(self, decision: DecisionOutput, eth_price: float) -> Optional[str]:
        """Process an agent decision as a virtual trade.

        Args:
            decision: The agent's decision output.
            eth_price: Current ETH price in USD.

        Returns:
            Summary string if a trade was executed, None if hold.
        """
        if decision.action == TradeAction.HOLD:
            return None

        if decision.suppressed_by is not None:
            return None

        if eth_price <= 0:
            return None

        # Simulate the trade
        fee_rate = 0.0005  # 0.05% Uniswap V3 fee

        if decision.action == TradeAction.BUY:
            # Buy ETH with USDC
            usdc_to_spend = self._state.usdc_balance * (decision.recommended_size / 100.0)
            if usdc_to_spend < 1.0:
                return None

            fee_usd = usdc_to_spend * fee_rate
            usdc_after_fee = usdc_to_spend - fee_usd
            eth_received = usdc_after_fee / eth_price

            self._state.usdc_balance -= usdc_to_spend
            self._state.eth_balance += eth_received
            self._state.total_fees_usd += fee_usd
            self._state.total_buys += 1

            trade_msg = (
                f"📝 PAPER BUY: {eth_received:.6f} ETH @ ${eth_price:.2f} "
                f"(spent ${usdc_to_spend:.2f}, fee ${fee_usd:.4f})"
            )

        elif decision.action == TradeAction.SELL:
            # Sell ETH for USDC
            eth_to_sell = self._state.eth_balance * (decision.recommended_size / 100.0)
            if eth_to_sell < 0.0001:
                return None

            usdc_received_gross = eth_to_sell * eth_price
            fee_usd = usdc_received_gross * fee_rate
            usdc_received = usdc_received_gross - fee_usd

            self._state.eth_balance -= eth_to_sell
            self._state.usdc_balance += usdc_received
            self._state.total_fees_usd += fee_usd
            self._state.total_sells += 1

            trade_msg = (
                f"📝 PAPER SELL: {eth_to_sell:.6f} ETH @ ${eth_price:.2f} "
                f"(received ${usdc_received:.2f}, fee ${fee_usd:.4f})"
            )
        else:
            return None

        # Update tracking
        self._state.total_trades += 1
        self._state.last_trade_ts = int(time.time())

        # Update peak and drawdown
        current_value = self._state.portfolio_value(eth_price)
        if current_value > self._state.peak_value_usd:
            self._state.peak_value_usd = current_value
        drawdown = (
            (self._state.peak_value_usd - current_value) / self._state.peak_value_usd * 100
            if self._state.peak_value_usd > 0
            else 0.0
        )
        if drawdown > self._state.max_drawdown_pct:
            self._state.max_drawdown_pct = drawdown

        # Log to CSV
        self._append_csv(decision, eth_price)

        # Save state
        self._save_state()

        logger.info(trade_msg)
        return trade_msg

    def summary(self, eth_price: float) -> str:
        """Get formatted performance summary.

        Args:
            eth_price: Current ETH price for valuation.

        Returns:
            Multi-line summary string.
        """
        value = self._state.portfolio_value(eth_price)
        pnl = self._state.pnl_usd(eth_price)
        pnl_pct = self._state.pnl_pct(eth_price)
        days_running = (time.time() - self._state.started_at) / 86400 if self._state.started_at > 0 else 0

        # Compare with HODL (if we had bought ETH at start)
        hodl_eth = self._state.initial_usdc / eth_price if eth_price > 0 else 0
        # We can't know the starting price easily, so compare with just holding USDC
        hodl_usdc_value = self._state.initial_usdc  # holding USDC = no change

        lines = [
            "═" * 50,
            "  📊 AI Agent Paper Trading Summary",
            "═" * 50,
            f"  Running: {days_running:.1f} days",
            f"  Initial: ${self._state.initial_usdc:.2f} USDC",
            "",
            f"  Current Portfolio:",
            f"    ETH:  {self._state.eth_balance:.6f} (${self._state.eth_balance * eth_price:.2f})",
            f"    USDC: ${self._state.usdc_balance:.2f}",
            f"    Total: ${value:.2f}",
            "",
            f"  Performance:",
            f"    P&L: ${pnl:+.2f} ({pnl_pct:+.2f}%)",
            f"    vs HODL USDC: ${pnl:+.2f}",
            f"    Max Drawdown: {self._state.max_drawdown_pct:.2f}%",
            f"    Total Fees: ${self._state.total_fees_usd:.4f}",
            "",
            f"  Trades:",
            f"    Total: {self._state.total_trades}",
            f"    Buys: {self._state.total_buys}",
            f"    Sells: {self._state.total_sells}",
            "═" * 50,
        ]
        return "\n".join(lines)

    @property
    def state(self) -> PaperState:
        """Current paper trading state."""
        return self._state

    def _load_state(self, initial_usdc: float) -> PaperState:
        """Load state from file or create new."""
        if _PAPER_STATE_PATH.exists():
            try:
                with open(_PAPER_STATE_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                state = PaperState(**data)
                logger.info(
                    "Paper state loaded: $%.2f portfolio, %d trades",
                    state.usdc_balance + state.eth_balance * 2500,  # approx
                    state.total_trades,
                )
                return state
            except (json.JSONDecodeError, TypeError, KeyError) as e:
                logger.warning("Failed to load paper state: %s. Starting fresh.", e)

        state = PaperState(
            initial_usdc=initial_usdc,
            usdc_balance=initial_usdc,
            started_at=int(time.time()),
        )
        return state

    def _save_state(self) -> None:
        """Save state atomically to JSON file."""
        _PAPER_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp_fd, tmp_path = tempfile.mkstemp(
            suffix=".tmp", prefix="paper_state_", dir=str(_PAPER_STATE_PATH.parent)
        )
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                json.dump(asdict(self._state), f, indent=2)
            os.replace(tmp_path, str(_PAPER_STATE_PATH))
        except Exception:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise

    def _ensure_csv(self) -> None:
        """Create CSV file with header if it doesn't exist."""
        _PAPER_CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
        if not _PAPER_CSV_PATH.exists():
            with open(_PAPER_CSV_PATH, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(_CSV_HEADER)

    def _append_csv(self, decision: DecisionOutput, eth_price: float) -> None:
        """Append trade record to CSV."""
        value = self._state.portfolio_value(eth_price)
        pnl = self._state.pnl_usd(eth_price)
        pnl_pct = self._state.pnl_pct(eth_price)

        row = [
            int(time.time()),
            decision.action.value,
            f"{eth_price:.2f}",
            f"{decision.recommended_size:.2f}",
            f"{decision.recommended_size_usd:.2f}",
            f"{decision.recommended_size_usd / eth_price:.6f}" if eth_price > 0 else "0",
            f"{decision.confidence:.4f}",
            f"{decision.composite_score:.4f}",
            decision.reasoning[:100],
            f"{self._state.eth_balance:.6f}",
            f"{self._state.usdc_balance:.2f}",
            f"{value:.2f}",
            f"{pnl:.2f}",
            f"{pnl_pct:.2f}",
        ]

        with open(_PAPER_CSV_PATH, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(row)
