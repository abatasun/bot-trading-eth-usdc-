"""Liquidation Cascade Detector — detect mass liquidation events.

Detects when leveraged positions are being force-closed en masse,
which often creates a price bottom (capitulation → bounce).

Data sources (all free, no API key):
- Open Interest change (from OnchainSignals, already fetched)
- Funding rate flip
- Price drop speed
- Volume spike

Signals a cascade when multiple conditions align:
- OI drops > threshold in 1H
- Funding flips from positive to negative
- Price drops > threshold in 1H
- Volume spikes > threshold

Pure function — accepts pre-fetched data, no I/O.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import List, Optional

import numpy as np

from src.models import Candle

logger = logging.getLogger("data.liquidation_detector")


@dataclass
class LiquidationContext:
    """Result of liquidation cascade detection."""

    # Is a cascade happening right now?
    cascade_detected: bool = False
    cascade_score: float = 0.0  # 0-1, higher = stronger cascade

    # Individual signals
    oi_drop_pct: float = 0.0       # OI change in last 1H (negative = drop)
    funding_flip: bool = False      # funding went from + to -
    price_drop_1h_pct: float = 0.0  # price change in last 1H
    volume_spike: float = 0.0       # volume / MA ratio

    # Metadata
    timestamp: float = 0.0


def detect_liquidation_cascade(
    candles_1h: List[Candle],
    *,
    oi_change_1h_pct: float = 0.0,
    funding_rate: float = 0.0,
    prev_funding_rate: float = 0.0,
    oi_drop_threshold: float = -3.0,
    price_drop_threshold: float = -2.5,
    volume_spike_threshold: float = 2.5,
) -> LiquidationContext:
    """Detect if a liquidation cascade is occurring.

    Args:
        candles_1h: Recent 1H candles (need at least 25)
        oi_change_1h_pct: OI change in last 1H (from derivatives data)
        funding_rate: Current funding rate
        prev_funding_rate: Previous funding rate (for flip detection)
        oi_drop_threshold: OI drop % to consider significant (default -3%)
        price_drop_threshold: Price drop % in 1H to consider (default -2.5%)
        volume_spike_threshold: Volume/MA ratio threshold (default 2.5x)

    Returns:
        LiquidationContext with cascade detection results
    """
    ctx = LiquidationContext(timestamp=time.time())

    if len(candles_1h) < 25:
        return ctx

    closes = np.array([c.close for c in candles_1h], dtype=float)
    volumes = np.array([c.volume for c in candles_1h], dtype=float)

    # Price drop in last bar
    if len(closes) >= 2 and closes[-2] > 0:
        ctx.price_drop_1h_pct = (closes[-1] - closes[-2]) / closes[-2] * 100

    # Volume spike
    vol_ma = float(np.mean(volumes[-20:])) if len(volumes) >= 20 else float(np.mean(volumes))
    if vol_ma > 0:
        ctx.volume_spike = float(volumes[-1]) / vol_ma

    # OI drop
    ctx.oi_drop_pct = oi_change_1h_pct

    # Funding flip
    ctx.funding_flip = (prev_funding_rate > 0 and funding_rate < 0)

    # Score individual signals (0-1 each)
    scores = []

    # OI drop score
    if oi_change_1h_pct <= oi_drop_threshold:
        oi_score = min(1.0, abs(oi_change_1h_pct) / abs(oi_drop_threshold * 2))
        scores.append(oi_score)
    else:
        scores.append(0.0)

    # Price drop score
    if ctx.price_drop_1h_pct <= price_drop_threshold:
        price_score = min(1.0, abs(ctx.price_drop_1h_pct) / abs(price_drop_threshold * 2))
        scores.append(price_score)
    else:
        scores.append(0.0)

    # Volume spike score
    if ctx.volume_spike >= volume_spike_threshold:
        vol_score = min(1.0, (ctx.volume_spike - 1.0) / (volume_spike_threshold * 2 - 1.0))
        scores.append(vol_score)
    else:
        scores.append(0.0)

    # Funding flip score
    scores.append(1.0 if ctx.funding_flip else 0.0)

    # Composite cascade score (weighted)
    weights = [0.35, 0.30, 0.20, 0.15]  # OI, price, volume, funding
    ctx.cascade_score = sum(s * w for s, w in zip(scores, weights))

    # Cascade detected if score > 0.5 (at least 2 strong signals)
    ctx.cascade_detected = ctx.cascade_score >= 0.5

    if ctx.cascade_detected:
        logger.info(
            "LIQUIDATION CASCADE detected! score=%.2f | "
            "OI=%.1f%% price=%.1f%% vol=%.1fx funding_flip=%s",
            ctx.cascade_score, ctx.oi_drop_pct,
            ctx.price_drop_1h_pct, ctx.volume_spike, ctx.funding_flip,
        )

    return ctx
