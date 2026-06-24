"""Risk Manager Agent module — portfolio-wide risk enforcement with audit trail.

Enforces allocation limits, daily loss limits, gas cost checks, trade frequency
anomaly detection, ETH reserve monitoring, and maintains an append-only audit trail.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiohttp
from pydantic import BaseModel

from src.mcp_agent.models import AuditEntry, RiskDecision, SignalPayload

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Additional models specific to risk agent
# ---------------------------------------------------------------------------


class DailySummary(BaseModel):
    """Daily summary report generated at 23:59 UTC."""

    date: str  # UTC ISO date (YYYY-MM-DD)
    total_trades: int = 0
    net_pnl_usdc: float = 0.0
    total_gas_eth: float = 0.0
    total_gas_usdc: float = 0.0
    signals_received: int = 0
    signals_acted_upon: int = 0
    allocation_pct: dict[str, float] = {}  # strategy -> percentage


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass
class RiskConfig:
    """Configuration for the RiskManagerAgent."""

    # Allocation limits per strategy (percentage of portfolio)
    allocation_limits: dict[str, float] = field(
        default_factory=lambda: {
            "accumulator": 0.60,
            "bottom_detector": 0.30,
            "rsi_divergence": 0.10,
        }
    )

    # Daily loss halt threshold (fraction of portfolio value at 00:00 UTC)
    daily_loss_threshold: float = 0.05

    # Gas cost maximum in USDC equivalent
    max_gas_usdc: float = 5.0

    # Trade frequency anomaly multiplier (current hour > multiplier * 7-day avg)
    frequency_anomaly_multiplier: float = 3.0

    # ETH reserve minimum for gas
    min_eth_reserve: float = 0.01

    # Audit trail file path
    audit_trail_file: Path = field(
        default_factory=lambda: Path("./logs/risk_audit.jsonl")
    )

    # Telegram alert config
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    @classmethod
    def from_env(cls) -> RiskConfig:
        """Load risk configuration from environment variables."""
        allocation_limits_raw = os.getenv("RISK_ALLOCATION_LIMITS", "")
        if allocation_limits_raw:
            try:
                allocation_limits = json.loads(allocation_limits_raw)
            except (json.JSONDecodeError, TypeError):
                allocation_limits = {
                    "accumulator": 0.60,
                    "bottom_detector": 0.30,
                    "rsi_divergence": 0.10,
                }
        else:
            allocation_limits = {
                "accumulator": 0.60,
                "bottom_detector": 0.30,
                "rsi_divergence": 0.10,
            }

        return cls(
            allocation_limits=allocation_limits,
            daily_loss_threshold=float(
                os.getenv("RISK_DAILY_LOSS_THRESHOLD", "0.05")
            ),
            max_gas_usdc=float(os.getenv("RISK_MAX_GAS_USDC", "5.0")),
            frequency_anomaly_multiplier=float(
                os.getenv("RISK_FREQUENCY_MULTIPLIER", "3.0")
            ),
            min_eth_reserve=float(
                os.getenv("RISK_MIN_ETH_RESERVE", "0.01")
            ),
            audit_trail_file=Path(
                os.getenv("RISK_AUDIT_FILE", "./logs/risk_audit.jsonl")
            ),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
        )


# ---------------------------------------------------------------------------
# RiskManagerAgent implementation
# ---------------------------------------------------------------------------


class RiskManagerAgent:
    """Autonomous risk control agent.

    Provides:
    - Trade confirmation with multi-check risk assessment
    - Per-strategy allocation limit enforcement
    - Daily loss halt (default 5% of portfolio value at 00:00 UTC)
    - Gas cost skip (default max 5 USDC equivalent)
    - Trade frequency anomaly detection (>3x 7-day average)
    - ETH reserve monitoring (halt below 0.01 ETH)
    - Halt/resume trading with audit trail
    - Daily summary generation at 23:59 UTC
    - Append-only JSONL audit trail
    """

    def __init__(self, config: RiskConfig | None = None) -> None:
        self._config = config or RiskConfig.from_env()

        # Trading halt state
        self._halted: bool = False
        self._halt_reason: str = ""
        self._halt_timestamp: str = ""

        # Portfolio tracking
        self._portfolio_value_at_midnight: float = 0.0
        self._cumulative_loss_today: float = 0.0
        self._current_allocations: dict[str, float] = {}  # strategy -> amount
        self._total_portfolio_value: float = 0.0

        # Trade frequency tracking: list of trade timestamps (epoch seconds)
        self._trade_timestamps: deque[float] = deque()

        # Daily summary accumulators
        self._daily_trades: int = 0
        self._daily_pnl: float = 0.0
        self._daily_gas_eth: float = 0.0
        self._daily_gas_usdc: float = 0.0
        self._daily_signals_received: int = 0
        self._daily_signals_acted: int = 0

        # ETH balance (updated externally or via wallet integration)
        self._eth_balance: float = 0.0

        # Current ETH/USDC price (updated externally)
        self._eth_price_usdc: float = 0.0

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def is_halted(self) -> bool:
        """True if trading is currently halted."""
        return self._halted

    @property
    def halt_reason(self) -> str:
        """Reason for the current trading halt, empty if not halted."""
        return self._halt_reason

    @property
    def config(self) -> RiskConfig:
        """Return the current risk configuration."""
        return self._config

    # ------------------------------------------------------------------
    # State setters (for external integration)
    # ------------------------------------------------------------------

    def set_portfolio_value_at_midnight(self, value: float) -> None:
        """Set the portfolio value measured at 00:00 UTC for daily loss calc."""
        self._portfolio_value_at_midnight = value

    def set_current_allocations(self, allocations: dict[str, float]) -> None:
        """Set current portfolio allocations per strategy (in USDC value)."""
        self._current_allocations = allocations

    def set_total_portfolio_value(self, value: float) -> None:
        """Set the current total portfolio value in USDC."""
        self._total_portfolio_value = value

    def set_eth_balance(self, balance: float) -> None:
        """Set the current ETH balance for reserve checks."""
        self._eth_balance = balance

    def set_eth_price(self, price_usdc: float) -> None:
        """Set the current ETH/USDC price for gas cost calculations."""
        self._eth_price_usdc = price_usdc

    def record_trade_pnl(self, pnl_usdc: float) -> None:
        """Record a realized trade P&L for daily loss tracking."""
        self._cumulative_loss_today += pnl_usdc
        self._daily_pnl += pnl_usdc
        self._daily_trades += 1
        self._trade_timestamps.append(time.time())

    def record_gas_spent(self, gas_eth: float, gas_usdc: float) -> None:
        """Record gas spent for daily summary."""
        self._daily_gas_eth += gas_eth
        self._daily_gas_usdc += gas_usdc

    def record_signal_received(self) -> None:
        """Increment the daily signals received counter."""
        self._daily_signals_received += 1

    def record_signal_acted(self) -> None:
        """Increment the daily signals acted upon counter."""
        self._daily_signals_acted += 1

    def reset_daily_counters(self) -> None:
        """Reset daily counters at 00:00 UTC."""
        self._cumulative_loss_today = 0.0
        self._daily_trades = 0
        self._daily_pnl = 0.0
        self._daily_gas_eth = 0.0
        self._daily_gas_usdc = 0.0
        self._daily_signals_received = 0
        self._daily_signals_acted = 0

    # ------------------------------------------------------------------
    # Core risk check methods
    # ------------------------------------------------------------------

    async def confirm_trade(self, signal: SignalPayload) -> RiskDecision:
        """Evaluate a trade signal against all risk checks.

        Runs checks in order:
        1. Halt status (reject all if halted)
        2. ETH reserve
        3. Daily loss limit
        4. Trade frequency anomaly
        5. Allocation limits (based on signal source)

        Returns a RiskDecision with approval/rejection and reasoning.
        """
        now_ts = int(time.time() * 1000)
        signal_ref = f"{signal.source_agent}:{signal.timestamp}"

        # Check 1: Is trading halted?
        if self._halted:
            decision = RiskDecision(
                approved=False,
                reason=f"Trading halted: {self._halt_reason}",
                timestamp=now_ts,
                signal_ref=signal_ref,
                decision_type="manual",
            )
            self.append_audit_entry(
                AuditEntry(
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    decision_type="manual",
                    approved=False,
                    triggering_signal=signal,
                    reasoning=f"Rejected: trading halted ({self._halt_reason})",
                    portfolio_state=self._get_portfolio_state_dict(),
                )
            )
            return decision

        # Check 2: ETH reserve
        eth_reserve_ok = await self.check_eth_reserve()
        if not eth_reserve_ok:
            decision = RiskDecision(
                approved=False,
                reason=(
                    f"ETH reserve too low: {self._eth_balance:.6f} ETH "
                    f"< minimum {self._config.min_eth_reserve} ETH"
                ),
                timestamp=now_ts,
                signal_ref=signal_ref,
                decision_type="reserve",
            )
            self.append_audit_entry(
                AuditEntry(
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    decision_type="reserve",
                    approved=False,
                    triggering_signal=signal,
                    reasoning=decision.reason,
                    portfolio_state=self._get_portfolio_state_dict(),
                )
            )
            return decision

        # Check 3: Daily loss limit
        daily_loss_ok = await self.check_daily_loss_limit()
        if not daily_loss_ok:
            decision = RiskDecision(
                approved=False,
                reason=(
                    f"Daily loss limit breached: cumulative loss "
                    f"{abs(self._cumulative_loss_today):.2f} USDC exceeds "
                    f"{self._config.daily_loss_threshold * 100:.1f}% of "
                    f"portfolio ({self._portfolio_value_at_midnight:.2f} USDC)"
                ),
                timestamp=now_ts,
                signal_ref=signal_ref,
                decision_type="daily_loss",
            )
            self.append_audit_entry(
                AuditEntry(
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    decision_type="daily_loss",
                    approved=False,
                    triggering_signal=signal,
                    reasoning=decision.reason,
                    portfolio_state=self._get_portfolio_state_dict(),
                )
            )
            return decision

        # Check 4: Trade frequency anomaly
        frequency_ok = await self.check_trade_frequency()
        if not frequency_ok:
            decision = RiskDecision(
                approved=False,
                reason="Trade frequency anomaly detected: exceeds 3x 7-day average",
                timestamp=now_ts,
                signal_ref=signal_ref,
                decision_type="frequency",
            )
            self.append_audit_entry(
                AuditEntry(
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    decision_type="frequency",
                    approved=False,
                    triggering_signal=signal,
                    reasoning=decision.reason,
                    portfolio_state=self._get_portfolio_state_dict(),
                )
            )
            return decision

        # Check 5: Allocation limits
        # Determine strategy from signal source
        strategy = self._map_source_to_strategy(signal.source_agent)
        # Use a default trade amount estimate (could be refined with actual amount)
        allocation_ok = await self.check_allocation_limits(strategy, 0.0)
        if not allocation_ok:
            current_pct = self._get_allocation_pct(strategy)
            limit_pct = self._config.allocation_limits.get(strategy, 1.0) * 100
            decision = RiskDecision(
                approved=False,
                reason=(
                    f"Allocation limit breached for '{strategy}': "
                    f"current {current_pct:.1f}% >= limit {limit_pct:.1f}%"
                ),
                timestamp=now_ts,
                signal_ref=signal_ref,
                decision_type="allocation",
            )
            self.append_audit_entry(
                AuditEntry(
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    decision_type="allocation",
                    approved=False,
                    triggering_signal=signal,
                    reasoning=decision.reason,
                    portfolio_state=self._get_portfolio_state_dict(),
                )
            )
            return decision

        # All checks passed — approve
        decision = RiskDecision(
            approved=True,
            reason="All risk checks passed",
            timestamp=now_ts,
            signal_ref=signal_ref,
            decision_type="allocation",
        )
        self.append_audit_entry(
            AuditEntry(
                timestamp=datetime.now(timezone.utc).isoformat(),
                decision_type="allocation",
                approved=True,
                triggering_signal=signal,
                reasoning="Trade approved: all risk checks passed",
                portfolio_state=self._get_portfolio_state_dict(),
            )
        )
        return decision

    async def check_allocation_limits(
        self, strategy: str, amount: float
    ) -> bool:
        """Check if a trade would breach per-strategy allocation limits.

        Allocation limits (fraction of total portfolio):
        - Accumulator: 60%
        - Bottom Detector: 30%
        - RSI Divergence: 10%

        Returns True if within limits, False if would breach.
        """
        limit = self._config.allocation_limits.get(strategy.lower(), 1.0)

        if self._total_portfolio_value <= 0:
            # Cannot compute allocation without portfolio value
            logger.warning(
                "Allocation check blocked: portfolio value unavailable (%.2f)",
                self._total_portfolio_value,
            )
            return False

        current_allocation = self._current_allocations.get(strategy.lower(), 0.0)
        projected_allocation = current_allocation + amount
        projected_pct = projected_allocation / self._total_portfolio_value

        if projected_pct > limit:
            logger.warning(
                "Allocation limit breach for '%s': projected %.1f%% > limit %.1f%%",
                strategy,
                projected_pct * 100,
                limit * 100,
            )
            return False

        return True

    async def check_daily_loss_limit(self) -> bool:
        """Check if cumulative daily losses exceed the configured threshold.

        Halts trading if losses exceed threshold % of portfolio value at 00:00 UTC.
        Returns True if within limits, False if threshold breached.
        """
        if self._portfolio_value_at_midnight <= 0:
            # Cannot compute loss percentage without reference value
            logger.warning(
                "Daily loss check blocked: midnight portfolio value unavailable (%.2f)",
                self._portfolio_value_at_midnight,
            )
            return False

        max_loss = self._portfolio_value_at_midnight * self._config.daily_loss_threshold

        # cumulative_loss_today is negative when losing money
        if self._cumulative_loss_today < 0 and abs(self._cumulative_loss_today) > max_loss:
            logger.warning(
                "Daily loss limit breached: loss %.2f USDC > threshold %.2f USDC "
                "(%.1f%% of %.2f)",
                abs(self._cumulative_loss_today),
                max_loss,
                self._config.daily_loss_threshold * 100,
                self._portfolio_value_at_midnight,
            )
            await self.halt_trading(
                f"Daily loss limit breached: "
                f"{abs(self._cumulative_loss_today):.2f} USDC loss "
                f"exceeds {self._config.daily_loss_threshold * 100:.1f}% threshold"
            )
            return False

        return True

    async def check_gas_cost(self, estimated_gas_eth: float) -> bool:
        """Check if estimated gas cost exceeds the configured maximum.

        Skips transaction when gas cost in USDC > max_gas_usdc (default 5 USDC).
        Returns True if gas cost is acceptable, False if too expensive.
        """
        if self._eth_price_usdc <= 0:
            # Cannot compute USDC equivalent without price
            logger.warning("ETH price not set, cannot evaluate gas cost.")
            return True

        gas_cost_usdc = estimated_gas_eth * self._eth_price_usdc

        if gas_cost_usdc > self._config.max_gas_usdc:
            logger.warning(
                "Gas cost too high: %.4f ETH = %.2f USDC > max %.2f USDC",
                estimated_gas_eth,
                gas_cost_usdc,
                self._config.max_gas_usdc,
            )
            return False

        return True

    async def check_trade_frequency(self) -> bool:
        """Check if current trade frequency exceeds anomaly threshold.

        Anomaly: current 1-hour trade count > 3x rolling 7-day average hourly count.
        Returns True if normal, False if anomaly detected.
        """
        now = time.time()
        one_hour_ago = now - 3600
        seven_days_ago = now - (7 * 24 * 3600)

        # Count trades in the last hour
        current_hour_count = sum(
            1 for ts in self._trade_timestamps if ts >= one_hour_ago
        )

        # Count trades in the last 7 days (excluding current hour for avg)
        seven_day_trades = [
            ts for ts in self._trade_timestamps
            if ts >= seven_days_ago and ts < one_hour_ago
        ]

        # Calculate 7-day average hourly count
        # 7 days = 168 hours (minus current hour = 167 hours for the average)
        hours_in_period = 7 * 24  # 168 hours
        if hours_in_period <= 0:
            return True

        avg_hourly = len(seven_day_trades) / hours_in_period

        # Anomaly threshold: current hour > 3x average
        threshold = avg_hourly * self._config.frequency_anomaly_multiplier

        if threshold > 0 and current_hour_count > threshold:
            logger.warning(
                "Trade frequency anomaly: %d trades in last hour > "
                "%.1f (3x avg of %.1f/hr)",
                current_hour_count,
                threshold,
                avg_hourly,
            )
            await self.halt_trading(
                f"Trade frequency anomaly: {current_hour_count} trades/hr "
                f"exceeds 3x 7-day average ({avg_hourly:.1f}/hr)"
            )
            return False

        return True

    async def check_eth_reserve(self) -> bool:
        """Check if ETH balance is above minimum reserve for gas.

        Halts trading when below minimum (default 0.01 ETH).
        Returns True if reserve is sufficient, False if too low.
        """
        if self._eth_balance < self._config.min_eth_reserve:
            logger.warning(
                "ETH reserve too low: %.6f ETH < minimum %.4f ETH",
                self._eth_balance,
                self._config.min_eth_reserve,
            )
            await self.halt_trading(
                f"ETH reserve below minimum: {self._eth_balance:.6f} ETH "
                f"< {self._config.min_eth_reserve} ETH"
            )
            await self._send_telegram_alert(
                f"[RISK] ETH reserve critically low: "
                f"{self._eth_balance:.6f} ETH "
                f"(minimum: {self._config.min_eth_reserve} ETH). "
                f"Trading halted."
            )
            return False

        return True

    # ------------------------------------------------------------------
    # Halt / Resume
    # ------------------------------------------------------------------

    async def halt_trading(self, reason: str) -> None:
        """Halt all trading with the given reason.

        Records the halt in the audit trail. While halted, all trade
        requests are rejected until resolved or manually resumed.
        """
        self._halted = True
        self._halt_reason = reason
        self._halt_timestamp = datetime.now(timezone.utc).isoformat()

        logger.warning("Trading HALTED: %s", reason)

        self.append_audit_entry(
            AuditEntry(
                timestamp=self._halt_timestamp,
                decision_type="halt",
                approved=False,
                triggering_signal=None,
                reasoning=f"Trading halted: {reason}",
                portfolio_state=self._get_portfolio_state_dict(),
            )
        )

        await self._send_telegram_alert(
            f"[RISK HALT] Trading halted: {reason}"
        )

    async def resume_trading(self) -> None:
        """Resume trading after a halt.

        Records the resume in the audit trail.
        """
        previous_reason = self._halt_reason
        self._halted = False
        self._halt_reason = ""
        self._halt_timestamp = ""

        logger.info("Trading RESUMED (was halted for: %s)", previous_reason)

        self.append_audit_entry(
            AuditEntry(
                timestamp=datetime.now(timezone.utc).isoformat(),
                decision_type="resume",
                approved=True,
                triggering_signal=None,
                reasoning=f"Trading resumed (previous halt: {previous_reason})",
                portfolio_state=self._get_portfolio_state_dict(),
            )
        )

        await self._send_telegram_alert(
            f"[RISK RESUME] Trading resumed. Previous halt: {previous_reason}"
        )

    # ------------------------------------------------------------------
    # Daily Summary
    # ------------------------------------------------------------------

    async def generate_daily_summary(self) -> DailySummary:
        """Generate a daily summary report (intended for 23:59 UTC).

        Contains: total trades, net P&L, gas spent, signals received/acted,
        and current allocation percentages per strategy.
        """
        allocation_pct: dict[str, float] = {}
        if self._total_portfolio_value > 0:
            for strategy, amount in self._current_allocations.items():
                allocation_pct[strategy] = (
                    amount / self._total_portfolio_value
                ) * 100
        else:
            allocation_pct = {k: 0.0 for k in self._config.allocation_limits}

        summary = DailySummary(
            date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            total_trades=self._daily_trades,
            net_pnl_usdc=self._daily_pnl,
            total_gas_eth=self._daily_gas_eth,
            total_gas_usdc=self._daily_gas_usdc,
            signals_received=self._daily_signals_received,
            signals_acted_upon=self._daily_signals_acted,
            allocation_pct=allocation_pct,
        )

        # Log the summary as an audit entry
        self.append_audit_entry(
            AuditEntry(
                timestamp=datetime.now(timezone.utc).isoformat(),
                decision_type="daily_summary",
                approved=True,
                triggering_signal=None,
                reasoning=f"Daily summary: {summary.total_trades} trades, "
                f"P&L {summary.net_pnl_usdc:.2f} USDC, "
                f"gas {summary.total_gas_eth:.6f} ETH",
                portfolio_state=self._get_portfolio_state_dict(),
            )
        )

        logger.info(
            "Daily summary generated: %d trades, P&L %.2f USDC, "
            "gas %.6f ETH (%.2f USDC)",
            summary.total_trades,
            summary.net_pnl_usdc,
            summary.total_gas_eth,
            summary.total_gas_usdc,
        )

        return summary

    # ------------------------------------------------------------------
    # Audit Trail
    # ------------------------------------------------------------------

    def append_audit_entry(self, entry: AuditEntry) -> None:
        """Append an audit entry to the JSONL audit trail.

        Writes are append-only and atomic (write + flush). Previously
        written entries cannot be modified or deleted.
        """
        audit_file = self._config.audit_trail_file
        try:
            audit_file.parent.mkdir(parents=True, exist_ok=True)

            # Serialize entry to JSON line
            entry_json = entry.model_dump_json()

            # Atomic append: open in append mode, write, flush
            with open(audit_file, "a", encoding="utf-8") as f:
                f.write(entry_json + "\n")
                f.flush()
                os.fsync(f.fileno())

        except Exception as e:
            logger.error("Failed to write audit entry: %s", e)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _map_source_to_strategy(self, source_agent: str) -> str:
        """Map a signal source agent name to a strategy key."""
        source_lower = source_agent.lower()
        if "accumulator" in source_lower:
            return "accumulator"
        elif "bottom" in source_lower:
            return "bottom_detector"
        elif "rsi" in source_lower:
            return "rsi_divergence"
        else:
            return source_lower

    def _get_allocation_pct(self, strategy: str) -> float:
        """Get current allocation percentage for a strategy."""
        if self._total_portfolio_value <= 0:
            return 0.0
        current = self._current_allocations.get(strategy.lower(), 0.0)
        return (current / self._total_portfolio_value) * 100

    def _get_portfolio_state_dict(self) -> dict[str, float]:
        """Get current portfolio state as a dict for audit entries."""
        state: dict[str, float] = {
            "total_value": self._total_portfolio_value,
            "eth_balance": self._eth_balance,
            "cumulative_loss_today": self._cumulative_loss_today,
        }
        for strategy, amount in self._current_allocations.items():
            state[f"alloc_{strategy}"] = amount
        return state

    async def _send_telegram_alert(self, message: str) -> None:
        """Send a Telegram alert to the configured chat."""
        token = self._config.telegram_bot_token
        chat_id = self._config.telegram_chat_id

        if not token or not chat_id:
            logger.warning(
                "Telegram not configured — alert not sent: %s", message
            )
            return

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    url,
                    json={"chat_id": chat_id, "text": message[:4000]},
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as resp:
                    if resp.status >= 400:
                        body = await resp.text()
                        logger.warning(
                            "Telegram alert HTTP %s: %s", resp.status, body
                        )
        except Exception as e:
            logger.warning("Telegram alert send failed: %s", e)
