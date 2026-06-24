"""JSON serialization and deserialization for ConfluenceResult.

Provides serialize/deserialize functions for persisting and transmitting
confluence score results. Timestamps are formatted as ISO 8601 UTC with
millisecond precision. Deserialization validates all fields and raises
ValueError on malformed input.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from src.bottom_detector.models import ConfluenceResult


def serialize_confluence_result(result: ConfluenceResult) -> str:
    """Serialize a ConfluenceResult to a JSON string.

    The output JSON contains:
    - score: float 0.0-1.0
    - timestamp: ISO 8601 UTC string with millisecond precision
    - signal_strengths: dict of signal_type -> strength float
    - signal_statuses: dict of signal_type -> "available"/"unavailable"
    - effective_weights: dict of signal_type -> weight float
    - metadata: object with excluded_signals list and exclusion_reasons dict

    Args:
        result: A valid ConfluenceResult instance.

    Returns:
        JSON string representation.
    """
    # Convert unix timestamp to ISO 8601 UTC with millisecond precision
    dt = datetime.fromtimestamp(result.timestamp, tz=timezone.utc)
    timestamp_iso = dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"

    # Build signal_statuses from signal_available
    signal_statuses: dict[str, str] = {}
    for signal_type, available in result.signal_available.items():
        signal_statuses[signal_type] = "available" if available else "unavailable"

    # Build exclusion_reasons from excluded_signals
    exclusion_reasons: dict[str, str] = {}
    for signal in result.excluded_signals:
        exclusion_reasons[signal] = "data_unavailable"

    payload = {
        "score": result.score,
        "timestamp": timestamp_iso,
        "signal_strengths": dict(result.signal_strengths),
        "signal_statuses": signal_statuses,
        "effective_weights": dict(result.effective_weights),
        "metadata": {
            "excluded_signals": list(result.excluded_signals),
            "exclusion_reasons": exclusion_reasons,
        },
    }

    return json.dumps(payload)


def deserialize_confluence_result(json_str: str) -> ConfluenceResult:
    """Deserialize a JSON string back into a ConfluenceResult.

    Validates all required fields and value constraints:
    - score must be in [0.0, 1.0]
    - signal strengths must be in [0.0, 1.0]
    - effective weights must be non-negative

    Unknown fields are silently ignored.

    Args:
        json_str: JSON string to parse.

    Returns:
        A validated ConfluenceResult instance.

    Raises:
        ValueError: On malformed JSON, missing required fields, type
            mismatches, or values out of valid range.
    """
    # Parse JSON
    try:
        data = json.loads(json_str)
    except (json.JSONDecodeError, TypeError) as e:
        raise ValueError(f"Malformed JSON: {e}") from e

    if not isinstance(data, dict):
        raise ValueError("JSON root must be an object")

    # Validate and extract required fields
    _require_field(data, "score", (int, float))
    _require_field(data, "timestamp", str)
    _require_field(data, "signal_strengths", dict)
    _require_field(data, "signal_statuses", dict)
    _require_field(data, "effective_weights", dict)
    _require_field(data, "metadata", dict)

    # Validate score range
    score = float(data["score"])
    if score < 0.0 or score > 1.0:
        raise ValueError(f"score out of range: {score} (must be 0.0–1.0)")

    # Parse timestamp
    timestamp_str = data["timestamp"]
    try:
        dt = _parse_iso_timestamp(timestamp_str)
    except (ValueError, TypeError) as e:
        raise ValueError(f"Invalid timestamp format: {e}") from e
    timestamp_unix = int(dt.timestamp())

    # Validate signal_strengths
    signal_strengths: dict[str, float] = {}
    for key, value in data["signal_strengths"].items():
        if not isinstance(key, str):
            raise ValueError(f"signal_strengths key must be string, got {type(key).__name__}")
        if not isinstance(value, (int, float)):
            raise ValueError(
                f"signal_strengths['{key}'] must be a number, got {type(value).__name__}"
            )
        strength = float(value)
        if strength < 0.0 or strength > 1.0:
            raise ValueError(
                f"signal_strengths['{key}'] out of range: {strength} (must be 0.0–1.0)"
            )
        signal_strengths[key] = strength

    # Validate signal_statuses and build signal_available
    signal_available: dict[str, bool] = {}
    for key, value in data["signal_statuses"].items():
        if not isinstance(key, str):
            raise ValueError(f"signal_statuses key must be string, got {type(key).__name__}")
        if not isinstance(value, str):
            raise ValueError(
                f"signal_statuses['{key}'] must be a string, got {type(value).__name__}"
            )
        signal_available[key] = value == "available"

    # Validate effective_weights
    effective_weights: dict[str, float] = {}
    for key, value in data["effective_weights"].items():
        if not isinstance(key, str):
            raise ValueError(f"effective_weights key must be string, got {type(key).__name__}")
        if not isinstance(value, (int, float)):
            raise ValueError(
                f"effective_weights['{key}'] must be a number, got {type(value).__name__}"
            )
        weight = float(value)
        if weight < 0.0:
            raise ValueError(
                f"effective_weights['{key}'] must be non-negative, got {weight}"
            )
        effective_weights[key] = weight

    # Validate metadata
    metadata = data["metadata"]
    if not isinstance(metadata, dict):
        raise ValueError("metadata must be an object")

    excluded_signals: list[str] = []
    if "excluded_signals" in metadata:
        if not isinstance(metadata["excluded_signals"], list):
            raise ValueError("metadata.excluded_signals must be a list")
        for item in metadata["excluded_signals"]:
            if not isinstance(item, str):
                raise ValueError(
                    f"metadata.excluded_signals items must be strings, got {type(item).__name__}"
                )
            excluded_signals.append(item)

    return ConfluenceResult(
        score=score,
        status=_infer_status(score, signal_available),
        signal_strengths=signal_strengths,
        signal_available=signal_available,
        effective_weights=effective_weights,
        excluded_signals=excluded_signals,
        timestamp=timestamp_unix,
    )


def _require_field(data: dict, field_name: str, expected_types: type | tuple[type, ...]) -> None:
    """Validate that a required field exists and has the correct type."""
    if field_name not in data:
        raise ValueError(f"Missing required field: '{field_name}'")
    value = data[field_name]
    if not isinstance(value, expected_types):
        type_names = (
            expected_types.__name__
            if isinstance(expected_types, type)
            else " or ".join(t.__name__ for t in expected_types)
        )
        raise ValueError(
            f"Field '{field_name}' must be {type_names}, got {type(value).__name__}"
        )


def _parse_iso_timestamp(timestamp_str: str) -> datetime:
    """Parse an ISO 8601 UTC timestamp string to a datetime object.

    Supports formats like:
    - 2024-01-15T08:00:00.000Z
    - 2024-01-15T08:00:00Z
    - 2024-01-15T08:00:00.123456Z
    """
    # Handle the trailing Z (UTC indicator)
    if timestamp_str.endswith("Z"):
        timestamp_str = timestamp_str[:-1] + "+00:00"

    dt = datetime.fromisoformat(timestamp_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _infer_status(score: float, signal_available: dict[str, bool]) -> str:
    """Infer the status field from available signals.

    The status is not serialized directly, so we infer it on deserialization:
    - "no_data" if no signals are available
    - "ok" otherwise
    """
    if not signal_available or not any(signal_available.values()):
        return "no_data"
    return "ok"
