"""Data models for the Macro Bottom Detector.

Defines dataclasses for per-asset state, signal results, confluence results,
and evaluation results.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class MacroSignalResult:
    """Result from a single macro signal analyzer.

    Attributes
    ----------
    signal_type : str
        Identifier for the signal (e.g. "ma200_distance", "weekly_rsi").
    strength : float
        Signal strength in the range [0.0, 1.0].
    available : bool
        True if the signal could be computed from available data.
    metadata : dict
        Signal-specific details (e.g. computed RSI value, MA200 distance).
    """

    signal_type: str
    strength: float
    available: bool
    metadata: dict = field(default_factory=dict)


@dataclass
class MacroConfluenceResult:
    """Result of the weighted confluence scoring across all macro signals.

    Attributes
    ----------
    score : float
        Weighted confluence score in the range [0.0, 1.0].
    status : str
        "ok" if at least one signal was available, "no_data" otherwise.
    signal_strengths : dict[str, float]
        Per-signal strength values.
    signal_available : dict[str, bool]
        Per-signal availability flags.
    effective_weights : dict[str, float]
        Normalized weights used in the scoring (only available signals).
    """

    score: float
    status: str
    signal_strengths: dict[str, float]
    signal_available: dict[str, bool]
    effective_weights: dict[str, float]


@dataclass
class MacroState:
    """Per-asset macro detector state, persisted to JSON.

    Tracks the last evaluation timestamp, confluence score, signal availability,
    signal strengths, last alert timestamp, and whether the asset is currently
    in a macro bottom state.
    """

    last_eval_ts: int | None = None
    score: float = 0.0
    signal_available: dict[str, bool] = field(default_factory=dict)
    signal_strengths: dict[str, float] = field(default_factory=dict)
    last_alert_ts: int | None = None
    is_macro_bottom: bool = False


@dataclass
class AssetMacroResult:
    """Result of evaluating a single asset for macro bottom conditions.

    Attributes
    ----------
    symbol : str
        The asset symbol (e.g. "ETH", "BTC").
    result : MacroConfluenceResult | None
        The confluence result if evaluation succeeded, None on failure.
    error : str | None
        Error message if evaluation failed, None on success.
    """

    symbol: str
    result: MacroConfluenceResult | None
    error: str | None = None

    @property
    def success(self) -> bool:
        """True if the evaluation produced a result without error."""
        return self.result is not None
