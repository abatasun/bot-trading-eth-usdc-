"""Unit tests for the MacroConfluenceScorer."""

from src.macro_bottom_detector.models import MacroConfluenceResult, MacroSignalResult
from src.macro_bottom_detector.scorer import compute_macro_confluence


def _signal(signal_type: str, strength: float, available: bool = True) -> MacroSignalResult:
    """Helper to create a MacroSignalResult."""
    return MacroSignalResult(signal_type=signal_type, strength=strength, available=available)


class TestComputeMacroConfluence:
    """Tests for compute_macro_confluence."""

    def test_no_signals_returns_no_data(self):
        """Empty signals dict returns score=0.0, status='no_data'."""
        result = compute_macro_confluence({}, {})
        assert result.score == 0.0
        assert result.status == "no_data"
        assert result.effective_weights == {}

    def test_all_unavailable_returns_no_data(self):
        """All signals unavailable returns score=0.0, status='no_data'."""
        signals = {
            "ma200_distance": _signal("ma200_distance", 0.5, available=False),
            "weekly_rsi": _signal("weekly_rsi", 0.8, available=False),
        }
        weights = {"ma200_distance": 0.25, "weekly_rsi": 0.25}
        result = compute_macro_confluence(signals, weights)
        assert result.score == 0.0
        assert result.status == "no_data"
        assert result.effective_weights == {}

    def test_zero_weight_sum_returns_no_data(self):
        """Available signals with zero weights returns no_data."""
        signals = {
            "ma200_distance": _signal("ma200_distance", 0.5, available=True),
        }
        weights = {"ma200_distance": 0.0}
        result = compute_macro_confluence(signals, weights)
        assert result.score == 0.0
        assert result.status == "no_data"

    def test_single_signal_full_weight(self):
        """Single available signal gets full weight, score equals its strength."""
        signals = {
            "ma200_distance": _signal("ma200_distance", 0.7, available=True),
        }
        weights = {"ma200_distance": 0.25}
        result = compute_macro_confluence(signals, weights)
        assert abs(result.score - 0.7) < 1e-9
        assert result.status == "ok"
        assert abs(result.effective_weights["ma200_distance"] - 1.0) < 1e-9

    def test_equal_weights_two_signals(self):
        """Two signals with equal weights produce average of strengths."""
        signals = {
            "ma200_distance": _signal("ma200_distance", 0.6, available=True),
            "weekly_rsi": _signal("weekly_rsi", 0.8, available=True),
        }
        weights = {"ma200_distance": 0.5, "weekly_rsi": 0.5}
        result = compute_macro_confluence(signals, weights)
        assert abs(result.score - 0.7) < 1e-9
        assert result.status == "ok"

    def test_unequal_weights(self):
        """Unequal weights produce correct weighted average."""
        signals = {
            "a": _signal("a", 1.0, available=True),
            "b": _signal("b", 0.0, available=True),
        }
        weights = {"a": 0.75, "b": 0.25}
        result = compute_macro_confluence(signals, weights)
        # weighted avg = (1.0 * 0.75 + 0.0 * 0.25) / (0.75 + 0.25) = 0.75
        assert abs(result.score - 0.75) < 1e-9

    def test_unavailable_signals_excluded(self):
        """Unavailable signals are excluded from scoring."""
        signals = {
            "a": _signal("a", 1.0, available=True),
            "b": _signal("b", 0.0, available=False),
        }
        weights = {"a": 0.5, "b": 0.5}
        result = compute_macro_confluence(signals, weights)
        # Only 'a' is available, so score = 1.0
        assert abs(result.score - 1.0) < 1e-9
        assert "b" not in result.effective_weights
        assert abs(result.effective_weights["a"] - 1.0) < 1e-9

    def test_all_strengths_zero_gives_zero_score(self):
        """All strengths at 0.0 produces score of exactly 0.0."""
        signals = {
            "a": _signal("a", 0.0, available=True),
            "b": _signal("b", 0.0, available=True),
        }
        weights = {"a": 0.5, "b": 0.5}
        result = compute_macro_confluence(signals, weights)
        assert result.score == 0.0
        assert result.status == "ok"

    def test_all_strengths_one_gives_one_score(self):
        """All strengths at 1.0 produces score of exactly 1.0."""
        signals = {
            "a": _signal("a", 1.0, available=True),
            "b": _signal("b", 1.0, available=True),
        }
        weights = {"a": 0.3, "b": 0.7}
        result = compute_macro_confluence(signals, weights)
        assert result.score == 1.0
        assert result.status == "ok"

    def test_signal_strengths_and_available_maps(self):
        """Result includes signal_strengths and signal_available for all signals."""
        signals = {
            "a": _signal("a", 0.5, available=True),
            "b": _signal("b", 0.3, available=False),
        }
        weights = {"a": 1.0, "b": 1.0}
        result = compute_macro_confluence(signals, weights)
        assert result.signal_strengths == {"a": 0.5, "b": 0.3}
        assert result.signal_available == {"a": True, "b": False}

    def test_missing_weight_defaults_to_zero(self):
        """Signal with no corresponding weight is treated as weight=0."""
        signals = {
            "a": _signal("a", 0.8, available=True),
            "b": _signal("b", 0.5, available=True),
        }
        # Only 'a' has a weight
        weights = {"a": 1.0}
        result = compute_macro_confluence(signals, weights)
        # weight_sum = 1.0 + 0.0 = 1.0
        # score = (0.8 * 1.0 + 0.5 * 0.0) / 1.0 = 0.8
        assert abs(result.score - 0.8) < 1e-9
        assert abs(result.effective_weights["a"] - 1.0) < 1e-9
        assert abs(result.effective_weights["b"] - 0.0) < 1e-9
