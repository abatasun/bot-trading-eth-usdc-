"""Unit tests for RiskManagerAgent.

Tests core risk check methods: allocation limits, daily loss, gas cost,
trade frequency, ETH reserve, halt/resume, daily summary, and audit trail.
"""

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path

import pytest

from src.mcp_agent.models import AuditEntry, RiskDecision, SignalPayload
from src.mcp_agent.risk_agent import DailySummary, RiskConfig, RiskManagerAgent


@pytest.fixture
def tmp_audit_file(tmp_path: Path) -> Path:
    """Create a temporary audit trail file path."""
    return tmp_path / "risk_audit.jsonl"


@pytest.fixture
def config(tmp_audit_file: Path) -> RiskConfig:
    """Create a test RiskConfig with temp audit file."""
    return RiskConfig(audit_trail_file=tmp_audit_file)


@pytest.fixture
def agent(config: RiskConfig) -> RiskManagerAgent:
    """Create a RiskManagerAgent with test config."""
    a = RiskManagerAgent(config)
    a.set_total_portfolio_value(10000.0)
    a.set_portfolio_value_at_midnight(10000.0)
    a.set_eth_balance(0.1)
    a.set_eth_price(2500.0)
    a.set_current_allocations({
        "accumulator": 3000.0,
        "bottom_detector": 1000.0,
        "rsi_divergence": 500.0,
    })
    return a


@pytest.fixture
def sample_signal() -> SignalPayload:
    """Create a sample signal for testing."""
    return SignalPayload(
        action="buy",
        confidence=0.85,
        source_agent="bottom_detector",
        timestamp=int(time.time() * 1000),
        asset_pair="ETH/USDC",
        timeframe="1h",
        indicators={"rsi": 30.0, "macd": -0.5},
    )


# ---------------------------------------------------------------------------
# Test confirm_trade
# ---------------------------------------------------------------------------


class TestConfirmTrade:
    """Tests for the confirm_trade method."""

    def test_approve_when_all_checks_pass(
        self, agent: RiskManagerAgent, sample_signal: SignalPayload
    ) -> None:
        result = asyncio.run(agent.confirm_trade(sample_signal))
        assert result.approved is True
        assert "All risk checks passed" in result.reason

    def test_reject_when_halted(
        self, agent: RiskManagerAgent, sample_signal: SignalPayload
    ) -> None:
        asyncio.run(agent.halt_trading("manual halt"))
        result = asyncio.run(agent.confirm_trade(sample_signal))
        assert result.approved is False
        assert "halted" in result.reason.lower()
        assert result.decision_type == "manual"

    def test_reject_when_eth_reserve_low(
        self, agent: RiskManagerAgent, sample_signal: SignalPayload
    ) -> None:
        agent.set_eth_balance(0.005)  # Below 0.01 minimum
        result = asyncio.run(agent.confirm_trade(sample_signal))
        assert result.approved is False
        assert result.decision_type == "reserve"

    def test_reject_when_daily_loss_exceeded(
        self, agent: RiskManagerAgent, sample_signal: SignalPayload
    ) -> None:
        # 5% of 10000 = 500 USDC loss threshold
        agent.record_trade_pnl(-600.0)  # Exceeds threshold
        result = asyncio.run(agent.confirm_trade(sample_signal))
        assert result.approved is False
        assert result.decision_type == "daily_loss"


# ---------------------------------------------------------------------------
# Test check_allocation_limits
# ---------------------------------------------------------------------------


class TestAllocationLimits:
    """Tests for check_allocation_limits."""

    def test_within_limits(self, agent: RiskManagerAgent) -> None:
        # accumulator at 3000/10000 = 30%, limit is 60%
        # Adding 2000 would make it 50% — still within
        result = asyncio.run(agent.check_allocation_limits("accumulator", 2000.0))
        assert result is True

    def test_exceeds_limit(self, agent: RiskManagerAgent) -> None:
        # accumulator at 3000/10000 = 30%, adding 4000 = 70% > 60% limit
        result = asyncio.run(agent.check_allocation_limits("accumulator", 4000.0))
        assert result is False

    def test_bottom_detector_limit(self, agent: RiskManagerAgent) -> None:
        # bottom_detector at 1000/10000 = 10%, adding 2500 = 35% > 30% limit
        result = asyncio.run(agent.check_allocation_limits("bottom_detector", 2500.0))
        assert result is False

    def test_rsi_divergence_limit(self, agent: RiskManagerAgent) -> None:
        # rsi_divergence at 500/10000 = 5%, adding 600 = 11% > 10% limit
        result = asyncio.run(agent.check_allocation_limits("rsi_divergence", 600.0))
        assert result is False

    def test_rsi_divergence_within_limit(self, agent: RiskManagerAgent) -> None:
        # rsi_divergence at 500/10000 = 5%, adding 400 = 9% < 10% limit
        result = asyncio.run(agent.check_allocation_limits("rsi_divergence", 400.0))
        assert result is True

    def test_zero_portfolio_value(self, agent: RiskManagerAgent) -> None:
        agent.set_total_portfolio_value(0.0)
        result = asyncio.run(agent.check_allocation_limits("accumulator", 1000.0))
        assert result is True  # Cannot compute, defaults to allow


