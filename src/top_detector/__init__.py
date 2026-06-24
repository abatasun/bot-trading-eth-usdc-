"""Altcoin Top Detector: confluence-based overbought/overextended signal system.

Combines five orthogonal market signals — RSI overbought multi-timeframe,
EMA overextension, funding rate positive extreme, bearish divergence, and
Bollinger Band upper breach — into a single probability score (0.0-1.0).
When the score exceeds a configurable threshold, the detector sends Telegram
alerts recommending "POTENTIAL TOP" action (take profit / reduce position).

Sub-modules:

- ``models``         : Core data models (TopDetectorState, TopScorerConfig, ConfluenceResult)
- ``config``         : TopDetectorSettings (pydantic-settings, TOP_ prefix)
- ``analyzers/``     : Pure-function signal analyzers
- ``scorer``         : Confluence scoring (weighted average of available signals)
- ``state_store``    : Atomic JSON state persistence per-asset
- ``detector``       : TopDetector orchestrator
- ``notifier``       : Telegram notification with per-asset dedup

CLI entry point: ``src.top_detector_cli``
"""
