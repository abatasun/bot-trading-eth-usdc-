"""Unit tests for the Funding Rate Analyzer.

Tests cover all key behaviors from Requirements 3.1–3.6:
- Empty data → unavailable
- Stale data → unavailable
- Rate >= threshold → strength 0.0
- Signal strength formula correctness
- Consecutive negative rates multiplier (1.5x, capped at 1.0)
- Edge cases (boundary values, single entry, etc.)
"""

from src.bottom_detector.analyzers.funding import analyze_funding_rate
from src.bottom_detector.models import FundingRateEntry


def test_empty_list_returns_unavailable():
    """Requirement 3.4: empty list → unavailable."""
    result = analyze_funding_rate([], eval_timestamp=1_000_000)
    assert result.available is False
    assert result.status == "unavailable"
    assert result.strength == 0.0
    assert result.signal_type == "funding_rate"


def test_stale_data_returns_unavailable():
    """Requirement 3.4: most recent entry older than staleness_hours → unavailable."""
    now = 1_000_000
    # 10 hours old, staleness is 9 hours
    entry = FundingRateEntry(timestamp=now - 36_001, rate=-0.0005)
    result = analyze_funding_rate([entry], eval_timestamp=now)
    assert result.available is False
    assert result.status == "unavailable"
    assert result.strength == 0.0


def test_stale_boundary_just_within():
    """Entry exactly at staleness boundary is still valid."""
    now = 1_000_000
    # Exactly 9 hours = 32400 seconds
    entry = FundingRateEntry(timestamp=now - 32_400, rate=-0.0005)
    result = analyze_funding_rate([entry], eval_timestamp=now)
    assert result.available is True
    assert result.strength > 0.0


def test_rate_at_threshold_returns_zero_strength():
    """Requirement 3.6: rate >= threshold → strength 0.0."""
    now = 1_000_000
    entry = FundingRateEntry(timestamp=now - 100, rate=-0.0001)  # exactly at threshold
    result = analyze_funding_rate([entry], eval_timestamp=now)
    assert result.available is True
    assert result.status == "no_extreme"
    assert result.strength == 0.0


def test_rate_above_threshold_returns_zero_strength():
    """Requirement 3.6: rate above threshold → strength 0.0."""
    now = 1_000_000
    entry = FundingRateEntry(timestamp=now - 100, rate=0.001)
    result = analyze_funding_rate([entry], eval_timestamp=now)
    assert result.available is True
    assert result.status == "no_extreme"
    assert result.strength == 0.0


def test_signal_strength_formula():
    """Requirement 3.2: strength = min(1.0, (threshold - rate) / (threshold - extreme_rate))."""
    now = 1_000_000
    # rate = -0.0005, threshold = -0.0001, extreme_rate = -0.001
    # strength = (-0.0001 - (-0.0005)) / (-0.0001 - (-0.001)) = 0.0004 / 0.0009 ≈ 0.4444
    entry = FundingRateEntry(timestamp=now - 100, rate=-0.0005)
    result = analyze_funding_rate([entry], eval_timestamp=now)
    assert result.available is True
    assert result.status == "ok"
    expected = ((-0.0001) - (-0.0005)) / ((-0.0001) - (-0.001))
    assert abs(result.strength - expected) < 1e-10


def test_signal_strength_capped_at_one():
    """Requirement 3.2: strength capped at 1.0 for extreme rates."""
    now = 1_000_000
    # rate = -0.005 (way beyond extreme_rate of -0.001)
    entry = FundingRateEntry(timestamp=now - 100, rate=-0.005)
    result = analyze_funding_rate([entry], eval_timestamp=now)
    assert result.strength == 1.0


def test_signal_strength_at_extreme_rate():
    """At exactly extreme_rate, strength should be 1.0."""
    now = 1_000_000
    entry = FundingRateEntry(timestamp=now - 100, rate=-0.001)
    result = analyze_funding_rate([entry], eval_timestamp=now)
    expected = min(1.0, (-0.0001 - (-0.001)) / (-0.0001 - (-0.001)))
    assert abs(result.strength - expected) < 1e-10
    assert result.strength == 1.0


