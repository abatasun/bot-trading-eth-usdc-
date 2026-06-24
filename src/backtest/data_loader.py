"""Data loader and validator for backtesting engine.

Loads historical candle and funding rate data from CSV files,
validates data integrity, and raises errors on fatal issues.

Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6
"""

from __future__ import annotations

import csv
import io
import logging
from pathlib import Path

from .data_models import CandleData, FundingData

logger = logging.getLogger(__name__)


class ValidationError(Exception):
    """Raised when data fails fatal validation checks.

    Fatal issues include non-monotonic timestamps, duplicate timestamps,
    and negative OHLCV values.
    """

    pass


def load_candles(filepath: str) -> list[CandleData]:
    """Load and validate candle data from a CSV file.

    Parses CSV with columns: timestamp, open, high, low, close, volume.
    Handles both CRLF and LF line endings (Requirement 8.6).

    Args:
        filepath: Path to the candle CSV file.

    Returns:
        List of validated CandleData objects.

    Raises:
        ValidationError: If data has non-monotonic timestamps, duplicates,
            or negative OHLCV values.
        FileNotFoundError: If the CSV file does not exist.
    """
    path = Path(filepath)
    if not path.exists():
        raise FileNotFoundError(f"Candle CSV file not found: {filepath}")

    # Read with universal newlines to handle CRLF/LF (Requirement 8.6)
    content = path.read_bytes().decode("utf-8")
    # Normalize line endings
    content = content.replace("\r\n", "\n").replace("\r", "\n")

    candles: list[CandleData] = []
    reader = csv.DictReader(io.StringIO(content))

    for row_num, row in enumerate(reader, start=2):  # start=2 because row 1 is header
        try:
            timestamp = int(row["timestamp"].strip()) if "timestamp" in row else int(row["ts"].strip())
            open_price = float(row["open"].strip())
            high_price = float(row["high"].strip())
            low_price = float(row["low"].strip())
            close_price = float(row["close"].strip())
            volume = float(row["volume"].strip())
        except (ValueError, KeyError) as e:
            raise ValidationError(
                f"Row {row_num}: Failed to parse candle data: {e}"
            )

        candles.append(
            CandleData(
                timestamp=timestamp,
                open=open_price,
                high=high_price,
                low=low_price,
                close=close_price,
                volume=volume,
            )
        )

    # Run validation - raises ValidationError on fatal issues
    _validate_candles_fatal(candles)

    # Run non-fatal validation (warnings)
    warnings = validate_candles(candles)
    for warning in warnings:
        logger.warning(warning)

    return candles


def load_funding_rates(filepath: str) -> list[FundingData]:
    """Load and validate funding rate data from a CSV file.

    Parses CSV with columns: timestamp, funding_rate, mark_price.
    Handles both CRLF and LF line endings (Requirement 8.6).

    Args:
        filepath: Path to the funding rate CSV file.

    Returns:
        List of validated FundingData objects.

    Raises:
        ValidationError: If data has non-monotonic timestamps or
            funding rates outside bounds (-0.1 to 0.1).
        FileNotFoundError: If the CSV file does not exist.
    """
    path = Path(filepath)
    if not path.exists():
        raise FileNotFoundError(f"Funding rate CSV file not found: {filepath}")

    # Read with universal newlines to handle CRLF/LF (Requirement 8.6)
    content = path.read_bytes().decode("utf-8")
    content = content.replace("\r\n", "\n").replace("\r", "\n")

    funding_rates: list[FundingData] = []
    reader = csv.DictReader(io.StringIO(content))

    for row_num, row in enumerate(reader, start=2):
        try:
            timestamp = int(row["timestamp"].strip())
            funding_rate = float(row["funding_rate"].strip())
            mark_price = float(row["mark_price"].strip())
        except (ValueError, KeyError) as e:
            raise ValidationError(
                f"Row {row_num}: Failed to parse funding rate data: {e}"
            )

        funding_rates.append(
            FundingData(
                timestamp=timestamp,
                funding_rate=funding_rate,
                mark_price=mark_price,
            )
        )

    # Validate funding rate data
    _validate_funding_rates_fatal(funding_rates)

    return funding_rates


def validate_candles(candles: list[CandleData]) -> list[str]:
    """Pure function: validate candle data and return list of warnings.

    Checks for non-fatal issues like timestamp gaps larger than 8 hours.
    Does NOT raise exceptions — returns warning messages only.

    This function assumes the candles have already passed fatal validation
    (monotonic timestamps, positive values, OHLCV constraints).

    Args:
        candles: List of CandleData to validate.

    Returns:
        List of warning messages (empty if no issues found).
    """
    warnings: list[str] = []

    if len(candles) < 2:
        return warnings

    # Check for gaps larger than 8 hours (2x the 4H interval)
    # 8 hours = 8 * 60 * 60 * 1000 = 28_800_000 ms
    gap_threshold_ms = 28_800_000

    for i in range(1, len(candles)):
        gap = candles[i].timestamp - candles[i - 1].timestamp
        if gap > gap_threshold_ms:
            gap_hours = gap / (3_600_000)
            warnings.append(
                f"Gap of {gap_hours:.1f} hours detected between index {i - 1} "
                f"(timestamp {candles[i - 1].timestamp}) and index {i} "
                f"(timestamp {candles[i].timestamp})"
            )

    return warnings


