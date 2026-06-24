"""Unit tests for the MA200 distance signal analyzer.

Tests cover Requirements 5.1–5.5:
- Fewer than 200 candles → unavailable
- Close >= MA200 → strength 0.0
- Close < MA200 → strength = min(1.0, abs(distance) / max_distance)
- Strength capped at 1.0
- MA200 computed as mean of 200 close prices
"""

from src.macro_bottom_detector.analyzers.ma200_distance import analyze_ma200_distance


def _make_candles(closes: list[float]) -> list[dict]:
    """Helper to create candle dicts from a list of close prices."""
    return [
        {
            "timestamp": i * 86400,
            "open": c,
            "high": c * 1.01,
            "low": c * 0.99,
            "close": c,
            "volume": 1000.0,
        }
        for i, c in enumerate(closes)
    ]


def test_insufficient_data_returns_unavailable():
    """Requirement 5.5: fewer than 200 candles → unavailable."""
    candles = _make_candles([100.0] * 199)
    result = analyze_ma200_distance(candles)
    assert result.available is False
    assert result.strength == 0.0
    assert result.signal_type == "ma200_distance"


def test_empty_list_returns_unavailable():
    """Requirement 5.5: empty list → unavailable."""
    result = analyze_ma200_distance([])
    assert result.available is False
    assert result.strength == 0.0


def test_close_above_ma200_returns_zero_strength():
    """Requirement 5.3: close >= MA200 → strength 0.0."""
    # 199 candles at 100, last candle at 200 → MA200 = (199*100 + 200)/200 = 100.5
    # close=200 > MA200=100.5 → strength=0.0
    closes = [100.0] * 199 + [200.0]
    candles = _make_candles(closes)
    result = analyze_ma200_distance(candles)
    assert result.available is True
    assert result.strength == 0.0


def test_close_equal_to_ma200_returns_zero_strength():
    """Requirement 5.3: close == MA200 → strength 0.0."""
    # All candles at same price → MA200 = close
    closes = [100.0] * 200
    candles = _make_candles(closes)
    result = analyze_ma200_distance(candles)
    assert result.available is True
    assert result.strength == 0.0


def test_close_below_ma200_computes_strength():
    """Requirement 5.4: close < MA200 → strength = min(1.0, abs(distance)/max_distance)."""
    # 199 candles at 100, last candle at 80
    # MA200 = (199*100 + 80)/200 = 99.9
    # distance = (80 - 99.9) / 99.9 = -0.19919919...
    # strength = min(1.0, 0.19919919... / 0.40) = 0.4979979...
    closes = [100.0] * 199 + [80.0]
    candles = _make_candles(closes)
    result = analyze_ma200_distance(candles)
    assert result.available is True

    ma200 = (199 * 100.0 + 80.0) / 200
    distance = (80.0 - ma200) / ma200
    expected_strength = min(1.0, abs(distance) / 0.40)
    assert abs(result.strength - expected_strength) < 1e-10


def test_strength_capped_at_one():
    """Requirement 5.4: strength capped at 1.0 for extreme distances."""
    # 199 candles at 100, last candle at 30
    # MA200 = (199*100 + 30)/200 = 99.65
    # distance = (30 - 99.65) / 99.65 = -0.6989...
    # strength = min(1.0, 0.6989 / 0.40) = min(1.0, 1.747) = 1.0
    closes = [100.0] * 199 + [30.0]
    candles = _make_candles(closes)
    result = analyze_ma200_distance(candles)
    assert result.available is True
    assert result.strength == 1.0


def test_custom_max_distance():
    """max_distance parameter controls the scaling."""
    # 199 candles at 100, last candle at 80
    # MA200 = 99.9, distance = -0.19919919...
    # With max_distance=0.20: strength = min(1.0, 0.19919919 / 0.20) = 0.9959...
    closes = [100.0] * 199 + [80.0]
    candles = _make_candles(closes)
    result = analyze_ma200_distance(candles, max_distance=0.20)
    assert result.available is True

    ma200 = (199 * 100.0 + 80.0) / 200
    distance = (80.0 - ma200) / ma200
    expected_strength = min(1.0, abs(distance) / 0.20)
    assert abs(result.strength - expected_strength) < 1e-10


def test_exactly_200_candles_is_sufficient():
    """Requirement 5.5: exactly 200 candles is sufficient."""
    closes = [100.0] * 200
    candles = _make_candles(closes)
    result = analyze_ma200_distance(candles)
    assert result.available is True


def test_more_than_200_candles_uses_last_200():
    """When more than 200 candles provided, uses the last 200."""
    # 50 candles at 200, then 200 candles at 100
    # The function should use the last 200 (all at 100)
    closes = [200.0] * 50 + [100.0] * 200
    candles = _make_candles(closes)
    result = analyze_ma200_distance(candles)
    assert result.available is True
    # MA200 of last 200 candles (all 100) = 100, close = 100 → strength = 0.0
    assert result.strength == 0.0


def test_metadata_contains_ma200_and_distance():
    """Metadata includes computed MA200, close, and distance values."""
    closes = [100.0] * 199 + [90.0]
    candles = _make_candles(closes)
    result = analyze_ma200_distance(candles)
    assert "ma200" in result.metadata
    assert "close" in result.metadata
    assert "distance" in result.metadata
    assert result.metadata["close"] == 90.0
