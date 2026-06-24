"""Unit tests for src/execution/uniswap_v3.py — exact-amount token approval.

Verifies the p0 fix: ``approve_weth`` and ``approve_usdc`` must pass the
requested amount (not an unlimited ``2**256 - 1``) to ``ERC20.approve``,
and must short-circuit when the existing allowance already covers the
requested amount.

The repository's pytest config sets ``asyncio_mode = auto`` (see
``pytest.ini``), so ``async def test_...`` functions are treated as
asyncio tests without explicit ``@pytest.mark.asyncio`` markers.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from src.execution.uniswap_v3 import UniswapV3Executor


def _make_executor(contract_mock, *, max_retries: int = 1) -> UniswapV3Executor:
    """Construct a UniswapV3Executor with a stubbed AsyncWeb3.

    ``self.w3.eth.contract(...)`` always returns ``contract_mock`` so that
    both the inner ``weth/usdc`` lookup and any other contract call share
    the same mock surface.
    """
    web3_mock = MagicMock()
    web3_mock.eth.contract.return_value = contract_mock

    settings = MagicMock()
    # _retry uses these to bound the loop; keep retries small for fast tests.
    settings.max_tx_retries = max_retries
    settings.tx_retry_base_delay_sec = 0.0
    settings.max_gas_gwei = 100.0
    settings.min_eth_for_gas = 0.0

    account = MagicMock()
    account.address = "0x000000000000000000000000000000000000dEaD"

    executor = UniswapV3Executor(web3_mock, settings=settings, account=account)
    return executor


# ---------------------------------------------------------------------------
# Test 1: approve_weth forwards the exact amount, not 2**256 - 1
# ---------------------------------------------------------------------------


async def test_approve_weth_uses_exact_amount():
    weth_mock = MagicMock()
    weth_mock.functions.allowance.return_value.call = AsyncMock(return_value=0)
    # build_transaction is awaited in the source, so it must be an AsyncMock
    # whose return value is the tx dict that _send_tx will consume.
    weth_mock.functions.approve.return_value.build_transaction = AsyncMock(
        return_value={"from": "0x0", "nonce": 0}
    )

    executor = _make_executor(weth_mock)
    executor._send_tx = AsyncMock(return_value="0xtxhash")
    executor._gas_ok = AsyncMock(return_value=True)

    result = await executor.approve_weth(12345)

    assert result == "0xtxhash"
    weth_mock.functions.approve.assert_called_once()
    args, kwargs = weth_mock.functions.approve.call_args
    # args = (router, amount); we care about the amount.
    assert args[1] == 12345, f"Expected amount=12345, got {args[1]}"
    assert args[1] != 2**256 - 1
    # build_transaction must have received the same tx payload shape.
    weth_mock.functions.approve.return_value.build_transaction.assert_awaited()


# ---------------------------------------------------------------------------
# Test 2: approve_weth short-circuits when current allowance >= requested
# ---------------------------------------------------------------------------


async def test_approve_weth_skips_when_already_approved():
    weth_mock = MagicMock()
    # Existing allowance (10_000) already covers the requested amount (5_000).
    weth_mock.functions.allowance.return_value.call = AsyncMock(return_value=10_000)

    executor = _make_executor(weth_mock)
    executor._send_tx = AsyncMock(return_value="0xshouldnotrun")
    executor._gas_ok = AsyncMock(return_value=True)

    result = await executor.approve_weth(5_000)

    assert result is None
    executor._send_tx.assert_not_called()
    # No approve() call should have been issued.
    weth_mock.functions.approve.assert_not_called()


# ---------------------------------------------------------------------------
# Test 3: approve_usdc forwards the exact amount (symmetric to weth)
# ---------------------------------------------------------------------------


async def test_approve_usdc_uses_exact_amount():
    usdc_mock = MagicMock()
    usdc_mock.functions.allowance.return_value.call = AsyncMock(return_value=0)
    usdc_mock.functions.approve.return_value.build_transaction = AsyncMock(
        return_value={"from": "0x0", "nonce": 0}
    )

    executor = _make_executor(usdc_mock)
    executor._send_tx = AsyncMock(return_value="0xtxhash_usdc")
    executor._gas_ok = AsyncMock(return_value=True)

    result = await executor.approve_usdc(67_890)

    assert result == "0xtxhash_usdc"
    usdc_mock.functions.approve.assert_called_once()
    args, kwargs = usdc_mock.functions.approve.call_args
    assert args[1] == 67_890, f"Expected amount=67_890, got {args[1]}"
    assert args[1] != 2**256 - 1
    usdc_mock.functions.approve.return_value.build_transaction.assert_awaited()
