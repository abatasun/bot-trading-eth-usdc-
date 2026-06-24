"""Signal service for extracting trading signals from bot state and trade files."""

import csv
import glob
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from src.dashboard.backend.models.signal import BottomSignal, Signal, SignalType

logger = logging.getLogger(__name__)

# Trade CSV file patterns to scan for buy/sell signals
TRADE_FILE_PATTERNS = ["*_paper.csv", "*_trades.csv", "trades_history.csv"]

# Maximum signals returned per response
MAX_SIGNALS = 500


class SignalService:
    """Extracts trading signals from bot state and trade files."""

    def __init__(self, logs_dir: str = "logs") -> None:
        self._logs_dir = Path(logs_dir)

    def get_signals(
        self, from_ts: int | None = None, to_ts: int | None = None
    ) -> list[Signal]:
        """Get buy/sell signals from trade CSV files.

        Args:
            from_ts: Optional start timestamp (Unix seconds, inclusive).
            to_ts: Optional end timestamp (Unix seconds, inclusive).

        Returns:
            List of Signal objects sorted by timestamp descending, max 500.
        """
        signals: list[Signal] = []

        # Discover trade CSV files
        csv_files = self._discover_trade_files()

        for csv_path in csv_files:
            try:
                file_signals = self._parse_trade_csv(csv_path, from_ts, to_ts)
                signals.extend(file_signals)
            except Exception as e:
                logger.warning(f"Failed to read trade file {csv_path}: {e}")
                continue

        # Sort by timestamp descending
        signals.sort(key=lambda s: s.timestamp, reverse=True)

        # Limit to max 500
        return signals[:MAX_SIGNALS]

    def get_bottom_signals(self) -> list[BottomSignal]:
        """Get bottom detector signals from state JSON files.

        Reads from:
        - logs/bottom_detector_state_*.json
        - logs/macro_bottom_state_*.json

        Returns:
            List of BottomSignal objects sorted by timestamp descending.
        """
        signals: list[BottomSignal] = []

        # Read bottom_detector_state_*.json files
        pattern_bd = str(self._logs_dir / "bottom_detector_state_*.json")
        for filepath in glob.glob(pattern_bd):
            path = Path(filepath)
            # Skip the generic file without asset suffix
            if path.name == "bottom_detector_state.json":
                continue
            try:
                signal = self._parse_bottom_detector_state(path)
                if signal is not None:
                    signals.append(signal)
            except Exception as e:
                logger.warning(f"Failed to read bottom detector state {path}: {e}")
                continue

        # Read macro_bottom_state_*.json files
        pattern_macro = str(self._logs_dir / "macro_bottom_state_*.json")
        for filepath in glob.glob(pattern_macro):
            path = Path(filepath)
            try:
                signal = self._parse_macro_bottom_state(path)
                if signal is not None:
                    signals.append(signal)
            except Exception as e:
                logger.warning(f"Failed to read macro bottom state {path}: {e}")
                continue

        # Sort by timestamp descending
        signals.sort(key=lambda s: s.timestamp, reverse=True)

        return signals[:MAX_SIGNALS]

    def _discover_trade_files(self) -> list[Path]:
        """Discover trade CSV files matching known patterns."""
        files: list[Path] = []
        for pattern in TRADE_FILE_PATTERNS:
            matched = glob.glob(str(self._logs_dir / pattern))
            for f in matched:
                path = Path(f)
                if path not in files:
                    files.append(path)
        return files

    def _parse_trade_csv(
        self, csv_path: Path, from_ts: int | None, to_ts: int | None
    ) -> list[Signal]:
        """Parse a trade CSV file and extract buy/sell signals.

        Supports multiple CSV formats:
        - accumulator_paper.csv: ts_utc, mode, reason, price, ...
        - swing_paper.csv / scalp_paper.csv: ts_utc, mode, action, reason, price, ...
        - rsi_divergence_trades.csv: ts_utc, action, position_id, side, price, size_eth, pnl_usd, reason, ...
        - rsi_divergence_paper.csv: timestamp, signal_type, direction, ..., price, ...
        - trades_history.csv: ts_utc, action, position_id, side, price, size_eth, pnl_usd, reason, extra
        """
        signals: list[Signal] = []
        bot_source = self._derive_bot_source(csv_path)

        with open(csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames is None:
                return signals

            headers = [h.strip() for h in reader.fieldnames]

            for row in reader:
                try:
                    signal = self._extract_signal_from_row(
                        row, headers, bot_source, from_ts, to_ts
                    )
                    if signal is not None:
                        signals.append(signal)
                except Exception as e:
                    logger.debug(f"Skipping row in {csv_path}: {e}")
                    continue

        return signals

    def _extract_signal_from_row(
        self,
        row: dict,
        headers: list[str],
        bot_source: str,
        from_ts: int | None,
        to_ts: int | None,
    ) -> Signal | None:
        """Extract a Signal from a CSV row, handling multiple formats."""
        # Determine timestamp
        timestamp_str = self._get_timestamp_str(row, headers)
        if not timestamp_str:
            return None

        # Parse timestamp to epoch seconds for filtering
        epoch_seconds = self._parse_timestamp_to_epoch(timestamp_str)
        if epoch_seconds is None:
            return None

        # Apply from/to filter
        if from_ts is not None and epoch_seconds < from_ts:
            return None
        if to_ts is not None and epoch_seconds > to_ts:
            return None

        # Determine signal type (buy/sell)
        signal_type = self._determine_signal_type(row, headers)
        if signal_type is None:
            return None

        # Get price
        price = self._get_price(row, headers)
        if price is None or price <= 0:
            return None

        # Get reason
        reason = self._get_reason(row, headers)

        # Convert timestamp to ISO 8601 UTC
        iso_timestamp = self._epoch_to_iso(epoch_seconds)

        return Signal(
            timestamp=iso_timestamp,
            type=signal_type,
            price=price,
            bot_source=bot_source,
            reason=reason[:200],
        )

    def _get_timestamp_str(self, row: dict, headers: list[str]) -> str | None:
        """Get the timestamp string from a row, trying multiple column names."""
        for col in ["ts_utc", "timestamp"]:
            if col in headers:
                val = row.get(col, "").strip()
                if val:
                    return val
        return None

    def _parse_timestamp_to_epoch(self, ts_str: str) -> int | None:
        """Parse a timestamp string to Unix epoch seconds.

        Supports:
        - ISO 8601 with timezone (e.g., 2026-05-14T18:19:17+00:00)
        - Unix timestamp as integer string (e.g., 1774838700)
        """
        # Try as integer (Unix timestamp)
        try:
            return int(ts_str)
        except ValueError:
            pass

        # Try ISO 8601 parsing
        try:
            dt = datetime.fromisoformat(ts_str)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
        except (ValueError, OSError):
            return None

    def _determine_signal_type(
        self, row: dict, headers: list[str]
    ) -> SignalType | None:
        """Determine if the row represents a buy or sell signal."""
        # Check 'action' column (swing_paper, scalp_paper, trades_history, rsi_divergence_trades)
        if "action" in headers:
            action = row.get("action", "").strip().lower()
            if action == "buy":
                return SignalType.BUY
            elif action == "sell":
                return SignalType.SELL

        # Check 'side' column (trades_history format)
        if "side" in headers:
            side = row.get("side", "").strip().lower()
            if side == "buy":
                return SignalType.BUY
            elif side == "sell":
                return SignalType.SELL

        # Check 'direction' column (rsi_divergence_paper)
        if "direction" in headers:
            direction = row.get("direction", "").strip().upper()
            if direction == "BUY":
                return SignalType.BUY
            elif direction == "SELL":
                return SignalType.SELL

        # For accumulator_paper.csv format (no explicit action column),
        # all entries are buys (accumulation)
        if "mode" in headers and "usd_in" in headers:
            return SignalType.BUY

        return None

    def _get_price(self, row: dict, headers: list[str]) -> float | None:
        """Extract price from the row."""
        if "price" in headers:
            try:
                return float(row.get("price", "0"))
            except (ValueError, TypeError):
                return None
        return None

    def _get_reason(self, row: dict, headers: list[str]) -> str:
        """Extract reason from the row."""
        for col in ["reason", "signal_type"]:
            if col in headers:
                val = row.get(col, "").strip()
                if val:
                    return val
        # Fallback: use mode if available
        if "mode" in headers:
            return row.get("mode", "").strip() or "trade"
        return "trade"

    def _derive_bot_source(self, csv_path: Path) -> str:
        """Derive bot_source identifier from CSV filename.

        Examples:
        - accumulator_paper.csv -> "accumulator"
        - rsi_divergence_trades.csv -> "rsi_divergence"
        - swing_paper.csv -> "swing"
        - scalp_paper.csv -> "scalp"
        - trades_history.csv -> "trades_history"
        """
        stem = csv_path.stem  # filename without extension
        # Remove known suffixes
        for suffix in ["_paper", "_trades"]:
            if stem.endswith(suffix):
                return stem[: -len(suffix)]
        return stem

    def _epoch_to_iso(self, epoch_seconds: int) -> str:
        """Convert Unix epoch seconds to ISO 8601 UTC string."""
        dt = datetime.fromtimestamp(epoch_seconds, tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _parse_bottom_detector_state(self, path: Path) -> BottomSignal | None:
        """Parse a bottom_detector_state_*.json file into a BottomSignal.

        Expected format:
        {
            "confluence_score": 0.0,
            "signal_active": {"volume": false, "mtf_rsi": false, ...},
            "is_buy_active": false,
            "updated_at": "2026-05-26T08:00:01+00:00"
        }
        """
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        # Extract asset from filename: bottom_detector_state_eth.json -> "eth"
        asset = self._extract_asset_from_filename(path.name, "bottom_detector_state_")

        # Get timestamp
        updated_at = data.get("updated_at")
        if not updated_at:
            return None

        epoch = self._parse_timestamp_to_epoch(updated_at)
        if epoch is None:
            return None

        iso_timestamp = self._epoch_to_iso(epoch)

        # Get confluence_score
        confluence_score = float(data.get("confluence_score", 0.0))

        # Build signals_detail from signal_active
        signal_active = data.get("signal_active", {})
        signals_detail = [
            {"signal": name, "active": active}
            for name, active in signal_active.items()
        ]

        # alert_fired = is_buy_active
        alert_fired = bool(data.get("is_buy_active", False))

        return BottomSignal(
            timestamp=iso_timestamp,
            asset=asset,
            confluence_score=confluence_score,
            signals_detail=signals_detail,
            alert_fired=alert_fired,
        )

    def _parse_macro_bottom_state(self, path: Path) -> BottomSignal | None:
        """Parse a macro_bottom_state_*.json file into a BottomSignal.

        Expected format:
        {
            "score": 0.24,
            "signal_available": {"ma200_distance": true, ...},
            "signal_strengths": {"ma200_distance": 0.43, ...},
            "is_macro_bottom": false,
            "updated_at": "2026-05-26T05:29:34+00:00"
        }
        """
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        # Extract asset from filename: macro_bottom_state_eth.json -> "eth"
        asset = self._extract_asset_from_filename(path.name, "macro_bottom_state_")

        # Get timestamp
        updated_at = data.get("updated_at")
        if not updated_at:
            return None

        epoch = self._parse_timestamp_to_epoch(updated_at)
        if epoch is None:
            return None

        iso_timestamp = self._epoch_to_iso(epoch)

        # Get confluence_score (called "score" in macro files)
        confluence_score = float(data.get("score", 0.0))

        # Build signals_detail from signal_strengths
        signal_strengths = data.get("signal_strengths", {})
        signals_detail = [
            {"signal": name, "strength": strength}
            for name, strength in signal_strengths.items()
        ]

        # alert_fired = is_macro_bottom
        alert_fired = bool(data.get("is_macro_bottom", False))

        return BottomSignal(
            timestamp=iso_timestamp,
            asset=asset,
            confluence_score=confluence_score,
            signals_detail=signals_detail,
            alert_fired=alert_fired,
        )

    def _extract_asset_from_filename(self, filename: str, prefix: str) -> str:
        """Extract asset name from filename given a prefix.

        Example: bottom_detector_state_eth.json with prefix "bottom_detector_state_" -> "eth"
        """
        # Remove .json extension
        stem = filename.replace(".json", "")
        # Remove prefix
        if stem.startswith(prefix):
            return stem[len(prefix):]
        return stem
