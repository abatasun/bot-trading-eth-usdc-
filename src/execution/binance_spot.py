"""Binance Spot execution: market orders with HMAC-SHA256 auth."""

from __future__ import annotations

import hashlib
import hmac
import logging
import time
from typing import Optional, Tuple

import aiohttp

logger = logging.getLogger(__name__)

BINANCE_SPOT_API = "https://api.binance.com"
SYMBOL = "ETHUSDC"


class BinanceSpotExecutor:
    def __init__(self, api_key: str, api_secret: str):
        self._api_key = api_key
        self._api_secret = api_secret.encode("utf-8")
        self._session: Optional[aiohttp.ClientSession] = None

    async def _session_get(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    def _sign(self, query: str) -> str:
        return hmac.new(self._api_secret, query.encode("utf-8"), hashlib.sha256).hexdigest()

    async def _signed_request(
        self, method: str, path: str, params: dict
    ) -> Optional[dict]:
        params["timestamp"] = int(time.time() * 1000)
        query = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
        signature = self._sign(query)
        url = f"{BINANCE_SPOT_API}{path}?{query}&signature={signature}"
        headers = {"X-MBX-APIKEY": self._api_key}

        session = await self._session_get()
        async with session.request(method, url, headers=headers) as resp:
            if resp.status == 429:
                logger.error("Binance rate limited")
                return None
            if resp.status >= 400:
                body = await resp.text()
                logger.error("Binance API error %d: %s", resp.status, body)
                return None
            return await resp.json()

    async def get_balances(self) -> Tuple[float, float]:
        """Return (eth_balance, usdc_balance) from Binance spot wallet.

        Only counts free (not locked in orders) balance.
        Returns (0.0, 0.0) on failure.
        """
        data = await self._signed_request("GET", "/api/v3/account", {})
        if not data or "balances" not in data:
            logger.warning("Failed to fetch Binance account balances")
            return (0.0, 0.0)

        eth = 0.0
        usdc = 0.0
        for bal in data["balances"]:
            if bal["asset"] == "ETH":
                eth = float(bal.get("free", "0"))
            elif bal["asset"] == "USDC":
                usdc = float(bal.get("free", "0"))
        return (eth, usdc)

    async def market_buy_usdc(self, usdc_amount: float) -> Optional[Tuple[float, float, float, str]]:
        """Buy ETH with USDC at market price.

        Returns (eth_received, usdc_spent, fee_qty, fee_asset) or None on failure.
        fee_asset is typically "ETH" for buys (fee charged on received asset).
        """
        params = {
            "symbol": SYMBOL,
            "side": "BUY",
            "type": "MARKET",
            "quoteOrderQty": f"{usdc_amount:.2f}",
        }
        data = await self._signed_request("POST", "/api/v3/order", params)
        if not data:
            return None

        eth_received = float(data.get("executedQty", "0"))
        usdc_spent = float(data.get("cummulativeQuoteQty", "0"))
        fills = data.get("fills", [])
        fee_qty = 0.0
        fee_asset = "ETH"
        for f in fills:
            fee_qty += float(f.get("commission", "0"))
            fee_asset = f.get("commissionAsset", fee_asset)
        return (eth_received, usdc_spent, fee_qty, fee_asset)

    async def market_sell_eth(self, eth_amount: float) -> Optional[Tuple[float, float, float, str]]:
        """Sell ETH for USDC at market price.

        Returns (usdc_received, eth_sold, fee_qty, fee_asset) or None on failure.
        fee_asset is typically "USDC" for sells (fee charged on received asset).
        """
        params = {
            "symbol": SYMBOL,
            "side": "SELL",
            "type": "MARKET",
            "quantity": f"{eth_amount:.6f}",
        }
        data = await self._signed_request("POST", "/api/v3/order", params)
        if not data:
            return None

        usdc_received = float(data.get("cummulativeQuoteQty", "0"))
        eth_sold = float(data.get("executedQty", "0"))
        fills = data.get("fills", [])
        fee_qty = 0.0
        fee_asset = "USDC"
        for f in fills:
            fee_qty += float(f.get("commission", "0"))
            fee_asset = f.get("commissionAsset", fee_asset)
        return (usdc_received, eth_sold, fee_qty, fee_asset)

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
