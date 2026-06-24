"""Property-based tests for Base MCP Agent Integration.

Uses Hypothesis to verify universal correctness properties across
randomly generated inputs for the MCP agent system.

Feature: base-mcp-agent-integration
"""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings, assume, HealthCheck
from hypothesis import strategies as st
from hypothesis.strategies import floats, lists, text, integers, composite
from pydantic import ValidationError

from src.mcp_agent.models import (
    AgentHealthStatus,
    AgentMetadata,
    AgentState,
    AgentStatus,
    AuditEntry,
    CoordinatorState,
    SignalPayload,
)
from src.mcp_agent.risk_agent import RiskConfig, RiskManagerAgent


# ══════════════════════════════════════════════════════════════════════════════
# Property 9: ERC-8004 Metadata Validation
# Validates: Requirements 4.2
#
# For any AgentMetadata instance, it SHALL be considered valid if and only if:
# name is 1-64 characters, strategies list has at most 20 items each at most
# 32 characters, version matches semver format X.Y.Z, operator_contact is
# 1-128 characters, and creation_timestamp is a positive integer.
# ══════════════════════════════════════════════════════════════════════════════


class TestERC8004MetadataValidation:
    """Property 9: ERC-8004 Metadata Validation.

    **Validates: Requirements 4.2**
    """

    @given(
        name=text(min_size=1, max_size=64, alphabet=st.characters(blacklist_categories=("Cs",))),
        num_strategies=integers(min_value=0, max_value=20),
        major=integers(min_value=0, max_value=99),
        minor=integers(min_value=0, max_value=99),
        patch=integers(min_value=0, max_value=99),
        operator_contact=text(min_size=1, max_size=128, alphabet=st.characters(blacklist_categories=("Cs",))),
        creation_timestamp=integers(min_value=1, max_value=2**31),
    )
    @settings(max_examples=100)
    def test_valid_metadata_is_accepted(
        self,
        name: str,
        num_strategies: int,
        major: int,
        minor: int,
        patch: int,
        operator_contact: str,
        creation_timestamp: int,
    ) -> None:
        """Valid metadata within all constraints should be accepted."""
        strategies = [f"strat{i}" for i in range(num_strategies)]
        version = f"{major}.{minor}.{patch}"

        metadata = AgentMetadata(
            name=name,
            strategies=strategies,
            version=version,
            operator_contact=operator_contact,
            creation_timestamp=creation_timestamp,
        )
        assert metadata.name == name
        assert metadata.version == version

    @given(name=text(min_size=0, max_size=0))
    @settings(max_examples=100)
    def test_empty_name_is_rejected(self, name: str) -> None:
        """Empty name should be rejected."""
        with pytest.raises(ValidationError):
            AgentMetadata(
                name=name,
                strategies=[],
                version="1.0.0",
                operator_contact="test@test.com",
                creation_timestamp=1000,
            )

    @given(name=text(min_size=65, max_size=200, alphabet=st.characters(blacklist_categories=("Cs",))))
    @settings(max_examples=100)
    def test_name_too_long_is_rejected(self, name: str) -> None:
        """Name longer than 64 characters should be rejected."""
        with pytest.raises(ValidationError):
            AgentMetadata(
                name=name,
                strategies=[],
                version="1.0.0",
                operator_contact="test@test.com",
                creation_timestamp=1000,
            )

    @given(
        num_strategies=integers(min_value=21, max_value=50),
    )
    @settings(max_examples=100)
    def test_too_many_strategies_is_rejected(self, num_strategies: int) -> None:
        """More than 20 strategies should be rejected."""
        strategies = [f"s{i}" for i in range(num_strategies)]
        with pytest.raises(ValidationError):
            AgentMetadata(
                name="test",
                strategies=strategies,
                version="1.0.0",
                operator_contact="test@test.com",
                creation_timestamp=1000,
            )

    @given(
        strategy_item=text(min_size=33, max_size=100, alphabet=st.characters(blacklist_categories=("Cs",))),
    )
    @settings(max_examples=100)
    def test_strategy_item_too_long_is_rejected(self, strategy_item: str) -> None:
        """Strategy item longer than 32 characters should be rejected."""
        with pytest.raises(ValidationError):
            AgentMetadata(
                name="test",
                strategies=[strategy_item],
                version="1.0.0",
                operator_contact="test@test.com",
                creation_timestamp=1000,
            )

    @given(
        version=st.one_of(
            text(min_size=0, max_size=0),  # empty
            text(min_size=1, max_size=20, alphabet=st.characters(
                whitelist_categories=("L",),
            )),  # letters only
            st.just("1.2"),  # missing patch
            st.just("1"),  # single number
            st.just("a.b.c"),  # non-numeric
        )
    )
    @settings(max_examples=100)
    def test_invalid_semver_is_rejected(self, version: str) -> None:
        """Invalid semver format should be rejected."""
        with pytest.raises(ValidationError):
            AgentMetadata(
                name="test",
                strategies=[],
                version=version,
                operator_contact="test@test.com",
                creation_timestamp=1000,
            )

    @given(operator_contact=text(min_size=0, max_size=0))
    @settings(max_examples=100)
    def test_empty_operator_contact_is_rejected(self, operator_contact: str) -> None:
        """Empty operator_contact should be rejected."""
        with pytest.raises(ValidationError):
            AgentMetadata(
                name="test",
                strategies=[],
                version="1.0.0",
                operator_contact=operator_contact,
                creation_timestamp=1000,
            )

    @given(
        operator_contact=text(
            min_size=129, max_size=200,
            alphabet=st.characters(blacklist_categories=("Cs",)),
        )
    )
    @settings(max_examples=100)
    def test_operator_contact_too_long_is_rejected(self, operator_contact: str) -> None:
        """Operator contact longer than 128 characters should be rejected."""
        with pytest.raises(ValidationError):
            AgentMetadata(
                name="test",
                strategies=[],
                version="1.0.0",
                operator_contact=operator_contact,
                creation_timestamp=1000,
            )

    @given(timestamp=st.integers(max_value=0))
    @settings(max_examples=100)
    def test_non_positive_timestamp_is_rejected(self, timestamp: int) -> None:
        """Non-positive creation_timestamp should be rejected."""
        with pytest.raises(ValidationError):
            AgentMetadata(
                name="test",
                strategies=[],
                version="1.0.0",
                operator_contact="test@test.com",
                creation_timestamp=timestamp,
            )


