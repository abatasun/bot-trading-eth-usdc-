"""Unit tests for the Funding Rate Positive Analyzer.

Tests cover all key behaviors from Requirements 4.1–4.7:
- Empty data → unavailable
- Stale data → unavailable
- Rate <= threshold → strength 0.0
- Signal strength formula correctness
- Consecutive positive rates multiplier (1.5x, capped at 1.0)
- Edge cases (boundary values, single entry, etc.)
"""

from src.top_detector.analyzers.funding_positive import analyze_funding_rate_positive
from src.bottom_detector.models import FundingRateEntry


def test_empty_list_returns_unavailable():
    """Requirement 4.6: empty list → unavailable."""
    result = analyze_funding_rate_positive([], eval_timestamp=1_000_000)
    assert result.available is False
    assert result.status == "unavailable"
    assert result.strength == 0.0
    assert result.signal_type == "funding_rate"


def test_stale_data_returns_unavailable():
    """Requirement 4.6: most recent entry older than staleness_hours → unavailable."""
    now = 1_000_000
    # 10 hours old, staleness is 9 hours
    entry = FundingRateEntry(timestamp=now - 36_001, rate=0.0005)
    result = analyze_funding_rate_positive([entry], eval_timestamp=now)
    assert result.available is False
    assert result.status == "unavailable"
    assert result.strength == 0.0


def test_stale_boundary_just_within():
    """Entry exactly at staleness boundary is still valid."""
    now = 1_000_000
    # Exactly 9 hours = 32400 seconds
    entry = FundingRateEntry(timestamp=now - 32_400, rate=0.0005)
    result = analyze_funding_rate_positive([entry], eval_timestamp=now)
    assert result.available is True
    assert result.strength > 0.0


def test_rate_at_threshold_returns_zero_strength():
    """Requirement 4.2: rate <= threshold → strength 0.0."""
    now = 1_000_000
    entry = FundingRateEntry(timestamp=now - 100, rate=0.0001)  # exactly at threshold
    result = analyze_funding_rate_positive([entry], eval_timestamp=now)
    assert result.available is True
    assert result.status == "no_extreme"
    assert result.strength == 0.0


def test_rate_below_threshold_returns_zero_strength():
    """Requirement 4.2: rate below threshold → strength 0.0."""
    now = 1_000_000
    entry = FundingRateEntry(timestamp=now - 100, rate=-0.001)
    result = analyze_funding_rate_positive([entry], eval_timestamp=now)
    assert result.available is True
    assert result.status == "no_extreme"
    assert result.strength == 0.0


def test_signal_strength_formula():
    """Requirement 4.3: strength = min(1.0, (rate - threshold) / (extreme_rate - threshold))."""
    now = 1_000_000
    # rate = 0.0005, threshold = 0.0001, extreme_rate = 0.001
    # strength = (0.0005 - 0.0001) / (0.001 - 0.0001) = 0.0004 / 0.0009 ≈ 0.4444
    entry = FundingRateEntry(timestamp=now - 100, rate=0.0005)
    result = analyze_funding_rate_positive([entry], eval_timestamp=now)
    assert result.available is True
    assert result.status == "ok"
    expected = (0.0005 - 0.0001) / (0.001 - 0.0001)
    assert abs(result.strength - expected) < 1e-10


def test_signal_strength_capped_at_one():
    """Requirement 4.3: strength capped at 1.0 for extreme rates."""
    now = 1_000_000
    # rate = 0.005 (way beyond extreme_rate of 0.001)
    entry = FundingRateEntry(timestamp=now - 100, rate=0.005)
    result = analyze_funding_rate_positive([entry], eval_timestamp=now)
    assert result.strength == 1.0


def test_signal_strength_at_extreme_rate():
    """At exactly extreme_rate, strength should be 1.0."""
    now = 1_000_000
    entry = FundingRateEntry(timestamp=now - 100, rate=0.001)
    result = analyze_funding_rate_positive([entry], eval_timestamp=now)
    expected = min(1.0, (0.001 - 0.0001) / (0.001 - 0.0001))
    assert abs(result.strength - expected) < 1e-10
    assert result.strength == 1.0


