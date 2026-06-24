"""Orderbook Imbalance Detector — detect bid/ask walls.

Fetches orderbook depth from Binance Futures (free, no API key)
and computes imbalance metrics:
- bid_ask_ratio: bid_volume / ask_volume (>1 = more buyers)
- imbalance: (bid - ask) / (bid + ask), range -1 to +1
- bid_wall_detected: True if large concentrated bid within 1% of price

Data source: Binance Futures public API
  GET /fapi/v1/depth?symbol=ETHUSDT&limit=20

Rate limit: very generous (2400 req/min).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Optional

import aiohttp

logger = logging.getLogger("data.orderbook_imbalance")

FAPI_DEPTH_URL = "https://fapi.binance.com/fapi/v1/depth"


@dataclass
class OrderbookContext:
    """Orderbook imbalance metrics."""

    # Core metrics
    bid_ask_ratio: float = 1.0      # bid_vol / ask_vol (>1 = bullish)
    imbalance: float = 0.0          # (bid-ask)/(bid+ask), -1 to +1
    bid_depth_usd: float = 0.0      # total USD on bid side (within 2%)
    ask_depth_usd: float = 0.0      # total USD on ask side (within 2%)

    # Wall detection
    bid_wall_detected: bool = False  # large concentrated bid
    ask_wall_detected: bool = False  # large concentrated ask
    wall_price: float = 0.0         # price level of detected wall

    # Metadata
    spread_pct: float = 0.0         # bid-ask spread %
    mid_price: float = 0.0
    timestamp: float = 0.0
    fetch_ok: bool = False
    error: str = ""


class OrderbookImbalanceDetector:
    """Fetch and analyze orderbook depth from Binance Futures.

    Args:
        symbol: Trading pair (default ETHUSDT)
        depth_limit: Number of price levels to fetch (5, 10, 20, 50, 100)
        wall_threshold_mult: Multiplier vs average level size to detect wall
        cache_ttl: Cache duration in seconds
    """

    def __init__(
        self,
        symbol: str = "ETHUSDT",
        depth_limit: int = 20,
        wall_threshold_mult: float = 3.0,
        cache_ttl: float = 15.0,
    ):
        self.symbol = symbol
        self.depth_limit = depth_limit
        self.wall_threshold_mult = wall_threshold_mult
        self.cache_ttl = cache_ttl
        self._cache: Optional[OrderbookContext] = None
        self._cache_ts: float = 0.0

    async def fetch(self) -> OrderbookContext:
        """Fetch orderbook and compute imbalance. Returns cached if fresh."""
        now = time.time()
        if self._cache and (now - self._cache_ts) < self.cache_ttl:
            return self._cache

        ctx = OrderbookContext(timestamp=now)

        try:
            url = f"{FAPI_DEPTH_URL}?symbol={self.symbol}&limit={self.depth_limit}"
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status != 200:
                        ctx.error = f"HTTP {resp.status}"
                        return ctx
                    data = await resp.json()

            bids = data.get("bids", [])  # [[price, qty], ...]
            asks = data.get("asks", [])

            if not bids or not asks:
                ctx.error = "empty orderbook"
                return ctx

            # Parse
            bid_prices = [float(b[0]) for b in bids]
            bid_qtys = [float(b[1]) for b in bids]
            ask_prices = [float(a[0]) for a in asks]
            ask_qtys = [float(a[1]) for a in asks]

            best_bid = bid_prices[0]
            best_ask = ask_prices[0]
            mid_price = (best_bid + best_ask) / 2
            ctx.mid_price = mid_price
            ctx.spread_pct = (best_ask - best_bid) / mid_price * 100

            # Compute depth within 2% of mid price
            bid_depth = sum(
                p * q for p, q in zip(bid_prices, bid_qtys)
                if p >= mid_price * 0.98
            )
            ask_depth = sum(
                p * q for p, q in zip(ask_prices, ask_qtys)
                if p <= mid_price * 1.02
            )

            ctx.bid_depth_usd = bid_depth
            ctx.ask_depth_usd = ask_depth

            # Imbalance
            total = bid_depth + ask_depth
            if total > 0:
                ctx.imbalance = (bid_depth - ask_depth) / total
                ctx.bid_ask_ratio = bid_depth / ask_depth if ask_depth > 0 else 10.0

            # Wall detection
            avg_bid_size = sum(bid_qtys) / len(bid_qtys) if bid_qtys else 0
            avg_ask_size = sum(ask_qtys) / len(ask_qtys) if ask_qtys else 0

            for p, q in zip(bid_prices, bid_qtys):
                if q >= avg_bid_size * self.wall_threshold_mult:
                    ctx.bid_wall_detected = True
                    ctx.wall_price = p
                    break

            for p, q in zip(ask_prices, ask_qtys):
                if q >= avg_ask_size * self.wall_threshold_mult:
                    ctx.ask_wall_detected = True
                    if not ctx.bid_wall_detected:
                        ctx.wall_price = p
                    break

            ctx.fetch_ok = True

            logger.debug(
                "Orderbook: imbalance=%+.3f ratio=%.2f bid=$%.0f ask=$%.0f "
                "bid_wall=%s ask_wall=%s spread=%.4f%%",
                ctx.imbalance, ctx.bid_ask_ratio,
                ctx.bid_depth_usd, ctx.ask_depth_usd,
                ctx.bid_wall_detected, ctx.ask_wall_detected,
                ctx.spread_pct,
            )

        except Exception as e:
            ctx.error = str(e)
            logger.warning("Orderbook fetch failed: %s", e)

        self._cache = ctx
        self._cache_ts = now
        return ctx
