"""Unit tests for TradeJournal.

Tests cover:
- Decision recording with signal context
- Outcome recording linked by decision_id
- Hit rate calculation per source within rolling window
- Performance summary generation
- Atomic write behavior (temp file → rename)
- Edge cases: empty journal, no outcomes, single decision
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from src.ai_agent.models import (
    DecisionOutput,
    NormalizedSignal,
    PerformanceSummary,
    SignalBundle,
    SignalDirection,
    TradeAction,
    TradeOutcome,
)
from src.ai_agent.trade_journal import TradeJournal


# ─── Helpers ──────────────────────────────────────────────────────────────────


def _make_decision(
    action: TradeAction = TradeAction.BUY,
    confidence: float = 0.75,
    composite_score: float = 0.75,
    decision_id: str = "test-001",
    timestamp: int | None = None,
) -> DecisionOutput:
    return DecisionOutput(
        action=action,
        confidence=confidence,
        composite_score=composite_score,
        recommended_size=15.0,
        recommended_size_usd=150.0,
        reasoning="Test decision",
        timestamp=timestamp or int(time.time()),
        decision_id=decision_id,
    )


def _make_signal(
    source: str,
    direction: SignalDirection = SignalDirection.BULLISH,
    strength: float = 0.8,
) -> NormalizedSignal:
    return NormalizedSignal(
        source=source,
        direction=direction,
        strength=strength,
        timeframe="1h",
        timestamp=int(time.time()),
    )


def _make_bundle(signals: list[NormalizedSignal]) -> SignalBundle:
    return SignalBundle(
        signals={s.source: s for s in signals},
        collected_at=int(time.time()),
    )


def _make_outcome(
    decision_id: str,
    profitable: bool = True,
    price_at_decision: float = 2000.0,
    price_after_24h: float = 2100.0,
) -> TradeOutcome:
    pct_change = (price_after_24h - price_at_decision) / price_at_decision
    return TradeOutcome(
        decision_id=decision_id,
        price_at_decision=price_at_decision,
        price_after_24h=price_after_24h,
        pct_change=pct_change,
        unrealized_pnl_usd=(price_after_24h - price_at_decision) * 0.1,
        profitable=profitable,
    )


# ─── Tests: File creation ────────────────────────────────────────────────────


def test_creates_csv_files_on_init(tmp_path: Path):
    """Journal creates decisions and outcomes CSV files on init."""
    csv_path = tmp_path / "journal.csv"
    journal = TradeJournal(path=csv_path)

    assert csv_path.exists()
    outcomes_path = tmp_path / "journal_outcomes.csv"
    assert outcomes_path.exists()


def test_creates_parent_directories(tmp_path: Path):
    """Journal creates parent directories if they don't exist."""
    csv_path = tmp_path / "nested" / "dir" / "journal.csv"
    journal = TradeJournal(path=csv_path)

    assert csv_path.exists()


def test_does_not_overwrite_existing_files(tmp_path: Path):
    """Journal does not overwrite existing CSV files on init."""
    csv_path = tmp_path / "journal.csv"
    journal = TradeJournal(path=csv_path)

    # Record a decision
    decision = _make_decision()
    signals = _make_bundle([_make_signal("regime_detector")])
    journal.record_decision(decision, signals)

    # Re-init should not wipe data
    journal2 = TradeJournal(path=csv_path)
    rows = journal2._read_csv(csv_path)
    assert len(rows) == 2  # header + 1 decision


# ─── Tests: record_decision ──────────────────────────────────────────────────


def test_record_decision_returns_decision_id(tmp_path: Path):
    """record_decision returns the decision_id."""
    journal = TradeJournal(path=tmp_path / "journal.csv")
    decision = _make_decision(decision_id="abc-123")
    signals = _make_bundle([_make_signal("regime_detector")])

    result = journal.record_decision(decision, signals)

    assert result == "abc-123"


