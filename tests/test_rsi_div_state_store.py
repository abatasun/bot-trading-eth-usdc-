"""Unit tests for RSI divergence state store.

Tests cover:
- Atomic write (verify temp file cleanup on error)
- Load with valid JSON
- Load with corrupt JSON (returns None, logs warning)
- Load with missing file (returns None)
- Load with wrong version (returns None, logs warning)
- Gap detection warning (updated_at > 10 minutes ago)
- Round-trip: save then load produces identical state
- Save creates parent directories if needed
- State fields are correctly serialized/deserialized (especially last_signal_pivots list)
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from src.rsi_divergence.state_store import (
    STATE_VERSION,
    RsiDivState,
    _check_gap,
    _from_dict,
    _to_dict,
    load_state,
    save_state,
)


class TestAtomicWrite:
    """Test atomic write behavior and temp file cleanup on error."""

    def test_save_creates_file(self, tmp_path: Path):
        """save_state should create the state file."""
        state_file = tmp_path / "state.json"
        state = RsiDivState(position="eth")
        save_state(state_file, state)
        assert state_file.exists()

    def test_no_temp_files_after_successful_save(self, tmp_path: Path):
        """After a successful save, no temp files should remain."""
        state_file = tmp_path / "state.json"
        state = RsiDivState(position="usdc")
        save_state(state_file, state)

        # Only the state file should exist in the directory
        files = list(tmp_path.iterdir())
        assert len(files) == 1
        assert files[0] == state_file

    def test_temp_file_cleaned_up_on_write_error(self, tmp_path: Path):
        """If json.dump raises, the temp file should be cleaned up."""
        state_file = tmp_path / "state.json"
        state = RsiDivState(position="eth")

        with patch("json.dump", side_effect=IOError("disk full")):
            with pytest.raises(IOError, match="disk full"):
                save_state(state_file, state)

        # No temp files should remain
        remaining = list(tmp_path.iterdir())
        assert all(not f.name.startswith("state.json.") for f in remaining)

    def test_original_file_preserved_on_write_error(self, tmp_path: Path):
        """If save fails, the original state file should remain intact."""
        state_file = tmp_path / "state.json"

        # Write initial state
        initial_state = RsiDivState(position="eth", last_trade_price=2500.0)
        save_state(state_file, initial_state)

        # Attempt a second save that fails
        new_state = RsiDivState(position="usdc", last_trade_price=3000.0)
        with patch("json.dump", side_effect=IOError("disk full")):
            with pytest.raises(IOError):
                save_state(state_file, new_state)

        # Original file should still be readable with original data
        loaded = load_state(state_file)
        assert loaded is not None
        assert loaded.position == "eth"
        assert loaded.last_trade_price == 2500.0


class TestLoadValidJSON:
    """Test loading state from valid JSON files."""

    def test_load_valid_state(self, tmp_path: Path):
        """Loading a valid state file should return the correct RsiDivState."""
        state_file = tmp_path / "state.json"
        data = {
            "version": STATE_VERSION,
            "position": "eth",
            "last_signal_ts": 1700000000,
            "last_signal_pivots": [1699990000, 1699995000, 1699991000, 1699996000],
            "last_trade_action": "buy",
            "last_trade_price": 2450.50,
            "last_trade_amount": 2.5,
            "last_swap_ts": 1700000000,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        state_file.write_text(json.dumps(data), encoding="utf-8")

        result = load_state(state_file)
        assert result is not None
        assert result.position == "eth"
        assert result.last_signal_ts == 1700000000
        assert result.last_signal_pivots == [1699990000, 1699995000, 1699991000, 1699996000]
        assert result.last_trade_action == "buy"
        assert result.last_trade_price == 2450.50
        assert result.last_trade_amount == 2.5
        assert result.last_swap_ts == 1700000000

    def test_load_minimal_valid_state(self, tmp_path: Path):
        """Loading a state with only required fields should use defaults."""
        state_file = tmp_path / "state.json"
        data = {
            "version": STATE_VERSION,
            "position": "usdc",
            "last_signal_ts": None,
            "last_signal_pivots": None,
            "last_trade_action": None,
            "last_trade_price": None,
            "last_trade_amount": None,
            "last_swap_ts": None,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        state_file.write_text(json.dumps(data), encoding="utf-8")

        result = load_state(state_file)
        assert result is not None
        assert result.position == "usdc"
        assert result.last_signal_ts is None
        assert result.last_signal_pivots is None
        assert result.last_trade_action is None


class TestLoadCorruptJSON:
    """Test loading state from corrupt JSON files."""

    def test_corrupt_json_returns_none(self, tmp_path: Path):
        """Corrupt JSON should return None."""
        state_file = tmp_path / "state.json"
        state_file.write_text("{invalid json content!!!", encoding="utf-8")

        result = load_state(state_file)
        assert result is None

    def test_corrupt_json_logs_warning(self, tmp_path: Path, caplog):
        """Corrupt JSON should log a warning."""
        state_file = tmp_path / "state.json"
        state_file.write_text("not valid json at all", encoding="utf-8")

        with caplog.at_level(logging.WARNING, logger="src.rsi_divergence.state_store"):
            result = load_state(state_file)

        assert result is None
        assert "could not be read" in caplog.text.lower() or "state file" in caplog.text.lower()

    def test_empty_file_returns_none(self, tmp_path: Path):
        """An empty file should return None."""
        state_file = tmp_path / "state.json"
        state_file.write_text("", encoding="utf-8")

        result = load_state(state_file)
        assert result is None


class TestLoadMissingFile:
    """Test loading state when file does not exist."""

    def test_missing_file_returns_none(self, tmp_path: Path):
        """A non-existent file should return None."""
        state_file = tmp_path / "nonexistent_state.json"
        result = load_state(state_file)
        assert result is None

    def test_missing_file_no_exception(self, tmp_path: Path):
        """Loading a missing file should not raise an exception."""
        state_file = tmp_path / "does_not_exist.json"
        # Should not raise
        result = load_state(state_file)
        assert result is None


class TestLoadWrongVersion:
    """Test loading state with wrong version number."""

    def test_wrong_version_returns_none(self, tmp_path: Path):
        """A state file with wrong version should return None."""
        state_file = tmp_path / "state.json"
        data = {
            "version": 999,
            "position": "eth",
            "last_signal_ts": None,
            "last_signal_pivots": None,
            "last_trade_action": None,
            "last_trade_price": None,
            "last_trade_amount": None,
            "last_swap_ts": None,
            "updated_at": "2026-01-15T10:05:05+00:00",
        }
        state_file.write_text(json.dumps(data), encoding="utf-8")

        result = load_state(state_file)
        assert result is None

    def test_wrong_version_logs_warning(self, tmp_path: Path, caplog):
        """A state file with wrong version should log a warning."""
        state_file = tmp_path / "state.json"
        data = {
            "version": 42,
            "position": "eth",
            "updated_at": "2026-01-15T10:05:05+00:00",
        }
        state_file.write_text(json.dumps(data), encoding="utf-8")

        with caplog.at_level(logging.WARNING, logger="src.rsi_divergence.state_store"):
            result = load_state(state_file)

        assert result is None
        assert "version" in caplog.text.lower()

    def test_missing_version_key_returns_none(self, tmp_path: Path):
        """A state file without a version key should return None."""
        state_file = tmp_path / "state.json"
        data = {"position": "eth", "updated_at": "2026-01-15T10:05:05+00:00"}
        state_file.write_text(json.dumps(data), encoding="utf-8")

        result = load_state(state_file)
        assert result is None


class TestGapDetection:
    """Test gap detection warning when updated_at > 10 minutes ago."""

    def test_gap_warning_logged_when_stale(self, tmp_path: Path, caplog):
        """If updated_at is more than 10 minutes ago, a warning should be logged."""
        state_file = tmp_path / "state.json"
        stale_time = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat(
            timespec="seconds"
        )
        data = {
            "version": STATE_VERSION,
            "position": "eth",
            "last_signal_ts": None,
            "last_signal_pivots": None,
            "last_trade_action": None,
            "last_trade_price": None,
            "last_trade_amount": None,
            "last_swap_ts": None,
            "updated_at": stale_time,
        }
        state_file.write_text(json.dumps(data), encoding="utf-8")

        with caplog.at_level(logging.WARNING, logger="src.rsi_divergence.state_store"):
            result = load_state(state_file)

        assert result is not None
        assert "gap" in caplog.text.lower()

    def test_no_gap_warning_when_recent(self, tmp_path: Path, caplog):
        """If updated_at is within 10 minutes, no gap warning should be logged."""
        state_file = tmp_path / "state.json"
        recent_time = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(
            timespec="seconds"
        )
        data = {
            "version": STATE_VERSION,
            "position": "usdc",
            "last_signal_ts": None,
            "last_signal_pivots": None,
            "last_trade_action": None,
            "last_trade_price": None,
            "last_trade_amount": None,
            "last_swap_ts": None,
            "updated_at": recent_time,
        }
        state_file.write_text(json.dumps(data), encoding="utf-8")

        with caplog.at_level(logging.WARNING, logger="src.rsi_divergence.state_store"):
            result = load_state(state_file)

        assert result is not None
        assert "gap" not in caplog.text.lower()

    def test_gap_check_with_empty_updated_at(self, tmp_path: Path, caplog):
        """Empty updated_at should not trigger gap warning."""
        state_file = tmp_path / "state.json"
        data = {
            "version": STATE_VERSION,
            "position": "eth",
            "last_signal_ts": None,
            "last_signal_pivots": None,
            "last_trade_action": None,
            "last_trade_price": None,
            "last_trade_amount": None,
            "last_swap_ts": None,
            "updated_at": "",
        }
        state_file.write_text(json.dumps(data), encoding="utf-8")

        with caplog.at_level(logging.WARNING, logger="src.rsi_divergence.state_store"):
            result = load_state(state_file)

        assert result is not None
        assert "gap" not in caplog.text.lower()


class TestRoundTrip:
    """Test save then load produces identical state."""

    def test_round_trip_full_state(self, tmp_path: Path):
        """Saving and loading a full state should produce identical values."""
        state_file = tmp_path / "state.json"
        original = RsiDivState(
            position="eth",
            last_signal_ts=1700000000,
            last_signal_pivots=[1699990000, 1699995000, 1699991000, 1699996000],
            last_trade_action="buy",
            last_trade_price=2450.50,
            last_trade_amount=2.5,
            last_swap_ts=1700000000,
        )

        save_state(state_file, original)
        loaded = load_state(state_file)

        assert loaded is not None
        assert loaded.position == original.position
        assert loaded.last_signal_ts == original.last_signal_ts
        assert loaded.last_signal_pivots == original.last_signal_pivots
        assert loaded.last_trade_action == original.last_trade_action
        assert loaded.last_trade_price == original.last_trade_price
        assert loaded.last_trade_amount == original.last_trade_amount
        assert loaded.last_swap_ts == original.last_swap_ts
        # updated_at is set by save_state, so it should be non-empty
        assert loaded.updated_at != ""

    def test_round_trip_minimal_state(self, tmp_path: Path):
        """Saving and loading a default state should produce identical values."""
        state_file = tmp_path / "state.json"
        original = RsiDivState()  # all defaults

        save_state(state_file, original)
        loaded = load_state(state_file)

        assert loaded is not None
        assert loaded.position == "usdc"
        assert loaded.last_signal_ts is None
        assert loaded.last_signal_pivots is None
        assert loaded.last_trade_action is None
        assert loaded.last_trade_price is None
        assert loaded.last_trade_amount is None
        assert loaded.last_swap_ts is None

    def test_round_trip_preserves_position_eth(self, tmp_path: Path):
        """Round-trip should preserve 'eth' position."""
        state_file = tmp_path / "state.json"
        state = RsiDivState(position="eth")
        save_state(state_file, state)
        loaded = load_state(state_file)
        assert loaded is not None
        assert loaded.position == "eth"

    def test_round_trip_preserves_position_usdc(self, tmp_path: Path):
        """Round-trip should preserve 'usdc' position."""
        state_file = tmp_path / "state.json"
        state = RsiDivState(position="usdc")
        save_state(state_file, state)
        loaded = load_state(state_file)
        assert loaded is not None
        assert loaded.position == "usdc"


class TestSaveCreatesDirectories:
    """Test that save_state creates parent directories if needed."""

    def test_creates_nested_directories(self, tmp_path: Path):
        """save_state should create parent directories that don't exist."""
        state_file = tmp_path / "deep" / "nested" / "dir" / "state.json"
        state = RsiDivState(position="eth", last_trade_price=3000.0)

        save_state(state_file, state)

        assert state_file.exists()
        loaded = load_state(state_file)
        assert loaded is not None
        assert loaded.position == "eth"
        assert loaded.last_trade_price == 3000.0

    def test_existing_directory_no_error(self, tmp_path: Path):
        """save_state should not error if parent directory already exists."""
        state_file = tmp_path / "state.json"
        state = RsiDivState(position="usdc")

        # Should not raise even though tmp_path already exists
        save_state(state_file, state)
        assert state_file.exists()


