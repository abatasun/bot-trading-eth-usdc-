"""Signal analyzers - pure functions, no I/O.

Each analyzer accepts data as arguments and returns a SignalResult.
Data fetching is handled by the existing fetchers in src/bottom_detector/fetchers/.

Analyzers:
- rsi_overbought      : RSI overbought multi-timeframe detection
- ema_overextension   : Price overextension above EMA50
- funding_positive    : Funding rate positive extreme (overleveraged longs)
- bearish_divergence  : Bearish divergence (price higher high + RSI lower high)
- bollinger_band      : Bollinger Band upper breach
"""
