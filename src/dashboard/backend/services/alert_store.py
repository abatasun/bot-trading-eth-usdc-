"""Alert Store - reads alert history from log files."""

from __future__ import annotations

import csv
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

from src.dashboard.backend.models.alert import Alert, AlertSeverity, AlertType

logger = logging.getLogger(__name__)

# Default threshold for bottom detector confluence score to be considered critical
_CONFLUENCE_CRITICAL_THRESHOLD = 0.6


class AlertStore:
    """Reads alert history from log files in the logs/ directory.

    Sources:
    - bottom_detector_state_*.json → type=bottom_detected
    - macro_bottom_state_*.json → type=macro_bottom
    - rsi_divergence_trades.csv / rsi_divergence_paper.csv → type=rsi_divergence
    """

    def __init__(self, logs_dir: str | Path = "logs") -> None:
        self._logs_dir = Path(logs_dir)

    def get_alerts(
        self,
        limit: int = 50,
        alert_type: str | None = None,
    ) -> list[Alert]:
        """Return alerts sorted by timestamp descending.

        Args:
            limit: Maximum number of alerts to return (default 50, max 200).
            alert_type: Optional filter by alert type name.

        Returns:
            List of Alert objects, sorted by timestamp descending.
        """
        # Clamp limit
        limit = max(1, min(limit, 200))

        alerts: list[Alert] = []

        # Collect from all sources
        alerts.extend(self._read_bottom_detector_alerts())
        alerts.extend(self._read_macro_bottom_alerts())
        alerts.extend(self._read_rsi_divergence_alerts())

        # Filter by type if specified
        if alert_type is not None:
            try:
                type_enum = AlertType(alert_type)
                alerts = [a for a in alerts if a.type == type_enum]
            except ValueError:
                # Invalid type filter — return empty
                return []

        # Sort by timestamp descending
        alerts.sort(key=lambda a: a.timestamp, reverse=True)

        # Apply limit
        return alerts[:limit]

    def _read_bottom_detector_alerts(self) -> list[Alert]:
        """Read alerts from bottom_detector_state_*.json files."""
        alerts: list[Alert] = []

        if not self._logs_dir.exists():
            return alerts

        pattern = re.compile(r"^bottom_detector_state_(\w+)\.json$")

        for filepath in self._logs_dir.glob("bottom_detector_state_*.json"):
            match = pattern.match(filepath.name)
            if not match:
                continue

            asset = match.group(1).upper()

            try:
                data = json.loads(filepath.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("Failed to read %s: %s", filepath, e)
                continue

            # Generate alert if buy signal is/was active or notification was sent
            updated_at = data.get("updated_at")
            confluence_score = data.get("confluence_score", 0.0)
            is_buy_active = data.get("is_buy_active", False)
            last_notification_ts = data.get("last_notification_ts")

            # Determine if there's an alert to report
            if is_buy_active or last_notification_ts is not None:
                timestamp = self._resolve_timestamp(
                    last_notification_ts, updated_at
                )
                if timestamp is None:
                    continue

                severity = (
                    AlertSeverity.CRITICAL
                    if confluence_score > _CONFLUENCE_CRITICAL_THRESHOLD
                    else AlertSeverity.WARNING
                )

                message = (
                    f"Bottom detected for {asset} "
                    f"(confluence_score={confluence_score:.2f})"
                )

                alerts.append(
                    Alert(
                        timestamp=timestamp,
                        type=AlertType.BOTTOM_DETECTED,
                        asset=asset,
                        message=message,
                        severity=severity,
                    )
                )

        return alerts

    def _read_macro_bottom_alerts(self) -> list[Alert]:
        """Read alerts from macro_bottom_state_*.json files."""
        alerts: list[Alert] = []

        if not self._logs_dir.exists():
            return alerts

        pattern = re.compile(r"^macro_bottom_state_(\w+)\.json$")

        for filepath in self._logs_dir.glob("macro_bottom_state_*.json"):
            match = pattern.match(filepath.name)
            if not match:
                continue

            asset = match.group(1).upper()

            try:
                data = json.loads(filepath.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("Failed to read %s: %s", filepath, e)
                continue

            is_macro_bottom = data.get("is_macro_bottom", False)
            last_alert_ts = data.get("last_alert_ts")
            updated_at = data.get("updated_at")
            score = data.get("score", 0.0)

            # Generate alert if macro bottom was detected or alert was fired
            if is_macro_bottom or last_alert_ts is not None:
                timestamp = self._resolve_timestamp(last_alert_ts, updated_at)
                if timestamp is None:
                    continue

                severity = (
                    AlertSeverity.CRITICAL
                    if is_macro_bottom
                    else AlertSeverity.WARNING
                )

                message = (
                    f"Macro bottom signal for {asset} (score={score:.2f})"
                )

                alerts.append(
                    Alert(
                        timestamp=timestamp,
                        type=AlertType.MACRO_BOTTOM,
                        asset=asset,
                        message=message,
                        severity=severity,
                    )
                )

        return alerts

    def _read_rsi_divergence_alerts(self) -> list[Alert]:
        """Read alerts from RSI divergence trade/paper CSV files."""
        alerts: list[Alert] = []

        if not self._logs_dir.exists():
            return alerts

        # Look for RSI divergence CSV files
        rsi_files = list(self._logs_dir.glob("rsi_divergence_trades.csv"))
        rsi_files.extend(self._logs_dir.glob("rsi_divergence_paper.csv"))

        for filepath in rsi_files:
            try:
                with open(filepath, encoding="utf-8", newline="") as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        alert = self._parse_rsi_row(row, filepath.name)
                        if alert is not None:
                            alerts.append(alert)
            except (OSError, csv.Error) as e:
                logger.warning("Failed to read %s: %s", filepath, e)
                continue

        return alerts

    def _parse_rsi_row(self, row: dict, filename: str) -> Alert | None:
        """Parse a single RSI divergence CSV row into an Alert."""
        timestamp = row.get("timestamp") or row.get("ts_utc")
        if not timestamp:
            return None

        # Normalize timestamp to ISO 8601 UTC
        timestamp = self._normalize_timestamp(timestamp)
        if timestamp is None:
            return None

        # Determine action/reason
        action = row.get("action", "").upper() or row.get("direction", "").upper()
        reason = row.get("reason", "") or row.get("signal_type", "")
        price = row.get("price", "")

        message = f"RSI divergence {reason} signal"
        if action:
            message += f" ({action})"
        if price:
            message += f" at ${price}"

        severity = AlertSeverity.WARNING

        return Alert(
            timestamp=timestamp,
            type=AlertType.RSI_DIVERGENCE,
            asset="ETH",
            message=message,
            severity=severity,
        )

    def _resolve_timestamp(
        self,
        unix_ts: int | float | None,
        iso_fallback: str | None,
    ) -> str | None:
        """Resolve a timestamp from unix epoch or ISO string fallback.

        Returns ISO 8601 UTC string or None if neither is available.
        """
        if unix_ts is not None:
            try:
                dt = datetime.fromtimestamp(float(unix_ts), tz=timezone.utc)
                return dt.isoformat()
            except (ValueError, TypeError, OSError):
                pass

        if iso_fallback is not None:
            return self._normalize_timestamp(iso_fallback)

        return None

    def _normalize_timestamp(self, ts: str) -> str | None:
        """Normalize a timestamp string to ISO 8601 UTC format."""
        if not ts:
            return None

        try:
            # Try parsing ISO format (with timezone)
            dt = datetime.fromisoformat(ts)
            # Convert to UTC
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc)
            else:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.isoformat()
        except (ValueError, TypeError):
            pass

        return None