# ---------------------------------------------------------------------------
# Test check_daily_loss_limit
# ---------------------------------------------------------------------------


class TestDailyLossLimit:
    """Tests for check_daily_loss_limit."""

    def test_within_limit(self, agent: RiskManagerAgent) -> None:
        agent.record_trade_pnl(-200.0)  # 2% loss, threshold is 5%
        result = asyncio.run(agent.check_daily_loss_limit())
        assert result is True

    def test_exceeds_limit(self, agent: RiskManagerAgent) -> None:
        agent.record_trade_pnl(-600.0)  # 6% loss, threshold is 5%
        result = asyncio.run(agent.check_daily_loss_limit())
        assert result is False
        assert agent.is_halted is True

    def test_exactly_at_limit(self, agent: RiskManagerAgent) -> None:
        agent.record_trade_pnl(-500.0)  # Exactly 5%, not exceeding
        result = asyncio.run(agent.check_daily_loss_limit())
        assert result is True  # Must exceed, not equal

    def test_positive_pnl_no_halt(self, agent: RiskManagerAgent) -> None:
        agent.record_trade_pnl(1000.0)  # Profit
        result = asyncio.run(agent.check_daily_loss_limit())
        assert result is True


# ---------------------------------------------------------------------------
# Test check_gas_cost
# ---------------------------------------------------------------------------


class TestGasCost:
    """Tests for check_gas_cost."""

    def test_acceptable_gas(self, agent: RiskManagerAgent) -> None:
        # 0.001 ETH * 2500 = 2.5 USDC < 5 USDC max
        result = asyncio.run(agent.check_gas_cost(0.001))
        assert result is True

    def test_excessive_gas(self, agent: RiskManagerAgent) -> None:
        # 0.003 ETH * 2500 = 7.5 USDC > 5 USDC max
        result = asyncio.run(agent.check_gas_cost(0.003))
        assert result is False

    def test_exactly_at_max(self, agent: RiskManagerAgent) -> None:
        # 0.002 ETH * 2500 = 5.0 USDC = max (not exceeding)
        result = asyncio.run(agent.check_gas_cost(0.002))
        assert result is True  # Equal to max, not exceeding

    def test_zero_eth_price(self, agent: RiskManagerAgent) -> None:
        agent.set_eth_price(0.0)
        result = asyncio.run(agent.check_gas_cost(0.01))
        assert result is True  # Cannot compute, defaults to allow


# ---------------------------------------------------------------------------
# Test check_trade_frequency
# ---------------------------------------------------------------------------


class TestTradeFrequency:
    """Tests for check_trade_frequency."""

    def test_no_history_no_anomaly(self, agent: RiskManagerAgent) -> None:
        result = asyncio.run(agent.check_trade_frequency())
        assert result is True

    def test_normal_frequency(self, agent: RiskManagerAgent) -> None:
        # Add some trades spread over 7 days (168 hours)
        now = time.time()
        for i in range(168):  # 1 trade per hour for 7 days
            agent._trade_timestamps.append(now - (i * 3600) - 3601)
        # Current hour: 0 trades — well below 3x avg of 1/hr
        result = asyncio.run(agent.check_trade_frequency())
        assert result is True

    def test_anomaly_detected(self, agent: RiskManagerAgent) -> None:
        now = time.time()
        # Add 7 days of history: 1 trade per hour = avg 1/hr
        for i in range(168):
            agent._trade_timestamps.append(now - (i * 3600) - 3601)
        # Add 4 trades in the current hour (> 3x avg of 1)
        for i in range(4):
            agent._trade_timestamps.append(now - (i * 60))
        result = asyncio.run(agent.check_trade_frequency())
        assert result is False
        assert agent.is_halted is True


# ---------------------------------------------------------------------------
# Test check_eth_reserve
# ---------------------------------------------------------------------------


class TestEthReserve:
    """Tests for check_eth_reserve."""

    def test_sufficient_reserve(self, agent: RiskManagerAgent) -> None:
        agent.set_eth_balance(0.05)
        result = asyncio.run(agent.check_eth_reserve())
        assert result is True

    def test_insufficient_reserve(self, agent: RiskManagerAgent) -> None:
        agent.set_eth_balance(0.005)
        result = asyncio.run(agent.check_eth_reserve())
        assert result is False
        assert agent.is_halted is True

    def test_exactly_at_minimum(self, agent: RiskManagerAgent) -> None:
        agent.set_eth_balance(0.01)
        result = asyncio.run(agent.check_eth_reserve())
        assert result is True  # Equal to minimum, not below


