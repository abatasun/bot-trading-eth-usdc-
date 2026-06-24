"""Async Web3 stack: provider, gas, balances.

Mendukung:
- RPC Failover: otomatis switch ke fallback RPC jika primary gagal
  (via src.infra.rpc_failover.RPCFailoverManager)
- Keystore: private key terenkripsi via Ethereum Keystore v3
  (via src.infra.keystore.load_private_key)

Backward compatible — PRIVATE_KEY plain text di .env tetap berfungsi.
"""

from __future__ import annotations

import logging
import time
from typing import Awaitable, Callable, Optional, TypeVar

from eth_account import Account
from web3 import AsyncWeb3
from web3.contract import Contract

from src.config import Settings
from src.constants import ERC20_ABI, USDC_BASE, WETH_BASE
from src.models import AccountSnapshot

logger = logging.getLogger(__name__)

T = TypeVar("T")


class Web3Stack:
    def __init__(self, settings: Settings):
        self.s = settings

        # ── RPC dengan failover support ────────────────────────────────
        # Coba inisialisasi failover manager; fallback ke URL langsung jika gagal
        try:
            from src.infra.rpc_failover import get_manager, init_manager
            mgr = get_manager()
            if mgr is None:
                mgr = init_manager(settings)
            self._rpc_manager = mgr
            rpc_url = mgr.current_url
        except Exception as e:
            logger.debug("RPC failover tidak tersedia: %s — pakai URL langsung", e)
            self._rpc_manager = None
            rpc_url = settings.rpc_http_url

        self.w3 = AsyncWeb3(AsyncWeb3.AsyncHTTPProvider(rpc_url))
        self.account: Optional[Account] = None

        # ── Load private key via keystore (atau plain text fallback) ───
        try:
            from src.infra.keystore import load_private_key
            private_key = load_private_key(settings)
        except Exception as e:
            logger.debug("Keystore load gagal: %s — fallback ke settings.private_key", e)
            private_key = getattr(settings, "private_key", None)

        if private_key:
            try:
                self.account = Account.from_key(
                    private_key if private_key.startswith("0x") else "0x" + private_key
                )
                logger.info("Wallet loaded: %s", self.account.address)
            except Exception as e:
                logger.error("Gagal load wallet dari private key: %s", e)

    def _rebuild_w3(self) -> None:
        """Rebuild self.w3 from the failover manager's current_url.

        Called after record_failure() triggers a failover so that subsequent
        requests hit the new (fallback) endpoint. No-op if there is no manager.
        """
        if not self._rpc_manager:
            return
        new_url = self._rpc_manager.current_url
        self.w3 = AsyncWeb3(AsyncWeb3.AsyncHTTPProvider(new_url))
        logger.info("web3 provider rebuilt to active RPC endpoint")

    async def _with_failover(self, op: Callable[[], Awaitable[T]]) -> T:
        """Run a web3 operation with failover handling.

        On success: record success (with latency).
        On transport/timeout error: record failure, rebuild w3 to the new
        endpoint (if failover triggered), and retry the operation ONCE.
        If the retry also fails, propagate the exception.

        This is what actually wires rpc_failover.RPCFailoverManager into the
        runtime — without it, record_failure()/record_success() are never
        called and the manager never switches endpoints.
        """
        if not self._rpc_manager:
            return await op()

        start = time.monotonic()
        try:
            result = await op()
        except Exception as e:
            self._rpc_manager.record_failure()
            # Decide whether we actually switched endpoints
            # (record_failure only fails over after error_threshold).
            prev_url = self._rpc_manager.current_endpoint.url
            self._rebuild_w3()
            new_url = self._rpc_manager.current_endpoint.url
            logger.warning(
                "RPC op failed (%s); recording failure (endpoint now: %s%s).",
                e,
                self._rpc_manager.current_endpoint.display_url,
                " — FAILOVER triggered" if new_url != prev_url else "",
            )
            # Retry once against the (possibly new) endpoint.
            return await op()

        latency_ms = (time.monotonic() - start) * 1000.0
        self._rpc_manager.record_success(latency_ms)
        return result

    async def chain_ok(self) -> bool:
        # Patch 2026-06-17: skip RPC in paper mode
        if not self.account:
            return True  # paper mode: assume chain is OK
        try:
            cid = await self._with_failover(lambda: self.w3.eth.chain_id)
            return int(cid) == 8453
        except Exception as e:
            logger.error("chain_id failed: %s", e)
            return False

    async def gas_gwei(self) -> Optional[float]:
        # Patch 2026-06-17: skip RPC in paper mode (menghindari Alchemy 429)
        if not self.account:
            return None  # paper mode: gas price tidak relevan
        try:
            price = await self._with_failover(lambda: self.w3.eth.gas_price)
            return float(self.w3.from_wei(price, "gwei"))
        except Exception as e:
            logger.warning("gas_price: %s", e)
            return None

    def usdc_contract(self) -> Contract:
        return self.w3.eth.contract(address=AsyncWeb3.to_checksum_address(USDC_BASE), abi=ERC20_ABI)

    def weth_contract(self) -> Contract:
        return self.w3.eth.contract(address=AsyncWeb3.to_checksum_address(WETH_BASE), abi=ERC20_ABI)

    async def snapshot(self, eth_price_usd: float) -> AccountSnapshot:
        # Patch 2026-06-17: paper mode skip RPC calls (was causing 429)
        if not self.account:
            # Paper mode: no wallet, no on-chain data needed
            eq = self.s.account_equity_usd
            return AccountSnapshot(
                eth_balance=eq / max(eth_price_usd, 1e-9),
                usdc_balance=0.0,
                eth_price_usd=eth_price_usd,
                equity_usd=eq,
                gas_gwei=None,
            )
        # Live mode: get gas + on-chain balances
        gas = await self.gas_gwei()
        addr = self.account.address
        eth_wei = await self._with_failover(lambda: self.w3.eth.get_balance(addr))
        eth = float(self.w3.from_wei(eth_wei, "ether"))
        usdc = await self._with_failover(
            lambda: self.usdc_contract().functions.balanceOf(addr).call()
        )
        dec = await self._with_failover(
            lambda: self.usdc_contract().functions.decimals().call()
        )
        usdc_f = float(usdc) / (10**int(dec))
        equity = eth * eth_price_usd + usdc_f
        return AccountSnapshot(
            eth_balance=eth,
            usdc_balance=usdc_f,
            eth_price_usd=eth_price_usd,
            equity_usd=equity,
            gas_gwei=gas,
        )
