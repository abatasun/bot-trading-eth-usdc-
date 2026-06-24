"""Signal analyzers — pure functions, no I/O.

Each analyzer accepts data as arguments and returns a MacroSignalResult.
Data fetching is handled by the orchestrator layer.

Analyzers:
- ma200_distance          : MA200 distance signal (price below 200-day MA)
- weekly_rsi              : Weekly RSI extreme detection
- volatility_compression  : Historically low volatility detection
- funding_trend           : Sustained negative funding rate detection
- ath_drawdown            : All-time-high drawdown signal
"""

from src.macro_bottom_detector.analyzers.ath_drawdown import analyze_ath_drawdown
from src.macro_bottom_detector.analyzers.ma200_distance import analyze_ma200_distance

__all__ = [
    "analyze_ath_drawdown",
    "analyze_ma200_distance",
]