# ---------------------------------------------------------------------------
# Test halt_trading and resume_trading
# ---------------------------------------------------------------------------


class TestHaltResume:
    """Tests for halt_trading and resume_trading."""

    def test_halt_sets_state(self, agent: RiskManagerAgent) -> None:
        asyncio.run(agent.halt_trading("test reason"))
        assert agent.is_halted is True
        assert agent.halt_reason == "test reason"

    def test_resume_clears_state(self, agent: RiskManagerAgent) -> None:
        asyncio.run(agent.halt_trading("test reason"))
        asyncio.run(agent.resume_trading())
        assert agent.is_halted is False
        assert agent.halt_reason == ""

    def test_halt_creates_audit_entry(
        self, agent: RiskManagerAgent, tmp_audit_file: Path
    ) -> None:
        asyncio.run(agent.halt_trading("audit test"))
        assert tmp_audit_file.exists()
        lines = tmp_audit_file.read_text().strip().split("\n")
        entry = json.loads(lines[-1])
        assert entry["decision_type"] == "halt"
        assert entry["approved"] is False

    def test_resume_creates_audit_entry(
        self, agent: RiskManagerAgent, tmp_audit_file: Path
    ) -> None:
        asyncio.run(agent.halt_trading("halt first"))
        asyncio.run(agent.resume_trading())
        lines = tmp_audit_file.read_text().strip().split("\n")
        entry = json.loads(lines[-1])
        assert entry["decision_type"] == "resume"
        assert entry["approved"] is True


# ---------------------------------------------------------------------------
# Test generate_daily_summary
# ---------------------------------------------------------------------------


class TestDailySummary:
    """Tests for generate_daily_summary."""

    def test_summary_fields(self, agent: RiskManagerAgent) -> None:
        agent.record_trade_pnl(50.0)
        agent.record_trade_pnl(-20.0)
        agent.record_gas_spent(0.001, 2.5)
        agent.record_signal_received()
        agent.record_signal_received()
        agent.record_signal_acted()

        summary = asyncio.run(agent.generate_daily_summary())
        assert summary.total_trades == 2
        assert summary.net_pnl_usdc == 30.0
        assert summary.total_gas_eth == 0.001
        assert summary.total_gas_usdc == 2.5
        assert summary.signals_received == 2
        assert summary.signals_acted_upon == 1
        assert "accumulator" in summary.allocation_pct

    def test_summary_allocation_percentages(self, agent: RiskManagerAgent) -> None:
        summary = asyncio.run(agent.generate_daily_summary())
        # accumulator: 3000/10000 = 30%
        assert abs(summary.allocation_pct["accumulator"] - 30.0) < 0.01


# ---------------------------------------------------------------------------
# Test append_audit_entry
# ---------------------------------------------------------------------------


class TestAuditTrail:
    """Tests for append_audit_entry."""

    def test_creates_file_and_writes(
        self, agent: RiskManagerAgent, tmp_audit_file: Path
    ) -> None:
        entry = AuditEntry(
            timestamp="2024-01-01T00:00:00+00:00",
            decision_type="allocation",
            approved=True,
            triggering_signal=None,
            reasoning="Test entry",
            portfolio_state={"total_value": 10000.0},
        )
        agent.append_audit_entry(entry)
        assert tmp_audit_file.exists()
        content = tmp_audit_file.read_text().strip()
        parsed = json.loads(content)
        assert parsed["decision_type"] == "allocation"
        assert parsed["approved"] is True

    def test_append_only(
        self, agent: RiskManagerAgent, tmp_audit_file: Path
    ) -> None:
        for i in range(3):
            entry = AuditEntry(
                timestamp=f"2024-01-01T00:0{i}:00+00:00",
                decision_type="allocation",
                approved=True,
                triggering_signal=None,
                reasoning=f"Entry {i}",
            )
            agent.append_audit_entry(entry)

        lines = tmp_audit_file.read_text().strip().split("\n")
        assert len(lines) == 3
        for i, line in enumerate(lines):
            parsed = json.loads(line)
            assert parsed["reasoning"] == f"Entry {i}"

    def test_entries_are_valid_json(
        self, agent: RiskManagerAgent, tmp_audit_file: Path
    ) -> None:
        entry = AuditEntry(
            timestamp="2024-01-01T00:00:00+00:00",
            decision_type="gas_cost",
            approved=False,
            triggering_signal=SignalPayload(
                action="buy",
                confidence=0.9,
                source_agent="test",
                timestamp=1700000000000,
                asset_pair="ETH/USDC",
                timeframe="1h",
            ),
            reasoning="Gas too high",
            portfolio_state={"eth_balance": 0.05},
        )
        agent.append_audit_entry(entry)
        content = tmp_audit_file.read_text().strip()
        parsed = json.loads(content)
        assert parsed["triggering_signal"]["action"] == "buy"
