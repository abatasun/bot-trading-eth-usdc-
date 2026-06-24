"""Basic tests for MigrationManager to verify core functionality."""

import asyncio
import json
import os
import shutil
import tempfile
from pathlib import Path

import pytest

from src.mcp_agent.migration import (
    MigrationConfig,
    MigrationManager,
    MigrationResult,
    SyncResult,
)


@pytest.fixture
def temp_dirs(tmp_path):
    """Create temporary directories for testing migration."""
    legacy_dir = tmp_path / "legacy"
    mcp_dir = tmp_path / "mcp_state"
    backup_dir = tmp_path / "backup"
    legacy_dir.mkdir()
    return legacy_dir, mcp_dir, backup_dir


@pytest.fixture
def sample_state():
    """Sample accumulator state for testing."""
    return {
        "version": 1,
        "policy_state": {
            "last_weekly_buy_ts": 1779584400,
            "last_dip_24h_buy_ts": None,
            "last_dd_buy_ts": 1779807600,
        },
        "paper_portfolio": {
            "eth": 1.367758995228772,
            "usdc": 244.6000000000002,
            "start_usdc": 3146.0,
        },
        "mode": "paper",
        "updated_at": "2026-05-27T06:06:36+00:00",
    }


@pytest.fixture
def migration_manager(temp_dirs):
    """Create a MigrationManager with temp directories."""
    legacy_dir, mcp_dir, backup_dir = temp_dirs
    config = MigrationConfig(
        legacy_state_dir=legacy_dir,
        mcp_state_dir=mcp_dir,
        backup_dir=backup_dir,
    )
    return MigrationManager(config=config)


class TestExecutionMode:
    """Tests for execution_mode property."""

    def test_default_is_legacy(self, migration_manager):
        """Default mode should be 'legacy' when env var is not set."""
        os.environ.pop("EXECUTION_MODE", None)
        assert migration_manager.execution_mode == "legacy"

    def test_legacy_mode(self, migration_manager):
        """Should return 'legacy' when set."""
        os.environ["EXECUTION_MODE"] = "legacy"
        assert migration_manager.execution_mode == "legacy"

    def test_mcp_mode(self, migration_manager):
        """Should return 'mcp' when set."""
        os.environ["EXECUTION_MODE"] = "mcp"
        assert migration_manager.execution_mode == "mcp"

    def test_dual_mode(self, migration_manager):
        """Should return 'dual' when set."""
        os.environ["EXECUTION_MODE"] = "dual"
        assert migration_manager.execution_mode == "dual"

    def test_invalid_mode_raises(self, migration_manager):
        """Should raise ValueError for invalid mode."""
        os.environ["EXECUTION_MODE"] = "invalid"
        with pytest.raises(ValueError, match="Invalid EXECUTION_MODE"):
            migration_manager.execution_mode

    def test_case_insensitive(self, migration_manager):
        """Should handle case-insensitive mode values."""
        os.environ["EXECUTION_MODE"] = "MCP"
        assert migration_manager.execution_mode == "mcp"

    def teardown_method(self):
        """Clean up env var after each test."""
        os.environ.pop("EXECUTION_MODE", None)


