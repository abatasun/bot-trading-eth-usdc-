"""Macro Bottom Detector: daily macro-scale bottom detection across multiple assets.

Evaluates 11 cryptocurrency assets using five orthogonal macro indicators —
MA200 distance, weekly RSI extremes, volatility compression, long-term funding
rate trends, and ATH drawdown — once per day at 00:00 UTC. A weighted
confluence score determines whether a macro bottom alert is warranted, with a
30-day cooldown per asset to prevent alert fatigue.

Sub-modules:

- ``config``         : MacroConfig (pydantic-settings, MACRO_ prefix)
- ``models``         : MacroState, MacroSignalResult, MacroConfluenceResult, AssetMacroResult
- ``analyzers/``     : Pure-function signal analyzers (ma200_distance, weekly_rsi,
                       volatility_compression, funding_trend, ath_drawdown)
- ``scorer``         : MacroConfluenceScorer (weighted average of available signals)
- ``state_store``    : Per-asset atomic JSON state persistence
- ``detector``       : MacroDetector orchestrator
- ``notifier``       : Telegram macro alert notifications

CLI entry point: ``src.bottom_detector_cli`` with ``--macro`` flag
"""

from src.macro_bottom_detector.config import MacroConfig
from src.macro_bottom_detector.models import (
    AssetMacroResult,
    MacroConfluenceResult,
    MacroSignalResult,
    MacroState,
)
from src.macro_bottom_detector.notifier import MacroNotifier
from src.macro_bottom_detector.scorer import compute_macro_confluence

__all__: list[str] = [
    "MacroConfig",
    "MacroNotifier",
    "AssetMacroResult",
    "MacroConfluenceResult",
    "MacroSignalResult",
    "MacroState",
    "compute_macro_confluence",
]