def test_record_decision_appends_row(tmp_path: Path):
    """record_decision appends a row to the decisions CSV."""
    csv_path = tmp_path / "journal.csv"
    journal = TradeJournal(path=csv_path)

    decision = _make_decision(decision_id="d-001")
    signals = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH, 0.9),
        _make_signal("rsi_divergence", SignalDirection.BEARISH, 0.6),
    ])

    journal.record_decision(decision, signals)

    rows = journal._read_csv(csv_path)
    assert len(rows) == 2  # header + 1 row
    data_row = rows[1]
    assert data_row[0] == "d-001"  # decision_id
    assert data_row[2] == "buy"  # action
    assert "regime_detector" in data_row[8]
    assert "rsi_divergence" in data_row[8]


def test_record_multiple_decisions(tmp_path: Path):
    """Multiple decisions are appended sequentially."""
    csv_path = tmp_path / "journal.csv"
    journal = TradeJournal(path=csv_path)

    for i in range(5):
        decision = _make_decision(decision_id=f"d-{i:03d}")
        signals = _make_bundle([_make_signal("regime_detector")])
        journal.record_decision(decision, signals)

    rows = journal._read_csv(csv_path)
    assert len(rows) == 6  # header + 5 rows


def test_record_decision_stores_signal_info(tmp_path: Path):
    """Decision record includes signal sources, directions, and strengths."""
    csv_path = tmp_path / "journal.csv"
    journal = TradeJournal(path=csv_path)

    decision = _make_decision(decision_id="d-sig")
    signals = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH, 0.85),
        _make_signal("ml_classifier", SignalDirection.BEARISH, 0.65),
    ])

    journal.record_decision(decision, signals)

    rows = journal._read_csv(csv_path)
    data_row = rows[1]
    sources = data_row[8].split("|")
    directions = data_row[9].split("|")
    strengths = data_row[10].split("|")

    assert "regime_detector" in sources
    assert "ml_classifier" in sources
    assert "bullish" in directions
    assert "bearish" in directions
    assert len(strengths) == 2


# ─── Tests: record_outcome ───────────────────────────────────────────────────


def test_record_outcome_appends_row(tmp_path: Path):
    """record_outcome appends a row to the outcomes CSV."""
    csv_path = tmp_path / "journal.csv"
    journal = TradeJournal(path=csv_path)

    outcome = _make_outcome("d-001", profitable=True)
    journal.record_outcome("d-001", outcome)

    outcomes_path = tmp_path / "journal_outcomes.csv"
    rows = journal._read_csv(outcomes_path)
    assert len(rows) == 2  # header + 1 row
    assert rows[1][0] == "d-001"
    assert rows[1][6] == "True"


def test_record_outcome_stores_price_data(tmp_path: Path):
    """Outcome record includes price and P&L data."""
    csv_path = tmp_path / "journal.csv"
    journal = TradeJournal(path=csv_path)

    outcome = _make_outcome(
        "d-002",
        profitable=False,
        price_at_decision=2500.0,
        price_after_24h=2400.0,
    )
    journal.record_outcome("d-002", outcome)

    outcomes_path = tmp_path / "journal_outcomes.csv"
    rows = journal._read_csv(outcomes_path)
    assert rows[1][2] == "2500.00"
    assert rows[1][3] == "2400.00"
    assert rows[1][6] == "False"


# ─── Tests: get_hit_rate ─────────────────────────────────────────────────────


def test_hit_rate_returns_none_when_empty(tmp_path: Path):
    """Hit rate returns None when no decisions exist."""
    journal = TradeJournal(path=tmp_path / "journal.csv")

    result = journal.get_hit_rate("regime_detector")

    assert result is None


def test_hit_rate_returns_none_when_no_outcomes(tmp_path: Path):
    """Hit rate returns None when decisions exist but no outcomes."""
    journal = TradeJournal(path=tmp_path / "journal.csv")

    decision = _make_decision(decision_id="d-001")
    signals = _make_bundle([_make_signal("regime_detector")])
    journal.record_decision(decision, signals)

    result = journal.get_hit_rate("regime_detector")

    assert result is None