# ══════════════════════════════════════════════════════════════════════════════
# Property 19: Daily Loss Halt Trigger
# Validates: Requirements 7.2
#
# For any sequence of realized trade P&L values since 00:00 UTC and a portfolio
# value measured at 00:00 UTC, if the cumulative realized losses exceed the
# configured threshold percentage (default 5%) of that portfolio value, the
# Risk Manager SHALL halt all trading. If losses are within the threshold,
# trading SHALL remain active.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty19DailyLossHaltTrigger:
    """Property 19: Daily Loss Halt Trigger.

    **Validates: Requirements 7.2**
    """

    @given(
        portfolio_value=floats(
            min_value=100.0, max_value=1_000_000.0,
            allow_nan=False, allow_infinity=False,
        ),
        threshold_pct=floats(
            min_value=0.01, max_value=0.50,
            allow_nan=False, allow_infinity=False,
        ),
        pnl_values=lists(
            floats(
                min_value=-10_000.0, max_value=10_000.0,
                allow_nan=False, allow_infinity=False,
            ),
            min_size=1,
            max_size=50,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_daily_loss_halt_trigger(
        self,
        portfolio_value: float,
        threshold_pct: float,
        pnl_values: list[float],
        tmp_path: Path,
    ) -> None:
        """Cumulative losses exceeding threshold halt trading; within threshold stays active."""
        # Set up agent with the given configuration
        config = RiskConfig(
            daily_loss_threshold=threshold_pct,
            audit_trail_file=tmp_path / "audit.jsonl",
        )
        agent = RiskManagerAgent(config)
        agent.set_portfolio_value_at_midnight(portfolio_value)

        # Record all trade P&L values
        for pnl in pnl_values:
            agent.record_trade_pnl(pnl)

        # Calculate expected behavior
        cumulative_pnl = sum(pnl_values)
        max_allowed_loss = portfolio_value * threshold_pct

        # Run the check
        result = asyncio.run(agent.check_daily_loss_limit())

        # Property assertion:
        # If cumulative P&L is negative and the absolute loss exceeds the threshold,
        # trading should be halted (result is False).
        # Otherwise, trading should remain active (result is True).
        if cumulative_pnl < 0 and abs(cumulative_pnl) > max_allowed_loss:
            assert result is False, (
                f"Expected halt: cumulative loss {abs(cumulative_pnl):.2f} "
                f"> threshold {max_allowed_loss:.2f} "
                f"({threshold_pct*100:.1f}% of {portfolio_value:.2f})"
            )
            assert agent.is_halted is True, (
                "Agent should be halted after daily loss limit breach"
            )
        else:
            assert result is True, (
                f"Expected active: cumulative P&L {cumulative_pnl:.2f}, "
                f"threshold {max_allowed_loss:.2f} "
                f"({threshold_pct*100:.1f}% of {portfolio_value:.2f})"
            )
            assert agent.is_halted is False, (
                "Agent should NOT be halted when losses are within threshold"
            )

    @given(
        portfolio_value=floats(
            min_value=100.0, max_value=1_000_000.0,
            allow_nan=False, allow_infinity=False,
        ),
        threshold_pct=floats(
            min_value=0.01, max_value=0.50,
            allow_nan=False, allow_infinity=False,
        ),
        profit_values=lists(
            floats(
                min_value=0.0, max_value=10_000.0,
                allow_nan=False, allow_infinity=False,
            ),
            min_size=1,
            max_size=20,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_positive_pnl_never_triggers_halt(
        self,
        portfolio_value: float,
        threshold_pct: float,
        profit_values: list[float],
        tmp_path: Path,
    ) -> None:
        """Positive cumulative P&L should never trigger a daily loss halt."""
        config = RiskConfig(
            daily_loss_threshold=threshold_pct,
            audit_trail_file=tmp_path / "audit.jsonl",
        )
        agent = RiskManagerAgent(config)
        agent.set_portfolio_value_at_midnight(portfolio_value)

        # Record only profits (non-negative P&L)
        for pnl in profit_values:
            agent.record_trade_pnl(pnl)

        result = asyncio.run(agent.check_daily_loss_limit())

        # Positive or zero cumulative P&L should never halt
        assert result is True, (
            f"Positive P&L should never trigger halt. "
            f"Cumulative: {sum(profit_values):.2f}"
        )
        assert agent.is_halted is False

    @given(
        portfolio_value=floats(
            min_value=100.0, max_value=1_000_000.0,
            allow_nan=False, allow_infinity=False,
        ),
        threshold_pct=floats(
            min_value=0.01, max_value=0.50,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_exact_threshold_boundary(
        self,
        portfolio_value: float,
        threshold_pct: float,
        tmp_path: Path,
    ) -> None:
        """Loss exactly at threshold should NOT trigger halt (must exceed, not equal)."""
        config = RiskConfig(
            daily_loss_threshold=threshold_pct,
            audit_trail_file=tmp_path / "audit.jsonl",
        )
        agent = RiskManagerAgent(config)
        agent.set_portfolio_value_at_midnight(portfolio_value)

        # Record a loss exactly at the threshold
        exact_threshold_loss = portfolio_value * threshold_pct
        agent.record_trade_pnl(-exact_threshold_loss)

        result = asyncio.run(agent.check_daily_loss_limit())

        # Exactly at threshold should NOT halt (implementation uses > not >=)
        assert result is True, (
            f"Loss exactly at threshold ({exact_threshold_loss:.2f}) "
            f"should NOT trigger halt"
        )
        assert agent.is_halted is False


# ══════════════════════════════════════════════════════════════════════════════
# Property 22: Audit Trail Append-Only Integrity
# Validates: Requirements 7.6
#
# For any sequence of AuditEntry writes, reading the audit trail SHALL return
# all entries in the exact order they were written, with no entries modified or
# deleted. Each new write SHALL only append to the end of the file without
# altering any previously written bytes.
# ══════════════════════════════════════════════════════════════════════════════


# Strategy: generate random AuditEntry instances
@composite
def audit_entry_strategy(draw: st.DrawFn) -> AuditEntry:
    """Generate a random AuditEntry for property testing."""
    decision_types = ["allocation", "daily_loss", "gas_cost", "frequency", "reserve", "manual", "halt", "resume"]
    decision_type = draw(st.sampled_from(decision_types))
    approved = draw(st.booleans())
    reasoning = draw(text(
        min_size=1, max_size=100,
        alphabet=st.characters(whitelist_categories=("L", "N", "P", "Z"), blacklist_characters=("\x00",)),
    ))
    timestamp_str = draw(st.from_regex(
        r"20[2-3][0-9]-[01][0-9]-[0-3][0-9]T[0-2][0-9]:[0-5][0-9]:[0-5][0-9]\+00:00",
        fullmatch=True,
    ))

    # Optionally include a triggering signal
    include_signal = draw(st.booleans())
    triggering_signal = None
    if include_signal:
        triggering_signal = SignalPayload(
            action=draw(st.sampled_from(["buy", "sell", "hold"])),
            confidence=draw(floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False)),
            source_agent=draw(text(min_size=1, max_size=20, alphabet=st.characters(whitelist_categories=("L", "N")))),
            timestamp=draw(integers(min_value=1, max_value=2**40)),
            asset_pair=draw(st.sampled_from(["ETH/USDC", "BTC/USDC", "ETH/BTC"])),
            timeframe=draw(st.sampled_from(["1m", "5m", "15m", "1h", "4h", "1d", "1w"])),
            indicators={},
        )

    # Portfolio state: random key-value pairs
    num_keys = draw(integers(min_value=0, max_value=5))
    portfolio_state = {}
    for i in range(num_keys):
        portfolio_state[f"metric_{i}"] = draw(floats(
            min_value=-1_000_000.0, max_value=1_000_000.0,
            allow_nan=False, allow_infinity=False,
        ))

    return AuditEntry(
        timestamp=timestamp_str,
        decision_type=decision_type,
        approved=approved,
        triggering_signal=triggering_signal,
        reasoning=reasoning,
        portfolio_state=portfolio_state,
    )


class TestProperty22AuditTrailAppendOnlyIntegrity:
    """Property 22: Audit Trail Append-Only Integrity.

    **Validates: Requirements 7.6**

    Feature: base-mcp-agent-integration, Property 22.
    """

    @given(
        entries=lists(
            audit_entry_strategy(),
            min_size=1,
            max_size=20,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
    )
    def test_all_entries_returned_in_order(
        self,
        entries: list[AuditEntry],
    ) -> None:
        """All written entries are returned in exact write order with no modifications."""
        import json

        with tempfile.TemporaryDirectory() as tmpdir:
            audit_file = Path(tmpdir) / "audit_trail.jsonl"
            config = RiskConfig(audit_trail_file=audit_file)
            agent = RiskManagerAgent(config)

            # Write all entries
            for entry in entries:
                agent.append_audit_entry(entry)

            # Read back all entries
            lines = audit_file.read_text(encoding="utf-8").strip().split("\n")

            # Property: number of entries matches
            assert len(lines) == len(entries), (
                f"Expected {len(entries)} entries, got {len(lines)}"
            )

            # Property: each entry matches in order and content
            for i, (line, original_entry) in enumerate(zip(lines, entries)):
                parsed = json.loads(line)
                expected = json.loads(original_entry.model_dump_json())
                assert parsed == expected, (
                    f"Entry {i} mismatch.\n"
                    f"Expected: {expected}\n"
                    f"Got: {parsed}"
                )

    @given(
        entries=lists(
            audit_entry_strategy(),
            min_size=2,
            max_size=20,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
    )
    def test_append_does_not_alter_previous_bytes(
        self,
        entries: list[AuditEntry],
    ) -> None:
        """Each new write only appends to the end; previously written bytes are unchanged."""
        with tempfile.TemporaryDirectory() as tmpdir:
            audit_file = Path(tmpdir) / "audit_trail.jsonl"
            config = RiskConfig(audit_trail_file=audit_file)
            agent = RiskManagerAgent(config)

            previous_content = b""

            for entry in entries:
                agent.append_audit_entry(entry)

                # Read current file content as raw bytes
                current_content = audit_file.read_bytes()

                # Property: the file starts with the exact same bytes as before
                assert current_content[:len(previous_content)] == previous_content, (
                    "Previously written bytes were altered! "
                    f"File content prefix changed after writing entry."
                )

                # Property: file grew (new content was appended)
                assert len(current_content) > len(previous_content), (
                    "File did not grow after appending an entry."
                )

                previous_content = current_content

    @given(
        entries=lists(
            audit_entry_strategy(),
            min_size=1,
            max_size=15,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
    )
    def test_no_entries_deleted_after_multiple_writes(
        self,
        entries: list[AuditEntry],
    ) -> None:
        """After writing N entries, the file contains exactly N lines (no deletions)."""
        import json

        with tempfile.TemporaryDirectory() as tmpdir:
            audit_file = Path(tmpdir) / "audit_trail.jsonl"
            config = RiskConfig(audit_trail_file=audit_file)
            agent = RiskManagerAgent(config)

            # Write entries one by one, checking count after each
            for i, entry in enumerate(entries, start=1):
                agent.append_audit_entry(entry)

                content = audit_file.read_text(encoding="utf-8").strip()
                lines = content.split("\n")

                # Property: line count equals number of entries written so far
                assert len(lines) == i, (
                    f"After writing {i} entries, file has {len(lines)} lines. "
                    f"Entries may have been deleted."
                )

                # Property: each line is valid JSON (no corruption)
                for line_idx, line in enumerate(lines):
                    try:
                        json.loads(line)
                    except json.JSONDecodeError:
                        pytest.fail(
                            f"Line {line_idx} is not valid JSON after writing entry {i}: "
                            f"{line[:100]}"
                        )



# ══════════════════════════════════════════════════════════════════════════════
# Property 20: Gas Cost Skip Decision
# Validates: Requirements 7.3
#
# For any estimated gas cost in ETH, current ETH/USDC price, and configured
# maximum gas cost in USDC, the Risk Manager SHALL skip the transaction if
# estimated_gas_eth × eth_price > max_gas_usdc, and SHALL allow it otherwise.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty20GasCostSkipDecision:
    """Property 20: Gas Cost Skip Decision.

    **Validates: Requirements 7.3**

    Feature: base-mcp-agent-integration, Property 20.
    """

    @given(
        estimated_gas_eth=floats(
            min_value=0.0001, max_value=1.0,
            allow_nan=False, allow_infinity=False,
        ),
        eth_price=floats(
            min_value=100.0, max_value=10_000.0,
            allow_nan=False, allow_infinity=False,
        ),
        max_gas_usdc=floats(
            min_value=0.1, max_value=100.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_gas_cost_skip_decision(
        self,
        estimated_gas_eth: float,
        eth_price: float,
        max_gas_usdc: float,
        tmp_path: Path,
    ) -> None:
        """Transaction is skipped iff estimated_gas_eth × eth_price > max_gas_usdc."""
        config = RiskConfig(
            max_gas_usdc=max_gas_usdc,
            audit_trail_file=tmp_path / "audit.jsonl",
        )
        agent = RiskManagerAgent(config)
        agent.set_eth_price(eth_price)

        result = asyncio.run(agent.check_gas_cost(estimated_gas_eth))

        gas_cost_usdc = estimated_gas_eth * eth_price

        if gas_cost_usdc > max_gas_usdc:
            assert result is False, (
                f"Expected skip: gas cost {gas_cost_usdc:.4f} USDC "
                f"(= {estimated_gas_eth:.6f} ETH × {eth_price:.2f}) "
                f"> max {max_gas_usdc:.2f} USDC"
            )
        else:
            assert result is True, (
                f"Expected allow: gas cost {gas_cost_usdc:.4f} USDC "
                f"(= {estimated_gas_eth:.6f} ETH × {eth_price:.2f}) "
                f"<= max {max_gas_usdc:.2f} USDC"
            )

    @given(
        estimated_gas_eth=floats(
            min_value=0.0001, max_value=1.0,
            allow_nan=False, allow_infinity=False,
        ),
        eth_price=floats(
            min_value=100.0, max_value=10_000.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_gas_cost_with_default_max(
        self,
        estimated_gas_eth: float,
        eth_price: float,
        tmp_path: Path,
    ) -> None:
        """Default max_gas_usdc=5.0 is applied correctly."""
        config = RiskConfig(
            audit_trail_file=tmp_path / "audit.jsonl",
        )
        agent = RiskManagerAgent(config)
        agent.set_eth_price(eth_price)

        assert config.max_gas_usdc == 5.0, "Default max_gas_usdc should be 5.0"

        result = asyncio.run(agent.check_gas_cost(estimated_gas_eth))

        gas_cost_usdc = estimated_gas_eth * eth_price

        if gas_cost_usdc > 5.0:
            assert result is False, (
                f"Expected skip with default max: gas cost {gas_cost_usdc:.4f} USDC > 5.0"
            )
        else:
            assert result is True, (
                f"Expected allow with default max: gas cost {gas_cost_usdc:.4f} USDC <= 5.0"
            )

    @given(
        eth_price=floats(
            min_value=100.0, max_value=10_000.0,
            allow_nan=False, allow_infinity=False,
        ),
        max_gas_usdc=floats(
            min_value=0.1, max_value=100.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_gas_cost_clearly_below_max_is_allowed(
        self,
        eth_price: float,
        max_gas_usdc: float,
        tmp_path: Path,
    ) -> None:
        """Gas cost clearly below max_gas_usdc should always be allowed."""
        # Use 90% of the boundary to avoid floating-point edge cases
        estimated_gas_eth = (max_gas_usdc * 0.9) / eth_price

        config = RiskConfig(
            max_gas_usdc=max_gas_usdc,
            audit_trail_file=tmp_path / "audit.jsonl",
        )
        agent = RiskManagerAgent(config)
        agent.set_eth_price(eth_price)

        result = asyncio.run(agent.check_gas_cost(estimated_gas_eth))

        # 90% of max should always be allowed
        assert result is True, (
            f"Gas cost at 90% of max should be allowed. "
            f"gas_eth={estimated_gas_eth:.8f}, price={eth_price:.2f}, "
            f"cost={estimated_gas_eth * eth_price:.4f} USDC, max={max_gas_usdc:.4f} USDC"
        )



# ══════════════════════════════════════════════════════════════════════════════
# Property 21: Trade Frequency Anomaly Detection
# Validates: Requirements 7.5
#
# For any 7-day trade history and current 1-hour trade count, if the current
# hour's count exceeds 3 times the rolling 7-day average hourly trade count,
# the Risk Manager SHALL flag an anomaly and pause trading. If the count is at
# or below 3x the average, no anomaly SHALL be flagged.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty21TradeFrequencyAnomalyDetection:
    """Property 21: Trade Frequency Anomaly Detection.

    **Validates: Requirements 7.5**
    """

    @given(
        historical_trades_per_hour=floats(
            min_value=0.0, max_value=50.0,
            allow_nan=False, allow_infinity=False,
        ),
        current_hour_count=integers(min_value=0, max_value=200),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_anomaly_detection_threshold(
        self,
        historical_trades_per_hour: float,
        current_hour_count: int,
        tmp_path: Path,
    ) -> None:
        """Current hour count > 3x 7-day avg hourly count flags anomaly; at or below does not."""
        import time as time_mod
        from collections import deque

        config = RiskConfig(
            frequency_anomaly_multiplier=3.0,
            audit_trail_file=tmp_path / "audit.jsonl",
        )
        agent = RiskManagerAgent(config)

        now = time_mod.time()
        one_hour_ago = now - 3600
        seven_days_ago = now - (7 * 24 * 3600)

        # Build historical trade timestamps spread over the 7-day period
        # (excluding the current hour). We distribute them evenly with margins
        # to avoid timing edge cases.
        total_historical = int(historical_trades_per_hour * 168)

        timestamps: deque[float] = deque()

        # Spread historical trades within the 7-day window with safety margins
        if total_historical > 0:
            period_start = seven_days_ago + 60  # 60s margin
            period_end = one_hour_ago - 60  # 60s margin
            if period_end <= period_start:
                period_start = seven_days_ago + 10
                period_end = one_hour_ago - 10
            interval = (period_end - period_start) / total_historical
            for i in range(total_historical):
                timestamps.append(period_start + i * interval)

        # Add current hour trades (placed well within the last hour)
        if current_hour_count > 0:
            # Place trades between 50s after one_hour_ago and 50s before now
            trade_window = 3500.0
            interval_current = trade_window / (current_hour_count + 1)
            for i in range(current_hour_count):
                timestamps.append((one_hour_ago + 50) + (i + 1) * interval_current)

        agent._trade_timestamps = timestamps

        # Calculate expected behavior matching the implementation logic
        # The implementation counts trades in [seven_days_ago, one_hour_ago) for avg
        # and divides by 168 hours
        avg_hourly = total_historical / 168.0
        threshold = avg_hourly * 3.0

        result = asyncio.run(agent.check_trade_frequency())

        if threshold > 0 and current_hour_count > threshold:
            # Anomaly should be flagged, trading paused
            assert result is False, (
                f"Expected anomaly: {current_hour_count} trades/hr > "
                f"threshold {threshold:.2f} (3x avg {avg_hourly:.2f}/hr)"
            )
            assert agent.is_halted is True, (
                "Agent should be halted after trade frequency anomaly"
            )
        else:
            # No anomaly, trading continues
            assert result is True, (
                f"Expected normal: {current_hour_count} trades/hr, "
                f"threshold {threshold:.2f} (3x avg {avg_hourly:.2f}/hr)"
            )
            assert agent.is_halted is False, (
                "Agent should NOT be halted when frequency is normal"
            )

    @given(
        current_hour_count=integers(min_value=0, max_value=100),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_no_history_never_flags_anomaly(
        self,
        current_hour_count: int,
        tmp_path: Path,
    ) -> None:
        """With no 7-day history, threshold is 0 so no anomaly is ever flagged."""
        import time as time_mod
        from collections import deque

        config = RiskConfig(
            frequency_anomaly_multiplier=3.0,
            audit_trail_file=tmp_path / "audit.jsonl",
        )
        agent = RiskManagerAgent(config)

        now = time_mod.time()
        one_hour_ago = now - 3600

        # Only current hour trades, no historical data
        timestamps: deque[float] = deque()
        if current_hour_count > 0:
            # Place trades well within the current hour
            trade_window = 3500.0
            interval = trade_window / (current_hour_count + 1)
            for i in range(current_hour_count):
                timestamps.append((one_hour_ago + 50) + (i + 1) * interval)

        agent._trade_timestamps = timestamps

        result = asyncio.run(agent.check_trade_frequency())

        # With no historical trades, avg_hourly = 0, threshold = 0
        # Implementation: "if threshold > 0 and current_hour_count > threshold"
        # When threshold is 0, condition is False, so no anomaly
        assert result is True, (
            f"No history means threshold=0, no anomaly should be flagged "
            f"regardless of current count ({current_hour_count})"
        )
        assert agent.is_halted is False

    @given(
        historical_trades_per_hour=floats(
            min_value=1.0, max_value=50.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_below_3x_threshold_no_anomaly(
        self,
        historical_trades_per_hour: float,
        tmp_path: Path,
    ) -> None:
        """Current hour count strictly below 3x average should NOT flag anomaly."""
        import time as time_mod
        import math
        from collections import deque

        config = RiskConfig(
            frequency_anomaly_multiplier=3.0,
            audit_trail_file=tmp_path / "audit.jsonl",
        )
        agent = RiskManagerAgent(config)

        now = time_mod.time()
        one_hour_ago = now - 3600
        seven_days_ago = now - (7 * 24 * 3600)

        # Build historical trades
        total_historical = int(historical_trades_per_hour * 168)
        assume(total_historical > 0)

        timestamps: deque[float] = deque()
        # Place historical trades well within the 7-day window (with margin)
        # to avoid timing edge cases where time.time() shifts the boundary
        period_start = seven_days_ago + 60  # 60s margin from start
        period_end = one_hour_ago - 60  # 60s margin from end
        assume(period_end > period_start)
        interval = (period_end - period_start) / total_historical
        for i in range(total_historical):
            timestamps.append(period_start + i * interval)

        # Set current hour count to strictly below threshold
        avg_hourly = total_historical / 168.0
        threshold = avg_hourly * 3.0
        # Use floor - 1 to ensure we're strictly below threshold
        current_hour_count = max(0, int(math.floor(threshold)) - 1)

        if current_hour_count > 0:
            # Place current hour trades well within the hour (with margin)
            interval_current = 3500.0 / (current_hour_count + 1)
            for i in range(current_hour_count):
                timestamps.append((one_hour_ago + 50) + (i + 1) * interval_current)

        agent._trade_timestamps = timestamps

        result = asyncio.run(agent.check_trade_frequency())

        # Strictly below threshold should not flag anomaly
        assert result is True, (
            f"Count {current_hour_count} below threshold {threshold:.4f} "
            f"should not flag anomaly"
        )
        assert agent.is_halted is False



# ══════════════════════════════════════════════════════════════════════════════
# Property 23: Halt Enforcement
# Validates: Requirements 7.8
#
# For any sequence of events where a trading halt is active, all trade requests
# SHALL be rejected until either the halt condition is resolved or the operator
# manually resumes trading. The halt reason and timestamp SHALL be recorded in
# the audit trail.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty23HaltEnforcement:
    """Property 23: Halt Enforcement.

    **Validates: Requirements 7.8**
    """

    @given(
        halt_reason=text(
            min_size=1, max_size=100,
            alphabet=st.characters(blacklist_categories=("Cs",)),
        ),
        num_signals=integers(min_value=1, max_value=10),
        confidence=floats(
            min_value=0.0, max_value=1.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_all_trades_rejected_while_halted(
        self,
        halt_reason: str,
        num_signals: int,
        confidence: float,
        tmp_path: Path,
    ) -> None:
        """All trade requests SHALL be rejected while a trading halt is active."""
        config = RiskConfig(
            audit_trail_file=tmp_path / "audit.jsonl",
            min_eth_reserve=0.0,  # Disable other halt triggers
        )
        agent = RiskManagerAgent(config)
        # Set up portfolio state so other checks don't interfere
        agent.set_portfolio_value_at_midnight(100_000.0)
        agent.set_total_portfolio_value(100_000.0)
        agent.set_eth_balance(1.0)
        agent.set_eth_price(3000.0)

        # Halt trading
        asyncio.run(agent.halt_trading(halt_reason))
        assert agent.is_halted is True

        # Submit multiple trade signals — all must be rejected
        for i in range(num_signals):
            signal = SignalPayload(
                action="buy",
                confidence=confidence,
                source_agent="bottom_detector",
                timestamp=1_700_000_000_000 + i,
                asset_pair="ETH/USDC",
                timeframe="1h",
                indicators={},
            )
            decision = asyncio.run(agent.confirm_trade(signal))
            assert decision.approved is False, (
                f"Signal {i} should be rejected while halted, "
                f"but got approved={decision.approved}"
            )
            assert "halt" in decision.reason.lower(), (
                f"Rejection reason should mention halt, got: {decision.reason}"
            )

    @given(
        halt_reason=text(
            min_size=1, max_size=100,
            alphabet=st.characters(blacklist_categories=("Cs",)),
        ),
        confidence=floats(
            min_value=0.0, max_value=1.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_trades_allowed_after_resume(
        self,
        halt_reason: str,
        confidence: float,
        tmp_path: Path,
    ) -> None:
        """Trade requests SHALL be allowed after operator manually resumes trading."""
        config = RiskConfig(
            audit_trail_file=tmp_path / "audit.jsonl",
            min_eth_reserve=0.0,
        )
        agent = RiskManagerAgent(config)
        agent.set_portfolio_value_at_midnight(100_000.0)
        agent.set_total_portfolio_value(100_000.0)
        agent.set_eth_balance(1.0)
        agent.set_eth_price(3000.0)

        # Halt then resume
        asyncio.run(agent.halt_trading(halt_reason))
        assert agent.is_halted is True

        asyncio.run(agent.resume_trading())
        assert agent.is_halted is False

        # After resume, trade should be approved (no other risk violations)
        signal = SignalPayload(
            action="buy",
            confidence=confidence,
            source_agent="bottom_detector",
            timestamp=1_700_000_000_000,
            asset_pair="ETH/USDC",
            timeframe="1h",
            indicators={},
        )
        decision = asyncio.run(agent.confirm_trade(signal))
        assert decision.approved is True, (
            f"Trade should be approved after resume, "
            f"but got approved={decision.approved}, reason={decision.reason}"
        )

    @given(
        halt_reason=text(
            min_size=1, max_size=100,
            alphabet=st.characters(
                whitelist_categories=("L", "N", "P", "S", "Z"),
                blacklist_categories=("Cs",),
                max_codepoint=127,
            ),
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_halt_reason_and_timestamp_recorded_in_audit(
        self,
        halt_reason: str,
        tmp_path: Path,
    ) -> None:
        """Halt reason and timestamp SHALL be recorded in the audit trail."""
        import json

        audit_file = tmp_path / "audit.jsonl"
        config = RiskConfig(
            audit_trail_file=audit_file,
        )
        agent = RiskManagerAgent(config)

        # Halt trading
        asyncio.run(agent.halt_trading(halt_reason))

        # Read audit trail and verify halt entry exists
        assert audit_file.exists(), "Audit trail file should exist after halt"
        entries = [
            json.loads(line)
            for line in audit_file.read_text(encoding="utf-8").strip().splitlines()
            if line.strip()
        ]

        # Find the halt entry
        halt_entries = [
            e for e in entries if e.get("decision_type") == "halt"
        ]
        assert len(halt_entries) >= 1, (
            f"Expected at least one halt entry in audit trail, "
            f"found {len(halt_entries)}"
        )

        halt_entry = halt_entries[-1]
        # Verify halt reason is recorded
        assert halt_reason in halt_entry["reasoning"], (
            f"Halt reason '{halt_reason}' should be in audit reasoning, "
            f"got: {halt_entry['reasoning']}"
        )
        # Verify timestamp is recorded (ISO-8601 format)
        assert "timestamp" in halt_entry, "Audit entry should have a timestamp"
        assert len(halt_entry["timestamp"]) > 0, "Timestamp should not be empty"

    @given(
        halt_reason=text(
            min_size=1, max_size=100,
            alphabet=st.characters(blacklist_categories=("Cs",)),
        ),
        num_signals_before_resume=integers(min_value=1, max_value=5),
        num_signals_after_resume=integers(min_value=1, max_value=5),
        confidence=floats(
            min_value=0.0, max_value=1.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_halt_persists_until_explicit_resume(
        self,
        halt_reason: str,
        num_signals_before_resume: int,
        num_signals_after_resume: int,
        confidence: float,
        tmp_path: Path,
    ) -> None:
        """Halt SHALL persist — rejecting all trades — until explicit resume."""
        config = RiskConfig(
            audit_trail_file=tmp_path / "audit.jsonl",
            min_eth_reserve=0.0,
        )
        agent = RiskManagerAgent(config)
        agent.set_portfolio_value_at_midnight(100_000.0)
        agent.set_total_portfolio_value(100_000.0)
        agent.set_eth_balance(1.0)
        agent.set_eth_price(3000.0)

        # Halt trading
        asyncio.run(agent.halt_trading(halt_reason))

        # All signals before resume must be rejected
        for i in range(num_signals_before_resume):
            signal = SignalPayload(
                action="buy",
                confidence=confidence,
                source_agent="accumulator",
                timestamp=1_700_000_000_000 + i,
                asset_pair="ETH/USDC",
                timeframe="5m",
                indicators={},
            )
            decision = asyncio.run(agent.confirm_trade(signal))
            assert decision.approved is False, (
                f"Signal {i} before resume should be rejected"
            )

        # Resume trading
        asyncio.run(agent.resume_trading())

        # All signals after resume must be approved
        for i in range(num_signals_after_resume):
            signal = SignalPayload(
                action="sell",
                confidence=confidence,
                source_agent="bottom_detector",
                timestamp=1_700_000_100_000 + i,
                asset_pair="ETH/USDC",
                timeframe="1h",
                indicators={},
            )
            decision = asyncio.run(agent.confirm_trade(signal))
            assert decision.approved is True, (
                f"Signal {i} after resume should be approved, "
                f"got reason: {decision.reason}"
            )



# ══════════════════════════════════════════════════════════════════════════════
# Property 13: Confidence Threshold Signal Filtering
# Validates: Requirements 5.6
#
# For any signal with confidence score C and configured threshold T, the
# Strategy Publisher SHALL publish the signal if and only if C > T. Negative
# thresholds result in all signals being published; thresholds above 1.0
# result in no signals being published.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty13ConfidenceThresholdSignalFiltering:
    """Property 13: Confidence Threshold Signal Filtering.

    **Validates: Requirements 5.6**
    """

    def _make_signal(self, confidence: float) -> "SignalPayload":
        """Create a minimal valid SignalPayload with the given confidence."""
        from src.mcp_agent.models import SignalPayload

        return SignalPayload(
            action="buy",
            confidence=confidence,
            source_agent="test_agent",
            timestamp=1700000000000,
            asset_pair="ETH/USDC",
            timeframe="1h",
            indicators={},
        )

    def _make_publisher(self, threshold: float) -> "StrategyPublisher":
        """Create a StrategyPublisher with the given confidence threshold."""
        from src.mcp_agent.publisher import PublisherConfig, StrategyPublisher

        config = PublisherConfig(confidence_threshold=threshold)
        return StrategyPublisher(config=config)

    @given(
        confidence=floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        threshold=floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    )
    @settings(max_examples=200)
    def test_normal_threshold_publishes_iff_confidence_exceeds(
        self,
        confidence: float,
        threshold: float,
    ) -> None:
        """In normal range [0.0, 1.0], signal is published iff confidence > threshold."""
        publisher = self._make_publisher(threshold)
        signal = self._make_signal(confidence)

        result = publisher._passes_confidence_filter(confidence)
        expected = confidence > threshold

        assert result == expected, (
            f"confidence={confidence}, threshold={threshold}: "
            f"expected _passes_confidence_filter={expected}, got {result}"
        )

    @given(
        confidence=floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        threshold=floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    )
    @settings(max_examples=200)
    def test_ingest_signal_respects_threshold(
        self,
        confidence: float,
        threshold: float,
    ) -> None:
        """ingest_signal() returns True iff confidence > threshold (normal range)."""
        publisher = self._make_publisher(threshold)
        signal = self._make_signal(confidence)

        result = publisher.ingest_signal(signal)
        expected = confidence > threshold

        assert result == expected, (
            f"confidence={confidence}, threshold={threshold}: "
            f"expected ingest_signal={expected}, got {result}"
        )

    @given(
        confidence=floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        threshold=floats(max_value=-0.001, min_value=-100.0, allow_nan=False, allow_infinity=False),
    )
    @settings(max_examples=100)
    def test_negative_threshold_publishes_all_signals(
        self,
        confidence: float,
        threshold: float,
    ) -> None:
        """Negative thresholds result in all signals being published."""
        publisher = self._make_publisher(threshold)
        signal = self._make_signal(confidence)

        # _passes_confidence_filter should always return True
        assert publisher._passes_confidence_filter(confidence) is True, (
            f"Negative threshold={threshold} should publish all signals, "
            f"but confidence={confidence} was filtered out"
        )

        # ingest_signal should always accept
        assert publisher.ingest_signal(signal) is True, (
            f"Negative threshold={threshold} should accept all signals via ingest_signal"
        )

    @given(
        confidence=floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        threshold=floats(min_value=1.001, max_value=100.0, allow_nan=False, allow_infinity=False),
    )
    @settings(max_examples=100)
    def test_threshold_above_one_publishes_no_signals(
        self,
        confidence: float,
        threshold: float,
    ) -> None:
        """Thresholds above 1.0 result in no signals being published."""
        publisher = self._make_publisher(threshold)
        signal = self._make_signal(confidence)

        # _passes_confidence_filter should always return False
        assert publisher._passes_confidence_filter(confidence) is False, (
            f"Threshold={threshold} (>1.0) should publish no signals, "
            f"but confidence={confidence} was accepted"
        )

        # ingest_signal should always reject
        assert publisher.ingest_signal(signal) is False, (
            f"Threshold={threshold} (>1.0) should reject all signals via ingest_signal"
        )

    @given(
        threshold=floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    )
    @settings(max_examples=100)
    def test_confidence_equal_to_threshold_is_not_published(
        self,
        threshold: float,
    ) -> None:
        """Signal with confidence exactly equal to threshold is NOT published (strict >)."""
        publisher = self._make_publisher(threshold)

        # confidence == threshold should NOT pass (strict greater-than)
        assert publisher._passes_confidence_filter(threshold) is False, (
            f"confidence={threshold} == threshold={threshold}: "
            f"should NOT pass (requires strict >)"
        )

    @given(
        confidence=floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
        threshold=floats(
            min_value=-100.0, max_value=100.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(max_examples=200)
    def test_full_range_threshold_consistency(
        self,
        confidence: float,
        threshold: float,
    ) -> None:
        """Unified property: covers negative, normal, and >1.0 threshold ranges."""
        publisher = self._make_publisher(threshold)

        result = publisher._passes_confidence_filter(confidence)

        if threshold < 0:
            expected = True  # negative threshold → all signals published
        elif threshold > 1.0:
            expected = False  # threshold > 1.0 → no signals published
        else:
            expected = confidence > threshold  # normal range → strict comparison

        assert result == expected, (
            f"confidence={confidence}, threshold={threshold}: "
            f"expected {expected}, got {result}"
        )


# ══════════════════════════════════════════════════════════════════════════════
# Property 2: API Key Validation
# Validates: Requirements 2.4
#
# For any string provided as an API key, the MCP Server SHALL accept it as
# valid if and only if it is a non-empty string with length between 32 and 128
# characters (inclusive). All other strings SHALL be rejected.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty2APIKeyValidation:
    """Property 2: API Key Validation.

    **Validates: Requirements 2.4**

    Feature: base-mcp-agent-integration, Property 2: API Key Validation.
    """

    @given(
        api_key=text(
            min_size=32,
            max_size=128,
            alphabet=st.characters(blacklist_categories=("Cs",)),
        ),
    )
    @settings(max_examples=100)
    def test_valid_api_key_is_accepted(self, api_key: str) -> None:
        """Any non-empty string with length 32-128 (inclusive) SHALL be accepted."""
        from src.mcp_agent.mcp_server import validate_api_key

        result = validate_api_key(api_key)
        assert result is None, (
            f"API key of length {len(api_key)} should be accepted (32-128 range), "
            f"but got error: {result}"
        )

    @given(
        api_key=text(
            min_size=1,
            max_size=31,
            alphabet=st.characters(blacklist_categories=("Cs",)),
        ),
    )
    @settings(max_examples=100)
    def test_short_api_key_is_rejected(self, api_key: str) -> None:
        """Any string shorter than 32 characters SHALL be rejected."""
        from src.mcp_agent.mcp_server import validate_api_key

        result = validate_api_key(api_key)
        assert result is not None, (
            f"API key of length {len(api_key)} should be rejected (too short), "
            f"but was accepted"
        )
        assert result.code == "AUTH_INVALID_KEY"

    @given(
        api_key=text(
            min_size=129,
            max_size=300,
            alphabet=st.characters(blacklist_categories=("Cs",)),
        ),
    )
    @settings(max_examples=100)
    def test_long_api_key_is_rejected(self, api_key: str) -> None:
        """Any string longer than 128 characters SHALL be rejected."""
        from src.mcp_agent.mcp_server import validate_api_key

        result = validate_api_key(api_key)
        assert result is not None, (
            f"API key of length {len(api_key)} should be rejected (too long), "
            f"but was accepted"
        )
        assert result.code == "AUTH_INVALID_KEY"

    @settings(max_examples=100)
    @given(data=st.data())
    def test_empty_string_is_rejected(self, data: st.DataObject) -> None:
        """An empty string SHALL be rejected."""
        from src.mcp_agent.mcp_server import validate_api_key

        result = validate_api_key("")
        assert result is not None, (
            "Empty string API key should be rejected, but was accepted"
        )
        assert result.code == "AUTH_INVALID_KEY"

    def test_none_is_rejected(self) -> None:
        """None API key SHALL be rejected."""
        from src.mcp_agent.mcp_server import validate_api_key

        result = validate_api_key(None)
        assert result is not None, (
            "None API key should be rejected, but was accepted"
        )
        assert result.code == "AUTH_INVALID_KEY"

    @given(
        api_key=text(
            alphabet=st.characters(blacklist_categories=("Cs",)),
            min_size=0,
            max_size=300,
        ),
    )
    @settings(max_examples=200)
    def test_acceptance_iff_length_32_to_128(self, api_key: str) -> None:
        """Unified property: accepted iff 32 <= len(key) <= 128 and key is non-empty."""
        from src.mcp_agent.mcp_server import validate_api_key

        result = validate_api_key(api_key)
        expected_valid = 32 <= len(api_key) <= 128

        if expected_valid:
            assert result is None, (
                f"API key of length {len(api_key)} should be accepted "
                f"(within 32-128 range), but got error: {result}"
            )
        else:
            assert result is not None, (
                f"API key of length {len(api_key)} should be rejected "
                f"(outside 32-128 range), but was accepted"
            )
            assert result.code == "AUTH_INVALID_KEY"

    @given(
        length=st.integers(min_value=32, max_value=128),
    )
    @settings(max_examples=100)
    def test_boundary_lengths_accepted(self, length: int) -> None:
        """Any key with length exactly in [32, 128] SHALL be accepted."""
        from src.mcp_agent.mcp_server import validate_api_key

        api_key = "a" * length
        result = validate_api_key(api_key)
        assert result is None, (
            f"API key of exact length {length} should be accepted, "
            f"but got error: {result}"
        )

    def test_boundary_31_rejected(self) -> None:
        """Key of length 31 (just below minimum) SHALL be rejected."""
        from src.mcp_agent.mcp_server import validate_api_key

        api_key = "a" * 31
        result = validate_api_key(api_key)
        assert result is not None, (
            "API key of length 31 should be rejected (below minimum 32)"
        )

    def test_boundary_129_rejected(self) -> None:
        """Key of length 129 (just above maximum) SHALL be rejected."""
        from src.mcp_agent.mcp_server import validate_api_key

        api_key = "a" * 129
        result = validate_api_key(api_key)
        assert result is not None, (
            "API key of length 129 should be rejected (above maximum 128)"
        )


# ══════════════════════════════════════════════════════════════════════════════
# Property 14: Execution Mode Validation
# Validates: Requirements 6.1
#
# For any string value of the EXECUTION_MODE environment variable, the system
# SHALL accept it if and only if it is exactly one of "legacy", "mcp", or
# "dual". All other values SHALL be rejected with a configuration error
# (ValueError).
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty14ExecutionModeValidation:
    """Property 14: Execution Mode Validation.

    **Validates: Requirements 6.1**

    Feature: base-mcp-agent-integration, Property 14: Execution Mode Validation.
    """

    VALID_MODES = ("legacy", "mcp", "dual")

    @given(
        mode=st.sampled_from([
            "legacy", "mcp", "dual",
            "Legacy", "MCP", "Dual",
            "LEGACY", "MCP", "DUAL",
            "LegAcY", "McP", "DuAl",
        ]),
    )
    @settings(max_examples=100)
    def test_valid_modes_are_accepted(self, mode: str) -> None:
        """Valid execution modes (case-insensitive) SHALL be accepted."""
        from src.mcp_agent.migration import MigrationManager

        os.environ["EXECUTION_MODE"] = mode
        try:
            manager = MigrationManager()
            result = manager.execution_mode
            assert result in self.VALID_MODES, (
                f"execution_mode returned '{result}' which is not one of {self.VALID_MODES}"
            )
            assert result == mode.strip().lower(), (
                f"Expected '{mode.strip().lower()}', got '{result}'"
            )
        finally:
            os.environ.pop("EXECUTION_MODE", None)

    @given(
        mode=text(
            min_size=1,
            max_size=100,
            alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters=("\x00",)),
        ).filter(lambda s: s.strip().lower() not in ("legacy", "mcp", "dual")),
    )
    @settings(max_examples=100)
    def test_invalid_modes_are_rejected_with_valueerror(self, mode: str) -> None:
        """Any string not matching valid modes SHALL be rejected with ValueError."""
        from src.mcp_agent.migration import MigrationManager

        os.environ["EXECUTION_MODE"] = mode
        try:
            manager = MigrationManager()
            with pytest.raises(ValueError):
                _ = manager.execution_mode
        finally:
            os.environ.pop("EXECUTION_MODE", None)

    @given(
        mode=st.sampled_from([
            "Legacy", "LEGACY", "lEgAcY",
            "Mcp", "MCP", "mCp",
            "Dual", "DUAL", "dUaL",
        ]),
    )
    @settings(max_examples=100)
    def test_case_insensitive_acceptance(self, mode: str) -> None:
        """Execution mode validation SHALL be case-insensitive."""
        from src.mcp_agent.migration import MigrationManager

        os.environ["EXECUTION_MODE"] = mode
        try:
            manager = MigrationManager()
            result = manager.execution_mode
            assert result == mode.strip().lower(), (
                f"Mode '{mode}' should normalize to '{mode.strip().lower()}', got '{result}'"
            )
        finally:
            os.environ.pop("EXECUTION_MODE", None)

    @given(
        mode=st.one_of(
            st.just(""),
            st.just(" "),
            st.just("  "),
            text(
                min_size=1,
                max_size=50,
                alphabet=st.characters(
                    whitelist_categories=("L", "N", "P"),
                    blacklist_categories=("Cs",),
                    blacklist_characters=("\x00",),
                ),
            ).filter(lambda s: s.strip().lower() not in ("legacy", "mcp", "dual")),
        ),
    )
    @settings(max_examples=100)
    def test_empty_and_arbitrary_strings_are_rejected(self, mode: str) -> None:
        """Empty strings and arbitrary non-valid strings SHALL raise ValueError."""
        from src.mcp_agent.migration import MigrationManager

        os.environ["EXECUTION_MODE"] = mode
        try:
            manager = MigrationManager()
            # Empty string after strip falls through to default "legacy" in some impls
            # but if set explicitly, it should be validated
            if mode.strip().lower() in ("legacy", "mcp", "dual"):
                # This shouldn't happen given our filter, but guard against it
                result = manager.execution_mode
                assert result in self.VALID_MODES
            else:
                with pytest.raises(ValueError):
                    _ = manager.execution_mode
        finally:
            os.environ.pop("EXECUTION_MODE", None)

    @given(
        valid_mode=st.sampled_from(["legacy", "mcp", "dual"]),
        padding=st.sampled_from(["", " ", "  ", "\t", "\n"]),
    )
    @settings(max_examples=100)
    def test_whitespace_padded_valid_modes(self, valid_mode: str, padding: str) -> None:
        """Valid modes with leading/trailing whitespace SHALL be accepted after strip."""
        from src.mcp_agent.migration import MigrationManager

        padded_mode = padding + valid_mode + padding
        os.environ["EXECUTION_MODE"] = padded_mode
        try:
            manager = MigrationManager()
            result = manager.execution_mode
            assert result == valid_mode, (
                f"Padded mode '{repr(padded_mode)}' should resolve to '{valid_mode}', "
                f"got '{result}'"
            )
        finally:
            os.environ.pop("EXECUTION_MODE", None)

    @settings(max_examples=100)
    @given(data=st.data())
    def test_unset_env_defaults_to_legacy(self, data: st.DataObject) -> None:
        """When EXECUTION_MODE is not set, it SHALL default to 'legacy'."""
        from src.mcp_agent.migration import MigrationManager

        # Ensure env var is not set
        os.environ.pop("EXECUTION_MODE", None)
        try:
            manager = MigrationManager()
            result = manager.execution_mode
            assert result == "legacy", (
                f"Unset EXECUTION_MODE should default to 'legacy', got '{result}'"
            )
        finally:
            os.environ.pop("EXECUTION_MODE", None)


# ══════════════════════════════════════════════════════════════════════════════
# Property 8: Coordinator State Round-Trip
# Validates: Requirements 3.9
#
# For any valid CoordinatorState object, writing it to the state file and
# reading it back SHALL produce an equivalent object with identical field values
# for all agents' health status, last signal, heartbeat timestamps, and restart
# counts.
# ══════════════════════════════════════════════════════════════════════════════


@composite
def agent_state_strategy(draw: st.DrawFn) -> AgentState:
    """Generate a random AgentState for property testing."""
    from src.mcp_agent.models import AgentState, AgentHealthStatus

    agent_id = draw(text(
        min_size=1, max_size=30,
        alphabet=st.characters(whitelist_categories=("L", "N"), whitelist_characters="_-"),
    ))
    health_status = draw(st.sampled_from(list(AgentHealthStatus)))
    last_heartbeat_ts = draw(integers(min_value=0, max_value=2**40))
    restart_count = draw(integers(min_value=0, max_value=10))

    # Optionally include a last_signal
    include_signal = draw(st.booleans())
    last_signal = None
    if include_signal:
        last_signal = SignalPayload(
            action=draw(st.sampled_from(["buy", "sell", "hold"])),
            confidence=draw(floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False)),
            source_agent=draw(text(
                min_size=1, max_size=20,
                alphabet=st.characters(whitelist_categories=("L", "N")),
            )),
            timestamp=draw(integers(min_value=1, max_value=2**40)),
            asset_pair=draw(st.sampled_from(["ETH/USDC", "BTC/USDC", "ETH/BTC"])),
            timeframe=draw(st.sampled_from(["1m", "5m", "15m", "1h", "4h", "1d", "1w"])),
            indicators=draw(st.dictionaries(
                keys=text(min_size=1, max_size=20, alphabet=st.characters(whitelist_categories=("L", "N"))),
                values=floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False),
                min_size=0,
                max_size=5,
            )),
        )

    return AgentState(
        agent_id=agent_id,
        last_signal=last_signal,
        health_status=health_status,
        last_heartbeat_ts=last_heartbeat_ts,
        restart_count=restart_count,
    )


@composite
def coordinator_state_strategy(draw: st.DrawFn) -> "CoordinatorState":
    """Generate a random CoordinatorState for property testing."""
    from src.mcp_agent.models import CoordinatorState

    num_agents = draw(integers(min_value=0, max_value=5))
    agents: dict[str, "AgentState"] = {}
    for _ in range(num_agents):
        agent_state = draw(agent_state_strategy())
        agents[agent_state.agent_id] = agent_state

    halt_active = draw(st.booleans())
    halt_reason = draw(text(
        min_size=0, max_size=100,
        alphabet=st.characters(whitelist_categories=("L", "N", "P", "Z"), blacklist_characters=("\x00",)),
    )) if halt_active else ""
    last_updated_ts = draw(integers(min_value=0, max_value=2**40))

    return CoordinatorState(
        agents=agents,
        halt_active=halt_active,
        halt_reason=halt_reason,
        last_updated_ts=last_updated_ts,
    )


class TestProperty8CoordinatorStateRoundTrip:
    """Property 8: Coordinator State Round-Trip.

    **Validates: Requirements 3.9**

    Feature: base-mcp-agent-integration, Property 8: Coordinator State Round-Trip.
    """

    @given(state=coordinator_state_strategy())
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
    )
    def test_state_round_trip_preserves_all_fields(
        self,
        state: "CoordinatorState",
    ) -> None:
        """Writing CoordinatorState and reading it back produces an equivalent object.

        All agents' health status, last signal, heartbeat timestamps, and restart
        counts SHALL be identical after round-trip.
        """
        from src.mcp_agent.coordinator import AgentCoordinator, CoordinatorConfig
        from src.mcp_agent.models import CoordinatorState

        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "coordinator_state.json"
            config = CoordinatorConfig(state_file=state_file)
            coordinator = AgentCoordinator(config=config)

            # Set the coordinator's internal state to our generated state
            coordinator._state = state

            # Save state to disk
            coordinator.save_state()

            # Capture the state after save (save_state updates last_updated_ts)
            saved_state = coordinator._state

            # Load state from disk using a fresh coordinator instance
            config2 = CoordinatorConfig(state_file=state_file)
            coordinator2 = AgentCoordinator(config=config2)
            loaded_state = coordinator2.state

            # Verify all agent fields are identical
            assert set(loaded_state.agents.keys()) == set(saved_state.agents.keys()), (
                f"Agent keys mismatch. "
                f"Expected: {set(saved_state.agents.keys())}, "
                f"Got: {set(loaded_state.agents.keys())}"
            )

            for agent_id in saved_state.agents:
                original = saved_state.agents[agent_id]
                loaded = loaded_state.agents[agent_id]

                assert loaded.agent_id == original.agent_id, (
                    f"Agent '{agent_id}' agent_id mismatch"
                )
                assert loaded.health_status == original.health_status, (
                    f"Agent '{agent_id}' health_status mismatch: "
                    f"{loaded.health_status} != {original.health_status}"
                )
                assert loaded.last_heartbeat_ts == original.last_heartbeat_ts, (
                    f"Agent '{agent_id}' last_heartbeat_ts mismatch: "
                    f"{loaded.last_heartbeat_ts} != {original.last_heartbeat_ts}"
                )
                assert loaded.restart_count == original.restart_count, (
                    f"Agent '{agent_id}' restart_count mismatch: "
                    f"{loaded.restart_count} != {original.restart_count}"
                )

                # Verify last_signal round-trip
                if original.last_signal is None:
                    assert loaded.last_signal is None, (
                        f"Agent '{agent_id}' last_signal should be None"
                    )
                else:
                    assert loaded.last_signal is not None, (
                        f"Agent '{agent_id}' last_signal should not be None"
                    )
                    assert loaded.last_signal.action == original.last_signal.action
                    assert loaded.last_signal.confidence == original.last_signal.confidence
                    assert loaded.last_signal.source_agent == original.last_signal.source_agent
                    assert loaded.last_signal.timestamp == original.last_signal.timestamp
                    assert loaded.last_signal.asset_pair == original.last_signal.asset_pair
                    assert loaded.last_signal.timeframe == original.last_signal.timeframe
                    assert loaded.last_signal.indicators == original.last_signal.indicators

            # Verify top-level coordinator fields
            assert loaded_state.halt_active == saved_state.halt_active, (
                f"halt_active mismatch: {loaded_state.halt_active} != {saved_state.halt_active}"
            )
            assert loaded_state.halt_reason == saved_state.halt_reason, (
                f"halt_reason mismatch: {loaded_state.halt_reason!r} != {saved_state.halt_reason!r}"
            )
            assert loaded_state.last_updated_ts == saved_state.last_updated_ts, (
                f"last_updated_ts mismatch: {loaded_state.last_updated_ts} != {saved_state.last_updated_ts}"
            )

    @given(state=coordinator_state_strategy())
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
    )
    def test_state_round_trip_model_equality(
        self,
        state: "CoordinatorState",
    ) -> None:
        """Round-trip via save/load produces a model that equals the saved model via model_dump."""
        from src.mcp_agent.coordinator import AgentCoordinator, CoordinatorConfig
        from src.mcp_agent.models import CoordinatorState

        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "coordinator_state.json"
            config = CoordinatorConfig(state_file=state_file)
            coordinator = AgentCoordinator(config=config)

            # Set state and save
            coordinator._state = state
            coordinator.save_state()

            # Get the serialized form of what was saved
            saved_dump = coordinator._state.model_dump()

            # Load and compare via model_dump
            loaded_state = CoordinatorState.model_validate_json(
                state_file.read_text(encoding="utf-8")
            )
            loaded_dump = loaded_state.model_dump()

            assert loaded_dump == saved_dump, (
                f"Model dump mismatch after round-trip.\n"
                f"Saved: {saved_dump}\n"
                f"Loaded: {loaded_dump}"
            )

    @given(state=coordinator_state_strategy())
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
    )
    def test_state_file_is_valid_json(
        self,
        state: "CoordinatorState",
    ) -> None:
        """The state file written by save_state is always valid JSON."""
        import json
        from src.mcp_agent.coordinator import AgentCoordinator, CoordinatorConfig

        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "coordinator_state.json"
            config = CoordinatorConfig(state_file=state_file)
            coordinator = AgentCoordinator(config=config)

            coordinator._state = state
            coordinator.save_state()

            # File must exist and be valid JSON
            assert state_file.exists(), "State file was not created"
            raw = state_file.read_text(encoding="utf-8")
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as e:
                pytest.fail(f"State file is not valid JSON: {e}")

            # Must be a dict with expected top-level keys
            assert isinstance(parsed, dict), "State file root must be a JSON object"
            assert "agents" in parsed, "State file must contain 'agents' key"
            assert "halt_active" in parsed, "State file must contain 'halt_active' key"
            assert "halt_reason" in parsed, "State file must contain 'halt_reason' key"
            assert "last_updated_ts" in parsed, "State file must contain 'last_updated_ts' key"


# ══════════════════════════════════════════════════════════════════════════════
# Property 7: Conflict Resolution Priority
# Validates: Requirements 3.8
#
# For any set of signals received within a 2-second window where at least two
# signals have opposing actions (buy vs sell, or buy/sell vs hold), the Agent
# Coordinator SHALL resolve the conflict by selecting the signal from the
# highest-priority agent according to the hierarchy:
# Risk_Manager_Agent (priority 3) > Bottom_Detector_Agent (priority 2) >
# Accumulator_Agent (priority 1), discarding all lower-priority conflicting
# signals.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty7ConflictResolutionPriority:
    """Property 7: Conflict Resolution Priority.

    **Validates: Requirements 3.8**

    Feature: base-mcp-agent-integration, Property 7: Conflict Resolution Priority.
    """

    # Agent source names mapped to their priority levels
    AGENT_SOURCES = {
        "risk_manager_agent": 3,
        "bottom_detector_agent": 2,
        "accumulator_agent": 1,
    }

    def _make_signal(
        self, action: str, source_agent: str, timestamp: int = 1_700_000_000_000
    ) -> SignalPayload:
        """Create a SignalPayload with the given action and source agent."""
        return SignalPayload(
            action=action,
            confidence=0.8,
            source_agent=source_agent,
            timestamp=timestamp,
            asset_pair="ETH/USDC",
            timeframe="1h",
            indicators={},
        )

    def _get_priority(self, source_agent: str) -> int:
        """Get the priority for a source agent name (matching coordinator logic)."""
        source_lower = source_agent.lower()
        if "risk" in source_lower:
            return 3
        elif "bottom" in source_lower:
            return 2
        elif "accumulator" in source_lower:
            return 1
        return 0

    @given(
        actions=lists(
            st.sampled_from(["buy", "sell", "hold"]),
            min_size=2,
            max_size=6,
        ),
        sources=lists(
            st.sampled_from([
                "risk_manager_agent",
                "bottom_detector_agent",
                "accumulator_agent",
            ]),
            min_size=2,
            max_size=6,
        ),
    )
    @settings(max_examples=200)
    def test_highest_priority_signal_wins_conflict(
        self,
        actions: list[str],
        sources: list[str],
    ) -> None:
        """The signal from the highest-priority agent wins in a conflict."""
        from src.mcp_agent.coordinator import AgentCoordinator, CoordinatorConfig

        # Ensure we have at least 2 signals
        n = min(len(actions), len(sources))
        assume(n >= 2)
        actions = actions[:n]
        sources = sources[:n]

        # Build signals
        signals = [
            self._make_signal(action, source, timestamp=1_700_000_000_000 + i)
            for i, (action, source) in enumerate(zip(actions, sources))
        ]

        # Ensure there's an actual conflict (opposing actions)
        action_set = set(actions)
        has_buy = "buy" in action_set
        has_sell = "sell" in action_set
        has_hold = "hold" in action_set
        has_conflict = (has_buy and has_sell) or ((has_buy or has_sell) and has_hold)
        assume(has_conflict)

        # Resolve conflict
        config = CoordinatorConfig(
            state_file=Path("./logs/test_coordinator_state.json"),
        )
        coordinator = AgentCoordinator(config=config)
        winner = coordinator.resolve_conflict(signals)

        # The winner must not be None (we have signals)
        assert winner is not None, "resolve_conflict should return a winner when signals are provided"

        # The winner must be the signal with the highest priority
        max_priority = max(self._get_priority(s.source_agent) for s in signals)
        winner_priority = self._get_priority(winner.source_agent)

        assert winner_priority == max_priority, (
            f"Expected winner priority {max_priority}, got {winner_priority}. "
            f"Winner source: '{winner.source_agent}'. "
            f"All signals: {[(s.source_agent, s.action, self._get_priority(s.source_agent)) for s in signals]}"
        )

    @given(
        action_pair=st.sampled_from([
            ("buy", "sell"),
            ("sell", "buy"),
            ("buy", "hold"),
            ("sell", "hold"),
            ("hold", "buy"),
            ("hold", "sell"),
        ]),
        high_source=st.sampled_from([
            "risk_manager_agent",
            "bottom_detector_agent",
        ]),
        low_source=st.sampled_from([
            "bottom_detector_agent",
            "accumulator_agent",
        ]),
    )
    @settings(max_examples=200)
    def test_lower_priority_signals_are_discarded(
        self,
        action_pair: tuple[str, str],
        high_source: str,
        low_source: str,
    ) -> None:
        """Lower-priority conflicting signals are discarded; only highest wins."""
        from src.mcp_agent.coordinator import AgentCoordinator, CoordinatorConfig

        # Ensure high_source actually has higher priority than low_source
        assume(self._get_priority(high_source) > self._get_priority(low_source))

        high_action, low_action = action_pair

        signals = [
            self._make_signal(high_action, high_source, timestamp=1_700_000_000_000),
            self._make_signal(low_action, low_source, timestamp=1_700_000_000_001),
        ]

        config = CoordinatorConfig(
            state_file=Path("./logs/test_coordinator_state.json"),
        )
        coordinator = AgentCoordinator(config=config)
        winner = coordinator.resolve_conflict(signals)

        assert winner is not None
        # The winner must be from the higher-priority source
        assert winner.source_agent == high_source, (
            f"Expected winner from '{high_source}' (priority {self._get_priority(high_source)}), "
            f"got '{winner.source_agent}' (priority {self._get_priority(winner.source_agent)})"
        )
        # The winner's action must match the high-priority signal's action
        assert winner.action == high_action, (
            f"Expected winner action '{high_action}', got '{winner.action}'"
        )

    @given(
        action=st.sampled_from(["buy", "sell", "hold"]),
        opposing_action=st.sampled_from(["buy", "sell", "hold"]),
        third_action=st.sampled_from(["buy", "sell", "hold"]),
    )
    @settings(max_examples=200)
    def test_risk_manager_always_wins_over_others(
        self,
        action: str,
        opposing_action: str,
        third_action: str,
    ) -> None:
        """Risk Manager Agent (priority 3) always wins over Bottom Detector and Accumulator."""
        from src.mcp_agent.coordinator import AgentCoordinator, CoordinatorConfig

        # Ensure there's a conflict
        action_set = {action, opposing_action, third_action}
        has_buy = "buy" in action_set
        has_sell = "sell" in action_set
        has_hold = "hold" in action_set
        has_conflict = (has_buy and has_sell) or ((has_buy or has_sell) and has_hold)
        assume(has_conflict)

        signals = [
            self._make_signal(action, "risk_manager_agent", timestamp=1_700_000_000_000),
            self._make_signal(opposing_action, "bottom_detector_agent", timestamp=1_700_000_000_001),
            self._make_signal(third_action, "accumulator_agent", timestamp=1_700_000_000_002),
        ]

        config = CoordinatorConfig(
            state_file=Path("./logs/test_coordinator_state.json"),
        )
        coordinator = AgentCoordinator(config=config)
        winner = coordinator.resolve_conflict(signals)

        assert winner is not None
        assert winner.source_agent == "risk_manager_agent", (
            f"Risk Manager should always win, but got '{winner.source_agent}'"
        )
        assert winner.action == action, (
            f"Winner action should be '{action}' (risk manager's action), got '{winner.action}'"
        )

    @given(
        bottom_action=st.sampled_from(["buy", "sell", "hold"]),
        accumulator_action=st.sampled_from(["buy", "sell", "hold"]),
    )
    @settings(max_examples=100)
    def test_bottom_detector_wins_over_accumulator(
        self,
        bottom_action: str,
        accumulator_action: str,
    ) -> None:
        """Bottom Detector Agent (priority 2) wins over Accumulator Agent (priority 1)."""
        from src.mcp_agent.coordinator import AgentCoordinator, CoordinatorConfig

        # Ensure there's a conflict between the two actions
        action_set = {bottom_action, accumulator_action}
        has_buy = "buy" in action_set
        has_sell = "sell" in action_set
        has_hold = "hold" in action_set
        has_conflict = (has_buy and has_sell) or ((has_buy or has_sell) and has_hold)
        assume(has_conflict)

        signals = [
            self._make_signal(bottom_action, "bottom_detector_agent", timestamp=1_700_000_000_000),
            self._make_signal(accumulator_action, "accumulator_agent", timestamp=1_700_000_000_001),
        ]

        config = CoordinatorConfig(
            state_file=Path("./logs/test_coordinator_state.json"),
        )
        coordinator = AgentCoordinator(config=config)
        winner = coordinator.resolve_conflict(signals)

        assert winner is not None
        assert winner.source_agent == "bottom_detector_agent", (
            f"Bottom Detector should win over Accumulator, but got '{winner.source_agent}'"
        )
        assert winner.action == bottom_action, (
            f"Winner action should be '{bottom_action}', got '{winner.action}'"
        )

    @given(
        confidence_values=lists(
            floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
            min_size=2,
            max_size=5,
        ),
        sources=lists(
            st.sampled_from([
                "risk_manager_agent",
                "bottom_detector_agent",
                "accumulator_agent",
            ]),
            min_size=2,
            max_size=5,
        ),
    )
    @settings(max_examples=100)
    def test_priority_based_not_confidence_based(
        self,
        confidence_values: list[float],
        sources: list[str],
    ) -> None:
        """Resolution is based on agent priority, not confidence score."""
        from src.mcp_agent.coordinator import AgentCoordinator, CoordinatorConfig

        n = min(len(confidence_values), len(sources))
        assume(n >= 2)
        confidence_values = confidence_values[:n]
        sources = sources[:n]

        # Assign alternating buy/sell to ensure conflict
        actions = ["buy" if i % 2 == 0 else "sell" for i in range(n)]

        signals = [
            SignalPayload(
                action=actions[i],
                confidence=confidence_values[i],
                source_agent=sources[i],
                timestamp=1_700_000_000_000 + i,
                asset_pair="ETH/USDC",
                timeframe="1h",
                indicators={},
            )
            for i in range(n)
        ]

        config = CoordinatorConfig(
            state_file=Path("./logs/test_coordinator_state.json"),
        )
        coordinator = AgentCoordinator(config=config)
        winner = coordinator.resolve_conflict(signals)

        assert winner is not None

        # Winner must be from the highest-priority source regardless of confidence
        max_priority = max(self._get_priority(s.source_agent) for s in signals)
        winner_priority = self._get_priority(winner.source_agent)

        assert winner_priority == max_priority, (
            f"Resolution should be priority-based, not confidence-based. "
            f"Expected priority {max_priority}, got {winner_priority}. "
            f"Confidences: {confidence_values}, Sources: {sources}"
        )

    @settings(max_examples=100)
    @given(st.data())
    def test_empty_signals_returns_none(self, data: st.DataObject) -> None:
        """resolve_conflict with empty list returns None."""
        from src.mcp_agent.coordinator import AgentCoordinator, CoordinatorConfig

        config = CoordinatorConfig(
            state_file=Path("./logs/test_coordinator_state.json"),
        )
        coordinator = AgentCoordinator(config=config)
        result = coordinator.resolve_conflict([])

        assert result is None, "Empty signal list should return None"


# ══════════════════════════════════════════════════════════════════════════════
# Property 25: Heartbeat Timeout Detection
# Validates: Requirements 8.7
#
# For any agent with a last_heartbeat timestamp and a current observation time,
# if the difference exceeds 30 seconds, the Agent Coordinator SHALL mark that
# agent's status as "unresponsive" (error state) and emit a state transition
# event with reason "heartbeat timeout". If the difference is 30 seconds or
# less, the agent SHALL remain in its current state.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty25HeartbeatTimeoutDetection:
    """Property 25: Heartbeat Timeout Detection.

    **Validates: Requirements 8.7**

    Feature: base-mcp-agent-integration, Property 25: Heartbeat Timeout Detection.
    """

    @given(
        elapsed_seconds=floats(
            min_value=30.01, max_value=600.0,
            allow_nan=False, allow_infinity=False,
        ),
        agent_id=text(
            min_size=1, max_size=30,
            alphabet=st.characters(whitelist_categories=("L", "N"), whitelist_characters="_-"),
        ),
    )
    @settings(max_examples=100)
    def test_heartbeat_exceeding_30s_marks_agent_unresponsive(
        self,
        elapsed_seconds: float,
        agent_id: str,
    ) -> None:
        """Agent with heartbeat older than 30s SHALL be marked as error with reason 'heartbeat timeout'."""
        from unittest.mock import patch

        from src.mcp_agent.observability import ObservabilityManager

        manager = ObservabilityManager()
        manager.register_agent(agent_id)

        # Set agent to RUNNING state so it's eligible for heartbeat checks
        manager.transition_agent_state(agent_id, AgentStatus.RUNNING, reason="started")

        # Simulate a heartbeat that occurred `elapsed_seconds` ago
        fake_now = 1_700_000_000.0
        heartbeat_time = fake_now - elapsed_seconds

        # Set the last heartbeat timestamp directly
        manager.health_tracker._agents[agent_id].last_heartbeat = heartbeat_time

        # Patch time.time() to return our fake_now
        with patch("src.mcp_agent.observability.time.time", return_value=fake_now):
            unresponsive = manager.check_heartbeat_timeouts()

        # Property: agent should be marked as unresponsive
        assert agent_id in unresponsive, (
            f"Agent '{agent_id}' with heartbeat {elapsed_seconds:.2f}s ago "
            f"(>30s) should be marked unresponsive"
        )

        # Verify status is ERROR
        health = manager.health_tracker.get_health(agent_id)
        assert health is not None
        assert health.status == AgentStatus.ERROR, (
            f"Agent status should be ERROR (unresponsive), got {health.status}"
        )

        # Verify state transition event was emitted with correct reason
        events = manager.state_emitter.get_recent_events(limit=10)
        timeout_events = [
            e for e in events
            if e.agent_id == agent_id
            and e.new_state == AgentStatus.ERROR
            and e.reason == "heartbeat timeout"
        ]
        assert len(timeout_events) >= 1, (
            f"Expected a state transition event with reason 'heartbeat timeout' "
            f"for agent '{agent_id}', found none. Events: {events}"
        )

    @given(
        elapsed_seconds=floats(
            min_value=0.0, max_value=30.0,
            allow_nan=False, allow_infinity=False,
        ),
        agent_id=text(
            min_size=1, max_size=30,
            alphabet=st.characters(whitelist_categories=("L", "N"), whitelist_characters="_-"),
        ),
    )
    @settings(max_examples=100)
    def test_heartbeat_within_30s_agent_remains_in_current_state(
        self,
        elapsed_seconds: float,
        agent_id: str,
    ) -> None:
        """Agent with heartbeat 30s or less old SHALL remain in its current state."""
        from unittest.mock import patch

        from src.mcp_agent.observability import ObservabilityManager

        manager = ObservabilityManager()
        manager.register_agent(agent_id)

        # Set agent to RUNNING state
        manager.transition_agent_state(agent_id, AgentStatus.RUNNING, reason="started")

        # Simulate a heartbeat that occurred `elapsed_seconds` ago (within threshold)
        fake_now = 1_700_000_000.0
        heartbeat_time = fake_now - elapsed_seconds

        manager.health_tracker._agents[agent_id].last_heartbeat = heartbeat_time

        # Record events before the check to compare
        events_before = len(manager.state_emitter.get_recent_events(limit=1000))

        with patch("src.mcp_agent.observability.time.time", return_value=fake_now):
            unresponsive = manager.check_heartbeat_timeouts()

        # Property: agent should NOT be marked as unresponsive
        assert agent_id not in unresponsive, (
            f"Agent '{agent_id}' with heartbeat {elapsed_seconds:.2f}s ago "
            f"(<=30s) should NOT be marked unresponsive"
        )

        # Verify status remains RUNNING
        health = manager.health_tracker.get_health(agent_id)
        assert health is not None
        assert health.status == AgentStatus.RUNNING, (
            f"Agent status should remain RUNNING, got {health.status}"
        )

        # Verify no new state transition events were emitted for this agent
        events_after = manager.state_emitter.get_recent_events(limit=1000)
        new_timeout_events = [
            e for e in events_after[events_before:]
            if e.agent_id == agent_id and e.reason == "heartbeat timeout"
        ]
        assert len(new_timeout_events) == 0, (
            f"No heartbeat timeout events should be emitted for agent "
            f"with heartbeat {elapsed_seconds:.2f}s ago (<=30s)"
        )

    @given(
        elapsed_seconds=floats(
            min_value=30.01, max_value=600.0,
            allow_nan=False, allow_infinity=False,
        ),
        agent_id=text(
            min_size=1, max_size=30,
            alphabet=st.characters(whitelist_categories=("L", "N"), whitelist_characters="_-"),
        ),
    )
    @settings(max_examples=100)
    def test_heartbeat_timeout_emits_state_transition_event(
        self,
        elapsed_seconds: float,
        agent_id: str,
    ) -> None:
        """State transition event SHALL have previous_state=RUNNING, new_state=ERROR, reason='heartbeat timeout'."""
        from unittest.mock import patch

        from src.mcp_agent.observability import ObservabilityManager

        manager = ObservabilityManager()
        manager.register_agent(agent_id)
        manager.transition_agent_state(agent_id, AgentStatus.RUNNING, reason="started")

        fake_now = 1_700_000_000.0
        manager.health_tracker._agents[agent_id].last_heartbeat = fake_now - elapsed_seconds

        with patch("src.mcp_agent.observability.time.time", return_value=fake_now):
            manager.check_heartbeat_timeouts()

        # Find the heartbeat timeout transition event
        events = manager.state_emitter.get_recent_events(limit=100)
        timeout_events = [
            e for e in events
            if e.agent_id == agent_id and e.reason == "heartbeat timeout"
        ]

        assert len(timeout_events) >= 1, (
            f"Expected heartbeat timeout event for agent '{agent_id}'"
        )

        event = timeout_events[-1]
        assert event.previous_state == AgentStatus.RUNNING, (
            f"Previous state should be RUNNING, got {event.previous_state}"
        )
        assert event.new_state == AgentStatus.ERROR, (
            f"New state should be ERROR, got {event.new_state}"
        )
        assert event.reason == "heartbeat timeout", (
            f"Reason should be 'heartbeat timeout', got '{event.reason}'"
        )

    @given(
        elapsed_seconds=floats(
            min_value=0.0, max_value=600.0,
            allow_nan=False, allow_infinity=False,
        ),
        agent_id=text(
            min_size=1, max_size=30,
            alphabet=st.characters(whitelist_categories=("L", "N"), whitelist_characters="_-"),
        ),
    )
    @settings(max_examples=100)
    def test_boundary_at_exactly_30_seconds_no_timeout(
        self,
        elapsed_seconds: float,
        agent_id: str,
    ) -> None:
        """Heartbeat at exactly 30 seconds SHALL NOT trigger timeout (requires strictly greater than)."""
        from unittest.mock import patch

        from src.mcp_agent.observability import AgentHealthTracker

        tracker = AgentHealthTracker()
        tracker.register_agent(agent_id)
        tracker.update_status(agent_id, AgentStatus.RUNNING)

        fake_now = 1_700_000_000.0
        # Set heartbeat to exactly 30 seconds ago
        tracker._agents[agent_id].last_heartbeat = fake_now - 30.0

        with patch("src.mcp_agent.observability.time.time", return_value=fake_now):
            is_timed_out = tracker.check_heartbeat_timeout(agent_id)

        # Exactly 30s should NOT be timed out (implementation uses > not >=)
        assert is_timed_out is False, (
            "Heartbeat exactly at 30s should NOT be considered timed out "
            "(threshold is strictly greater than 30s)"
        )

    @given(
        elapsed_seconds=floats(
            min_value=30.01, max_value=600.0,
            allow_nan=False, allow_infinity=False,
        ),
        agent_id=text(
            min_size=1, max_size=30,
            alphabet=st.characters(whitelist_categories=("L", "N"), whitelist_characters="_-"),
        ),
        initial_status=st.sampled_from([AgentStatus.PAUSED, AgentStatus.STOPPED, AgentStatus.ERROR]),
    )
    @settings(max_examples=100)
    def test_non_running_agents_not_checked_for_timeout(
        self,
        elapsed_seconds: float,
        agent_id: str,
        initial_status: AgentStatus,
    ) -> None:
        """Agents not in RUNNING or STARTING state SHALL NOT be checked for heartbeat timeout."""
        from unittest.mock import patch

        from src.mcp_agent.observability import ObservabilityManager

        manager = ObservabilityManager()
        manager.register_agent(agent_id)

        # Set agent to a non-running state
        manager.health_tracker.update_status(agent_id, initial_status)

        fake_now = 1_700_000_000.0
        manager.health_tracker._agents[agent_id].last_heartbeat = fake_now - elapsed_seconds

        with patch("src.mcp_agent.observability.time.time", return_value=fake_now):
            unresponsive = manager.check_heartbeat_timeouts()

        # Non-running agents should not be flagged
        assert agent_id not in unresponsive, (
            f"Agent '{agent_id}' in state {initial_status} should NOT be "
            f"checked for heartbeat timeout"
        )


# ══════════════════════════════════════════════════════════════════════════════
# Property 10: ERC-8004 Signature Integrity
# Validates: Requirements 4.3, 4.4
#
# For any request payload, signing it with the agent's wallet key and then
# verifying the signature against the agent's registered address SHALL succeed.
# Conversely, for any request with a signature that does not match the claimed
# address (wrong key, tampered payload, or unregistered address), verification
# SHALL fail.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty10ERC8004SignatureIntegrity:
    """Property 10: ERC-8004 Signature Integrity.

    **Validates: Requirements 4.3, 4.4**

    Feature: base-mcp-agent-integration, Property 10: ERC-8004 Signature Integrity.
    """

    # Test private key and its corresponding address
    TEST_PRIVATE_KEY = "0x4c0883a69102937d6231471b5dbb6204fe512961708279f3e6a3b2c1484c9e5e"
    TEST_ADDRESS = "0x3ADfFC04972C5a25fA4ae25Edc0569C18De4229c"

    # A second private key for "wrong key" scenarios
    WRONG_PRIVATE_KEY = "0x5de4111afa1a4b94908f83103eb1f1706367c2e68ca870fc3fb9a804cdab365a"

    def _make_identity(self, private_key: str) -> "AgentIdentity":
        """Create an AgentIdentity instance with the given private key."""
        from src.mcp_agent.identity import AgentIdentity, IdentityConfig

        config = IdentityConfig(
            private_key=private_key,
            chain_id=84532,
            rpc_url="https://sepolia.base.org",
            registry_address="",
        )
        return AgentIdentity(config=config)

    @given(
        payload=st.binary(min_size=1, max_size=1024),
    )
    @settings(max_examples=100, deadline=None)
    def test_sign_and_verify_with_correct_key_succeeds(
        self,
        payload: bytes,
    ) -> None:
        """Signing a payload and recovering the address SHALL match the agent's address.

        For any request payload, signing it with the agent's wallet key and then
        verifying the signature against the agent's registered address SHALL succeed.
        """
        identity = self._make_identity(self.TEST_PRIVATE_KEY)

        # Sign the payload
        signature = identity.sign_request(payload)

        # Recover the address from the signature
        recovered_address = identity._recover_address(signature, payload)

        # Property: recovered address matches the agent's wallet address
        assert recovered_address.lower() == self.TEST_ADDRESS.lower(), (
            f"Signature verification failed: "
            f"recovered={recovered_address}, expected={self.TEST_ADDRESS}"
        )

    @given(
        payload=st.binary(min_size=1, max_size=1024),
    )
    @settings(max_examples=100, deadline=None)
    def test_wrong_key_signature_does_not_match_claimed_address(
        self,
        payload: bytes,
    ) -> None:
        """A signature from a different key SHALL NOT verify against the claimed address.

        For any request with a signature that does not match the claimed address
        (wrong key), verification SHALL fail.
        """
        # Sign with the WRONG key
        wrong_identity = self._make_identity(self.WRONG_PRIVATE_KEY)
        signature = wrong_identity.sign_request(payload)

        # Try to verify against the TEST address (not the wrong key's address)
        correct_identity = self._make_identity(self.TEST_PRIVATE_KEY)
        recovered_address = correct_identity._recover_address(signature, payload)

        # Property: recovered address does NOT match the claimed (test) address
        assert recovered_address.lower() != self.TEST_ADDRESS.lower(), (
            f"Wrong key signature should NOT verify against claimed address. "
            f"recovered={recovered_address}, claimed={self.TEST_ADDRESS}"
        )

    @given(
        payload=st.binary(min_size=1, max_size=1024),
        tamper_byte=st.binary(min_size=1, max_size=1),
        tamper_position=st.integers(min_value=0, max_value=1023),
    )
    @settings(max_examples=100, deadline=None)
    def test_tampered_payload_does_not_verify(
        self,
        payload: bytes,
        tamper_byte: bytes,
        tamper_position: int,
    ) -> None:
        """A signature verified against a tampered payload SHALL fail.

        For any request with a tampered payload, verification SHALL fail.
        """
        identity = self._make_identity(self.TEST_PRIVATE_KEY)

        # Sign the original payload
        signature = identity.sign_request(payload)

        # Tamper with the payload
        tamper_pos = tamper_position % len(payload)
        tampered_payload = bytearray(payload)

        # Ensure the tampered byte is actually different
        original_byte = tampered_payload[tamper_pos]
        new_byte = tamper_byte[0]
        if new_byte == original_byte:
            new_byte = (original_byte + 1) % 256
        tampered_payload[tamper_pos] = new_byte
        tampered_payload = bytes(tampered_payload)

        # Verify: the tampered payload should NOT recover the correct address
        recovered_address = identity._recover_address(signature, tampered_payload)

        # Property: recovered address does NOT match the agent's address
        assert recovered_address.lower() != self.TEST_ADDRESS.lower(), (
            f"Tampered payload should NOT verify against agent address. "
            f"recovered={recovered_address}, expected mismatch with={self.TEST_ADDRESS}"
        )

    @given(
        payload=st.binary(min_size=1, max_size=1024),
    )
    @settings(max_examples=100, deadline=None)
    def test_signature_is_deterministic_for_same_payload(
        self,
        payload: bytes,
    ) -> None:
        """Signing the same payload with the same key SHALL produce the same signature."""
        identity = self._make_identity(self.TEST_PRIVATE_KEY)

        sig1 = identity.sign_request(payload)
        sig2 = identity.sign_request(payload)

        # Property: same key + same payload = same signature
        assert sig1 == sig2, (
            "Signing the same payload twice should produce identical signatures"
        )

    @given(
        payload=st.binary(min_size=1, max_size=1024),
    )
    @settings(max_examples=100, deadline=None)
    def test_different_keys_produce_different_signatures(
        self,
        payload: bytes,
    ) -> None:
        """Different keys signing the same payload SHALL produce different signatures."""
        identity1 = self._make_identity(self.TEST_PRIVATE_KEY)
        identity2 = self._make_identity(self.WRONG_PRIVATE_KEY)

        sig1 = identity1.sign_request(payload)
        sig2 = identity2.sign_request(payload)

        # Property: different keys produce different signatures
        assert sig1 != sig2, (
            "Different keys should produce different signatures for the same payload"
        )


# ══════════════════════════════════════════════════════════════════════════════
# Property 24: Latency Percentile Calculation
# Validates: Requirements 8.3
#
# For any sequence of latency measurements within a 5-minute rolling window,
# the calculated p50, p95, and p99 values SHALL equal the correct statistical
# percentiles of that sequence. Measurements older than 5 minutes SHALL be
# excluded from the calculation.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty24LatencyPercentileCalculation:
    """Property 24: Latency Percentile Calculation.

    **Validates: Requirements 8.3**

    Feature: base-mcp-agent-integration, Property 24: Latency Percentile Calculation.
    """

    @staticmethod
    def _reference_percentile(sorted_values: list[float], n: int, pct: int) -> float:
        """Reference implementation matching LatencyTracker._percentile (nearest-rank).

        Computes rank = (pct/100) * n, takes floor, clamps to [0, n-1].
        """
        if n == 0:
            return 0.0
        rank = (pct / 100.0) * n
        index = int(rank)
        if index >= n:
            index = n - 1
        if index < 0:
            index = 0
        return sorted_values[index]

    @given(
        latencies=lists(
            floats(min_value=0.01, max_value=10_000.0, allow_nan=False, allow_infinity=False),
            min_size=1,
            max_size=200,
        ),
    )
    @settings(max_examples=100)
    def test_percentiles_match_reference_for_in_window_measurements(
        self,
        latencies: list[float],
    ) -> None:
        """For measurements all within the window, p50/p95/p99 match the reference calculation."""
        from unittest.mock import patch

        from src.mcp_agent.observability import LatencyTracker

        tracker = LatencyTracker(window_seconds=300.0)

        # Use a fixed "now" time so all measurements are within the window
        fake_now = 1_700_000_000.0

        with patch("src.mcp_agent.observability.time.time", return_value=fake_now):
            # Record all measurements with timestamps within the last 5 minutes
            for i, latency_ms in enumerate(latencies):
                # Spread timestamps within the window (all within last 300s)
                ts = fake_now - 299.0 + (i * 0.01)  # all within window
                tracker.record(latency_ms, timestamp=ts)

            # Get metrics
            metrics = tracker.get_metrics()

        # Compute expected percentiles using reference implementation
        sorted_values = sorted(latencies)
        n = len(sorted_values)

        expected_p50 = self._reference_percentile(sorted_values, n, 50)
        expected_p95 = self._reference_percentile(sorted_values, n, 95)
        expected_p99 = self._reference_percentile(sorted_values, n, 99)

        assert metrics.p50_ms == expected_p50, (
            f"p50 mismatch: got {metrics.p50_ms}, expected {expected_p50} "
            f"for {n} measurements"
        )
        assert metrics.p95_ms == expected_p95, (
            f"p95 mismatch: got {metrics.p95_ms}, expected {expected_p95} "
            f"for {n} measurements"
        )
        assert metrics.p99_ms == expected_p99, (
            f"p99 mismatch: got {metrics.p99_ms}, expected {expected_p99} "
            f"for {n} measurements"
        )

    @given(
        in_window_latencies=lists(
            floats(min_value=0.01, max_value=5_000.0, allow_nan=False, allow_infinity=False),
            min_size=1,
            max_size=50,
        ),
        expired_latencies=lists(
            floats(min_value=0.01, max_value=5_000.0, allow_nan=False, allow_infinity=False),
            min_size=1,
            max_size=50,
        ),
    )
    @settings(max_examples=100)
    def test_expired_measurements_excluded_from_calculation(
        self,
        in_window_latencies: list[float],
        expired_latencies: list[float],
    ) -> None:
        """Measurements older than 5 minutes SHALL be excluded from the percentile calculation."""
        from unittest.mock import patch

        from src.mcp_agent.observability import LatencyTracker

        tracker = LatencyTracker(window_seconds=300.0)

        fake_now = 1_700_000_000.0

        # Record expired measurements (older than 5 minutes)
        for i, latency_ms in enumerate(expired_latencies):
            ts = fake_now - 400.0 - i  # well outside the 5-minute window
            tracker._measurements.append((ts, latency_ms))

        # Record in-window measurements
        for i, latency_ms in enumerate(in_window_latencies):
            ts = fake_now - 200.0 + (i * 0.01)  # within the window
            tracker._measurements.append((ts, latency_ms))

        # Get metrics with fake_now so pruning removes expired entries
        with patch("src.mcp_agent.observability.time.time", return_value=fake_now):
            metrics = tracker.get_metrics()

        # Expected: only in-window measurements contribute to percentiles
        sorted_values = sorted(in_window_latencies)
        n = len(sorted_values)

        expected_p50 = self._reference_percentile(sorted_values, n, 50)
        expected_p95 = self._reference_percentile(sorted_values, n, 95)
        expected_p99 = self._reference_percentile(sorted_values, n, 99)

        assert metrics.p50_ms == expected_p50, (
            f"p50 mismatch after pruning: got {metrics.p50_ms}, expected {expected_p50}. "
            f"Expired measurements should be excluded."
        )
        assert metrics.p95_ms == expected_p95, (
            f"p95 mismatch after pruning: got {metrics.p95_ms}, expected {expected_p95}. "
            f"Expired measurements should be excluded."
        )
        assert metrics.p99_ms == expected_p99, (
            f"p99 mismatch after pruning: got {metrics.p99_ms}, expected {expected_p99}. "
            f"Expired measurements should be excluded."
        )

    @given(
        latencies=lists(
            floats(min_value=0.01, max_value=10_000.0, allow_nan=False, allow_infinity=False),
            min_size=1,
            max_size=100,
        ),
    )
    @settings(max_examples=100)
    def test_percentile_ordering_invariant(
        self,
        latencies: list[float],
    ) -> None:
        """p50 <= p95 <= p99 must always hold for any set of measurements."""
        from unittest.mock import patch

        from src.mcp_agent.observability import LatencyTracker

        tracker = LatencyTracker(window_seconds=300.0)

        fake_now = 1_700_000_000.0

        with patch("src.mcp_agent.observability.time.time", return_value=fake_now):
            for i, latency_ms in enumerate(latencies):
                ts = fake_now - 250.0 + (i * 0.01)
                tracker.record(latency_ms, timestamp=ts)

            metrics = tracker.get_metrics()

        assert metrics.p50_ms <= metrics.p95_ms, (
            f"p50 ({metrics.p50_ms}) should be <= p95 ({metrics.p95_ms})"
        )
        assert metrics.p95_ms <= metrics.p99_ms, (
            f"p95 ({metrics.p95_ms}) should be <= p99 ({metrics.p99_ms})"
        )

    @given(
        expired_latencies=lists(
            floats(min_value=0.01, max_value=5_000.0, allow_nan=False, allow_infinity=False),
            min_size=1,
            max_size=50,
        ),
    )
    @settings(max_examples=100)
    def test_all_expired_returns_zeros(
        self,
        expired_latencies: list[float],
    ) -> None:
        """When all measurements are expired, get_metrics returns zeros."""
        from unittest.mock import patch

        from src.mcp_agent.observability import LatencyTracker

        tracker = LatencyTracker(window_seconds=300.0)

        fake_now = 1_700_000_000.0

        # Record all measurements as expired (older than 5 minutes)
        for i, latency_ms in enumerate(expired_latencies):
            ts = fake_now - 400.0 - i  # well outside the window
            tracker._measurements.append((ts, latency_ms))

        with patch("src.mcp_agent.observability.time.time", return_value=fake_now):
            metrics = tracker.get_metrics()

        assert metrics.p50_ms == 0.0, (
            f"p50 should be 0.0 when all measurements expired, got {metrics.p50_ms}"
        )
        assert metrics.p95_ms == 0.0, (
            f"p95 should be 0.0 when all measurements expired, got {metrics.p95_ms}"
        )
        assert metrics.p99_ms == 0.0, (
            f"p99 should be 0.0 when all measurements expired, got {metrics.p99_ms}"
        )

    @given(
        single_latency=floats(
            min_value=0.01, max_value=10_000.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(max_examples=100)
    def test_single_measurement_all_percentiles_equal(
        self,
        single_latency: float,
    ) -> None:
        """With a single measurement, p50 == p95 == p99 == that measurement."""
        from unittest.mock import patch

        from src.mcp_agent.observability import LatencyTracker

        tracker = LatencyTracker(window_seconds=300.0)

        fake_now = 1_700_000_000.0

        with patch("src.mcp_agent.observability.time.time", return_value=fake_now):
            tracker.record(single_latency, timestamp=fake_now - 100.0)
            metrics = tracker.get_metrics()

        assert metrics.p50_ms == single_latency, (
            f"Single measurement: p50 should equal {single_latency}, got {metrics.p50_ms}"
        )
        assert metrics.p95_ms == single_latency, (
            f"Single measurement: p95 should equal {single_latency}, got {metrics.p95_ms}"
        )
        assert metrics.p99_ms == single_latency, (
            f"Single measurement: p99 should equal {single_latency}, got {metrics.p99_ms}"
        )


# ══════════════════════════════════════════════════════════════════════════════
# Property 15: Migration Integrity Verification
# Validates: Requirements 6.2
#
# For any source state (JSON data), migrating to the MCP-compatible store and
# running the integrity check SHALL pass if and only if field counts match and
# critical values are identical between source and destination. Any discrepancy
# SHALL cause the check to fail.
# ══════════════════════════════════════════════════════════════════════════════


# Strategy: generate nested JSON-like data structures (dicts, lists, scalars)
@composite
def json_data_strategy(draw: st.DrawFn, max_depth: int = 3) -> Any:
    """Generate random JSON-compatible data structures for migration testing."""
    from typing import Any as _Any

    if max_depth <= 0:
        # Base case: generate scalar values
        return draw(st.one_of(
            st.integers(min_value=-1_000_000, max_value=1_000_000),
            floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False),
            text(min_size=0, max_size=50, alphabet=st.characters(whitelist_categories=("L", "N", "P", "Z"))),
            st.booleans(),
            st.none(),
        ))

    return draw(st.one_of(
        # Scalar values
        st.integers(min_value=-1_000_000, max_value=1_000_000),
        floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False),
        text(min_size=0, max_size=50, alphabet=st.characters(whitelist_categories=("L", "N", "P", "Z"))),
        st.booleans(),
        st.none(),
        # Nested dict
        st.dictionaries(
            keys=text(min_size=1, max_size=20, alphabet=st.characters(whitelist_categories=("L", "N"))),
            values=st.deferred(lambda: json_data_strategy(max_depth=max_depth - 1)),
            min_size=0,
            max_size=5,
        ),
        # Nested list
        lists(
            st.deferred(lambda: json_data_strategy(max_depth=max_depth - 1)),
            min_size=0,
            max_size=5,
        ),
    ))


@composite
def migration_state_strategy(draw: st.DrawFn) -> dict:
    """Generate a realistic migration state dict (simulating JSON state files)."""
    # Generate a dict with typical state file structure
    state = {}

    # Portfolio balances (critical values)
    state["paper_portfolio"] = {
        "eth": draw(floats(min_value=0.0, max_value=100.0, allow_nan=False, allow_infinity=False)),
        "usdc": draw(floats(min_value=0.0, max_value=100_000.0, allow_nan=False, allow_infinity=False)),
    }

    # Last timestamps (critical values)
    state["last_update_ts"] = draw(integers(min_value=1_600_000_000, max_value=2_000_000_000))

    # Strategy parameters
    num_params = draw(integers(min_value=0, max_value=5))
    state["params"] = {}
    for i in range(num_params):
        state["params"][f"param_{i}"] = draw(floats(
            min_value=-100.0, max_value=100.0,
            allow_nan=False, allow_infinity=False,
        ))

    # Trade history (list of records)
    num_trades = draw(integers(min_value=0, max_value=5))
    state["trades"] = []
    for _ in range(num_trades):
        state["trades"].append({
            "timestamp": draw(integers(min_value=1_600_000_000, max_value=2_000_000_000)),
            "action": draw(st.sampled_from(["buy", "sell"])),
            "amount": draw(floats(min_value=0.01, max_value=1000.0, allow_nan=False, allow_infinity=False)),
        })

    # Optional nested config
    if draw(st.booleans()):
        state["config"] = {
            "mode": draw(st.sampled_from(["aggressive", "conservative", "balanced"])),
            "enabled": draw(st.booleans()),
        }

    return state


class TestProperty15MigrationIntegrityVerification:
    """Property 15: Migration Integrity Verification.

    **Validates: Requirements 6.2**

    Feature: base-mcp-agent-integration, Property 15: Migration Integrity Verification.
    """

    @given(source_data=migration_state_strategy())
    @settings(max_examples=100)
    def test_identical_source_and_dest_passes_integrity(
        self,
        source_data: dict,
    ) -> None:
        """When source and destination are identical, integrity check SHALL pass."""
        import copy

        from src.mcp_agent.migration import MigrationManager

        manager = MigrationManager()
        dest_data = copy.deepcopy(source_data)

        result = manager.verify_migration_integrity(source_data, dest_data)

        assert result is True, (
            f"Identical source and destination should pass integrity check. "
            f"Source: {source_data}"
        )

    @given(
        source_data=migration_state_strategy(),
        extra_key=text(min_size=1, max_size=20, alphabet=st.characters(whitelist_categories=("L", "N"))),
        extra_value=st.one_of(
            st.integers(min_value=-1000, max_value=1000),
            floats(min_value=-100.0, max_value=100.0, allow_nan=False, allow_infinity=False),
            text(min_size=1, max_size=20, alphabet=st.characters(whitelist_categories=("L", "N"))),
        ),
    )
    @settings(max_examples=100)
    def test_extra_field_in_dest_fails_integrity(
        self,
        source_data: dict,
        extra_key: str,
        extra_value,
    ) -> None:
        """When destination has extra fields (field count mismatch), integrity check SHALL fail."""
        import copy

        from src.mcp_agent.migration import MigrationManager

        # Ensure the extra key doesn't already exist in source
        assume(extra_key not in source_data)

        manager = MigrationManager()
        dest_data = copy.deepcopy(source_data)
        dest_data[extra_key] = extra_value

        result = manager.verify_migration_integrity(source_data, dest_data)

        assert result is False, (
            f"Extra field '{extra_key}' in destination should fail integrity check. "
            f"Source keys: {list(source_data.keys())}, "
            f"Dest keys: {list(dest_data.keys())}"
        )

    @given(
        source_data=migration_state_strategy(),
        extra_key=text(min_size=1, max_size=20, alphabet=st.characters(whitelist_categories=("L", "N"))),
        extra_value=st.one_of(
            st.integers(min_value=-1000, max_value=1000),
            floats(min_value=-100.0, max_value=100.0, allow_nan=False, allow_infinity=False),
            text(min_size=1, max_size=20, alphabet=st.characters(whitelist_categories=("L", "N"))),
        ),
    )
    @settings(max_examples=100)
    def test_missing_field_in_dest_fails_integrity(
        self,
        source_data: dict,
        extra_key: str,
        extra_value,
    ) -> None:
        """When destination is missing fields from source, integrity check SHALL fail."""
        import copy

        from src.mcp_agent.migration import MigrationManager

        # Add a field to source that won't be in dest
        assume(extra_key not in source_data)

        manager = MigrationManager()
        source_with_extra = copy.deepcopy(source_data)
        source_with_extra[extra_key] = extra_value
        dest_data = copy.deepcopy(source_data)  # missing the extra key

        result = manager.verify_migration_integrity(source_with_extra, dest_data)

        assert result is False, (
            f"Missing field '{extra_key}' in destination should fail integrity check."
        )

    @given(source_data=migration_state_strategy())
    @settings(max_examples=100)
    def test_modified_critical_value_fails_integrity(
        self,
        source_data: dict,
    ) -> None:
        """When a critical value (balance/timestamp) is modified, integrity check SHALL fail."""
        import copy

        from src.mcp_agent.migration import MigrationManager

        manager = MigrationManager()
        dest_data = copy.deepcopy(source_data)

        # Modify a critical value — the ETH balance in paper_portfolio
        original_eth = dest_data["paper_portfolio"]["eth"]
        dest_data["paper_portfolio"]["eth"] = original_eth + 0.001  # small discrepancy

        result = manager.verify_migration_integrity(source_data, dest_data)

        assert result is False, (
            f"Modified critical value (eth balance: {original_eth} -> "
            f"{dest_data['paper_portfolio']['eth']}) should fail integrity check."
        )

    @given(source_data=migration_state_strategy())
    @settings(max_examples=100)
    def test_modified_timestamp_fails_integrity(
        self,
        source_data: dict,
    ) -> None:
        """When a timestamp value is modified, integrity check SHALL fail."""
        import copy

        from src.mcp_agent.migration import MigrationManager

        manager = MigrationManager()
        dest_data = copy.deepcopy(source_data)

        # Modify the last_update_ts (critical value)
        dest_data["last_update_ts"] = source_data["last_update_ts"] + 1

        result = manager.verify_migration_integrity(source_data, dest_data)

        assert result is False, (
            f"Modified timestamp ({source_data['last_update_ts']} -> "
            f"{dest_data['last_update_ts']}) should fail integrity check."
        )

    @given(
        source_data=json_data_strategy(max_depth=3),
    )
    @settings(max_examples=100)
    def test_arbitrary_json_identical_passes(
        self,
        source_data,
    ) -> None:
        """For any arbitrary JSON-compatible data, identical copy passes integrity check."""
        import copy

        from src.mcp_agent.migration import MigrationManager

        manager = MigrationManager()
        dest_data = copy.deepcopy(source_data)

        result = manager.verify_migration_integrity(source_data, dest_data)

        assert result is True, (
            f"Identical arbitrary JSON data should pass integrity check. "
            f"Type: {type(source_data).__name__}"
        )

    @given(
        source_data=migration_state_strategy(),
    )
    @settings(max_examples=100)
    def test_type_mismatch_fails_integrity(
        self,
        source_data: dict,
    ) -> None:
        """When source is a dict but dest is a different type, integrity check SHALL fail."""
        from src.mcp_agent.migration import MigrationManager

        manager = MigrationManager()

        # Replace dest with a list (type mismatch)
        result = manager.verify_migration_integrity(source_data, [source_data])

        assert result is False, (
            "Type mismatch (dict vs list) should fail integrity check."
        )

    @given(
        source_data=migration_state_strategy(),
    )
    @settings(max_examples=100)
    def test_list_length_mismatch_fails_integrity(
        self,
        source_data: dict,
    ) -> None:
        """When a list in dest has different length, integrity check SHALL fail."""
        import copy

        from src.mcp_agent.migration import MigrationManager

        manager = MigrationManager()
        dest_data = copy.deepcopy(source_data)

        # Add an extra item to the trades list in dest
        dest_data["trades"].append({
            "timestamp": 1_700_000_000,
            "action": "buy",
            "amount": 1.0,
        })

        result = manager.verify_migration_integrity(source_data, dest_data)

        assert result is False, (
            f"List length mismatch (source trades: {len(source_data['trades'])}, "
            f"dest trades: {len(dest_data['trades'])}) should fail integrity check."
        )

    @given(
        source_list=lists(
            st.one_of(
                st.integers(min_value=-1000, max_value=1000),
                floats(min_value=-100.0, max_value=100.0, allow_nan=False, allow_infinity=False),
                text(min_size=0, max_size=20, alphabet=st.characters(whitelist_categories=("L", "N"))),
            ),
            min_size=1,
            max_size=10,
        ),
        modify_index=integers(min_value=0, max_value=9),
    )
    @settings(max_examples=100)
    def test_list_element_modification_fails_integrity(
        self,
        source_list: list,
        modify_index: int,
    ) -> None:
        """When a list element value is modified, integrity check SHALL fail."""
        import copy

        from src.mcp_agent.migration import MigrationManager

        # Ensure index is within bounds
        assume(modify_index < len(source_list))

        manager = MigrationManager()
        dest_list = copy.deepcopy(source_list)

        # Modify the element at the given index
        original = dest_list[modify_index]
        if isinstance(original, int):
            dest_list[modify_index] = original + 1
        elif isinstance(original, float):
            dest_list[modify_index] = original + 0.001
        elif isinstance(original, str):
            dest_list[modify_index] = original + "x"
        else:
            # Fallback: replace with a different value
            dest_list[modify_index] = "MODIFIED"

        # Only assert failure if the modification actually changed the value
        assume(dest_list[modify_index] != source_list[modify_index])

        result = manager.verify_migration_integrity(source_list, dest_list)

        assert result is False, (
            f"Modified list element at index {modify_index} "
            f"({source_list[modify_index]} -> {dest_list[modify_index]}) "
            f"should fail integrity check."
        )


# ══════════════════════════════════════════════════════════════════════════════
# Property 3: Rate Limiting Sliding Window
# Validates: Requirements 2.6, 2.9
#
# For any sequence of request timestamps from a single client, the rate limiter
# SHALL allow a request if and only if fewer than 60 requests from that client
# have occurred within the preceding 60-second sliding window. When a request
# is rejected, the response SHALL include the correct number of seconds until
# the oldest request in the window expires.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty3RateLimitingSlidingWindow:
    """Property 3: Rate Limiting Sliding Window.

    **Validates: Requirements 2.6, 2.9**

    Feature: base-mcp-agent-integration, Property 3: Rate Limiting Sliding Window.
    """

    @given(
        num_requests=st.integers(min_value=1, max_value=59),
        base_time=st.floats(
            min_value=1_000_000.0, max_value=2_000_000_000.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(max_examples=100)
    def test_requests_below_limit_are_allowed(
        self,
        num_requests: int,
        base_time: float,
    ) -> None:
        """Fewer than 60 requests within the window SHALL be allowed."""
        from src.mcp_agent.mcp_server import RateLimiter

        limiter = RateLimiter()
        client_id = "test_client"

        # Record requests all within the window
        for i in range(num_requests):
            timestamp = base_time + i * 0.5  # spread within window
            error = limiter.allow(client_id, now=timestamp)
            assert error is None, (
                f"Request {i+1}/{num_requests} should be allowed "
                f"(below limit of 60), but got error: {error}"
            )

    @given(
        base_time=st.floats(
            min_value=1_000_000.0, max_value=2_000_000_000.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(max_examples=100)
    def test_request_at_limit_is_rejected(
        self,
        base_time: float,
    ) -> None:
        """The 61st request within the window SHALL be rejected."""
        from src.mcp_agent.mcp_server import RateLimiter

        limiter = RateLimiter()
        client_id = "test_client"

        # Fill up to the limit (60 requests)
        for i in range(60):
            timestamp = base_time + i * 0.5
            error = limiter.allow(client_id, now=timestamp)
            assert error is None, (
                f"Request {i+1}/60 should be allowed, but got error: {error}"
            )

        # The 61st request should be rejected
        reject_time = base_time + 30.0  # still within window
        error = limiter.check(client_id, now=reject_time)
        assert error is not None, (
            "The 61st request within the window should be rejected"
        )
        assert error.code == "RATE_LIMIT_EXCEEDED"

    @given(
        num_requests=st.integers(min_value=60, max_value=100),
        base_time=st.floats(
            min_value=1_000_000.0, max_value=2_000_000_000.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(max_examples=100)
    def test_retry_after_seconds_is_correct(
        self,
        num_requests: int,
        base_time: float,
    ) -> None:
        """When rejected, retry_after_seconds SHALL equal seconds until oldest request expires."""
        from src.mcp_agent.mcp_server import RateLimiter

        limiter = RateLimiter()
        client_id = "test_client"

        # Record exactly 60 requests spread within the window
        timestamps = []
        for i in range(60):
            ts = base_time + i * 0.5
            timestamps.append(ts)
            limiter.record(client_id, now=ts)

        # Try to make a request after all 60 are recorded
        check_time = base_time + 35.0  # within window of all requests
        error = limiter.check(client_id, now=check_time)

        assert error is not None, "Should be rate limited after 60 requests"

        # The retry_after_seconds should be the time until the oldest request
        # in the window expires (oldest + window_seconds - now)
        oldest = min(timestamps)
        expected_retry = round((oldest + 60.0) - check_time, 1)

        actual_retry = error.details["retry_after_seconds"]
        assert actual_retry == expected_retry, (
            f"retry_after_seconds should be {expected_retry} "
            f"(oldest={oldest}, window=60, now={check_time}), "
            f"but got {actual_retry}"
        )

    @given(
        num_initial=st.integers(min_value=60, max_value=80),
        base_time=st.floats(
            min_value=1_000_000.0, max_value=2_000_000_000.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(max_examples=100)
    def test_requests_allowed_after_window_expires(
        self,
        num_initial: int,
        base_time: float,
    ) -> None:
        """After the sliding window expires, new requests SHALL be allowed."""
        from src.mcp_agent.mcp_server import RateLimiter

        limiter = RateLimiter()
        client_id = "test_client"

        # Fill up the window with 60 requests
        for i in range(60):
            ts = base_time + i * 0.1
            limiter.record(client_id, now=ts)

        # Verify we're rate limited
        check_time = base_time + 30.0
        error = limiter.check(client_id, now=check_time)
        assert error is not None, "Should be rate limited"

        # After the window expires (all requests are older than 60s), should be allowed
        after_window = base_time + 61.0  # all requests at base_time+0..5.9 are now >60s old
        error = limiter.check(client_id, now=after_window)
        assert error is None, (
            "Requests should be allowed after the sliding window expires"
        )

    @given(
        request_times=st.lists(
            st.floats(min_value=0.0, max_value=120.0, allow_nan=False, allow_infinity=False),
            min_size=1,
            max_size=100,
        ),
        base_time=st.floats(
            min_value=1_000_000.0, max_value=2_000_000_000.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(max_examples=100)
    def test_sliding_window_property_for_arbitrary_sequences(
        self,
        request_times: list[float],
        base_time: float,
    ) -> None:
        """For any sequence of timestamps, allow iff <60 requests in preceding 60s window."""
        from src.mcp_agent.mcp_server import RateLimiter

        limiter = RateLimiter()
        client_id = "test_client"

        # Sort timestamps to simulate chronological order
        sorted_times = sorted(request_times)
        absolute_times = [base_time + t for t in sorted_times]

        recorded_times: list[float] = []

        for now in absolute_times:
            # Count how many recorded requests are within the window [now-60, now]
            cutoff = now - 60.0
            in_window = [t for t in recorded_times if t > cutoff]

            error = limiter.check(client_id, now=now)

            if len(in_window) < 60:
                # Should be allowed
                assert error is None, (
                    f"Request at {now} should be allowed: "
                    f"only {len(in_window)} requests in window (< 60)"
                )
                # Record it (simulating allow behavior)
                limiter.record(client_id, now=now)
                recorded_times.append(now)
            else:
                # Should be rejected
                assert error is not None, (
                    f"Request at {now} should be rejected: "
                    f"{len(in_window)} requests in window (>= 60)"
                )
                assert error.code == "RATE_LIMIT_EXCEEDED"

                # Verify retry_after_seconds
                oldest_in_window = min(in_window)
                expected_retry = round((oldest_in_window + 60.0) - now, 1)
                actual_retry = error.details["retry_after_seconds"]
                assert actual_retry == expected_retry, (
                    f"retry_after_seconds mismatch: expected {expected_retry}, "
                    f"got {actual_retry}"
                )

    @given(
        base_time=st.floats(
            min_value=1_000_000.0, max_value=2_000_000_000.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(max_examples=100)
    def test_different_clients_have_independent_limits(
        self,
        base_time: float,
    ) -> None:
        """Rate limits SHALL be per-client; one client's usage does not affect another."""
        from src.mcp_agent.mcp_server import RateLimiter

        limiter = RateLimiter()
        client_a = "client_a"
        client_b = "client_b"

        # Fill client_a to the limit
        for i in range(60):
            ts = base_time + i * 0.5
            limiter.record(client_a, now=ts)

        # client_a should be rate limited
        error_a = limiter.check(client_a, now=base_time + 30.0)
        assert error_a is not None, "client_a should be rate limited"

        # client_b should still be allowed (independent window)
        error_b = limiter.check(client_b, now=base_time + 30.0)
        assert error_b is None, (
            "client_b should NOT be rate limited by client_a's usage"
        )


# ══════════════════════════════════════════════════════════════════════════════
# Property 17: Dual-Mode Balance Synchronization
# Validates: Requirements 6.5
#
# For any pair of ETH balances (legacy path vs Agentic Wallet) and pair of
# USDC balances, if either the ETH or USDC balance differs by more than 1%
# between the two paths, the system SHALL halt execution. If both are within
# 1%, execution SHALL continue.
#
# Feature: base-mcp-agent-integration, Property 17: Dual-Mode Balance Synchronization.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty17DualModeBalanceSynchronization:
    """Property 17: Dual-Mode Balance Synchronization.

    **Validates: Requirements 6.5**

    Feature: base-mcp-agent-integration, Property 17: Dual-Mode Balance Synchronization.
    """

    @staticmethod
    def _setup_state_dirs(
        tmp_path: Path,
        legacy_eth: float,
        legacy_usdc: float,
        mcp_eth: float,
        mcp_usdc: float,
    ) -> tuple[Path, Path]:
        """Create temp dirs with accumulator_state.json containing paper_portfolio."""
        import json

        legacy_dir = tmp_path / "legacy"
        mcp_dir = tmp_path / "mcp"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        mcp_dir.mkdir(parents=True, exist_ok=True)

        legacy_state = {"paper_portfolio": {"eth": legacy_eth, "usdc": legacy_usdc}}
        mcp_state = {"paper_portfolio": {"eth": mcp_eth, "usdc": mcp_usdc}}

        (legacy_dir / "accumulator_state.json").write_text(
            json.dumps(legacy_state), encoding="utf-8"
        )
        (mcp_dir / "accumulator_state.json").write_text(
            json.dumps(mcp_state), encoding="utf-8"
        )

        return legacy_dir, mcp_dir

    @staticmethod
    def _balance_exceeds_threshold(a: float, b: float, threshold_pct: float = 1.0) -> bool:
        """Check if two balances differ by more than threshold_pct.

        Uses the same formula as MigrationManager: abs(a - b) / max(a, b) * 100 > threshold.
        Returns False if both are zero (no divergence possible).
        """
        if a <= 0 and b <= 0:
            return False
        max_val = max(a, b)
        if max_val <= 0:
            return False
        diff_pct = abs(a - b) / max_val * 100
        return diff_pct > threshold_pct

    @given(
        legacy_eth=floats(min_value=0.0, max_value=100.0, allow_nan=False, allow_infinity=False),
        legacy_usdc=floats(min_value=0.0, max_value=100000.0, allow_nan=False, allow_infinity=False),
        mcp_eth=floats(min_value=0.0, max_value=100.0, allow_nan=False, allow_infinity=False),
        mcp_usdc=floats(min_value=0.0, max_value=100000.0, allow_nan=False, allow_infinity=False),
    )
    @settings(max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture])
    def test_halt_when_balance_exceeds_one_percent(
        self,
        legacy_eth: float,
        legacy_usdc: float,
        mcp_eth: float,
        mcp_usdc: float,
    ) -> None:
        """System SHALL halt if ETH or USDC balance differs by more than 1%."""
        import tempfile

        from src.mcp_agent.migration import MigrationManager

        eth_diverges = self._balance_exceeds_threshold(legacy_eth, mcp_eth)
        usdc_diverges = self._balance_exceeds_threshold(legacy_usdc, mcp_usdc)
        should_halt = eth_diverges or usdc_diverges

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            legacy_dir, mcp_dir = self._setup_state_dirs(
                tmp_path, legacy_eth, legacy_usdc, mcp_eth, mcp_usdc
            )

            os.environ["EXECUTION_MODE"] = "dual"
            try:
                manager = MigrationManager(
                    legacy_state_dir=legacy_dir,
                    mcp_state_dir=mcp_dir,
                )

                result = asyncio.run(manager.sync_dual_mode_state())

                if should_halt:
                    assert result.halted is True, (
                        f"Expected halt: legacy_eth={legacy_eth}, mcp_eth={mcp_eth}, "
                        f"legacy_usdc={legacy_usdc}, mcp_usdc={mcp_usdc}. "
                        f"ETH diverges={eth_diverges}, USDC diverges={usdc_diverges}"
                    )
                    assert result.synced is False
                    assert manager.is_halted is True
                else:
                    assert result.halted is False, (
                        f"Expected no halt: legacy_eth={legacy_eth}, mcp_eth={mcp_eth}, "
                        f"legacy_usdc={legacy_usdc}, mcp_usdc={mcp_usdc}. "
                        f"ETH diverges={eth_diverges}, USDC diverges={usdc_diverges}"
                    )
                    assert result.synced is True
                    assert manager.is_halted is False
            finally:
                os.environ.pop("EXECUTION_MODE", None)

    @given(
        legacy_eth=floats(min_value=0.01, max_value=100.0, allow_nan=False, allow_infinity=False),
        legacy_usdc=floats(min_value=1.0, max_value=100000.0, allow_nan=False, allow_infinity=False),
        eth_factor=floats(min_value=0.995, max_value=1.005, allow_nan=False, allow_infinity=False),
        usdc_factor=floats(min_value=0.995, max_value=1.005, allow_nan=False, allow_infinity=False),
    )
    @settings(max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture])
    def test_continue_when_balances_within_one_percent(
        self,
        legacy_eth: float,
        legacy_usdc: float,
        eth_factor: float,
        usdc_factor: float,
    ) -> None:
        """Execution SHALL continue when both ETH and USDC are within 1%."""
        import tempfile

        from src.mcp_agent.migration import MigrationManager

        mcp_eth = legacy_eth * eth_factor
        mcp_usdc = legacy_usdc * usdc_factor

        # Verify our inputs are actually within 1%
        assume(not self._balance_exceeds_threshold(legacy_eth, mcp_eth))
        assume(not self._balance_exceeds_threshold(legacy_usdc, mcp_usdc))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            legacy_dir, mcp_dir = self._setup_state_dirs(
                tmp_path, legacy_eth, legacy_usdc, mcp_eth, mcp_usdc
            )

            os.environ["EXECUTION_MODE"] = "dual"
            try:
                manager = MigrationManager(
                    legacy_state_dir=legacy_dir,
                    mcp_state_dir=mcp_dir,
                )

                result = asyncio.run(manager.sync_dual_mode_state())

                assert result.halted is False, (
                    f"Should NOT halt: legacy_eth={legacy_eth}, mcp_eth={mcp_eth}, "
                    f"legacy_usdc={legacy_usdc}, mcp_usdc={mcp_usdc}"
                )
                assert result.synced is True
                assert manager.is_halted is False
            finally:
                os.environ.pop("EXECUTION_MODE", None)

    @given(
        legacy_eth=floats(min_value=0.01, max_value=100.0, allow_nan=False, allow_infinity=False),
        legacy_usdc=floats(min_value=1.0, max_value=100000.0, allow_nan=False, allow_infinity=False),
        divergence_factor=floats(min_value=1.02, max_value=5.0, allow_nan=False, allow_infinity=False),
    )
    @settings(max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture])
    def test_halt_when_eth_diverges_beyond_threshold(
        self,
        legacy_eth: float,
        legacy_usdc: float,
        divergence_factor: float,
    ) -> None:
        """System SHALL halt when ETH balance diverges by more than 1%."""
        import tempfile

        from src.mcp_agent.migration import MigrationManager

        mcp_eth = legacy_eth * divergence_factor  # >1% divergence
        mcp_usdc = legacy_usdc  # USDC identical

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            legacy_dir, mcp_dir = self._setup_state_dirs(
                tmp_path, legacy_eth, legacy_usdc, mcp_eth, mcp_usdc
            )

            os.environ["EXECUTION_MODE"] = "dual"
            try:
                manager = MigrationManager(
                    legacy_state_dir=legacy_dir,
                    mcp_state_dir=mcp_dir,
                )

                result = asyncio.run(manager.sync_dual_mode_state())

                assert result.halted is True, (
                    f"Should halt on ETH divergence: legacy={legacy_eth}, "
                    f"mcp={mcp_eth}, factor={divergence_factor}"
                )
                assert result.synced is False
                assert manager.is_halted is True
                assert "ETH" in result.error
            finally:
                os.environ.pop("EXECUTION_MODE", None)

    @given(
        legacy_eth=floats(min_value=0.01, max_value=100.0, allow_nan=False, allow_infinity=False),
        legacy_usdc=floats(min_value=1.0, max_value=100000.0, allow_nan=False, allow_infinity=False),
        divergence_factor=floats(min_value=1.02, max_value=5.0, allow_nan=False, allow_infinity=False),
    )
    @settings(max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture])
    def test_halt_when_usdc_diverges_beyond_threshold(
        self,
        legacy_eth: float,
        legacy_usdc: float,
        divergence_factor: float,
    ) -> None:
        """System SHALL halt when USDC balance diverges by more than 1%."""
        import tempfile

        from src.mcp_agent.migration import MigrationManager

        mcp_eth = legacy_eth  # ETH identical
        mcp_usdc = legacy_usdc * divergence_factor  # >1% divergence

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            legacy_dir, mcp_dir = self._setup_state_dirs(
                tmp_path, legacy_eth, legacy_usdc, mcp_eth, mcp_usdc
            )

            os.environ["EXECUTION_MODE"] = "dual"
            try:
                manager = MigrationManager(
                    legacy_state_dir=legacy_dir,
                    mcp_state_dir=mcp_dir,
                )

                result = asyncio.run(manager.sync_dual_mode_state())

                assert result.halted is True, (
                    f"Should halt on USDC divergence: legacy={legacy_usdc}, "
                    f"mcp={mcp_usdc}, factor={divergence_factor}"
                )
                assert result.synced is False
                assert manager.is_halted is True
                assert "USDC" in result.error
            finally:
                os.environ.pop("EXECUTION_MODE", None)

    @given(
        legacy_eth=floats(min_value=0.0, max_value=100.0, allow_nan=False, allow_infinity=False),
        legacy_usdc=floats(min_value=0.0, max_value=100000.0, allow_nan=False, allow_infinity=False),
        mcp_eth=floats(min_value=0.0, max_value=100.0, allow_nan=False, allow_infinity=False),
        mcp_usdc=floats(min_value=0.0, max_value=100000.0, allow_nan=False, allow_infinity=False),
        mode=st.sampled_from(["legacy", "mcp"]),
    )
    @settings(max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture])
    def test_non_dual_mode_always_synced(
        self,
        legacy_eth: float,
        legacy_usdc: float,
        mcp_eth: float,
        mcp_usdc: float,
        mode: str,
    ) -> None:
        """Balance check SHALL NOT apply in legacy or mcp modes — always synced."""
        import tempfile

        from src.mcp_agent.migration import MigrationManager

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            legacy_dir, mcp_dir = self._setup_state_dirs(
                tmp_path, legacy_eth, legacy_usdc, mcp_eth, mcp_usdc
            )

            os.environ["EXECUTION_MODE"] = mode
            try:
                manager = MigrationManager(
                    legacy_state_dir=legacy_dir,
                    mcp_state_dir=mcp_dir,
                )

                result = asyncio.run(manager.sync_dual_mode_state())

                assert result.synced is True, (
                    f"Non-dual mode '{mode}' should always return synced=True "
                    f"regardless of balance differences"
                )
                assert result.halted is False
            finally:
                os.environ.pop("EXECUTION_MODE", None)


# ══════════════════════════════════════════════════════════════════════════════
# Property 11: x402 Payment Gate
# Validates: Requirements 5.1, 5.2
#
# For any signal request that does not include a valid payment proof, the
# Strategy Publisher SHALL respond with HTTP 402 containing: the required
# payment amount, the accepted payment network (Base L2), and the recipient
# wallet address. The response SHALL never deliver signal data without valid
# payment.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty11X402PaymentGate:
    """Property 11: x402 Payment Gate.

    **Validates: Requirements 5.1, 5.2**

    Feature: base-mcp-agent-integration, Property 11.
    """

    @given(
        payer_address=text(
            min_size=1,
            max_size=64,
            alphabet=st.characters(whitelist_categories=("L", "N")),
        ),
        single_price=floats(
            min_value=0.0001, max_value=10.0,
            allow_nan=False, allow_infinity=False,
        ),
        hourly_price=floats(
            min_value=0.001, max_value=50.0,
            allow_nan=False, allow_infinity=False,
        ),
        daily_price=floats(
            min_value=0.01, max_value=100.0,
            allow_nan=False, allow_infinity=False,
        ),
        recipient_address=text(
            min_size=1,
            max_size=64,
            alphabet=st.characters(whitelist_categories=("L", "N")),
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_no_payment_proof_returns_402_with_payment_details(
        self,
        payer_address: str,
        single_price: float,
        hourly_price: float,
        daily_price: float,
        recipient_address: str,
    ) -> None:
        """Request without payment_proof SHALL get HTTP 402 with payment details."""
        from src.mcp_agent.publisher import (
            PublisherConfig,
            SignalRequest,
            StrategyPublisher,
        )

        config = PublisherConfig(
            single_signal_price_eth=single_price,
            hourly_bundle_price_eth=hourly_price,
            daily_pass_price_eth=daily_price,
            recipient_address=recipient_address,
        )
        publisher = StrategyPublisher(config=config)

        # Ingest a signal so one is available (ensures 402 is not due to no signal)
        signal = SignalPayload(
            action="buy",
            confidence=0.95,
            source_agent="test_agent",
            timestamp=1700000000000,
            asset_pair="ETH/USDC",
            timeframe="1h",
            indicators={},
        )
        publisher.ingest_signal(signal)

        # Create request with NO payment proof
        request = SignalRequest(
            payer_address=payer_address,
            payment_proof=None,
        )

        response = asyncio.run(publisher.handle_signal_request(request))

        # Property: status code SHALL be 402
        assert response.status_code == 402, (
            f"Expected HTTP 402 for request without payment proof, "
            f"got {response.status_code}"
        )

        # Property: payment_details SHALL be present
        assert response.payment_details is not None, (
            "HTTP 402 response must include payment_details"
        )

        # Property: required_amount_eth SHALL match configured single price
        assert response.payment_details.required_amount_eth == single_price, (
            f"Expected required_amount_eth={single_price}, "
            f"got {response.payment_details.required_amount_eth}"
        )

        # Property: accepted_network SHALL be "Base L2"
        assert response.payment_details.accepted_network == "Base L2", (
            f"Expected accepted_network='Base L2', "
            f"got '{response.payment_details.accepted_network}'"
        )

        # Property: recipient_address SHALL match configured address
        assert response.payment_details.recipient_address == recipient_address, (
            f"Expected recipient_address='{recipient_address}', "
            f"got '{response.payment_details.recipient_address}'"
        )

        # Property: signal data SHALL NOT be delivered
        assert response.signal is None, (
            "HTTP 402 response must NOT contain signal data"
        )

    @given(
        payer_address=text(
            min_size=1,
            max_size=64,
            alphabet=st.characters(whitelist_categories=("L", "N")),
        ),
        confidence=floats(
            min_value=0.0, max_value=1.0,
            allow_nan=False, allow_infinity=False,
        ),
        action=st.sampled_from(["buy", "sell", "hold"]),
        timeframe=st.sampled_from(["1m", "5m", "15m", "1h", "4h", "1d", "1w"]),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_no_payment_never_delivers_signal_regardless_of_signal_state(
        self,
        payer_address: str,
        confidence: float,
        action: str,
        timeframe: str,
    ) -> None:
        """Signal data SHALL never be delivered without valid payment, regardless of available signals."""
        from src.mcp_agent.publisher import (
            PublisherConfig,
            SignalRequest,
            StrategyPublisher,
        )

        config = PublisherConfig(
            single_signal_price_eth=0.001,
            recipient_address="0xRecipient123",
            confidence_threshold=-1.0,  # Accept all signals
        )
        publisher = StrategyPublisher(config=config)

        # Ingest a signal with the given parameters
        signal = SignalPayload(
            action=action,
            confidence=confidence,
            source_agent="detector",
            timestamp=1700000000000,
            asset_pair="ETH/USDC",
            timeframe=timeframe,
            indicators={},
        )
        publisher.ingest_signal(signal)

        # Request without payment proof
        request = SignalRequest(
            payer_address=payer_address,
            payment_proof=None,
        )

        response = asyncio.run(publisher.handle_signal_request(request))

        # Property: SHALL respond with 402
        assert response.status_code == 402, (
            f"Expected HTTP 402, got {response.status_code}"
        )

        # Property: SHALL NOT deliver signal data
        assert response.signal is None, (
            "Signal data must NEVER be delivered without valid payment"
        )

    @given(
        payer_address=text(
            min_size=0,
            max_size=64,
            alphabet=st.characters(whitelist_categories=("L", "N", "Z")),
        ),
        recipient_address=text(
            min_size=1,
            max_size=64,
            alphabet=st.characters(whitelist_categories=("L", "N")),
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_402_response_always_contains_base_l2_network(
        self,
        payer_address: str,
        recipient_address: str,
    ) -> None:
        """HTTP 402 response SHALL always specify 'Base L2' as the accepted payment network."""
        from src.mcp_agent.publisher import (
            PublisherConfig,
            SignalRequest,
            StrategyPublisher,
        )

        config = PublisherConfig(
            recipient_address=recipient_address,
        )
        publisher = StrategyPublisher(config=config)

        request = SignalRequest(
            payer_address=payer_address,
            payment_proof=None,
        )

        response = asyncio.run(publisher.handle_signal_request(request))

        assert response.status_code == 402
        assert response.payment_details is not None
        assert response.payment_details.accepted_network == "Base L2", (
            f"Accepted network must always be 'Base L2', "
            f"got '{response.payment_details.accepted_network}'"
        )

    @given(
        single_price=floats(
            min_value=0.0001, max_value=10.0,
            allow_nan=False, allow_infinity=False,
        ),
        hourly_price=floats(
            min_value=0.001, max_value=50.0,
            allow_nan=False, allow_infinity=False,
        ),
        daily_price=floats(
            min_value=0.01, max_value=100.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_402_response_includes_all_tier_pricing(
        self,
        single_price: float,
        hourly_price: float,
        daily_price: float,
    ) -> None:
        """HTTP 402 response SHALL include pricing for all available subscription tiers."""
        from src.mcp_agent.publisher import (
            PublisherConfig,
            SignalRequest,
            StrategyPublisher,
        )

        config = PublisherConfig(
            single_signal_price_eth=single_price,
            hourly_bundle_price_eth=hourly_price,
            daily_pass_price_eth=daily_price,
            recipient_address="0xWallet",
        )
        publisher = StrategyPublisher(config=config)

        request = SignalRequest(
            payer_address="requester",
            payment_proof=None,
        )

        response = asyncio.run(publisher.handle_signal_request(request))

        assert response.status_code == 402
        assert response.payment_details is not None

        # Verify tier pricing is included
        tiers = response.payment_details.available_tiers
        assert "single" in tiers, "Available tiers must include 'single'"
        assert "hourly" in tiers, "Available tiers must include 'hourly'"
        assert "daily" in tiers, "Available tiers must include 'daily'"
        assert tiers["single"] == single_price
        assert tiers["hourly"] == hourly_price
        assert tiers["daily"] == daily_price


# ══════════════════════════════════════════════════════════════════════════════
# Property 16: Migration Rollback on Failure
# Validates: Requirements 6.6
#
# For any state at migration start, if migration encounters an error at any
# point during transfer, the system SHALL restore the original state files from
# the backup created at migration start, revert EXECUTION_MODE to "legacy",
# and the restored state SHALL be byte-identical to the pre-migration state.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty16MigrationRollbackOnFailure:
    """Property 16: Migration Rollback on Failure.

    **Validates: Requirements 6.6**

    Feature: base-mcp-agent-integration, Property 16.
    """

    @given(
        num_json_files=integers(min_value=1, max_value=5),
        num_csv_files=integers(min_value=0, max_value=3),
        json_content_seed=lists(
            st.binary(min_size=10, max_size=500),
            min_size=1,
            max_size=5,
        ),
        csv_content_seed=lists(
            st.binary(min_size=10, max_size=300),
            min_size=0,
            max_size=3,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
    )
    def test_rollback_restores_byte_identical_state(
        self,
        num_json_files: int,
        num_csv_files: int,
        json_content_seed: list[bytes],
        csv_content_seed: list[bytes],
    ) -> None:
        """After rollback, restored state files are byte-identical to pre-migration state."""
        import json as json_mod

        from src.mcp_agent.migration import MigrationManager, MigrationConfig

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            legacy_dir = tmp_path / "legacy_state"
            mcp_dir = tmp_path / "mcp_state"
            backup_dir = mcp_dir / "_backup"

            legacy_dir.mkdir(parents=True)
            mcp_dir.mkdir(parents=True)
            backup_dir.mkdir(parents=True)

            # Create original state files with deterministic content
            original_files: dict[str, bytes] = {}

            # Create JSON state files
            for i in range(num_json_files):
                filename = f"state_{i}.json"
                # Use seed bytes to create valid JSON content
                seed = json_content_seed[i % len(json_content_seed)]
                content = json_mod.dumps({
                    "data": seed.hex(),
                    "index": i,
                    "paper_portfolio": {"eth": 1.5 + i * 0.1, "usdc": 1000.0 + i * 50},
                }).encode("utf-8")
                (legacy_dir / filename).write_bytes(content)
                original_files[filename] = content

            # Create CSV state files
            for i in range(num_csv_files):
                filename = f"trades_{i}.csv"
                seed = csv_content_seed[i % len(csv_content_seed)] if csv_content_seed else b"default"
                content = f"timestamp,action,amount,price\n{seed.hex()},{i},100.0,2500.0\n".encode("utf-8")
                (legacy_dir / filename).write_bytes(content)
                original_files[filename] = content

            # Simulate backup creation (as migrate_to_mcp does at migration start)
            for filename, content in original_files.items():
                (backup_dir / filename).write_bytes(content)

            # Simulate corruption/modification of legacy files (as if migration
            # partially wrote to them or they were modified during transfer)
            for filename in original_files:
                filepath = legacy_dir / filename
                filepath.write_bytes(b"CORRUPTED_DURING_MIGRATION")

            # Set up MigrationManager
            config = MigrationConfig(
                legacy_state_dir=legacy_dir,
                mcp_state_dir=mcp_dir,
                backup_dir=backup_dir,
            )
            manager = MigrationManager(config=config)

            # Set EXECUTION_MODE to something other than legacy to verify revert
            os.environ["EXECUTION_MODE"] = "mcp"

            try:
                # Perform rollback
                asyncio.run(manager.rollback_to_legacy())

                # Property 1: EXECUTION_MODE is reverted to "legacy"
                assert os.environ.get("EXECUTION_MODE") == "legacy", (
                    "EXECUTION_MODE should be reverted to 'legacy' after rollback"
                )

                # Property 2: All original files are restored byte-identical
                for filename, original_content in original_files.items():
                    restored_path = legacy_dir / filename
                    assert restored_path.exists(), (
                        f"File {filename} should exist after rollback"
                    )
                    restored_content = restored_path.read_bytes()
                    assert restored_content == original_content, (
                        f"File {filename} is not byte-identical after rollback. "
                        f"Expected {len(original_content)} bytes, got {len(restored_content)} bytes."
                    )
            finally:
                os.environ.pop("EXECUTION_MODE", None)

    @given(
        file_contents=lists(
            st.binary(min_size=1, max_size=1000),
            min_size=1,
            max_size=8,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
    )
    def test_rollback_reverts_execution_mode_to_legacy(
        self,
        file_contents: list[bytes],
    ) -> None:
        """Rollback SHALL always revert EXECUTION_MODE to 'legacy' regardless of prior mode."""
        import json as json_mod

        from src.mcp_agent.migration import MigrationManager, MigrationConfig

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            legacy_dir = tmp_path / "legacy"
            mcp_dir = tmp_path / "mcp"
            backup_dir = mcp_dir / "_backup"

            legacy_dir.mkdir(parents=True)
            mcp_dir.mkdir(parents=True)
            backup_dir.mkdir(parents=True)

            # Create state files and their backups
            for i, content in enumerate(file_contents):
                filename = f"state_{i}.json"
                json_content = json_mod.dumps({"raw": content.hex(), "idx": i}).encode("utf-8")
                (legacy_dir / filename).write_bytes(json_content)
                (backup_dir / filename).write_bytes(json_content)

            config = MigrationConfig(
                legacy_state_dir=legacy_dir,
                mcp_state_dir=mcp_dir,
                backup_dir=backup_dir,
            )
            manager = MigrationManager(config=config)

            # Test with "mcp" mode
            os.environ["EXECUTION_MODE"] = "mcp"
            try:
                asyncio.run(manager.rollback_to_legacy())
                assert os.environ.get("EXECUTION_MODE") == "legacy", (
                    "EXECUTION_MODE should be 'legacy' after rollback from 'mcp'"
                )
            finally:
                os.environ.pop("EXECUTION_MODE", None)

            # Recreate mcp_dir since rollback removes it
            mcp_dir.mkdir(parents=True, exist_ok=True)
            backup_dir.mkdir(parents=True, exist_ok=True)
            for i, content in enumerate(file_contents):
                filename = f"state_{i}.json"
                json_content = json_mod.dumps({"raw": content.hex(), "idx": i}).encode("utf-8")
                (backup_dir / filename).write_bytes(json_content)

            # Test with "dual" mode
            os.environ["EXECUTION_MODE"] = "dual"
            try:
                asyncio.run(manager.rollback_to_legacy())
                assert os.environ.get("EXECUTION_MODE") == "legacy", (
                    "EXECUTION_MODE should be 'legacy' after rollback from 'dual'"
                )
            finally:
                os.environ.pop("EXECUTION_MODE", None)

    @given(
        num_files=integers(min_value=1, max_value=6),
        file_sizes=lists(
            integers(min_value=50, max_value=2000),
            min_size=1,
            max_size=6,
        ),
    )
    @settings(
        max_examples=100,
        suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
    )
    def test_rollback_after_partial_migration_failure(
        self,
        num_files: int,
        file_sizes: list[int],
    ) -> None:
        """Even after partial migration failure, rollback restores all files byte-identically."""
        import json as json_mod

        from src.mcp_agent.migration import MigrationManager, MigrationConfig

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            legacy_dir = tmp_path / "legacy"
            mcp_dir = tmp_path / "mcp"
            backup_dir = mcp_dir / "_backup"

            legacy_dir.mkdir(parents=True)
            mcp_dir.mkdir(parents=True)
            backup_dir.mkdir(parents=True)

            # Create original state files
            original_files: dict[str, bytes] = {}
            for i in range(num_files):
                size = file_sizes[i % len(file_sizes)]
                filename = f"data_{i}.json"
                # Create deterministic content of the specified size
                payload = {"values": list(range(size // 4)), "file_id": i}
                content = json_mod.dumps(payload).encode("utf-8")
                (legacy_dir / filename).write_bytes(content)
                (backup_dir / filename).write_bytes(content)
                original_files[filename] = content

            # Simulate partial migration: some files corrupted, some missing
            for i, filename in enumerate(original_files):
                filepath = legacy_dir / filename
                if i % 2 == 0:
                    # Corrupt some files
                    filepath.write_bytes(b"PARTIAL_WRITE_FAILURE")
                else:
                    # Delete some files (simulating incomplete transfer)
                    filepath.unlink()

            config = MigrationConfig(
                legacy_state_dir=legacy_dir,
                mcp_state_dir=mcp_dir,
                backup_dir=backup_dir,
            )
            manager = MigrationManager(config=config)

            os.environ["EXECUTION_MODE"] = "mcp"
            try:
                asyncio.run(manager.rollback_to_legacy())

                # All files should be restored byte-identically
                for filename, original_content in original_files.items():
                    restored_path = legacy_dir / filename
                    assert restored_path.exists(), (
                        f"File {filename} should be restored after rollback"
                    )
                    restored_content = restored_path.read_bytes()
                    assert restored_content == original_content, (
                        f"File {filename} not byte-identical after rollback from partial failure. "
                        f"Expected {len(original_content)} bytes, got {len(restored_content)} bytes."
                    )

                # EXECUTION_MODE reverted
                assert os.environ.get("EXECUTION_MODE") == "legacy"
            finally:
                os.environ.pop("EXECUTION_MODE", None)


# ══════════════════════════════════════════════════════════════════════════════
# Property 5: Strategy Parameter Bounds Validation
# Validates: Requirements 2.7
#
# For any parameter name and value submitted via adjust_strategy_params, the
# MCP Server SHALL accept the value if and only if it falls within the
# configured bounds for that parameter. Values outside bounds SHALL be rejected
# with an error identifying the parameter and its valid range.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty5StrategyParameterBoundsValidation:
    """Property 5: Strategy Parameter Bounds Validation.

    **Validates: Requirements 2.7**

    Feature: base-mcp-agent-integration, Property 5.
    """

    @given(
        data=st.data(),
    )
    @settings(max_examples=150)
    def test_value_within_bounds_is_accepted(
        self,
        data: st.DataObject,
    ) -> None:
        """A value within [min, max] for a known parameter SHALL be accepted."""
        from src.mcp_agent.mcp_server import DEFAULT_PARAM_BOUNDS, validate_strategy_params

        param_name = data.draw(st.sampled_from(list(DEFAULT_PARAM_BOUNDS.keys())))
        min_val, max_val = DEFAULT_PARAM_BOUNDS[param_name]
        value = data.draw(floats(
            min_value=min_val, max_value=max_val,
            allow_nan=False, allow_infinity=False,
        ))

        result = validate_strategy_params({param_name: value})
        assert result is None, (
            f"Parameter '{param_name}' with value {value} is within bounds "
            f"[{min_val}, {max_val}] but was rejected: {result}"
        )

    @given(
        param_name=st.sampled_from(list(
            __import__("src.mcp_agent.mcp_server", fromlist=["DEFAULT_PARAM_BOUNDS"]).DEFAULT_PARAM_BOUNDS.keys()
        )),
        value=floats(allow_nan=False, allow_infinity=False),
    )
    @settings(max_examples=150)
    def test_value_outside_bounds_is_rejected(
        self,
        param_name: str,
        value: float,
    ) -> None:
        """A value outside [min, max] for a known parameter SHALL be rejected with error details."""
        from src.mcp_agent.mcp_server import DEFAULT_PARAM_BOUNDS, validate_strategy_params

        min_val, max_val = DEFAULT_PARAM_BOUNDS[param_name]
        assume(value < min_val or value > max_val)

        result = validate_strategy_params({param_name: value})
        assert result is not None, (
            f"Parameter '{param_name}' with value {value} is outside bounds "
            f"[{min_val}, {max_val}] but was accepted"
        )
        assert result.code == "PARAM_OUT_OF_BOUNDS", (
            f"Expected error code 'PARAM_OUT_OF_BOUNDS', got '{result.code}'"
        )
        # Error SHALL identify the parameter and its valid range
        assert result.details["parameter"] == param_name
        assert result.details["min"] == min_val
        assert result.details["max"] == max_val
        assert result.details["value"] == value

    @given(
        param_name=text(
            min_size=1, max_size=50,
            alphabet=st.characters(whitelist_categories=("L", "N", "Pd")),
        ),
        value=floats(
            min_value=-1000.0, max_value=1000.0,
            allow_nan=False, allow_infinity=False,
        ),
    )
    @settings(max_examples=100)
    def test_unknown_parameter_is_rejected(
        self,
        param_name: str,
        value: float,
    ) -> None:
        """An unknown parameter name SHALL be rejected."""
        from src.mcp_agent.mcp_server import DEFAULT_PARAM_BOUNDS, validate_strategy_params

        assume(param_name not in DEFAULT_PARAM_BOUNDS)

        result = validate_strategy_params({param_name: value})
        assert result is not None, (
            f"Unknown parameter '{param_name}' should be rejected"
        )
        assert result.code == "PARAM_UNKNOWN", (
            f"Expected error code 'PARAM_UNKNOWN', got '{result.code}'"
        )
        assert result.details["parameter"] == param_name

    @given(
        param_name=st.sampled_from(list(
            __import__("src.mcp_agent.mcp_server", fromlist=["DEFAULT_PARAM_BOUNDS"]).DEFAULT_PARAM_BOUNDS.keys()
        )),
        non_numeric_value=st.one_of(
            text(min_size=1, max_size=20, alphabet=st.characters(whitelist_categories=("L",))),
            st.just(None),
            lists(floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False), min_size=1, max_size=3),
            st.dictionaries(
                keys=text(min_size=1, max_size=5, alphabet=st.characters(whitelist_categories=("L",))),
                values=st.just(1),
                min_size=1,
                max_size=2,
            ),
        ),
    )
    @settings(max_examples=100)
    def test_non_numeric_value_is_rejected(
        self,
        param_name: str,
        non_numeric_value: Any,
    ) -> None:
        """A non-numeric value for any parameter SHALL be rejected."""
        from src.mcp_agent.mcp_server import validate_strategy_params

        result = validate_strategy_params({param_name: non_numeric_value})
        assert result is not None, (
            f"Non-numeric value {non_numeric_value!r} for '{param_name}' should be rejected"
        )
        assert result.code == "PARAM_INVALID_TYPE", (
            f"Expected error code 'PARAM_INVALID_TYPE', got '{result.code}'"
        )

    @given(
        param_name=st.sampled_from(list(
            __import__("src.mcp_agent.mcp_server", fromlist=["DEFAULT_PARAM_BOUNDS"]).DEFAULT_PARAM_BOUNDS.keys()
        )),
    )
    @settings(max_examples=100)
    def test_boundary_values_are_accepted(
        self,
        param_name: str,
    ) -> None:
        """Values exactly at min and max boundaries SHALL be accepted."""
        from src.mcp_agent.mcp_server import DEFAULT_PARAM_BOUNDS, validate_strategy_params

        min_val, max_val = DEFAULT_PARAM_BOUNDS[param_name]

        # Test exact min boundary
        result_min = validate_strategy_params({param_name: min_val})
        assert result_min is None, (
            f"Parameter '{param_name}' at exact min {min_val} should be accepted"
        )

        # Test exact max boundary
        result_max = validate_strategy_params({param_name: max_val})
        assert result_max is None, (
            f"Parameter '{param_name}' at exact max {max_val} should be accepted"
        )

    @given(
        param_name=st.sampled_from(list(
            __import__("src.mcp_agent.mcp_server", fromlist=["DEFAULT_PARAM_BOUNDS"]).DEFAULT_PARAM_BOUNDS.keys()
        )),
        offset=floats(min_value=0.001, max_value=1000.0, allow_nan=False, allow_infinity=False),
    )
    @settings(max_examples=100)
    def test_value_just_below_min_is_rejected(
        self,
        param_name: str,
        offset: float,
    ) -> None:
        """A value just below the minimum bound SHALL be rejected."""
        from src.mcp_agent.mcp_server import DEFAULT_PARAM_BOUNDS, validate_strategy_params

        min_val, _ = DEFAULT_PARAM_BOUNDS[param_name]
        below_min = min_val - offset
        assume(below_min < min_val)  # guard against float precision

        result = validate_strategy_params({param_name: below_min})
        assert result is not None, (
            f"Parameter '{param_name}' with value {below_min} (below min {min_val}) "
            f"should be rejected"
        )
        assert result.code == "PARAM_OUT_OF_BOUNDS"

    @given(
        param_name=st.sampled_from(list(
            __import__("src.mcp_agent.mcp_server", fromlist=["DEFAULT_PARAM_BOUNDS"]).DEFAULT_PARAM_BOUNDS.keys()
        )),
        offset=floats(min_value=0.001, max_value=1000.0, allow_nan=False, allow_infinity=False),
    )
    @settings(max_examples=100)
    def test_value_just_above_max_is_rejected(
        self,
        param_name: str,
        offset: float,
    ) -> None:
        """A value just above the maximum bound SHALL be rejected."""
        from src.mcp_agent.mcp_server import DEFAULT_PARAM_BOUNDS, validate_strategy_params

        _, max_val = DEFAULT_PARAM_BOUNDS[param_name]
        above_max = max_val + offset
        assume(above_max > max_val)  # guard against float precision

        result = validate_strategy_params({param_name: above_max})
        assert result is not None, (
            f"Parameter '{param_name}' with value {above_max} (above max {max_val}) "
            f"should be rejected"
        )
        assert result.code == "PARAM_OUT_OF_BOUNDS"

    @given(
        bounds=st.dictionaries(
            keys=text(min_size=1, max_size=20, alphabet=st.characters(whitelist_categories=("L", "N", "Pd"))),
            values=st.tuples(
                floats(min_value=-1000.0, max_value=1000.0, allow_nan=False, allow_infinity=False),
                floats(min_value=-1000.0, max_value=1000.0, allow_nan=False, allow_infinity=False),
            ),
            min_size=1,
            max_size=5,
        ),
        value=floats(min_value=-2000.0, max_value=2000.0, allow_nan=False, allow_infinity=False),
    )
    @settings(max_examples=100)
    def test_custom_bounds_are_respected(
        self,
        bounds: dict[str, tuple[float, float]],
        value: float,
    ) -> None:
        """Custom bounds configuration SHALL be used for validation when provided."""
        from src.mcp_agent.mcp_server import validate_strategy_params

        # Ensure bounds have min <= max
        normalized_bounds = {}
        for k, (a, b) in bounds.items():
            normalized_bounds[k] = (min(a, b), max(a, b))

        # Pick the first parameter name from bounds
        param_name = next(iter(normalized_bounds))
        min_val, max_val = normalized_bounds[param_name]

        result = validate_strategy_params({param_name: value}, bounds=normalized_bounds)

        if min_val <= value <= max_val:
            assert result is None, (
                f"Value {value} within custom bounds [{min_val}, {max_val}] "
                f"for '{param_name}' should be accepted"
            )
        else:
            assert result is not None, (
                f"Value {value} outside custom bounds [{min_val}, {max_val}] "
                f"for '{param_name}' should be rejected"
            )
            assert result.code == "PARAM_OUT_OF_BOUNDS"


# ══════════════════════════════════════════════════════════════════════════════
# Property 4: Malformed Request Error Handling
# Validates: Requirements 2.5
#
# For any MCP request that has missing required fields, references an
# unrecognized tool name, or contains an unparseable payload, the MCP Server
# SHALL return a structured error response containing an error code and a
# human-readable description. The server SHALL NOT crash or return an
# unstructured response.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty4MalformedRequestErrorHandling:
    """Property 4: Malformed Request Error Handling.

    **Validates: Requirements 2.5**

    Feature: base-mcp-agent-integration, Property 4.
    """

    # Valid API key for bypassing auth middleware (32 chars minimum)
    VALID_API_KEY = "a" * 32

    def _make_server(self):
        """Create an MCPServerApp instance for testing."""
        from src.mcp_agent.mcp_server import MCPServerApp

        return MCPServerApp()

    @given(
        tool_name=text(
            min_size=1,
            max_size=50,
            alphabet=st.characters(whitelist_categories=("L", "N", "P"), blacklist_characters=("\x00",)),
        ),
    )
    @settings(max_examples=100)
    def test_unrecognized_tool_returns_structured_error(
        self,
        tool_name: str,
    ) -> None:
        """Any unrecognized tool name SHALL return a structured error with code and message."""
        from src.mcp_agent.mcp_server import MCPServerApp

        # Exclude valid tool names
        valid_tools = {
            "get_market_status",
            "get_portfolio_snapshot",
            "get_active_signals",
            "execute_manual_trade",
            "adjust_strategy_params",
            "get_trade_history",
        }
        assume(tool_name not in valid_tools)

        server = MCPServerApp()
        result = asyncio.run(
            server.invoke_tool(
                tool_name=tool_name,
                params={},
                api_key=self.VALID_API_KEY,
                client_id="test_client",
            )
        )

        # Property: result is a structured dict (not crash, not unstructured)
        assert isinstance(result, dict), (
            f"Expected structured dict response, got {type(result).__name__}"
        )
        # Property: contains error code
        assert "code" in result, (
            f"Structured error must contain 'code' field. Got: {result}"
        )
        # Property: contains human-readable message
        assert "message" in result, (
            f"Structured error must contain 'message' field. Got: {result}"
        )
        # Property: error flag is set
        assert result.get("error") is True, (
            f"Structured error must have error=True. Got: {result}"
        )
        # Property: code is a non-empty string
        assert isinstance(result["code"], str) and len(result["code"]) > 0, (
            f"Error code must be a non-empty string. Got: {result['code']}"
        )
        # Property: message is a non-empty string
        assert isinstance(result["message"], str) and len(result["message"]) > 0, (
            f"Error message must be a non-empty string. Got: {result['message']}"
        )

    @given(
        # Generate random subsets of required fields to omit
        omit_direction=st.booleans(),
        omit_amount=st.booleans(),
        omit_pair=st.booleans(),
    )
    @settings(max_examples=100)
    def test_execute_manual_trade_missing_fields_returns_structured_error(
        self,
        omit_direction: bool,
        omit_amount: bool,
        omit_pair: bool,
    ) -> None:
        """execute_manual_trade with missing required fields SHALL return structured error."""
        from src.mcp_agent.mcp_server import MCPServerApp

        # At least one field must be missing for this to be a malformed request
        assume(omit_direction or omit_amount or omit_pair)

        params: dict = {}
        if not omit_direction:
            params["direction"] = "buy"
        if not omit_amount:
            params["amount"] = 100.0
        if not omit_pair:
            params["pair"] = "ETH/USDC"

        server = MCPServerApp()
        result = asyncio.run(
            server.invoke_tool(
                tool_name="execute_manual_trade",
                params=params,
                api_key=self.VALID_API_KEY,
                client_id="test_client",
            )
        )

        # Property: result is a structured dict
        assert isinstance(result, dict), (
            f"Expected structured dict response, got {type(result).__name__}"
        )
        # Property: contains error code
        assert "code" in result, (
            f"Missing fields should produce error with 'code'. Got: {result}"
        )
        # Property: contains human-readable message
        assert "message" in result, (
            f"Missing fields should produce error with 'message'. Got: {result}"
        )
        # Property: error flag is set
        assert result.get("error") is True, (
            f"Missing fields should produce error=True. Got: {result}"
        )

    @given(
        # Generate invalid payloads for execute_manual_trade
        direction=st.one_of(
            st.just(123),          # wrong type
            st.just(None),         # null
            st.just([]),           # list instead of string
            st.just({}),           # dict instead of string
            st.just(True),         # bool instead of string
        ),
    )
    @settings(max_examples=100)
    def test_execute_manual_trade_invalid_type_returns_structured_error(
        self,
        direction,
    ) -> None:
        """execute_manual_trade with wrong field types SHALL return structured error."""
        from src.mcp_agent.mcp_server import MCPServerApp

        server = MCPServerApp()
        result = asyncio.run(
            server.invoke_tool(
                tool_name="execute_manual_trade",
                params={"direction": direction, "amount": 100.0, "pair": "ETH/USDC"},
                api_key=self.VALID_API_KEY,
                client_id="test_client",
            )
        )

        # Property: result is a structured dict (server did not crash)
        assert isinstance(result, dict), (
            f"Expected structured dict response, got {type(result).__name__}"
        )
        # Property: contains error code
        assert "code" in result, (
            f"Invalid type should produce error with 'code'. Got: {result}"
        )
        # Property: contains human-readable message
        assert "message" in result, (
            f"Invalid type should produce error with 'message'. Got: {result}"
        )
        # Property: error flag is set
        assert result.get("error") is True, (
            f"Invalid type should produce error=True. Got: {result}"
        )

    @given(
        params=st.one_of(
            # Non-dict params that would cause TypeError in handler dispatch
            st.just({"unexpected_key": "value"}),
            st.just({"foo": 123, "bar": "baz", "qux": [1, 2, 3]}),
            # Params with wrong types for adjust_strategy_params
            st.just({"params": "not_a_dict"}),
            st.just({"params": 12345}),
            st.just({"params": None}),
        ),
    )
    @settings(max_examples=100)
    def test_adjust_strategy_params_malformed_returns_structured_error(
        self,
        params: dict,
    ) -> None:
        """adjust_strategy_params with malformed payload SHALL return structured error."""
        from src.mcp_agent.mcp_server import MCPServerApp

        server = MCPServerApp()
        result = asyncio.run(
            server.invoke_tool(
                tool_name="adjust_strategy_params",
                params=params,
                api_key=self.VALID_API_KEY,
                client_id="test_client",
            )
        )

        # Property: result is a structured dict (server did not crash)
        assert isinstance(result, dict), (
            f"Expected structured dict response, got {type(result).__name__}"
        )
        # Property: contains error code
        assert "code" in result, (
            f"Malformed params should produce error with 'code'. Got: {result}"
        )
        # Property: contains human-readable message
        assert "message" in result, (
            f"Malformed params should produce error with 'message'. Got: {result}"
        )
        # Property: error flag is set
        assert result.get("error") is True, (
            f"Malformed params should produce error=True. Got: {result}"
        )

    @given(
        tool_name=st.sampled_from([
            "get_market_status",
            "get_portfolio_snapshot",
            "get_active_signals",
            "execute_manual_trade",
            "adjust_strategy_params",
            "get_trade_history",
        ]),
        random_params=st.dictionaries(
            keys=text(
                min_size=1,
                max_size=20,
                alphabet=st.characters(whitelist_categories=("L", "N")),
            ),
            values=st.one_of(
                st.integers(min_value=-1000, max_value=1000),
                text(min_size=0, max_size=50, alphabet=st.characters(whitelist_categories=("L", "N"))),
                st.booleans(),
                st.none(),
                st.floats(allow_nan=False, allow_infinity=False),
            ),
            min_size=1,
            max_size=5,
        ),
    )
    @settings(max_examples=100)
    def test_random_params_never_crash_server(
        self,
        tool_name: str,
        random_params: dict,
    ) -> None:
        """Any random params to any tool SHALL NOT crash the server; returns structured response."""
        from src.mcp_agent.mcp_server import MCPServerApp

        # Exclude params that happen to be valid for the tool
        # (we want to test that invalid params don't crash)
        if tool_name == "execute_manual_trade":
            assume(
                "direction" not in random_params
                or "amount" not in random_params
                or "pair" not in random_params
            )
        if tool_name == "adjust_strategy_params":
            assume("params" not in random_params or not isinstance(random_params.get("params"), dict))

        server = MCPServerApp()

        # The server SHALL NOT crash — this is the primary property
        try:
            result = asyncio.run(
                server.invoke_tool(
                    tool_name=tool_name,
                    params=random_params,
                    api_key=self.VALID_API_KEY,
                    client_id="test_client",
                )
            )
        except Exception as exc:
            pytest.fail(
                f"Server crashed with {type(exc).__name__}: {exc}\n"
                f"Tool: {tool_name}, Params: {random_params}"
            )

        # Property: result is always a structured response (dict or list)
        assert isinstance(result, (dict, list)), (
            f"Expected structured response (dict or list), got {type(result).__name__}. "
            f"Tool: {tool_name}, Params: {random_params}"
        )

        # If it's an error response, it must have code and message
        if isinstance(result, dict) and result.get("error") is True:
            assert "code" in result, (
                f"Error response must contain 'code'. Got: {result}"
            )
            assert "message" in result, (
                f"Error response must contain 'message'. Got: {result}"
            )
            assert isinstance(result["code"], str) and len(result["code"]) > 0
            assert isinstance(result["message"], str) and len(result["message"]) > 0

    @given(
        amount=st.one_of(
            st.just(0),
            st.just(-1),
            st.just(-100.5),
            floats(max_value=-0.01, allow_nan=False, allow_infinity=False),
        ),
    )
    @settings(max_examples=100)
    def test_execute_manual_trade_invalid_amount_returns_structured_error(
        self,
        amount,
    ) -> None:
        """execute_manual_trade with non-positive amount SHALL return structured error."""
        from src.mcp_agent.mcp_server import MCPServerApp

        server = MCPServerApp()
        result = asyncio.run(
            server.invoke_tool(
                tool_name="execute_manual_trade",
                params={"direction": "buy", "amount": amount, "pair": "ETH/USDC"},
                api_key=self.VALID_API_KEY,
                client_id="test_client",
            )
        )

        # Property: result is a structured dict
        assert isinstance(result, dict), (
            f"Expected structured dict response, got {type(result).__name__}"
        )
        # Property: contains error code
        assert "code" in result, (
            f"Invalid amount should produce error with 'code'. Got: {result}"
        )
        # Property: contains human-readable message
        assert "message" in result, (
            f"Invalid amount should produce error with 'message'. Got: {result}"
        )
        # Property: error flag is set
        assert result.get("error") is True, (
            f"Invalid amount should produce error=True. Got: {result}"
        )


# ══════════════════════════════════════════════════════════════════════════════
# Property 12: Subscription Tier Access Control
# Validates: Requirements 5.4
#
# For any payer with an active subscription tier, access SHALL be granted
# according to tier rules: "single" grants access to exactly one signal
# (consumed after delivery), "hourly" grants access within a 60-minute
# rolling window, and "daily" grants access within a 24-hour rolling window.
# Access outside these windows SHALL require new payment.
# ══════════════════════════════════════════════════════════════════════════════


class TestProperty12SubscriptionTierAccessControl:
    """Property 12: Subscription Tier Access Control.

    **Validates: Requirements 5.4**
    """

    def _make_publisher(self) -> "StrategyPublisher":
        """Create a StrategyPublisher instance for testing."""
        from src.mcp_agent.publisher import PublisherConfig, StrategyPublisher

        config = PublisherConfig(confidence_threshold=0.0)
        return StrategyPublisher(config=config)

    @given(
        payer=text(
            min_size=1,
            max_size=42,
            alphabet=st.characters(
                whitelist_categories=("L", "N"),
                whitelist_characters="0x",
            ),
        ),
    )
    @settings(max_examples=100)
    def test_single_tier_grants_exactly_one_access(self, payer: str) -> None:
        """Single tier grants access to exactly one signal, then requires new payment."""
        from unittest.mock import patch

        from src.mcp_agent.models import SubscriptionTier
        from src.mcp_agent.publisher import StrategyPublisher

        publisher = self._make_publisher()

        # Register a single-tier subscription
        publisher._register_subscription(payer, SubscriptionTier.SINGLE)

        # First check: access should be granted
        result = publisher.check_subscription(payer)
        assert result == SubscriptionTier.SINGLE, (
            f"Single tier should grant access on first check, got {result}"
        )

        # Simulate signal delivery by incrementing signals_delivered
        publisher._subscriptions[payer].signals_delivered += 1

        # Second check: access should be denied (consumed)
        result = publisher.check_subscription(payer)
        assert result is None, (
            f"Single tier should deny access after one delivery, got {result}"
        )

    @given(
        payer=text(
            min_size=1,
            max_size=42,
            alphabet=st.characters(
                whitelist_categories=("L", "N"),
                whitelist_characters="0x",
            ),
        ),
        elapsed_seconds=floats(
            min_value=0.0, max_value=3599.9, allow_nan=False, allow_infinity=False
        ),
    )
    @settings(max_examples=100)
    def test_hourly_tier_grants_access_within_window(
        self, payer: str, elapsed_seconds: float
    ) -> None:
        """Hourly tier grants access within a 60-minute rolling window."""
        from unittest.mock import patch

        from src.mcp_agent.models import SubscriptionTier

        publisher = self._make_publisher()

        # Register an hourly subscription at a fixed time
        purchase_time = 1700000000.0
        with patch("time.time", return_value=purchase_time):
            publisher._register_subscription(payer, SubscriptionTier.HOURLY)

        # Check access within the window (elapsed < 3600s)
        check_time = purchase_time + elapsed_seconds
        with patch("time.time", return_value=check_time):
            result = publisher.check_subscription(payer)

        assert result == SubscriptionTier.HOURLY, (
            f"Hourly tier should grant access at elapsed={elapsed_seconds:.1f}s "
            f"(within 60-min window), got {result}"
        )

    @given(
        payer=text(
            min_size=1,
            max_size=42,
            alphabet=st.characters(
                whitelist_categories=("L", "N"),
                whitelist_characters="0x",
            ),
        ),
        elapsed_seconds=floats(
            min_value=3600.1, max_value=100000.0, allow_nan=False, allow_infinity=False
        ),
    )
    @settings(max_examples=100)
    def test_hourly_tier_denies_access_outside_window(
        self, payer: str, elapsed_seconds: float
    ) -> None:
        """Hourly tier denies access outside the 60-minute rolling window."""
        from unittest.mock import patch

        from src.mcp_agent.models import SubscriptionTier

        publisher = self._make_publisher()

        # Register an hourly subscription at a fixed time
        purchase_time = 1700000000.0
        with patch("time.time", return_value=purchase_time):
            publisher._register_subscription(payer, SubscriptionTier.HOURLY)

        # Check access outside the window (elapsed > 3600s)
        check_time = purchase_time + elapsed_seconds
        with patch("time.time", return_value=check_time):
            result = publisher.check_subscription(payer)

        assert result is None, (
            f"Hourly tier should deny access at elapsed={elapsed_seconds:.1f}s "
            f"(outside 60-min window), got {result}"
        )

    @given(
        payer=text(
            min_size=1,
            max_size=42,
            alphabet=st.characters(
                whitelist_categories=("L", "N"),
                whitelist_characters="0x",
            ),
        ),
        elapsed_seconds=floats(
            min_value=0.0, max_value=86399.9, allow_nan=False, allow_infinity=False
        ),
    )
    @settings(max_examples=100)
    def test_daily_tier_grants_access_within_window(
        self, payer: str, elapsed_seconds: float
    ) -> None:
        """Daily tier grants access within a 24-hour rolling window."""
        from unittest.mock import patch

        from src.mcp_agent.models import SubscriptionTier

        publisher = self._make_publisher()

        # Register a daily subscription at a fixed time
        purchase_time = 1700000000.0
        with patch("time.time", return_value=purchase_time):
            publisher._register_subscription(payer, SubscriptionTier.DAILY)

        # Check access within the window (elapsed < 86400s)
        check_time = purchase_time + elapsed_seconds
        with patch("time.time", return_value=check_time):
            result = publisher.check_subscription(payer)

        assert result == SubscriptionTier.DAILY, (
            f"Daily tier should grant access at elapsed={elapsed_seconds:.1f}s "
            f"(within 24-hour window), got {result}"
        )

    @given(
        payer=text(
            min_size=1,
            max_size=42,
            alphabet=st.characters(
                whitelist_categories=("L", "N"),
                whitelist_characters="0x",
            ),
        ),
        elapsed_seconds=floats(
            min_value=86400.1, max_value=200000.0, allow_nan=False, allow_infinity=False
        ),
    )
    @settings(max_examples=100)
    def test_daily_tier_denies_access_outside_window(
        self, payer: str, elapsed_seconds: float
    ) -> None:
        """Daily tier denies access outside the 24-hour rolling window."""
        from unittest.mock import patch

        from src.mcp_agent.models import SubscriptionTier

        publisher = self._make_publisher()

        # Register a daily subscription at a fixed time
        purchase_time = 1700000000.0
        with patch("time.time", return_value=purchase_time):
            publisher._register_subscription(payer, SubscriptionTier.DAILY)

        # Check access outside the window (elapsed > 86400s)
        check_time = purchase_time + elapsed_seconds
        with patch("time.time", return_value=check_time):
            result = publisher.check_subscription(payer)

        assert result is None, (
            f"Daily tier should deny access at elapsed={elapsed_seconds:.1f}s "
            f"(outside 24-hour window), got {result}"
        )

    @given(
        payer=text(
            min_size=1,
            max_size=42,
            alphabet=st.characters(
                whitelist_categories=("L", "N"),
                whitelist_characters="0x",
            ),
        ),
        tier=st.sampled_from(["single", "hourly", "daily"]),
    )
    @settings(max_examples=100)
    def test_no_subscription_returns_none(self, payer: str, tier: str) -> None:
        """A payer without any registered subscription gets no access."""
        publisher = self._make_publisher()

        # Without registering any subscription, check_subscription returns None
        result = publisher.check_subscription(payer)
        assert result is None, (
            f"Payer without subscription should get None, got {result}"
        )

    @given(
        payer=text(
            min_size=1,
            max_size=42,
            alphabet=st.characters(
                whitelist_categories=("L", "N"),
                whitelist_characters="0x",
            ),
        ),
        num_deliveries=integers(min_value=2, max_value=50),
    )
    @settings(max_examples=100)
    def test_single_tier_consumed_after_exactly_one_delivery(
        self, payer: str, num_deliveries: int
    ) -> None:
        """Single tier is consumed after exactly one signal delivery — subsequent checks fail."""
        from unittest.mock import patch

        from src.mcp_agent.models import SubscriptionTier

        publisher = self._make_publisher()

        purchase_time = 1700000000.0
        with patch("time.time", return_value=purchase_time):
            publisher._register_subscription(payer, SubscriptionTier.SINGLE)

        # Before any delivery, access is granted
        with patch("time.time", return_value=purchase_time + 1.0):
            result = publisher.check_subscription(payer)
        assert result == SubscriptionTier.SINGLE

        # Simulate delivery
        publisher._subscriptions[payer].signals_delivered = 1

        # After delivery, all subsequent checks should return None
        with patch("time.time", return_value=purchase_time + 2.0):
            result = publisher.check_subscription(payer)
        assert result is None, (
            f"Single tier should be consumed after 1 delivery, got {result}"
        )

    @given(
        payer=text(
            min_size=1,
            max_size=42,
            alphabet=st.characters(
                whitelist_categories=("L", "N"),
                whitelist_characters="0x",
            ),
        ),
        num_checks=integers(min_value=2, max_value=20),
        elapsed_seconds=floats(
            min_value=0.0, max_value=3500.0, allow_nan=False, allow_infinity=False
        ),
    )
    @settings(max_examples=100)
    def test_hourly_tier_allows_multiple_signals_within_window(
        self, payer: str, num_checks: int, elapsed_seconds: float
    ) -> None:
        """Hourly tier allows access to multiple signals within the 60-min window."""
        from unittest.mock import patch

        from src.mcp_agent.models import SubscriptionTier

        publisher = self._make_publisher()

        purchase_time = 1700000000.0
        with patch("time.time", return_value=purchase_time):
            publisher._register_subscription(payer, SubscriptionTier.HOURLY)

        # Multiple checks within the window should all succeed
        check_time = purchase_time + elapsed_seconds
        for i in range(num_checks):
            with patch("time.time", return_value=check_time + i):
                result = publisher.check_subscription(payer)
            assert result == SubscriptionTier.HOURLY, (
                f"Hourly tier should allow check #{i+1} within window, got {result}"
            )
