"""Bridge: compute bottom confluence score from Candle objects.

Lightweight adapter between the swing accumulator (uses Candle dataclass)
and the bottom detector (uses list[dict]). Pure function, no I/O.

Enhanced version: also fetches funding rate from Binance Futures (free)
for a more complete bottom score.

Usage in swing policy:
    from src.bottom_detector.bridge import compute_bottom_score
    score = compute_bottom_score(candles_4h)  # returns 0.0-1.0
"""

from __future__ import annotations

import time
from typing import List, Optional

from src.bottom_detector.analyzers.mtf_rsi import analyze_mtf_rsi
from src.bottom_detector.analyzers.volume import analyze_volume
from src.bottom_detector.analyzers.funding import analyze_funding_rate
from src.bottom_detector.models import FundingRateEntry, ScorerConfig, SignalResult
from src.bottom_detector.scorer import compute_confluence
from src.models import Candle


def _candles_to_dicts(candles: List[Candle]) -> list:
    """Convert Candle dataclass list to list[dict] for analyzers."""
    return [
        {
            "open": c.open,
            "high": c.high,
            "low": c.low,
            "close": c.close,
            "volume": c.volume,
            "timestamp": c.ts,
        }
        for c in candles
    ]


def compute_bottom_score(
    candles_4h: List[Candle],
    *,
    eval_timestamp: Optional[int] = None,
    funding_rates: Optional[List[FundingRateEntry]] = None,
) -> float:
    """Compute bottom confluence score from 4H candles.

    Returns a score between 0.0 and 1.0:
    - 0.0 = no bottom signals
    - 0.5 = moderate bottom signals
    - 1.0 = strong bottom (all signals aligned)

    Uses volume, MTF RSI, and optionally funding rate analyzers.
    Exchange flow excluded (needs paid API).

    Args:
        candles_4h: 4H candles (need at least 50 for meaningful analysis)
        eval_timestamp: Unix timestamp for evaluation (default: now)
        funding_rates: Optional funding rate data for enhanced scoring

    Returns:
        Confluence score 0.0-1.0
    """
    if len(candles_4h) < 50:
        return 0.0

    if eval_timestamp is None:
        eval_timestamp = int(time.time())

    dicts = _candles_to_dicts(candles_4h)

    # Run volume analyzer
    volume_result = analyze_volume(
        dicts,
        volume_ma_period=20,
        price_range_period=90,
        volume_threshold=1.5,
        volume_max_ratio=5.0,
        price_percentile_max=20.0,
    )

    # Run MTF RSI analyzer
    mtf_rsi_result = analyze_mtf_rsi(
        dicts,
        eval_timestamp=eval_timestamp,
    )

    # Run funding rate analyzer if data available
    if funding_rates and len(funding_rates) >= 3:
        funding_result = analyze_funding_rate(
            funding_rates,
            eval_timestamp=eval_timestamp,
            threshold=-0.0001,  # negative funding = shorts paying longs = bearish
            extreme_rate=-0.0005,
            staleness_hours=24,
        )
    else:
        funding_result = SignalResult(
            signal_type="funding_rate",
            strength=0.0,
            available=False,
            status="unavailable",
            timestamp=eval_timestamp,
        )

    # Compute confluence
    signals = {
        "volume": volume_result,
        "mtf_rsi": mtf_rsi_result,
        "funding_rate": funding_result,
        "exchange_flow": SignalResult(
            signal_type="exchange_flow",
            strength=0.0,
            available=False,
            status="unavailable",
            timestamp=eval_timestamp,
        ),
    }

    config = ScorerConfig()
    result = compute_confluence(signals, config)
    return result.score


async def compute_bottom_score_with_funding(
    candles_4h: List[Candle],
) -> float:
    """Enhanced bottom score: includes live funding rate from Binance Futures.

    Async version that fetches funding rate data. Use in runner (async context).
    For backtest, use compute_bottom_score() without funding (sync).
    """
    import aiohttp

    eval_ts = int(time.time())
    funding_rates: List[FundingRateEntry] = []

    try:
        url = "https://fapi.binance.com/fapi/v1/fundingRate?symbol=ETHUSDT&limit=20"
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    for entry in data:
                        funding_rates.append(FundingRateEntry(
                            timestamp=int(entry["fundingTime"]) // 1000,
                            rate=float(entry["fundingRate"]),
                        ))
    except Exception:
        pass  # graceful: proceed without funding data

    return compute_bottom_score(
        candles_4h,
        eval_timestamp=eval_ts,
        funding_rates=funding_rates if funding_rates else None,
    )