def test_hit_rate_all_profitable(tmp_path: Path):
    """Hit rate is 1.0 when all qualifying decisions are profitable."""
    journal = TradeJournal(path=tmp_path / "journal.csv")

    for i in range(3):
        decision = _make_decision(
            decision_id=f"d-{i:03d}",
            action=TradeAction.BUY,
        )
        signals = _make_bundle([
            _make_signal("regime_detector", SignalDirection.BULLISH),
        ])
        journal.record_decision(decision, signals)
        journal.record_outcome(
            f"d-{i:03d}", _make_outcome(f"d-{i:03d}", profitable=True)
        )

    result = journal.get_hit_rate("regime_detector")

    assert result == pytest.approx(1.0)


def test_hit_rate_none_profitable(tmp_path: Path):
    """Hit rate is 0.0 when no qualifying decisions are profitable."""
    journal = TradeJournal(path=tmp_path / "journal.csv")

    for i in range(3):
        decision = _make_decision(
            decision_id=f"d-{i:03d}",
            action=TradeAction.BUY,
        )
        signals = _make_bundle([
            _make_signal("regime_detector", SignalDirection.BULLISH),
        ])
        journal.record_decision(decision, signals)
        journal.record_outcome(
            f"d-{i:03d}", _make_outcome(f"d-{i:03d}", profitable=False)
        )

    result = journal.get_hit_rate("regime_detector")

    assert result == pytest.approx(0.0)


def test_hit_rate_mixed_results(tmp_path: Path):
    """Hit rate correctly calculates mixed profitable/unprofitable."""
    journal = TradeJournal(path=tmp_path / "journal.csv")

    # 2 profitable, 1 unprofitable
    for i, profitable in enumerate([True, True, False]):
        decision = _make_decision(
            decision_id=f"d-{i:03d}",
            action=TradeAction.BUY,
        )
        signals = _make_bundle([
            _make_signal("regime_detector", SignalDirection.BULLISH),
        ])
        journal.record_decision(decision, signals)
        journal.record_outcome(
            f"d-{i:03d}", _make_outcome(f"d-{i:03d}", profitable=profitable)
        )

    result = journal.get_hit_rate("regime_detector")

    assert result == pytest.approx(2.0 / 3.0)


def test_hit_rate_ignores_hold_decisions(tmp_path: Path):
    """Hit rate ignores hold decisions."""
    journal = TradeJournal(path=tmp_path / "journal.csv")

    # Record a hold decision
    hold_decision = _make_decision(
        decision_id="d-hold",
        action=TradeAction.HOLD,
    )
    signals = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH),
    ])
    journal.record_decision(hold_decision, signals)
    journal.record_outcome("d-hold", _make_outcome("d-hold", profitable=True))

    # Record a buy decision
    buy_decision = _make_decision(
        decision_id="d-buy",
        action=TradeAction.BUY,
    )
    journal.record_decision(buy_decision, signals)
    journal.record_outcome("d-buy", _make_outcome("d-buy", profitable=True))

    result = journal.get_hit_rate("regime_detector")

    # Only the buy decision counts
    assert result == pytest.approx(1.0)


def test_hit_rate_sell_with_bearish_source(tmp_path: Path):
    """Hit rate counts sell decisions where source was bearish."""
    journal = TradeJournal(path=tmp_path / "journal.csv")

    decision = _make_decision(
        decision_id="d-sell",
        action=TradeAction.SELL,
        composite_score=-0.8,
    )
    signals = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BEARISH),
    ])
    journal.record_decision(decision, signals)
    journal.record_outcome("d-sell", _make_outcome("d-sell", profitable=True))

    result = journal.get_hit_rate("regime_detector")

    assert result == pytest.approx(1.0)


def test_hit_rate_ignores_source_not_agreeing(tmp_path: Path):
    """Hit rate ignores decisions where source didn't agree with action."""
    journal = TradeJournal(path=tmp_path / "journal.csv")

    # Buy decision but regime_detector was bearish (disagreed)
    decision = _make_decision(
        decision_id="d-disagree",
        action=TradeAction.BUY,
    )
    signals = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BEARISH),
    ])
    journal.record_decision(decision, signals)
    journal.record_outcome(
        "d-disagree", _make_outcome("d-disagree", profitable=True)
    )

    result = journal.get_hit_rate("regime_detector")

    # Source didn't agree with action, so not counted
    assert result is None


