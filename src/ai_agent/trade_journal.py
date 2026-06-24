"""Trade Journal for the Trading Decision Agent.

Append-only CSV logger for decision tracking and performance analysis.
Uses atomic writes (write to temp file → rename) to prevent corruption.

Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7
"""

from __future__ import annotations

import csv
import os
import tempfile
import time
from pathlib import Path
from typing import Optional

from src.ai_agent.models import (
    DecisionOutput,
    PerformanceSummary,
    SignalBundle,
    SignalDirection,
    TradeAction,
    TradeOutcome,
)


# CSV column definitions
DECISION_COLUMNS = [
    "decision_id",
    "timestamp",
    "action",
    "composite_score",
    "confidence",
    "recommended_size",
    "recommended_size_usd",
    "reasoning",
    "signal_sources",
    "signal_directions",
    "signal_strengths",
]

OUTCOME_COLUMNS = [
    "decision_id",
    "outcome_timestamp",
    "price_at_decision",
    "price_after_24h",
    "pct_change",
    "unrealized_pnl_usd",
    "profitable",
]


class TradeJournal:
    """Track decisions and outcomes for performance learning.

    Maintains two CSV files:
    - decisions CSV: records every decision with signal context
    - outcomes CSV: records 24h outcomes linked by decision_id

    Uses atomic writes (write to temp → os.rename) to prevent corruption.
    """

    def __init__(self, path: Path = Path("logs/trade_journal.csv")):
        """Initialize the trade journal.

        Args:
            path: Path to the decisions CSV file. Outcomes are stored
                  at the same location with '_outcomes' suffix.
        """
        self._decisions_path = Path(path)
        self._outcomes_path = self._decisions_path.parent / (
            self._decisions_path.stem + "_outcomes.csv"
        )
        self._ensure_files()

    def _ensure_files(self) -> None:
        """Create CSV files with headers if they don't exist."""
        self._decisions_path.parent.mkdir(parents=True, exist_ok=True)

        if not self._decisions_path.exists():
            self._write_atomic(
                self._decisions_path,
                [DECISION_COLUMNS],
            )

        if not self._outcomes_path.exists():
            self._write_atomic(
                self._outcomes_path,
                [OUTCOME_COLUMNS],
            )

    def _write_atomic(self, path: Path, rows: list[list]) -> None:
        """Write rows to a CSV file atomically.

        Writes to a temp file in the same directory, then renames
        to the target path to prevent corruption on crash.
        """
        dir_path = path.parent
        dir_path.mkdir(parents=True, exist_ok=True)

        fd, tmp_path = tempfile.mkstemp(
            suffix=".tmp", prefix=path.stem + "_", dir=str(dir_path)
        )
        try:
            with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerows(rows)
            os.replace(tmp_path, str(path))
        except Exception:
            # Clean up temp file on failure
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise

    def _append_atomic(self, path: Path, row: list) -> None:
        """Append a single row to a CSV file atomically.

        Reads existing content, appends the new row, then writes
        atomically to prevent corruption.
        """
        existing_rows = self._read_csv(path)
        existing_rows.append(row)
        self._write_atomic(path, existing_rows)

    def _read_csv(self, path: Path) -> list[list]:
        """Read all rows from a CSV file."""
        if not path.exists():
            return []
        with open(path, "r", newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            return list(reader)

    def record_decision(
        self, decision: DecisionOutput, signals: SignalBundle
    ) -> str:
        """Record a new decision with signal context.

        Args:
            decision: The decision output to record.
            signals: The signal bundle that produced this decision.

        Returns:
            The unique decision_id for later outcome linking.
        """
        # Extract signal info
        sources = []
        directions = []
        strengths = []
        for source_id, signal in signals.signals.items():
            sources.append(source_id)
            directions.append(signal.direction.value)
            strengths.append(f"{signal.strength:.4f}")

        row = [
            decision.decision_id,
            str(decision.timestamp),
            decision.action.value,
            f"{decision.composite_score:.6f}",
            f"{decision.confidence:.6f}",
            f"{decision.recommended_size:.4f}",
            f"{decision.recommended_size_usd:.2f}",
            decision.reasoning,
            "|".join(sources),
            "|".join(directions),
            "|".join(strengths),
        ]

        self._append_atomic(self._decisions_path, row)
        return decision.decision_id

    def record_outcome(self, decision_id: str, outcome: TradeOutcome) -> None:
        """Record 24h outcome for a previous decision.

        Args:
            decision_id: The decision_id to link this outcome to.
            outcome: The trade outcome data.
        """
        row = [
            decision_id,
            str(int(time.time())),
            f"{outcome.price_at_decision:.2f}",
            f"{outcome.price_after_24h:.2f}",
            f"{outcome.pct_change:.6f}",
            f"{outcome.unrealized_pnl_usd:.2f}",
            str(outcome.profitable),
        ]

        self._append_atomic(self._outcomes_path, row)

    def get_hit_rate(self, source: str, window_days: int = 30) -> Optional[float]:
        """Calculate rolling hit rate for a signal source.

        Counts profitable decisions where the given source was bullish
        (for buys) or bearish (for sells) within the time window.

        Args:
            source: The signal source identifier (e.g., "regime_detector").
            window_days: Number of days to look back (default 30).

        Returns:
            Hit rate as a float (0.0 to 1.0), or None if no qualifying
            decisions exist in the window.
        """
        decisions = self._read_csv(self._decisions_path)
        outcomes = self._read_csv(self._outcomes_path)

        if len(decisions) <= 1 or len(outcomes) <= 1:
            return None

        # Build outcome lookup by decision_id
        outcome_map: dict[str, bool] = {}
        for row in outcomes[1:]:  # skip header
            if len(row) >= 7:
                did = row[0]
                profitable = row[6] == "True"
                outcome_map[did] = profitable

        # Calculate cutoff timestamp
        cutoff_ts = int(time.time()) - (window_days * 86400)

        total = 0
        profitable_count = 0

        for row in decisions[1:]:  # skip header
            if len(row) < 11:
                continue

            decision_id = row[0]
            timestamp = int(row[1])
            action = row[2]

            # Skip if outside window
            if timestamp < cutoff_ts:
                continue

            # Skip hold decisions
            if action == TradeAction.HOLD.value:
                continue

            # Check if this source was in the signals
            sources_str = row[8]
            directions_str = row[9]

            sources_list = sources_str.split("|") if sources_str else []
            directions_list = directions_str.split("|") if directions_str else []

            if source not in sources_list:
                continue

            source_idx = sources_list.index(source)
            if source_idx >= len(directions_list):
                continue

            source_direction = directions_list[source_idx]

            # Check if source agreed with the action
            # For buys: source should be bullish
            # For sells: source should be bearish
            source_agreed = False
            if action == TradeAction.BUY.value and source_direction == SignalDirection.BULLISH.value:
                source_agreed = True
            elif action == TradeAction.SELL.value and source_direction == SignalDirection.BEARISH.value:
                source_agreed = True

            if not source_agreed:
                continue

            # Check if we have an outcome for this decision
            if decision_id not in outcome_map:
                continue

            total += 1
            if outcome_map[decision_id]:
                profitable_count += 1

        if total == 0:
            return None

        return profitable_count / total

    def get_performance_summary(self) -> PerformanceSummary:
        """Get overall performance metrics.

        Returns:
            PerformanceSummary with total decisions, action counts,
            hit rates, confidence analysis, and best/worst sources.
        """
        decisions = self._read_csv(self._decisions_path)
        outcomes = self._read_csv(self._outcomes_path)

        # Build outcome lookup
        outcome_map: dict[str, bool] = {}
        for row in outcomes[1:]:  # skip header
            if len(row) >= 7:
                outcome_map[row[0]] = row[6] == "True"

        total_decisions = 0
        buy_count = 0
        sell_count = 0
        hold_count = 0
        winners_confidence: list[float] = []
        losers_confidence: list[float] = []

        # Track per-source stats
        source_total: dict[str, int] = {}
        source_profitable: dict[str, int] = {}

        for row in decisions[1:]:  # skip header
            if len(row) < 11:
                continue

            total_decisions += 1
            decision_id = row[0]
            action = row[2]
            confidence = float(row[4])

            if action == TradeAction.BUY.value:
                buy_count += 1
            elif action == TradeAction.SELL.value:
                sell_count += 1
            else:
                hold_count += 1

            # Skip hold for outcome analysis
            if action == TradeAction.HOLD.value:
                continue

            # Track confidence for winners/losers
            if decision_id in outcome_map:
                if outcome_map[decision_id]:
                    winners_confidence.append(confidence)
                else:
                    losers_confidence.append(confidence)

            # Track per-source hit rates
            sources_str = row[8]
            directions_str = row[9]
            sources_list = sources_str.split("|") if sources_str else []
            directions_list = directions_str.split("|") if directions_str else []

            for i, src in enumerate(sources_list):
                if i >= len(directions_list):
                    break

                direction = directions_list[i]

                # Check if source agreed with action
                agreed = False
                if action == TradeAction.BUY.value and direction == SignalDirection.BULLISH.value:
                    agreed = True
                elif action == TradeAction.SELL.value and direction == SignalDirection.BEARISH.value:
                    agreed = True

                if not agreed:
                    continue

                if decision_id in outcome_map:
                    source_total[src] = source_total.get(src, 0) + 1
                    if outcome_map[decision_id]:
                        source_profitable[src] = source_profitable.get(src, 0) + 1

        # Calculate overall hit rate
        total_with_outcomes = len(winners_confidence) + len(losers_confidence)
        overall_hit_rate = (
            len(winners_confidence) / total_with_outcomes
            if total_with_outcomes > 0
            else 0.0
        )

        # Calculate per-source hit rates
        hit_rate_per_source: dict[str, float] = {}
        for src, total in source_total.items():
            if total > 0:
                hit_rate_per_source[src] = source_profitable.get(src, 0) / total
            else:
                hit_rate_per_source[src] = 0.0

        # Average confidence
        avg_confidence_winners = (
            sum(winners_confidence) / len(winners_confidence)
            if winners_confidence
            else 0.0
        )
        avg_confidence_losers = (
            sum(losers_confidence) / len(losers_confidence)
            if losers_confidence
            else 0.0
        )

        # Best/worst source
        best_source = ""
        worst_source = ""
        if hit_rate_per_source:
            best_source = max(hit_rate_per_source, key=hit_rate_per_source.get)  # type: ignore
            worst_source = min(hit_rate_per_source, key=hit_rate_per_source.get)  # type: ignore

        return PerformanceSummary(
            total_decisions=total_decisions,
            buy_count=buy_count,
            sell_count=sell_count,
            hold_count=hold_count,
            overall_hit_rate=overall_hit_rate,
            hit_rate_per_source=hit_rate_per_source,
            avg_confidence_winners=avg_confidence_winners,
            avg_confidence_losers=avg_confidence_losers,
            best_source=best_source,
            worst_source=worst_source,
        )
