"""Multi-Signal Bottom Detector: confluence-based buy signal system.

Combines four orthogonal market signals — volume accumulation, multi-timeframe
RSI divergence, funding rate extremes, and exchange outflows — into a single
probability score (0.0–1.0). When the score exceeds a configurable threshold,
the detector triggers buys through the existing accumulator_swing shallow-buy
mechanism.

Sub-modules:

- ``models``         : Core data models (SignalResult, ConfluenceResult, DetectorState)
- ``config``         : BottomDetectorSettings (pydantic-settings, BOTTOM_ prefix)
- ``analyzers/``     : Pure-function signal analyzers (volume, mtf_rsi, funding, exchange_flow)
- ``scorer``         : Confluence scoring (weighted average of available signals)
- ``serialization``  : JSON serialize/deserialize for ConfluenceResult
- ``fetchers/``      : Data fetching layer (funding rate, exchange flow)
- ``integration``    : SwingPolicyBridge — connects to accumulator_swing
- ``state_store``    : Atomic JSON state persistence
- ``detector``       : BottomDetector orchestrator
- ``notifier``       : Telegram notification logic

CLI entry point: ``src.bottom_detector_cli``
"""

# Lazy imports — modules created in parallel tasks (1.2, 1.3).
# These will resolve once models.py and config.py are implemented.

from src.bottom_detector.models import (
    ConfluenceResult,
    DetectorState,
    SignalResult,
)
from src.bottom_detector.config import BottomDetectorSettings
from src.bottom_detector.detector import BottomDetector

__all__ = [
    "BottomDetectorSettings",
    "SignalResult",
    "ConfluenceResult",
    "DetectorState",
    "BottomDetector",
]