def test_hit_rate_respects_window(tmp_path: Path):
    """Hit rate only considers decisions within the time window."""
    journal = TradeJournal(path=tmp_path / "journal.csv")

    now = int(time.time())

    # Old decision (40 days ago) - outside 30-day window
    old_decision = _make_decision(
        decision_id="d-old",
        action=TradeAction.BUY,
        timestamp=now - (40 * 86400),
    )
    signals = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH),
    ])
    journal.record_decision(old_decision, signals)
    journal.record_outcome("d-old", _make_outcome("d-old", profitable=False))

    # Recent decision (5 days ago) - inside window
    recent_decision = _make_decision(
        decision_id="d-recent",
        action=TradeAction.BUY,
        timestamp=now - (5 * 86400),
    )
    journal.record_decision(recent_decision, signals)
    journal.record_outcome("d-recent", _make_outcome("d-recent", profitable=True))

    result = journal.get_hit_rate("regime_detector", window_days=30)

    # Only the recent decision counts
    assert result == pytest.approx(1.0)


def test_hit_rate_unknown_source_returns_none(tmp_path: Path):
    """Hit rate returns None for a source not present in any decision."""
    journal = TradeJournal(path=tmp_path / "journal.csv")

    decision = _make_decision(decision_id="d-001", action=TradeAction.BUY)
    signals = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH),
    ])
    journal.record_decision(decision, signals)
    journal.record_outcome("d-001", _make_outcome("d-001", profitable=True))

    result = journal.get_hit_rate("nonexistent_source")

    assert result is None


# ─── Tests: get_performance_summary ──────────────────────────────────────────


def test_performance_summary_empty_journal(tmp_path: Path):
    """Performance summary with empty journal returns zeros."""
    journal = TradeJournal(path=tmp_path / "journal.csv")

    summary = journal.get_performance_summary()

    assert summary.total_decisions == 0
    assert summary.buy_count == 0
    assert summary.sell_count == 0
    assert summary.hold_count == 0
    assert summary.overall_hit_rate == 0.0
    assert summary.hit_rate_per_source == {}
    assert summary.best_source == ""
    assert summary.worst_source == ""


def test_performance_summary_counts_actions(tmp_path: Path):
    """Performance summary correctly counts buy/sell/hold."""
    journal = TradeJournal(path=tmp_path / "journal.csv")
    signals = _make_bundle([_make_signal("regime_detector")])

    # 2 buys, 1 sell, 1 hold
    for i, action in enumerate([TradeAction.BUY, TradeAction.BUY, TradeAction.SELL, TradeAction.HOLD]):
        decision = _make_decision(decision_id=f"d-{i}", action=action)
        journal.record_decision(decision, signals)

    summary = journal.get_performance_summary()

    assert summary.total_decisions == 4
    assert summary.buy_count == 2
    assert summary.sell_count == 1
    assert summary.hold_count == 1


def test_performance_summary_overall_hit_rate(tmp_path: Path):
    """Performance summary calculates correct overall hit rate."""
    journal = TradeJournal(path=tmp_path / "journal.csv")
    signals = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH),
    ])

    # 3 buys: 2 profitable, 1 not
    for i, profitable in enumerate([True, True, False]):
        decision = _make_decision(decision_id=f"d-{i}", action=TradeAction.BUY)
        journal.record_decision(decision, signals)
        journal.record_outcome(f"d-{i}", _make_outcome(f"d-{i}", profitable=profitable))

    summary = journal.get_performance_summary()

    assert summary.overall_hit_rate == pytest.approx(2.0 / 3.0)


