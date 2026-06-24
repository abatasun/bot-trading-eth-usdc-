"""Analyzer for asset rotation bot — PURE FUNCTIONS, NO I/O.

Computes composite strength scores for each asset based on:
- RSI Momentum (weight 0.25)
- EMA Slope (weight 0.25)
- N-Day Return (weight 0.25)
- Volatility-Adjusted Return (weight 0.25)
"""

from __future__ import annotations

import numpy as np

from .config import ARConfig
from .models import AssetStrength


def _compute_rsi(prices: np.ndarray, period: int = 14) -> float:
    """Compute RSI using Wilder smoothing.

    Parameters
    ----------
    prices : np.ndarray
        Array of close prices.
    period : int
        RSI period (default 14).

    Returns
    -------
    float
        RSI value between 0 and 100.
    """
    deltas = np.diff(prices)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)

    # Wilder smoothing: use expanding mean for first value
    avg_gain = np.mean(gains[:period])
    avg_loss = np.mean(losses[:period])

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def _compute_ema(prices: np.ndarray, period: int) -> np.ndarray:
    """Compute EMA array using Wilder-like smoothing factor.

    Parameters
    ----------
    prices : np.ndarray
        Array of close prices.
    period : int
        EMA period.

    Returns
    -------
    np.ndarray
        EMA values with same length as input.
    """
    ema = np.empty_like(prices)
    ema[0] = prices[0]
    multiplier = 2.0 / (period + 1)
    for i in range(1, len(prices)):
        ema[i] = (prices[i] - ema[i - 1]) * multiplier + ema[i - 1]
    return ema


def _compute_atr(
    highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, period: int = 14
) -> float:
    """Compute ATR (Average True Range).

    Parameters
    ----------
    highs, lows, closes : np.ndarray
        OHLC price arrays.
    period : int
        ATR period.

    Returns
    -------
    float
        ATR value.
    """
    tr = np.maximum(
        highs[1:] - lows[1:],
        np.maximum(
            np.abs(highs[1:] - closes[:-1]),
            np.abs(lows[1:] - closes[:-1]),
        ),
    )
    return float(np.mean(tr[-period:]))


def _normalize_cross_asset(values: dict[str, float]) -> dict[str, float]:
    """Normalize values across all assets using min-max scaling.

    Parameters
    ----------
    values : dict[str, float]
        Raw values keyed by symbol.

    Returns
    -------
    dict[str, float]
        Normalized values in [0, 1].
    """
    raw = np.array(list(values.values()))
    min_val = np.min(raw)
    max_val = np.max(raw)
    if max_val - min_val < 1e-9:
        return {sym: 0.5 for sym in values}
    return {
        sym: float((val - min_val) / (max_val - min_val))
        for sym, val in values.items()
    }


def analyze_all(
    candles_by_asset: dict[str, list[dict]],
    config: ARConfig,
) -> dict[str, AssetStrength]:
    """Analyze all assets and compute composite strength scores.

    Parameters
    ----------
    candles_by_asset : dict[str, list[dict]]
        Candles keyed by symbol. Each candle dict has: timestamp, open, high, low, close, volume.
    config : ARConfig
        Configuration object.

    Returns
    -------
    dict[str, AssetStrength]
        AssetStrength objects keyed by symbol.
    """
    raw_rsi: dict[str, float] = {}
    raw_ema_slope: dict[str, float] = {}
    raw_nday_return: dict[str, float] = {}
    raw_vol_adj: dict[str, float] = {}

    results: dict[str, AssetStrength] = {}

    for symbol, candles in candles_by_asset.items():
        if candles is None or len(candles) < config.lookback_bars:
            continue

        close = np.array([c["close"] for c in candles])
        high = np.array([c["high"] for c in candles])
        low = np.array([c["low"] for c in candles])

        # Latest price
        price = float(close[-1])
        timestamp = int(candles[-1]["timestamp"])

        # 1. RSI (raw score 0-100, we'll clamp to 0-1 after)
        rsi_raw = _compute_rsi(close, config.rsi_period)
        # Score = clamp((rsi - 40) / 40, 0, 1)
        rsi_score = float(np.clip((rsi_raw - 40) / 40, 0, 1))
        raw_rsi[symbol] = rsi_score

        # 2. EMA Slope: (ema50[-1] - ema50[-20]) / ema50[-20] * 100
        ema_arr = _compute_ema(close, config.ema_period)
        ema_slope_raw = (ema_arr[-1] - ema_arr[-20]) / ema_arr[-20] * 100
        raw_ema_slope[symbol] = float(ema_slope_raw)

        # 3. N-Day Return: (close[-1] - close[-48]) / close[-48] * 100
        if len(close) >= config.nday_lookback + 1:
            nday_return_raw = (close[-1] - close[-config.nday_lookback]) / close[-config.nday_lookback] * 100
        else:
            nday_return_raw = 0.0
        raw_nday_return[symbol] = float(nday_return_raw)

        # 4. Volatility-Adjusted Return: return / (atr_ratio + 0.001)
        atr_val = _compute_atr(high, low, close, config.atr_period)
        atr_ratio = atr_val / price if price > 0 else 0.0
        vol_adj_raw = nday_return_raw / (atr_ratio + 0.001)
        raw_vol_adj[symbol] = float(vol_adj_raw)

        results[symbol] = AssetStrength(
            symbol=symbol,
            composite_score=0.0,  # will be filled after normalization
            rank=0,
            signals={},
            price=price,
            timestamp=timestamp,
        )

    # Normalize scores cross-asset
    norm_rsi = _normalize_cross_asset(raw_rsi)
    norm_ema = _normalize_cross_asset(raw_ema_slope)
    norm_nday = _normalize_cross_asset(raw_nday_return)
    norm_vol = _normalize_cross_asset(raw_vol_adj)

    # Compute composite scores
    for symbol in results:
        rsi_s = norm_rsi.get(symbol, 0.5)
        ema_s = norm_ema.get(symbol, 0.5)
        nday_s = norm_nday.get(symbol, 0.5)
        vol_s = norm_vol.get(symbol, 0.5)

        composite = 0.25 * rsi_s + 0.25 * ema_s + 0.25 * nday_s + 0.25 * vol_s

        results[symbol].composite_score = composite
        results[symbol].signals = {
            "rsi": rsi_s,
            "ema_slope": ema_s,
            "nday_return": nday_s,
            "vol_adj": vol_s,
        }

    # Assign ranks (1 = best)
    sorted_symbols = sorted(
        results.keys(), key=lambda s: results[s].composite_score, reverse=True
    )
    for rank, symbol in enumerate(sorted_symbols, start=1):
        results[symbol].rank = rank

    return results