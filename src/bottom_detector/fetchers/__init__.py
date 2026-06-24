"""Data fetchers — I/O layer for external signal data.

Fetchers handle network requests, caching, and fallback logic.
They return raw data structures that are passed to the pure-function analyzers.

Fetchers:
- funding_rate    : Binance/Bybit perpetual funding rate data
- exchange_flow   : On-chain analytics API (configurable endpoint)
- binance_candles : Binance spot 4H OHLCV klines for any symbol
"""