def test_performance_summary_per_source_hit_rate(tmp_path: Path):
    """Performance summary calculates per-source hit rates."""
    journal = TradeJournal(path=tmp_path / "journal.csv")

    # Decision with regime_detector bullish (profitable)
    d1 = _make_decision(decision_id="d-1", action=TradeAction.BUY)
    s1 = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH),
        _make_signal("rsi_divergence", SignalDirection.BULLISH),
    ])
    journal.record_decision(d1, s1)
    journal.record_outcome("d-1", _make_outcome("d-1", profitable=True))

    # Decision with regime_detector bullish (not profitable)
    d2 = _make_decision(decision_id="d-2", action=TradeAction.BUY)
    s2 = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH),
        _make_signal("rsi_divergence", SignalDirection.BULLISH),
    ])
    journal.record_decision(d2, s2)
    journal.record_outcome("d-2", _make_outcome("d-2", profitable=False))

    summary = journal.get_performance_summary()

    # Both sources: 1 profitable out of 2 = 0.5
    assert summary.hit_rate_per_source["regime_detector"] == pytest.approx(0.5)
    assert summary.hit_rate_per_source["rsi_divergence"] == pytest.approx(0.5)


def test_performance_summary_best_worst_source(tmp_path: Path):
    """Performance summary identifies best and worst sources."""
    journal = TradeJournal(path=tmp_path / "journal.csv")

    # Source A: 2/2 profitable = 100%
    for i in range(2):
        d = _make_decision(decision_id=f"d-a-{i}", action=TradeAction.BUY)
        s = _make_bundle([_make_signal("source_a", SignalDirection.BULLISH)])
        journal.record_decision(d, s)
        journal.record_outcome(f"d-a-{i}", _make_outcome(f"d-a-{i}", profitable=True))

    # Source B: 0/2 profitable = 0%
    for i in range(2):
        d = _make_decision(decision_id=f"d-b-{i}", action=TradeAction.BUY)
        s = _make_bundle([_make_signal("source_b", SignalDirection.BULLISH)])
        journal.record_decision(d, s)
        journal.record_outcome(f"d-b-{i}", _make_outcome(f"d-b-{i}", profitable=False))

    summary = journal.get_performance_summary()

    assert summary.best_source == "source_a"
    assert summary.worst_source == "source_b"


def test_performance_summary_confidence_analysis(tmp_path: Path):
    """Performance summary calculates avg confidence for winners/losers."""
    journal = TradeJournal(path=tmp_path / "journal.csv")
    signals = _make_bundle([
        _make_signal("regime_detector", SignalDirection.BULLISH),
    ])

    # Winner with confidence 0.9
    d1 = _make_decision(decision_id="d-win", action=TradeAction.BUY, confidence=0.9)
    journal.record_decision(d1, signals)
    journal.record_outcome("d-win", _make_outcome("d-win", profitable=True))

    # Loser with confidence 0.65
    d2 = _make_decision(decision_id="d-lose", action=TradeAction.BUY, confidence=0.65)
    journal.record_decision(d2, signals)
    journal.record_outcome("d-lose", _make_outcome("d-lose", profitable=False))

    summary = journal.get_performance_summary()

    assert summary.avg_confidence_winners == pytest.approx(0.9)
    assert summary.avg_confidence_losers == pytest.approx(0.65)


# ─── Tests: Atomic writes ────────────────────────────────────────────────────


def test_atomic_write_no_temp_files_left(tmp_path: Path):
    """Atomic writes don't leave temp files behind."""
    csv_path = tmp_path / "journal.csv"
    journal = TradeJournal(path=csv_path)

    decision = _make_decision(decision_id="d-001")
    signals = _make_bundle([_make_signal("regime_detector")])
    journal.record_decision(decision, signals)

    # Check no temp files remain
    files = list(tmp_path.iterdir())
    temp_files = [f for f in files if f.suffix == ".tmp"]
    assert len(temp_files) == 0


def test_atomic_write_file_is_valid_csv(tmp_path: Path):
    """After atomic write, file is valid CSV."""
    csv_path = tmp_path / "journal.csv"
    journal = TradeJournal(path=csv_path)

    decision = _make_decision(decision_id="d-001")
    signals = _make_bundle([_make_signal("regime_detector")])
    journal.record_decision(decision, signals)

    # Read back and verify it's valid CSV
    import csv as csv_mod

    with open(csv_path, "r", newline="", encoding="utf-8") as f:
        reader = csv_mod.reader(f)
        rows = list(reader)

    assert len(rows) == 2
    assert rows[0][0] == "decision_id"  # header
    assert rows[1][0] == "d-001"  # data
