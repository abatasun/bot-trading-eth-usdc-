"""Unit tests for ConfluenceResult serialization/deserialization."""

from __future__ import annotations

import json

import pytest

from src.bottom_detector.models import ConfluenceResult
from src.bottom_detector.serialization import (
    deserialize_confluence_result,
    serialize_confluence_result,
)


def _make_result(
    score: float = 0.72,
    timestamp: int = 1705305600,  # 2024-01-15T08:00:00Z
) -> ConfluenceResult:
    """Create a sample ConfluenceResult for testing."""
    return ConfluenceResult(
        score=score,
        status="ok",
        signal_strengths={
            "volume": 0.85,
            "mtf_rsi": 0.60,
            "funding_rate": 0.0,
            "exchange_flow": 0.45,
        },
        signal_available={
            "volume": True,
            "mtf_rsi": True,
            "funding_rate": False,
            "exchange_flow": True,
        },
        effective_weights={
            "volume": 0.3125,
            "mtf_rsi": 0.4375,
            "exchange_flow": 0.25,
        },
        excluded_signals=["funding_rate"],
        timestamp=timestamp,
    )


class TestSerialize:
    """Tests for serialize_confluence_result."""

    def test_produces_valid_json(self) -> None:
        result = _make_result()
        json_str = serialize_confluence_result(result)
        data = json.loads(json_str)
        assert isinstance(data, dict)

    def test_contains_required_fields(self) -> None:
        result = _make_result()
        json_str = serialize_confluence_result(result)
        data = json.loads(json_str)
        assert "score" in data
        assert "timestamp" in data
        assert "signal_strengths" in data
        assert "signal_statuses" in data
        assert "effective_weights" in data
        assert "metadata" in data

    def test_score_value(self) -> None:
        result = _make_result(score=0.72)
        json_str = serialize_confluence_result(result)
        data = json.loads(json_str)
        assert data["score"] == 0.72

    def test_timestamp_iso_format(self) -> None:
        result = _make_result(timestamp=1705305600)
        json_str = serialize_confluence_result(result)
        data = json.loads(json_str)
        assert data["timestamp"] == "2024-01-15T08:00:00.000Z"

    def test_signal_statuses_mapping(self) -> None:
        result = _make_result()
        json_str = serialize_confluence_result(result)
        data = json.loads(json_str)
        assert data["signal_statuses"]["volume"] == "available"
        assert data["signal_statuses"]["funding_rate"] == "unavailable"

    def test_metadata_excluded_signals(self) -> None:
        result = _make_result()
        json_str = serialize_confluence_result(result)
        data = json.loads(json_str)
        assert data["metadata"]["excluded_signals"] == ["funding_rate"]
        assert data["metadata"]["exclusion_reasons"]["funding_rate"] == "data_unavailable"

    def test_effective_weights_preserved(self) -> None:
        result = _make_result()
        json_str = serialize_confluence_result(result)
        data = json.loads(json_str)
        assert data["effective_weights"]["volume"] == 0.3125