def test_consecutive_negative_multiplier_applied():
    """Requirement 3.3: 3+ consecutive negative rates spaced <= 9h → 1.5x multiplier."""
    now = 1_000_000
    # 3 entries spaced 8 hours apart (28800s), all negative
    entries = [
        FundingRateEntry(timestamp=now - 0, rate=-0.0003),
        FundingRateEntry(timestamp=now - 28_800, rate=-0.0002),
        FundingRateEntry(timestamp=now - 57_600, rate=-0.0004),
    ]
    result = analyze_funding_rate(entries, eval_timestamp=now)
    # Base strength for rate=-0.0003: (0.0001 - (-0.0003)) / ... wait
    # threshold=-0.0001, rate=-0.0003
    # strength = (-0.0001 - (-0.0003)) / (-0.0001 - (-0.001)) = 0.0002 / 0.0009 ≈ 0.2222
    # With 1.5x: 0.2222 * 1.5 ≈ 0.3333
    base = (-0.0001 - (-0.0003)) / (-0.0001 - (-0.001))
    expected = base * 1.5
    assert abs(result.strength - expected) < 1e-10
    assert result.metadata["consecutive_negative"] is True


def test_consecutive_multiplier_capped_at_one():
    """Requirement 3.3: multiplier result capped at 1.0."""
    now = 1_000_000
    # rate = -0.0008 → base strength = 0.7778, * 1.5 = 1.1667 → capped at 1.0
    entries = [
        FundingRateEntry(timestamp=now - 0, rate=-0.0008),
        FundingRateEntry(timestamp=now - 28_800, rate=-0.0002),
        FundingRateEntry(timestamp=now - 57_600, rate=-0.0004),
    ]
    result = analyze_funding_rate(entries, eval_timestamp=now)
    assert result.strength == 1.0
    assert result.metadata["consecutive_negative"] is True


def test_consecutive_not_applied_with_large_gaps():
    """Gaps > 9h between entries prevent consecutive multiplier."""
    now = 1_000_000
    # Entries spaced 10 hours apart (36000s > 32400s)
    entries = [
        FundingRateEntry(timestamp=now - 0, rate=-0.0003),
        FundingRateEntry(timestamp=now - 36_000, rate=-0.0002),
        FundingRateEntry(timestamp=now - 72_000, rate=-0.0004),
    ]
    result = analyze_funding_rate(entries, eval_timestamp=now)
    base = (-0.0001 - (-0.0003)) / (-0.0001 - (-0.001))
    assert abs(result.strength - base) < 1e-10
    assert result.metadata["consecutive_negative"] is False


def test_consecutive_not_applied_with_positive_rate_in_chain():
    """A positive rate in the chain breaks the consecutive count."""
    now = 1_000_000
    entries = [
        FundingRateEntry(timestamp=now - 0, rate=-0.0003),
        FundingRateEntry(timestamp=now - 28_800, rate=0.0001),  # positive breaks chain
        FundingRateEntry(timestamp=now - 57_600, rate=-0.0004),
    ]
    result = analyze_funding_rate(entries, eval_timestamp=now)
    assert result.metadata["consecutive_negative"] is False


def test_most_recent_entry_selected_from_unordered_list():
    """The function finds the most recent entry regardless of list order."""
    now = 1_000_000
    entries = [
        FundingRateEntry(timestamp=now - 57_600, rate=-0.0004),
        FundingRateEntry(timestamp=now - 100, rate=-0.0005),  # most recent
        FundingRateEntry(timestamp=now - 28_800, rate=-0.0002),
    ]
    result = analyze_funding_rate(entries, eval_timestamp=now)
    # Should use rate=-0.0005 (most recent)
    # All 3 entries are negative and spaced <= 9h apart, so consecutive multiplier applies
    base = (-0.0001 - (-0.0005)) / (-0.0001 - (-0.001))
    expected = base * 1.5  # consecutive multiplier
    assert abs(result.strength - expected) < 1e-10


def test_single_entry_no_consecutive():
    """Single entry cannot trigger consecutive multiplier."""
    now = 1_000_000
    entries = [FundingRateEntry(timestamp=now - 100, rate=-0.0005)]
    result = analyze_funding_rate(entries, eval_timestamp=now)
    base = (-0.0001 - (-0.0005)) / (-0.0001 - (-0.001))
    assert abs(result.strength - base) < 1e-10
    assert result.metadata["consecutive_negative"] is False