def test_consecutive_positive_multiplier_applied():
    """Requirement 4.4: 3+ consecutive positive rates spaced <= 9h → 1.5x multiplier."""
    now = 1_000_000
    # 3 entries spaced 8 hours apart (28800s), all positive
    entries = [
        FundingRateEntry(timestamp=now - 0, rate=0.0003),
        FundingRateEntry(timestamp=now - 28_800, rate=0.0002),
        FundingRateEntry(timestamp=now - 57_600, rate=0.0004),
    ]
    result = analyze_funding_rate_positive(entries, eval_timestamp=now)
    # Base strength for rate=0.0003:
    # strength = (0.0003 - 0.0001) / (0.001 - 0.0001) = 0.0002 / 0.0009 ≈ 0.2222
    # With 1.5x: 0.2222 * 1.5 ≈ 0.3333
    base = (0.0003 - 0.0001) / (0.001 - 0.0001)
    expected = base * 1.5
    assert abs(result.strength - expected) < 1e-10
    assert result.metadata["consecutive_positive"] is True


def test_consecutive_multiplier_capped_at_one():
    """Requirement 4.4: multiplier result capped at 1.0."""
    now = 1_000_000
    # rate = 0.0008 → base strength = 0.7778, * 1.5 = 1.1667 → capped at 1.0
    entries = [
        FundingRateEntry(timestamp=now - 0, rate=0.0008),
        FundingRateEntry(timestamp=now - 28_800, rate=0.0002),
        FundingRateEntry(timestamp=now - 57_600, rate=0.0004),
    ]
    result = analyze_funding_rate_positive(entries, eval_timestamp=now)
    assert result.strength == 1.0
    assert result.metadata["consecutive_positive"] is True


def test_consecutive_not_applied_with_large_gaps():
    """Gaps > 9h between entries prevent consecutive multiplier."""
    now = 1_000_000
    # Entries spaced 10 hours apart (36000s > 32400s)
    entries = [
        FundingRateEntry(timestamp=now - 0, rate=0.0003),
        FundingRateEntry(timestamp=now - 36_000, rate=0.0002),
        FundingRateEntry(timestamp=now - 72_000, rate=0.0004),
    ]
    result = analyze_funding_rate_positive(entries, eval_timestamp=now)
    base = (0.0003 - 0.0001) / (0.001 - 0.0001)
    assert abs(result.strength - base) < 1e-10
    assert result.metadata["consecutive_positive"] is False


def test_consecutive_not_applied_with_negative_rate_in_chain():
    """A non-positive rate in the chain breaks the consecutive count."""
    now = 1_000_000
    entries = [
        FundingRateEntry(timestamp=now - 0, rate=0.0003),
        FundingRateEntry(timestamp=now - 28_800, rate=-0.0001),  # negative breaks chain
        FundingRateEntry(timestamp=now - 57_600, rate=0.0004),
    ]
    result = analyze_funding_rate_positive(entries, eval_timestamp=now)
    assert result.metadata["consecutive_positive"] is False


def test_most_recent_entry_selected_from_unordered_list():
    """The function finds the most recent entry regardless of list order."""
    now = 1_000_000
    entries = [
        FundingRateEntry(timestamp=now - 57_600, rate=0.0004),
        FundingRateEntry(timestamp=now - 100, rate=0.0005),  # most recent
        FundingRateEntry(timestamp=now - 28_800, rate=0.0002),
    ]
    result = analyze_funding_rate_positive(entries, eval_timestamp=now)
    # Should use rate=0.0005 (most recent)
    # All 3 entries are positive and spaced <= 9h apart, so consecutive multiplier applies
    base = (0.0005 - 0.0001) / (0.001 - 0.0001)
    expected = min(1.0, base * 1.5)  # consecutive multiplier
    assert abs(result.strength - expected) < 1e-10


def test_single_entry_no_consecutive():
    """Single entry cannot trigger consecutive multiplier."""
    now = 1_000_000
    entries = [FundingRateEntry(timestamp=now - 100, rate=0.0005)]
    result = analyze_funding_rate_positive(entries, eval_timestamp=now)
    base = (0.0005 - 0.0001) / (0.001 - 0.0001)
    assert abs(result.strength - base) < 1e-10
    assert result.metadata["consecutive_positive"] is False


def test_zero_rate_in_chain_breaks_consecutive():
    """A zero rate (rate <= 0) breaks the consecutive positive chain."""
    now = 1_000_000
    entries = [
        FundingRateEntry(timestamp=now - 0, rate=0.0003),
        FundingRateEntry(timestamp=now - 28_800, rate=0.0),  # zero breaks chain
        FundingRateEntry(timestamp=now - 57_600, rate=0.0004),
    ]
    result = analyze_funding_rate_positive(entries, eval_timestamp=now)
    assert result.metadata["consecutive_positive"] is False
