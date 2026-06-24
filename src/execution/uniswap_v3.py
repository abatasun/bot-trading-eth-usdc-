"""Uniswap V3 SwapRouter02 execution on Base with gas guard & retries."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional, Tuple

from eth_account.signers.local import LocalAccount
from web3 import AsyncWeb3
from web3.exceptions import ContractLogicError

from src.config import Settings
from src.constants import (
    ERC20_ABI,
    QUOTER_ABI,
    QUOTER_V2,
    SWAP_ROUTER_02,
    SWAP_ROUTER_ABI,
    USDC_BASE,
    WETH_BASE,
    WETH_ABI,
)

logger = logging.getLogger(__name__)


class UniswapV3Executor:
    def __init__(self, w3: AsyncWeb3, settings: Settings, account: LocalAccount):
        self.w3 = w3
        self.s = settings
        self.account = account
        self.router = w3.eth.contract(
            address=AsyncWeb3.to_checksum_address(SWAP_ROUTER_02), abi=SWAP_ROUTER_ABI
        )
        self.quoter = w3.eth.contract(
            address=AsyncWeb3.to_checksum_address(QUOTER_V2), abi=QUOTER_ABI
        )

    async def _quote_out(
        self, token_in: str, token_out: str, amount_in: int, fee: int
    ) -> Optional[int]:
        params = (
            AsyncWeb3.to_checksum_address(token_in),
            AsyncWeb3.to_checksum_address(token_out),
            amount_in,
            fee,
            0,
        )
        try:
            out = await self.quoter.functions.quoteExactInputSingle(params).call()
            if isinstance(out, (list, tuple)):
                return int(out[0])
            return int(out)
        except ContractLogicError as e:
            logger.warning("Quoter reverted: %s", e)
        except Exception as e:
            logger.warning("Quoter error: %s", e)
        return None

    def _min_out(self, expected: Optional[int], slip_bps: int) -> int:
        if expected is None or expected <= 0:
            return 0
        return int(expected * (10_000 - slip_bps) / 10_000)

    async def _gas_ok(self) -> bool:
        g = await self.w3.eth.gas_price
        gwei = float(self.w3.from_wei(g, "gwei"))
        if gwei > self.s.max_gas_gwei:
            logger.warning("Abort: gas %.4f gwei > max %.4f", gwei, self.s.max_gas_gwei)
            return False
        return True

    async def _eth_balance_ok(self, expected_gas_wei: int = 0) -> bool:
        """Cek wallet punya cukup ETH untuk gas reserve.

        Bot abort kalau ETH balance < (min_eth_for_gas + expected_gas_wei).
        Ini protect dari kasus: bot kirim tx, tapi gas habis ditengah jalan,
        nonce sudah used, bot stuck.
        """
        bal_wei = await self.w3.eth.get_balance(self.account.address)
        bal_eth = float(self.w3.from_wei(bal_wei, "ether"))
        reserve_eth = self.s.min_eth_for_gas
        expected_gas_eth = float(self.w3.from_wei(expected_gas_wei, "ether"))
        required = reserve_eth + expected_gas_eth
        if bal_eth < required:
            logger.error(
                "Abort: ETH balance %.6f < required %.6f (reserve %.6f + gas %.6f). "
                "Topup wallet untuk lanjut.",
                bal_eth, required, reserve_eth, expected_gas_eth,
            )
            return False
        return True

    async def _send_tx(self, tx: dict[str, Any]) -> str:
        gas_price = await self.w3.eth.gas_price
        tx.setdefault("gasPrice", gas_price)
        nonce = await self.w3.eth.get_transaction_count(self.account.address, "pending")
        tx["nonce"] = nonce
        tx["chainId"] = await self.w3.eth.chain_id
        if "gas" not in tx:
            tx["gas"] = int(await self.w3.eth.estimate_gas(tx) * 1.12)
        # Pre-check: wallet punya cukup ETH untuk gas + reserve?
        gas_wei_estimated = int(tx["gas"]) * int(gas_price)
        # Plus value (kalau wrap ETH)
        value_wei = int(tx.get("value", 0))
        total_required_wei = gas_wei_estimated + value_wei
        if not await self._eth_balance_ok(expected_gas_wei=total_required_wei):
            raise RuntimeError("Insufficient ETH for gas + reserve")
        signed = self.account.sign_transaction(tx)
        raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
        h = await self.w3.eth.send_raw_transaction(raw)
        receipt = await self.w3.eth.wait_for_transaction_receipt(h, timeout=600)
        if receipt["status"] != 1:
            raise RuntimeError(f"tx reverted: {h.hex()}")
        return h.hex()

    async def _retry(self, coro_factory):
        delay = self.s.tx_retry_base_delay_sec
        last: Optional[BaseException] = None
        for attempt in range(self.s.max_tx_retries):
            try:
                return await coro_factory()
            except Exception as e:
                last = e
                logger.warning("tx attempt %s failed: %s", attempt + 1, e)
                await asyncio.sleep(delay)
                delay *= 2
        assert last is not None
        raise last

    async def wrap_eth(self, amount_wei: int) -> str:
        weth = self.w3.eth.contract(
            address=AsyncWeb3.to_checksum_address(WETH_BASE), abi=WETH_ABI
        )

        async def _one():
            if not await self._gas_ok():
                raise RuntimeError("gas too high")
            tx = await weth.functions.deposit().build_transaction(
                {
                    "from": self.account.address,
                    "value": amount_wei,
                }
            )
            return await self._send_tx(tx)

        return await self._retry(_one)

    async def approve_weth(self, amount: int) -> Optional[str]:
        weth = self.w3.eth.contract(
            address=AsyncWeb3.to_checksum_address(WETH_BASE), abi=WETH_ABI
        )
        router = AsyncWeb3.to_checksum_address(SWAP_ROUTER_02)
        cur = await weth.functions.allowance(self.account.address, router).call()
        if cur >= amount:
            return None

        async def _one():
            if not await self._gas_ok():
                raise RuntimeError("gas too high")
            tx = await weth.functions.approve(router, amount).build_transaction(
                {"from": self.account.address}
            )
            return await self._send_tx(tx)

        return await self._retry(_one)

    async def approve_usdc(self, amount: int) -> Optional[str]:
        usdc = self.w3.eth.contract(
            address=AsyncWeb3.to_checksum_address(USDC_BASE), abi=ERC20_ABI
        )
        router = AsyncWeb3.to_checksum_address(SWAP_ROUTER_02)
        cur = await usdc.functions.allowance(self.account.address, router).call()
        if cur >= amount:
            return None

        async def _one():
            if not await self._gas_ok():
                raise RuntimeError("gas too high")
            tx = await usdc.functions.approve(router, amount).build_transaction(
                {"from": self.account.address}
            )
            return await self._send_tx(tx)

        return await self._retry(_one)

    async def swap_exact_in(
        self,
        token_in: str,
        token_out: str,
        fee: int,
        amount_in: int,
        recipient: str,
        fallback_expected_out: Optional[int],
    ) -> Tuple[str, int]:
        deadline = int(time.time()) + self.s.tx_deadline_seconds
        expected = await self._quote_out(token_in, token_out, amount_in, fee)
        if expected is None or expected <= 0:
            expected = fallback_expected_out
        amount_out_min = self._min_out(expected, self.s.slippage_bps)
        if amount_out_min <= 0:
            raise RuntimeError("Swap dibatalkan: tidak ada kuotasi output yang valid (Quoter gagal).")
        params = (
            AsyncWeb3.to_checksum_address(token_in),
            AsyncWeb3.to_checksum_address(token_out),
            fee,
            AsyncWeb3.to_checksum_address(recipient),
            deadline,
            amount_in,
            amount_out_min,
            0,
        )

        async def _one():
            if not await self._gas_ok():
                raise RuntimeError("gas too high")
            tx = await self.router.functions.exactInputSingle(params).build_transaction(
                {
                    "from": self.account.address,
                    "value": 0,
                }
            )
            h = await self._send_tx(tx)
            return h, amount_out_min

        return await self._retry(_one)

    async def swap_eth_to_usdc(self, amount_eth: float, spot_usdc_per_eth: float) -> str:
        amount_wei = self.w3.to_wei(amount_eth, "ether")
        fallback = int(amount_eth * spot_usdc_per_eth * 10**6)
        await self.wrap_eth(amount_wei)
        await self.approve_weth(amount_wei)
        h, _ = await self.swap_exact_in(
            WETH_BASE,
            USDC_BASE,
            self.s.pool_fee,
            amount_wei,
            self.account.address,
            fallback_expected_out=fallback,
        )
        return h

    async def swap_usdc_to_eth(self, amount_usdc: float, spot_usdc_per_eth: float) -> str:
        usdc = self.w3.eth.contract(
            address=AsyncWeb3.to_checksum_address(USDC_BASE), abi=ERC20_ABI
        )
        dec = await usdc.functions.decimals().call()
        amount = int(amount_usdc * (10 ** int(dec)))
        eth_amt = amount_usdc / max(spot_usdc_per_eth, 1e-9)
        fallback = int(eth_amt * 10**18)
        await self.approve_usdc(amount)
        # Patch 2026-06-24: read WETH balance BEFORE the swap so we unwrap only
        # the ETH bought in THIS swap, not the entire wallet WETH balance.
        # Previously this read balance after swap and withdrew ALL of it, which
        # would drain any leftover WETH from prior trades/runs.
        weth = self.w3.eth.contract(
            address=AsyncWeb3.to_checksum_address(WETH_BASE), abi=WETH_ABI
        )
        weth_bal_before = await weth.functions.balanceOf(self.account.address).call()
        h, _ = await self.swap_exact_in(
            USDC_BASE,
            WETH_BASE,
            self.s.pool_fee,
            amount,
            self.account.address,
            fallback_expected_out=fallback,
        )
        weth_bal_after = await weth.functions.balanceOf(self.account.address).call()
        # Unwrap only the WETH gained from this swap (delta). Guard against
        # edge cases (swap reverted, balance went down) by unwrapping the max of
        # the delta and 0 — never more than we received.
        unwrap_amt = weth_bal_after - weth_bal_before
        if unwrap_amt <= 0:
            logger.warning(
                "swap_usdc_to_eth: no WETH gained (before=%s after=%s) — skipping unwrap",
                weth_bal_before, weth_bal_after,
            )
            return h

        async def _unwrap():
            if not await self._gas_ok():
                raise RuntimeError("gas too high")
            tx = await weth.functions.withdraw(unwrap_amt).build_transaction(
                {"from": self.account.address}
            )
            return await self._send_tx(tx)

        await self._retry(_unwrap)
        return h
