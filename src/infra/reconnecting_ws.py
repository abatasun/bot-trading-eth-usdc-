"""Auto-reconnecting WebSocket helper untuk RPC / heartbeat."""

from __future__ import annotations

import asyncio
import json
import logging
import random
from typing import Awaitable, Callable

import websockets
from websockets.exceptions import ConnectionClosed

logger = logging.getLogger(__name__)


async def reconnecting_ws_loop(
    url: str,
    on_message: Callable[[dict], Awaitable[None]],
    *,
    subscribe_new_heads: bool = True,
    ping_interval: float = 20.0,
    reconnect_base_delay: float = 1.0,
    reconnect_max_delay: float = 60.0,
) -> None:
    """
    Menjaga koneksi WebSocket dengan exponential backoff + jitter.
    Secara default mengirim eth_subscribe newHeads (kompatibel dengan banyak RPC).
    """
    delay = reconnect_base_delay
    while True:
        try:
            async with websockets.connect(
                url,
                ping_interval=ping_interval,
                close_timeout=10,
                max_size=2**22,
            ) as ws:
                delay = reconnect_base_delay
                logger.info("WebSocket connected")
                if subscribe_new_heads:
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": 1,
                                "method": "eth_subscribe",
                                "params": ["newHeads"],
                            }
                        )
                    )
                async for raw in ws:
                    if isinstance(raw, (bytes, bytearray)):
                        raw = raw.decode()
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    await on_message(msg)
        except (ConnectionClosed, OSError, asyncio.CancelledError) as e:
            logger.warning("WebSocket putus (%s), reconnect dalam %.1fs", e, delay)
            await asyncio.sleep(delay + random.uniform(0, delay * 0.25))
            delay = min(reconnect_max_delay, delay * 2)
        except Exception:
            logger.exception("WebSocket error tak terduga")
            await asyncio.sleep(delay)