class TestVerifyMigrationIntegrity:
    """Tests for verify_migration_integrity method."""

    def test_identical_dicts_pass(self, migration_manager):
        """Identical source and dest should pass."""
        data = {"key1": "value1", "key2": 42, "nested": {"a": 1}}
        assert migration_manager.verify_migration_integrity(data, data.copy()) is True

    def test_field_count_mismatch_fails(self, migration_manager):
        """Different field counts should fail."""
        source = {"a": 1, "b": 2}
        dest = {"a": 1}
        assert migration_manager.verify_migration_integrity(source, dest) is False

    def test_value_mismatch_fails(self, migration_manager):
        """Different values should fail."""
        source = {"balance": 100.0}
        dest = {"balance": 99.0}
        assert migration_manager.verify_migration_integrity(source, dest) is False

    def test_nested_dict_mismatch_fails(self, migration_manager):
        """Nested dict differences should fail."""
        source = {"portfolio": {"eth": 1.5, "usdc": 200.0}}
        dest = {"portfolio": {"eth": 1.5, "usdc": 199.0}}
        assert migration_manager.verify_migration_integrity(source, dest) is False

    def test_list_length_mismatch_fails(self, migration_manager):
        """Different list lengths should fail."""
        source = {"items": [1, 2, 3]}
        dest = {"items": [1, 2]}
        assert migration_manager.verify_migration_integrity(source, dest) is False

    def test_none_values_match(self, migration_manager):
        """None values should match correctly."""
        source = {"key": None}
        dest = {"key": None}
        assert migration_manager.verify_migration_integrity(source, dest) is True

    def test_complex_state_passes(self, migration_manager, sample_state):
        """Full accumulator state should pass integrity check."""
        import copy

        dest = copy.deepcopy(sample_state)
        assert (
            migration_manager.verify_migration_integrity(sample_state, dest)
            is True
        )


class TestMigrateToMcp:
    """Tests for migrate_to_mcp method."""

    def test_migrate_json_files(self, temp_dirs, sample_state):
        """Should copy JSON state files to MCP store."""
        legacy_dir, mcp_dir, backup_dir = temp_dirs
        config = MigrationConfig(
            legacy_state_dir=legacy_dir,
            mcp_state_dir=mcp_dir,
            backup_dir=backup_dir,
        )
        manager = MigrationManager(config=config)

        # Create a state file in legacy dir
        state_file = legacy_dir / "accumulator_state.json"
        state_file.write_text(json.dumps(sample_state), encoding="utf-8")

        result = asyncio.run(manager.migrate_to_mcp())

        assert result.success is True
        assert result.files_migrated >= 1
        assert result.duration_seconds > 0
        assert (mcp_dir / "accumulator_state.json").exists()

    def test_migrate_deferred_when_pending_tx(self, temp_dirs):
        """Should defer migration when a swap transaction is pending."""
        legacy_dir, mcp_dir, backup_dir = temp_dirs
        config = MigrationConfig(
            legacy_state_dir=legacy_dir,
            mcp_state_dir=mcp_dir,
            backup_dir=backup_dir,
        )
        manager = MigrationManager(config=config)
        manager.set_pending_transaction("0xabc123")

        result = asyncio.run(manager.migrate_to_mcp())

        assert result.success is False
        assert "deferred" in result.error.lower()
        assert "0xabc123" in result.error

    def test_migrate_creates_backup(self, temp_dirs, sample_state):
        """Should create backup before migration."""
        legacy_dir, mcp_dir, backup_dir = temp_dirs
        config = MigrationConfig(
            legacy_state_dir=legacy_dir,
            mcp_state_dir=mcp_dir,
            backup_dir=backup_dir,
        )
        manager = MigrationManager(config=config)

        # Create state file
        state_file = legacy_dir / "accumulator_state.json"
        state_file.write_text(json.dumps(sample_state), encoding="utf-8")

        asyncio.run(manager.migrate_to_mcp())

        # Backup should exist
        assert backup_dir.exists()
        assert (backup_dir / "accumulator_state.json").exists()


class TestRollbackToLegacy:
    """Tests for rollback_to_legacy method."""

    def test_rollback_restores_files(self, temp_dirs, sample_state):
        """Should restore files from backup."""
        legacy_dir, mcp_dir, backup_dir = temp_dirs
        config = MigrationConfig(
            legacy_state_dir=legacy_dir,
            mcp_state_dir=mcp_dir,
            backup_dir=backup_dir,
        )
        manager = MigrationManager(config=config)

        # Create backup manually
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_file = backup_dir / "accumulator_state.json"
        backup_file.write_text(json.dumps(sample_state), encoding="utf-8")

        # Create MCP dir (should be removed on rollback)
        mcp_dir.mkdir(parents=True, exist_ok=True)
        (mcp_dir / "some_file.json").write_text("{}", encoding="utf-8")

        asyncio.run(manager.rollback_to_legacy())

        # Legacy file should be restored
        assert (legacy_dir / "accumulator_state.json").exists()
        restored = json.loads(
            (legacy_dir / "accumulator_state.json").read_text(encoding="utf-8")
        )
        assert restored == sample_state

        # MCP dir should be removed
        assert not mcp_dir.exists()

        # EXECUTION_MODE should be 'legacy'
        assert os.environ.get("EXECUTION_MODE") == "legacy"

    def teardown_method(self):
        os.environ.pop("EXECUTION_MODE", None)


