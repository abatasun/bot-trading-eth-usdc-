"""Price Service — Binance WebSocket stream and candle cache management."""

import asyncio
import json
import logging
from collections import deque

import httpx
import websockets
from fastapi import WebSocket, WebSocketDisconnect

from src.dashboard.backend.models.candle import Candle, CandleInterval

logger = logging.getLogger(__name__)

# Binance endpoints
BINANCE_WS_URL = "wss://stream.binance.com/ws/ethusdc@kline_1m"
BINANCE_REST_BASE = "https://api.binance.com"
BINANCE_KLINES_PATH = "/api/v3/klines"

# Cache limits
MAX_CACHE_PER_INTERVAL = 1000
MAX_WS_CACHE = 500
MAX_CLIENTS = 50

# Reconnection parameters
RECONNECT_BASE_DELAY = 1.0  # seconds
RECONNECT_MAX_DELAY = 60.0  # seconds


def _parse_kline_rest(raw: list) -> Candle:
    """Parse a Binance REST kline array into a Candle model.

    Binance REST format: [open_time, open, high, low, close, volume, close_time, ...]
    """
    return Candle(
        timestamp=int(raw[0]),
        open=float(raw[1]),
        high=float(raw[2]),
        low=float(raw[3]),
        close=float(raw[4]),
        volume=float(raw[5]),
    )


def _parse_kline_ws(data: dict) -> Candle:
    """Parse a Binance WebSocket kline message into a Candle model.

    Expected format: {"k": {"t": open_time, "o": open, "h": high, "l": low, "c": close, "v": volume, ...}}
    """
    k = data["k"]
    return Candle(
        timestamp=int(k["t"]),
        open=float(k["o"]),
        high=float(k["h"]),
        low=float(k["l"]),
        close=float(k["c"]),
        volume=float(k["v"]),
    )