class TestDeserialize:
    """Tests for deserialize_confluence_result."""

    def test_round_trip(self) -> None:
        original = _make_result()
        json_str = serialize_confluence_result(original)
        restored = deserialize_confluence_result(json_str)
        assert restored.score == original.score
        assert restored.signal_strengths == original.signal_strengths
        assert restored.signal_available == original.signal_available
        assert restored.effective_weights == original.effective_weights
        assert restored.excluded_signals == original.excluded_signals
        assert restored.timestamp == original.timestamp

    def test_ignores_unknown_fields(self) -> None:
        original = _make_result()
        json_str = serialize_confluence_result(original)
        data = json.loads(json_str)
        data["unknown_field"] = "should be ignored"
        data["another_extra"] = 42
        modified_json = json.dumps(data)
        restored = deserialize_confluence_result(modified_json)
        assert restored.score == original.score

    def test_malformed_json_raises(self) -> None:
        with pytest.raises(ValueError, match="Malformed JSON"):
            deserialize_confluence_result("not valid json {{{")

    def test_missing_score_raises(self) -> None:
        data = {
            "timestamp": "2024-01-15T08:00:00.000Z",
            "signal_strengths": {},
            "signal_statuses": {},
            "effective_weights": {},
            "metadata": {"excluded_signals": []},
        }
        with pytest.raises(ValueError, match="Missing required field: 'score'"):
            deserialize_confluence_result(json.dumps(data))

    def test_missing_timestamp_raises(self) -> None:
        data = {
            "score": 0.5,
            "signal_strengths": {},
            "signal_statuses": {},
            "effective_weights": {},
            "metadata": {"excluded_signals": []},
        }
        with pytest.raises(ValueError, match="Missing required field: 'timestamp'"):
            deserialize_confluence_result(json.dumps(data))

    def test_score_out_of_range_raises(self) -> None:
        data = {
            "score": 1.5,
            "timestamp": "2024-01-15T08:00:00.000Z",
            "signal_strengths": {},
            "signal_statuses": {},
            "effective_weights": {},
            "metadata": {"excluded_signals": []},
        }
        with pytest.raises(ValueError, match="score out of range"):
            deserialize_confluence_result(json.dumps(data))

    def test_negative_score_raises(self) -> None:
        data = {
            "score": -0.1,
            "timestamp": "2024-01-15T08:00:00.000Z",
            "signal_strengths": {},
            "signal_statuses": {},
            "effective_weights": {},
            "metadata": {"excluded_signals": []},
        }
        with pytest.raises(ValueError, match="score out of range"):
            deserialize_confluence_result(json.dumps(data))

    def test_strength_out_of_range_raises(self) -> None:
        data = {
            "score": 0.5,
            "timestamp": "2024-01-15T08:00:00.000Z",
            "signal_strengths": {"volume": 1.5},
            "signal_statuses": {},
            "effective_weights": {},
            "metadata": {"excluded_signals": []},
        }
        with pytest.raises(ValueError, match="signal_strengths.*out of range"):
            deserialize_confluence_result(json.dumps(data))

    def test_negative_weight_raises(self) -> None:
        data = {
            "score": 0.5,
            "timestamp": "2024-01-15T08:00:00.000Z",
            "signal_strengths": {},
            "signal_statuses": {},
            "effective_weights": {"volume": -0.1},
            "metadata": {"excluded_signals": []},
        }
        with pytest.raises(ValueError, match="effective_weights.*non-negative"):
            deserialize_confluence_result(json.dumps(data))

    def test_wrong_type_score_raises(self) -> None:
        data = {
            "score": "not_a_number",
            "timestamp": "2024-01-15T08:00:00.000Z",
            "signal_strengths": {},
            "signal_statuses": {},
            "effective_weights": {},
            "metadata": {"excluded_signals": []},
        }
        with pytest.raises(ValueError, match="Field 'score' must be"):
            deserialize_confluence_result(json.dumps(data))

    def test_wrong_type_strength_value_raises(self) -> None:
        data = {
            "score": 0.5,
            "timestamp": "2024-01-15T08:00:00.000Z",
            "signal_strengths": {"volume": "high"},
            "signal_statuses": {},
            "effective_weights": {},
            "metadata": {"excluded_signals": []},
        }
        with pytest.raises(ValueError, match="signal_strengths.*must be a number"):
            deserialize_confluence_result(json.dumps(data))

    def test_status_inferred_as_ok(self) -> None:
        original = _make_result()
        json_str = serialize_confluence_result(original)
        restored = deserialize_confluence_result(json_str)
        assert restored.status == "ok"

    def test_status_inferred_as_no_data(self) -> None:
        result = ConfluenceResult(
            score=0.0,
            status="no_data",
            signal_strengths={},
            signal_available={},
            effective_weights={},
            excluded_signals=[],
            timestamp=1705305600,
        )
        json_str = serialize_confluence_result(result)
        restored = deserialize_confluence_result(json_str)
        assert restored.status == "no_data"
