"""Signal analyzers — pure functions, no I/O.

Each analyzer accepts data as arguments and returns a SignalResult.
Data fetching is handled by the fetchers layer.

Analyzers:
- volume          : Accumulation volume detection
- mtf_rsi         : Multi-timeframe RSI divergence confluence
- funding         : Funding rate extreme detection
- exchange_flow   : Exchange net outflow detection
"""
