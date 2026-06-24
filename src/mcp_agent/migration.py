"""Migration Manager module — dual-mode operation and state migration.

Manages transition between legacy mode (private key + direct Web3) and MCP mode
(Agentic Wallet + MCP protocol). Handles state migration, integrity verification,
rollback, and dual-mode balance synchronization.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import time
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# Valid execution modes
VALID_EXECUTION_MODES = ("legacy", "mcp", "dual")


# ---------------------------------------------------------------------------
# Configuration & Result Models
# ---------------------------------------------------------------------------


class MigrationConfig(BaseModel):
    """Configuration for the MigrationManager."""

    legacy_state_dir: Path = Path("logs")
    mcp_state_dir: Path = Path("logs/mcp_state")
    backup_dir: Path = Path("logs/mcp_state/_backup")
    balance_diff_threshold_pct: float = 1.0


class MigrationResult(BaseModel):
    """Result of a migration operation."""

    success: bool
    files_migrated: int = 0
    duration_seconds: float = 0.0
    error: str = ""
    source_balances: dict[str, float] = {}
    dest_balances: dict[str, float] = {}


class SyncResult(BaseModel):
    """Result of a dual-mode state synchronization."""

    synced: bool
    halted: bool = False
    legacy_balances: dict[str, float] = {}
    mcp_balances: dict[str, float] = {}
    error: str = ""


# ---------------------------------------------------------------------------
# Migration Manager
# ---------------------------------------------------------------------------


class MigrationError(Exception):
    """Raised when migration encounters an unrecoverable error."""

    pass


class MigrationManager:
    """Manages dual-mode operation and state migration.

    Handles:
    - EXECUTION_MODE environment variable validation
    - State migration from legacy JSON/CSV files to MCP-compatible store
    - Integrity verification comparing field counts and critical values
    - Rollback to legacy on failure (restoring from backup)
    - Dual-mode balance synchronization at each evaluation cycle
    - Deferred mode switch when transactions are pending
    """

    def __init__(
        self,
        config: MigrationConfig | None = None,
        legacy_state_dir: Path | None = None,
        mcp_state_dir: Path | None = None,
    ) -> None:
        if config is not None:
            self._legacy_state_dir = config.legacy_state_dir
            self._mcp_state_dir = config.mcp_state_dir
            self._backup_dir = config.backup_dir
            self._balance_threshold = config.balance_diff_threshold_pct
        else:
            self._legacy_state_dir = legacy_state_dir or Path("logs")
            self._mcp_state_dir = mcp_state_dir or Path("logs/mcp_state")
            self._backup_dir = self._mcp_state_dir / "_backup"
            self._balance_threshold = 1.0

        self._pending_tx: str | None = None
        self._is_halted: bool = False

    @property
    def execution_mode(self) -> Literal["legacy", "mcp", "dual"]:
        """Read EXECUTION_MODE from environment variable.

        Returns:
            One of "legacy", "mcp", or "dual".

        Raises:
            ValueError: If EXECUTION_MODE is not a valid value.
        """
        mode = os.environ.get("EXECUTION_MODE", "legacy").strip().lower()
        if mode not in VALID_EXECUTION_MODES:
            raise ValueError(
                f"Invalid EXECUTION_MODE '{mode}'. "
                f"Must be one of: {', '.join(VALID_EXECUTION_MODES)}"
            )
        return mode  # type: ignore[return-value]

    @property
    def is_legacy_mode(self) -> bool:
        """Check if running in legacy mode."""
        return self.execution_mode == "legacy"

    @property
    def is_mcp_mode(self) -> bool:
        """Check if running in MCP mode."""
        return self.execution_mode == "mcp"

    @property
    def is_dual_mode(self) -> bool:
        """Check if running in dual mode."""
        return self.execution_mode == "dual"

    @property
    def is_halted(self) -> bool:
        """Check if execution is halted due to balance mismatch."""
        return self._is_halted

    def set_pending_transaction(self, tx_id: str) -> None:
        """Mark a transaction as pending (defers mode switch)."""
        self._pending_tx = tx_id
        logger.info("Mode switch deferred: pending transaction %s", tx_id)

    def clear_pending_transaction(self) -> None:
        """Clear pending transaction (allows mode switch)."""
        self._pending_tx = None

    @property
    def has_pending_transaction(self) -> bool:
        """Check if a transaction is pending."""
        return self._pending_tx is not None

    async def migrate_to_mcp(self) -> MigrationResult:
        """Migrate state from legacy to MCP-compatible store.

        Copies all JSON state files and CSV trade logs to the MCP state
        directory. Creates a backup of the original state before migration.

        Returns:
            MigrationResult with migration summary.
        """
        if self.has_pending_transaction:
            return MigrationResult(
                success=False,
                error=f"Migration deferred: pending transaction {self._pending_tx}. "
                "Wait for confirmation or failure before switching modes.",
            )

        start_time = time.time()
        migrated_files = 0

        # Create directories
        self._mcp_state_dir.mkdir(parents=True, exist_ok=True)
        self._backup_dir.mkdir(parents=True, exist_ok=True)

        try:
            # Find all state files (JSON + CSV)
            state_files: list[Path] = []
            if self._legacy_state_dir.exists():
                state_files = list(self._legacy_state_dir.glob("*.json"))
                state_files += list(self._legacy_state_dir.glob("*.csv"))

            # Backup original files
            for f in state_files:
                backup_path = self._backup_dir / f.name
                shutil.copy2(f, backup_path)

            # Copy to MCP state directory
            for f in state_files:
                dest = self._mcp_state_dir / f.name
                shutil.copy2(f, dest)
                migrated_files += 1

            # Verify integrity
            for f in state_files:
                if f.suffix == ".json":
                    source_data = self._load_json(f)
                    dest_data = self._load_json(self._mcp_state_dir / f.name)
                    if source_data is not None and dest_data is not None:
                        if not self.verify_migration_integrity(source_data, dest_data):
                            raise MigrationError(
                                f"Integrity check failed for {f.name}"
                            )

            duration = time.time() - start_time

            logger.info(
                "Migration completed: %d files in %.2fs",
                migrated_files,
                duration,
            )

            return MigrationResult(
                success=True,
                files_migrated=migrated_files,
                duration_seconds=round(duration, 3),
            )

        except MigrationError as e:
            await self.rollback_to_legacy()
            return MigrationResult(success=False, error=str(e))
        except Exception as e:
            logger.error("Migration failed: %s", e)
            await self.rollback_to_legacy()
            return MigrationResult(success=False, error=str(e))

    async def rollback_to_legacy(self) -> None:
        """Rollback to legacy mode by restoring from backup.

        Restores original state files from the backup created at migration
        start, removes MCP state directory, and reverts EXECUTION_MODE.
        """
        logger.warning("Rolling back to legacy mode...")

        # Restore from backup
        if self._backup_dir.exists():
            for backup_file in self._backup_dir.iterdir():
                if backup_file.is_file():
                    dest = self._legacy_state_dir / backup_file.name
                    shutil.copy2(backup_file, dest)
            logger.info("Restored files from backup")

        # Remove MCP state directory
        if self._mcp_state_dir.exists():
            shutil.rmtree(self._mcp_state_dir)

        # Revert execution mode
        os.environ["EXECUTION_MODE"] = "legacy"
        self._is_halted = False
        logger.info("EXECUTION_MODE reverted to 'legacy'")

    async def sync_dual_mode_state(self) -> SyncResult:
        """Synchronize portfolio state between legacy and MCP paths.

        Only applies in dual mode. Compares ETH and USDC balances between
        legacy execution path and Agentic Wallet.

        Returns:
            SyncResult with sync status and balance comparison.
        """
        try:
            mode = self.execution_mode
        except ValueError:
            return SyncResult(synced=True)

        if mode != "dual":
            return SyncResult(synced=True)

        legacy_balances = self._get_legacy_balances()
        mcp_balances = self._get_mcp_balances()

        # Check ETH balance divergence
        eth_legacy = legacy_balances.get("eth", 0.0)
        eth_mcp = mcp_balances.get("eth", 0.0)
        if eth_legacy > 0 or eth_mcp > 0:
            eth_max = max(eth_legacy, eth_mcp)
            if eth_max > 0:
                eth_diff_pct = abs(eth_legacy - eth_mcp) / eth_max * 100
                if eth_diff_pct > self._balance_threshold:
                    self._is_halted = True
                    msg = (
                        f"ETH balance mismatch: legacy={eth_legacy:.6f}, "
                        f"mcp={eth_mcp:.6f} (diff={eth_diff_pct:.2f}%)"
                    )
                    logger.error(msg)
                    return SyncResult(
                        synced=False,
                        halted=True,
                        legacy_balances=legacy_balances,
                        mcp_balances=mcp_balances,
                        error=msg,
                    )

        # Check USDC balance divergence
        usdc_legacy = legacy_balances.get("usdc", 0.0)
        usdc_mcp = mcp_balances.get("usdc", 0.0)
        if usdc_legacy > 0 or usdc_mcp > 0:
            usdc_max = max(usdc_legacy, usdc_mcp)
            if usdc_max > 0:
                usdc_diff_pct = abs(usdc_legacy - usdc_mcp) / usdc_max * 100
                if usdc_diff_pct > self._balance_threshold:
                    self._is_halted = True
                    msg = (
                        f"USDC balance mismatch: legacy={usdc_legacy:.2f}, "
                        f"mcp={usdc_mcp:.2f} (diff={usdc_diff_pct:.2f}%)"
                    )
                    logger.error(msg)
                    return SyncResult(
                        synced=False,
                        halted=True,
                        legacy_balances=legacy_balances,
                        mcp_balances=mcp_balances,
                        error=msg,
                    )

        self._is_halted = False
        return SyncResult(
            synced=True,
            halted=False,
            legacy_balances=legacy_balances,
            mcp_balances=mcp_balances,
        )

    def verify_migration_integrity(self, source: Any, dest: Any) -> bool:
        """Verify migration integrity by deep comparison.

        Recursively compares source and destination data structures to ensure
        all field counts and values match exactly.

        Args:
            source: Source data (dict, list, or scalar).
            dest: Destination data (dict, list, or scalar).

        Returns:
            True if integrity check passes, False otherwise.
        """
        if type(source) != type(dest):
            logger.error(
                "Type mismatch: source=%s, dest=%s", type(source), type(dest)
            )
            return False

        if isinstance(source, dict):
            if len(source) != len(dest):
                logger.error(
                    "Dict field count mismatch: source=%d, dest=%d",
                    len(source),
                    len(dest),
                )
                return False
            for key in source:
                if key not in dest:
                    logger.error("Missing key in destination: %s", key)
                    return False
                if not self.verify_migration_integrity(source[key], dest[key]):
                    return False
            return True

        if isinstance(source, list):
            if len(source) != len(dest):
                logger.error(
                    "List length mismatch: source=%d, dest=%d",
                    len(source),
                    len(dest),
                )
                return False
            for i, (s, d) in enumerate(zip(source, dest)):
                if not self.verify_migration_integrity(s, d):
                    return False
            return True

        # Scalar comparison
        if source != dest:
            logger.error("Value mismatch: source=%s, dest=%s", source, dest)
            return False

        return True

    def _load_json(self, path: Path) -> dict | None:
        """Load a JSON file, returning None on failure."""
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None

    def _get_legacy_balances(self) -> dict[str, float]:
        """Get balances from legacy state files."""
        balances: dict[str, float] = {"eth": 0.0, "usdc": 0.0}

        acc_path = self._legacy_state_dir / "accumulator_state.json"
        if acc_path.exists():
            data = self._load_json(acc_path)
            if data:
                pp = data.get("paper_portfolio", {})
                balances["eth"] += pp.get("eth", 0.0)
                balances["usdc"] += pp.get("usdc", 0.0)

        return balances

    def _get_mcp_balances(self) -> dict[str, float]:
        """Get balances from MCP state store."""
        balances: dict[str, float] = {"eth": 0.0, "usdc": 0.0}

        acc_path = self._mcp_state_dir / "accumulator_state.json"
        if acc_path.exists():
            data = self._load_json(acc_path)
            if data:
                pp = data.get("paper_portfolio", {})
                balances["eth"] += pp.get("eth", 0.0)
                balances["usdc"] += pp.get("usdc", 0.0)

        return balances