class TestFieldSerialization:
    """Test state fields are correctly serialized/deserialized."""

    def test_last_signal_pivots_list(self, tmp_path: Path):
        """last_signal_pivots list should be correctly serialized and deserialized."""
        state_file = tmp_path / "state.json"
        pivots = [1699990000, 1699995000, 1699991000, 1699996000]
        state = RsiDivState(last_signal_pivots=pivots)

        save_state(state_file, state)
        loaded = load_state(state_file)

        assert loaded is not None
        assert loaded.last_signal_pivots == pivots
        assert isinstance(loaded.last_signal_pivots, list)
        assert len(loaded.last_signal_pivots) == 4
        assert all(isinstance(x, int) for x in loaded.last_signal_pivots)

    def test_last_signal_pivots_none(self, tmp_path: Path):
        """None pivots should be correctly serialized and deserialized."""
        state_file = tmp_path / "state.json"
        state = RsiDivState(last_signal_pivots=None)

        save_state(state_file, state)
        loaded = load_state(state_file)

        assert loaded is not None
        assert loaded.last_signal_pivots is None

    def test_last_signal_pivots_wrong_length_ignored(self, tmp_path: Path):
        """Pivots list with wrong length should be treated as None on load."""
        state_file = tmp_path / "state.json"
        data = {
            "version": STATE_VERSION,
            "position": "eth",
            "last_signal_ts": None,
            "last_signal_pivots": [1, 2, 3],  # wrong length (should be 4)
            "last_trade_action": None,
            "last_trade_price": None,
            "last_trade_amount": None,
            "last_swap_ts": None,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        state_file.write_text(json.dumps(data), encoding="utf-8")

        loaded = load_state(state_file)
        assert loaded is not None
        assert loaded.last_signal_pivots is None

    def test_float_precision_preserved(self, tmp_path: Path):
        """Float values should maintain precision through round-trip."""
        state_file = tmp_path / "state.json"
        state = RsiDivState(
            last_trade_price=2450.123456789,
            last_trade_amount=1.234567890123,
        )

        save_state(state_file, state)
        loaded = load_state(state_file)

        assert loaded is not None
        assert loaded.last_trade_price == 2450.123456789
        assert loaded.last_trade_amount == 1.234567890123

    def test_updated_at_set_on_save(self, tmp_path: Path):
        """save_state should set updated_at to current UTC time."""
        state_file = tmp_path / "state.json"
        state = RsiDivState(position="eth")

        before = datetime.now(timezone.utc)
        save_state(state_file, state)
        after = datetime.now(timezone.utc)

        loaded = load_state(state_file)
        assert loaded is not None
        assert loaded.updated_at != ""

        # Parse the updated_at and verify it's between before and after
        updated = datetime.fromisoformat(loaded.updated_at.replace("Z", "+00:00"))
        # Allow 1 second tolerance for rounding
        assert before - timedelta(seconds=1) <= updated <= after + timedelta(seconds=1)

    def test_json_file_is_valid_json(self, tmp_path: Path):
        """The saved file should be valid, readable JSON."""
        state_file = tmp_path / "state.json"
        state = RsiDivState(
            position="eth",
            last_signal_ts=1700000000,
            last_signal_pivots=[100, 200, 300, 400],
            last_trade_action="sell",
            last_trade_price=3000.0,
            last_trade_amount=1.5,
            last_swap_ts=1700000000,
        )

        save_state(state_file, state)

        # Read raw JSON and verify structure
        raw = json.loads(state_file.read_text(encoding="utf-8"))
        assert raw["version"] == STATE_VERSION
        assert raw["position"] == "eth"
        assert raw["last_signal_ts"] == 1700000000
        assert raw["last_signal_pivots"] == [100, 200, 300, 400]
        assert raw["last_trade_action"] == "sell"
        assert raw["last_trade_price"] == 3000.0
        assert raw["last_trade_amount"] == 1.5
        assert raw["last_swap_ts"] == 1700000000
        assert "updated_at" in raw