class TestSyncDualModeState:
    """Tests for sync_dual_mode_state method."""

    def test_sync_only_in_dual_mode(self, temp_dirs):
        """Should skip sync when not in dual mode."""
        legacy_dir, mcp_dir, backup_dir = temp_dirs
        config = MigrationConfig(
            legacy_state_dir=legacy_dir,
            mcp_state_dir=mcp_dir,
            backup_dir=backup_dir,
        )
        manager = MigrationManager(config=config)
        os.environ["EXECUTION_MODE"] = "legacy"

        result = asyncio.run(manager.sync_dual_mode_state())
        assert result.synced is True

    def test_sync_halts_on_balance_mismatch(self, temp_dirs):
        """Should halt when balance differs by >1%."""
        legacy_dir, mcp_dir, backup_dir = temp_dirs
        config = MigrationConfig(
            legacy_state_dir=legacy_dir,
            mcp_state_dir=mcp_dir,
            backup_dir=backup_dir,
            balance_diff_threshold_pct=1.0,
        )
        manager = MigrationManager(config=config)
        os.environ["EXECUTION_MODE"] = "dual"

        # Create legacy state with certain balances
        legacy_state = {
            "paper_portfolio": {"eth": 1.0, "usdc": 1000.0, "start_usdc": 3000.0}
        }
        (legacy_dir / "accumulator_state.json").write_text(
            json.dumps(legacy_state), encoding="utf-8"
        )

        # Create MCP state with different balances (>1% diff)
        mcp_dir.mkdir(parents=True, exist_ok=True)
        mcp_state = {
            "paper_portfolio": {"eth": 1.5, "usdc": 1000.0, "start_usdc": 3000.0}
        }
        (mcp_dir / "accumulator_state.json").write_text(
            json.dumps(mcp_state), encoding="utf-8"
        )

        result = asyncio.run(manager.sync_dual_mode_state())
        assert result.synced is False
        assert result.halted is True
        assert manager.is_halted is True

    def test_sync_ok_when_balances_match(self, temp_dirs):
        """Should not halt when balances are within 1%."""
        legacy_dir, mcp_dir, backup_dir = temp_dirs
        config = MigrationConfig(
            legacy_state_dir=legacy_dir,
            mcp_state_dir=mcp_dir,
            backup_dir=backup_dir,
            balance_diff_threshold_pct=1.0,
        )
        manager = MigrationManager(config=config)
        os.environ["EXECUTION_MODE"] = "dual"

        # Create matching states
        state = {
            "paper_portfolio": {"eth": 1.0, "usdc": 1000.0, "start_usdc": 3000.0}
        }
        (legacy_dir / "accumulator_state.json").write_text(
            json.dumps(state), encoding="utf-8"
        )
        mcp_dir.mkdir(parents=True, exist_ok=True)
        (mcp_dir / "accumulator_state.json").write_text(
            json.dumps(state), encoding="utf-8"
        )

        result = asyncio.run(manager.sync_dual_mode_state())
        assert result.synced is True
        assert result.halted is False
        assert manager.is_halted is False

    def teardown_method(self):
        os.environ.pop("EXECUTION_MODE", None)


class TestPendingTransaction:
    """Tests for pending transaction management."""

    def test_set_and_clear_pending(self, migration_manager):
        """Should track pending transaction state."""
        assert migration_manager.has_pending_transaction is False

        migration_manager.set_pending_transaction("0xabc")
        assert migration_manager.has_pending_transaction is True

        migration_manager.clear_pending_transaction()
        assert migration_manager.has_pending_transaction is False