class PriceService:
    """Manages real-time price data from Binance.

    Singleton service that:
    - Connects to Binance WebSocket for 1m kline stream
    - Maintains in-memory cache for 6 intervals (1000 candles each)
    - Maintains a WebSocket client cache (500 most recent 1m candles)
    - Broadcasts new candles to subscribed clients
    - Handles reconnection with exponential backoff
    """

    def __init__(self) -> None:
        # Cache: interval string -> deque of Candle (max 1000 per interval)
        self._cache: dict[str, deque[Candle]] = {
            interval.value: deque(maxlen=MAX_CACHE_PER_INTERVAL)
            for interval in CandleInterval
        }
        # WebSocket client cache: 500 most recent 1m candles
        self._ws_cache_1m: deque[Candle] = deque(maxlen=MAX_WS_CACHE)
        # Connected WebSocket clients
        self._clients: set[WebSocket] = set()
        # Binance connection status
        self._binance_connected: bool = False
        # Internal tasks
        self._ws_task: asyncio.Task | None = None
        self._running: bool = False
        # Reconnection state
        self._reconnect_attempt: int = 0

    async def start(self) -> None:
        """Start the price service: fetch historical data and connect to Binance WS."""
        self._running = True
        logger.info("PriceService starting...")

        # Fetch historical candles for all intervals
        await self._fetch_historical_candles()

        # Start WebSocket connection task
        self._ws_task = asyncio.create_task(self._ws_loop())
        logger.info("PriceService started.")

    async def stop(self) -> None:
        """Stop the price service and clean up resources."""
        self._running = False
        if self._ws_task is not None:
            self._ws_task.cancel()
            try:
                await self._ws_task
            except asyncio.CancelledError:
                pass
            self._ws_task = None

        # Notify clients of disconnection
        await self._broadcast_status(connected=False)
        self._binance_connected = False
        logger.info("PriceService stopped.")

    async def get_cached_candles(self, interval: str, limit: int) -> list[Candle]:
        """Return cached candles for the given interval, up to limit.

        Args:
            interval: One of the CandleInterval values (e.g. "1m", "5m", etc.)
            limit: Maximum number of candles to return (1-1000)

        Returns:
            List of Candle objects sorted by timestamp ascending.
        """
        cache = self._cache.get(interval)
        if cache is None:
            return []
        # deque maintains chronological order; return the last `limit` items
        candles = list(cache)
        return candles[-limit:] if len(candles) > limit else candles

    @property
    def binance_connected(self) -> bool:
        """Whether the service is currently connected to Binance."""
        return self._binance_connected

    @property
    def cache_available(self) -> bool:
        """Whether any cached data is available."""
        return any(len(c) > 0 for c in self._cache.values())

    async def subscribe(self, ws: WebSocket) -> None:
        """Subscribe a WebSocket client to price updates.

        Sends cached candles and current connection status on connect.
        Rejects if max clients reached.
        """
        if len(self._clients) >= MAX_CLIENTS:
            await ws.close(code=1013, reason="Max clients reached")
            return

        self._clients.add(ws)
        logger.info(
            "Client subscribed to price updates. Total clients: %d", len(self._clients)
        )

        # Send cached 1m candles as initial data
        try:
            cached = list(self._ws_cache_1m)
            if cached:
                init_msg = {
                    "type": "candles_init",
                    "data": [c.model_dump() for c in cached],
                }
                await ws.send_json(init_msg)

            # Send current connection status
            status_msg = {"type": "status", "connected": self._binance_connected}
            await ws.send_json(status_msg)
        except (WebSocketDisconnect, RuntimeError):
            # Client disconnected during initial send
            self._clients.discard(ws)

    async def unsubscribe(self, ws: WebSocket) -> None:
        """Unsubscribe a WebSocket client from price updates."""
        self._clients.discard(ws)
        logger.info(
            "Client unsubscribed from price updates. Total clients: %d",
            len(self._clients),
        )

    async def _fetch_historical_candles(self) -> None:
        """Fetch historical candles from Binance REST API for all 6 intervals."""
        async with httpx.AsyncClient(timeout=30.0) as client:
            for interval in CandleInterval:
                try:
                    url = f"{BINANCE_REST_BASE}{BINANCE_KLINES_PATH}"
                    params = {
                        "symbol": "ETHUSDC",
                        "interval": interval.value,
                        "limit": MAX_CACHE_PER_INTERVAL,
                    }
                    response = await client.get(url, params=params)
                    response.raise_for_status()

                    raw_candles = response.json()
                    for raw in raw_candles:
                        candle = _parse_kline_rest(raw)
                        self._cache[interval.value].append(candle)

                    # Also populate ws_cache_1m from 1m data
                    if interval == CandleInterval.M1:
                        for candle in list(self._cache[interval.value])[-MAX_WS_CACHE:]:
                            self._ws_cache_1m.append(candle)

                    logger.info(
                        "Fetched %d historical candles for interval %s",
                        len(self._cache[interval.value]),
                        interval.value,
                    )
                except (httpx.HTTPError, httpx.TimeoutException, Exception) as e:
                    logger.warning(
                        "Failed to fetch historical candles for %s: %s",
                        interval.value,
                        e,
                    )

    async def _ws_loop(self) -> None:
        """Main WebSocket loop with exponential backoff reconnection."""
        while self._running:
            try:
                await self._connect_and_listen()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("Binance WebSocket error: %s", e)

            if not self._running:
                break

            # Connection lost — notify clients
            if self._binance_connected:
                self._binance_connected = False
                await self._broadcast_status(connected=False)

            # Exponential backoff
            delay = min(
                RECONNECT_BASE_DELAY * (2**self._reconnect_attempt),
                RECONNECT_MAX_DELAY,
            )
            self._reconnect_attempt += 1
            logger.info(
                "Reconnecting to Binance in %.1fs (attempt %d)...",
                delay,
                self._reconnect_attempt,
            )
            await asyncio.sleep(delay)

    async def _connect_and_listen(self) -> None:
        """Connect to Binance WebSocket and process incoming kline messages."""
        async with websockets.connect(BINANCE_WS_URL) as ws:
            self._binance_connected = True
            self._reconnect_attempt = 0
            logger.info("Connected to Binance WebSocket.")

            # Notify clients of connection
            await self._broadcast_status(connected=True)

            async for raw_msg in ws:
                if not self._running:
                    break

                try:
                    data = json.loads(raw_msg)
                except json.JSONDecodeError:
                    continue

                # Only process kline events
                if data.get("e") != "kline":
                    continue

                candle = _parse_kline_ws(data)
                is_closed = data["k"].get("x", False)

                # Update 1m cache
                self._update_cache("1m", candle)

                # Update ws_cache_1m
                self._update_ws_cache(candle)

                # Broadcast to all clients
                await self._broadcast_candle(candle, is_closed)

    def _update_cache(self, interval: str, candle: Candle) -> None:
        """Update the interval cache with a new or updated candle.

        If the candle has the same timestamp as the last candle in cache,
        update it in place. Otherwise append.
        """
        cache = self._cache.get(interval)
        if cache is None:
            return

        if cache and cache[-1].timestamp == candle.timestamp:
            cache[-1] = candle
        else:
            cache.append(candle)

    def _update_ws_cache(self, candle: Candle) -> None:
        """Update the WebSocket client cache with a new or updated 1m candle.

        If the candle has the same timestamp as the last candle, update in place.
        Otherwise append.
        """
        if self._ws_cache_1m and self._ws_cache_1m[-1].timestamp == candle.timestamp:
            self._ws_cache_1m[-1] = candle
        else:
            self._ws_cache_1m.append(candle)

    async def _broadcast_candle(self, candle: Candle, is_closed: bool) -> None:
        """Broadcast a candle update to all connected clients.

        Must complete within 500ms per requirement 2.4.
        """
        if not self._clients:
            return

        msg = {
            "type": "candle",
            "data": candle.model_dump(),
            "closed": is_closed,
        }

        # Send to all clients concurrently with a timeout
        disconnected: list[WebSocket] = []

        async def _send(client: WebSocket) -> None:
            try:
                await asyncio.wait_for(client.send_json(msg), timeout=0.5)
            except (
                WebSocketDisconnect,
                RuntimeError,
                asyncio.TimeoutError,
                Exception,
            ):
                disconnected.append(client)

        await asyncio.gather(*[_send(client) for client in list(self._clients)])

        # Clean up disconnected clients
        for client in disconnected:
            self._clients.discard(client)

    async def _broadcast_status(self, connected: bool) -> None:
        """Broadcast connection status to all connected clients."""
        if not self._clients:
            return

        msg = {"type": "status", "connected": connected}
        disconnected: list[WebSocket] = []

        async def _send(client: WebSocket) -> None:
            try:
                await asyncio.wait_for(client.send_json(msg), timeout=0.5)
            except (
                WebSocketDisconnect,
                RuntimeError,
                asyncio.TimeoutError,
                Exception,
            ):
                disconnected.append(client)

        await asyncio.gather(*[_send(client) for client in list(self._clients)])

        # Clean up disconnected clients
        for client in disconnected:
            self._clients.discard(client)


# Singleton instance
_price_service: PriceService | None = None


def get_price_service() -> PriceService:
    """Get or create the singleton PriceService instance."""
    global _price_service
    if _price_service is None:
        _price_service = PriceService()
    return _price_service