def _validate_candles_fatal(candles: list[CandleData]) -> None:
    """Validate candle data for fatal issues.

    Raises ValidationError if:
    - Timestamps are not monotonically increasing
    - Duplicate timestamps exist
    - Any OHLCV value is negative
    - OHLCV constraint violated: low <= open <= high, low <= close <= high

    Args:
        candles: List of CandleData to validate.

    Raises:
        ValidationError: On any fatal validation failure.
    """
    if not candles:
        return

    for i, candle in enumerate(candles):
        # Check for negative values (Requirement 8.1)
        if candle.open <= 0:
            raise ValidationError(
                f"Candle at index {i} (timestamp {candle.timestamp}): "
                f"open price must be positive, got {candle.open}"
            )
        if candle.high <= 0:
            raise ValidationError(
                f"Candle at index {i} (timestamp {candle.timestamp}): "
                f"high price must be positive, got {candle.high}"
            )
        if candle.low <= 0:
            raise ValidationError(
                f"Candle at index {i} (timestamp {candle.timestamp}): "
                f"low price must be positive, got {candle.low}"
            )
        if candle.close <= 0:
            raise ValidationError(
                f"Candle at index {i} (timestamp {candle.timestamp}): "
                f"close price must be positive, got {candle.close}"
            )
        if candle.volume < 0:
            raise ValidationError(
                f"Candle at index {i} (timestamp {candle.timestamp}): "
                f"volume must be non-negative, got {candle.volume}"
            )

        # Check OHLCV constraints (Requirement 8.3)
        # low <= open <= high
        if candle.low > candle.open:
            raise ValidationError(
                f"Candle at index {i} (timestamp {candle.timestamp}): "
                f"low ({candle.low}) > open ({candle.open})"
            )
        if candle.open > candle.high:
            raise ValidationError(
                f"Candle at index {i} (timestamp {candle.timestamp}): "
                f"open ({candle.open}) > high ({candle.high})"
            )
        # low <= close <= high
        if candle.low > candle.close:
            raise ValidationError(
                f"Candle at index {i} (timestamp {candle.timestamp}): "
                f"low ({candle.low}) > close ({candle.close})"
            )
        if candle.close > candle.high:
            raise ValidationError(
                f"Candle at index {i} (timestamp {candle.timestamp}): "
                f"close ({candle.close}) > high ({candle.high})"
            )

    # Check monotonically increasing timestamps and no duplicates (Requirement 8.1)
    for i in range(1, len(candles)):
        if candles[i].timestamp <= candles[i - 1].timestamp:
            if candles[i].timestamp == candles[i - 1].timestamp:
                raise ValidationError(
                    f"Duplicate timestamp at index {i}: {candles[i].timestamp}"
                )
            else:
                raise ValidationError(
                    f"Non-monotonic timestamp at index {i}: "
                    f"{candles[i].timestamp} <= {candles[i - 1].timestamp}"
                )


def _validate_funding_rates_fatal(funding_rates: list[FundingData]) -> None:
    """Validate funding rate data for fatal issues.

    Raises ValidationError if:
    - Timestamps are not monotonically increasing
    - Funding rate is outside bounds (-0.1 to 0.1)

    Args:
        funding_rates: List of FundingData to validate.

    Raises:
        ValidationError: On any fatal validation failure.
    """
    if not funding_rates:
        return

    for i, entry in enumerate(funding_rates):
        # Check funding rate bounds (Requirement 8.5)
        if entry.funding_rate < -0.1 or entry.funding_rate > 0.1:
            raise ValidationError(
                f"Funding rate at index {i} (timestamp {entry.timestamp}): "
                f"funding_rate {entry.funding_rate} outside bounds [-0.1, 0.1]"
            )

    # Check monotonically increasing timestamps (Requirement 8.5)
    for i in range(1, len(funding_rates)):
        if funding_rates[i].timestamp <= funding_rates[i - 1].timestamp:
            if funding_rates[i].timestamp == funding_rates[i - 1].timestamp:
                raise ValidationError(
                    f"Duplicate funding rate timestamp at index {i}: "
                    f"{funding_rates[i].timestamp}"
                )
            else:
                raise ValidationError(
                    f"Non-monotonic funding rate timestamp at index {i}: "
                    f"{funding_rates[i].timestamp} <= {funding_rates[i - 1].timestamp}"
                )
