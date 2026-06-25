"""Manual live swap test — verify on-chain execution sebelum bot live mode.

Test setiap arah swap dengan modal SANGAT KECIL:
  - usdc-to-eth: BUY ETH dengan USDC (default $1)
  - eth-to-usdc: SELL ETH ke USDC (default 0.001 ETH ≈ $2)

Safety features:
  - Confirmation manual (type "yes" untuk lanjut)
  - Max cap $20 — refuse swap besar
  - Pre-check ETH gas reserve, balance check
  - Slippage protection (default 0.5%, abort kalau quote bad)
  - Audit log auto ke logs/live_tx_audit.csv
  - Dry-run mode (--dry-run) untuk simulate tanpa actual tx

Pre-conditions sebelum pakai:
  - Wallet sudah funded di Base mainnet (cek via scripts.wallet_health)
  - TRADING_MODE=live di .env
  - Bot trading DIMATIKAN (emergency_stop.bat) — jangan paralel
  - Bersedia tunggu 5-15 menit per swap

Usage:
    python -m scripts.manual_test_swap usdc-to-eth --amount 1.0
    python -m scripts.manual_test_swap eth-to-usdc --amount 0.001
    python -m scripts.manual_test_swap usdc-to-eth --amount 1.0 --dry-run

Output:
  - Console report detailed
  - logs/live_tx_audit.csv (kalau eksekusi real)
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from web3 import AsyncWeb3

from src.config import load_settings
from src.constants import (
    ERC20_ABI, QUOTER_ABI, QUOTER_V2,
    SWAP_ROUTER_02, SWAP_ROUTER_ABI,
    USDC_BASE, WETH_BASE, WETH_ABI,
)
from src.execution.live_audit import log_audit
from src.execution.web3_client import Web3Stack


# ── Safety caps ──────────────────────────────────────────────────────────
MAX_USDC = 20.0     # max $20 per swap
MAX_ETH = 0.01      # max 0.01 ETH (~$20)
DEFAULT_USDC_AMT = 1.0
DEFAULT_ETH_AMT = 0.001


# ── Helpers ──────────────────────────────────────────────────────────────


def _print_header():
    print("=" * 60)
    print("  MANUAL LIVE SWAP TEST")
    print("=" * 60)


def _print_section(title):
    print(f"\n--- {title} ---")


def _confirm(prompt: str) -> bool:
    """Minta user type 'yes' untuk lanjut. Anything else = abort."""
    answer = input(f"\n{prompt} (type 'yes' to confirm, anything else cancel): ").strip().lower()
    return answer == "yes"


async def _quote_out(w3, quoter, token_in, token_out, amount_in, fee) -> Optional[int]:
    params = (
        AsyncWeb3.to_checksum_address(token_in),
        AsyncWeb3.to_checksum_address(token_out),
        amount_in, fee, 0,
    )
    try:
        out = await quoter.functions.quoteExactInputSingle(params).call()
        if isinstance(out, (list, tuple)):
            return int(out[0])
        return int(out)
    except Exception as e:
        print(f"  ⚠ Quoter error: {e}")
        return None


async def _send_tx(w3, account, tx: dict, label: str) -> Optional[str]:
    """Sign & send tx, wait receipt. Return tx hash or None kalau fail."""
    try:
        gas_price = await w3.eth.gas_price
        tx.setdefault("gasPrice", gas_price)
        nonce = await w3.eth.get_transaction_count(account.address, "pending")
        tx["nonce"] = nonce
        tx["chainId"] = await w3.eth.chain_id
        if "gas" not in tx:
            tx["gas"] = int(await w3.eth.estimate_gas(tx) * 1.12)
        signed = account.sign_transaction(tx)
        raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
        h = await w3.eth.send_raw_transaction(raw)
        print(f"  → {label} sent: 0x{h.hex()[:16]}... waiting receipt...")
        receipt = await w3.eth.wait_for_transaction_receipt(h, timeout=600)
        if receipt["status"] != 1:
            print(f"  ✗ {label} REVERTED: 0x{h.hex()}")
            return None
        gas_used = int(receipt["gasUsed"])
        gas_cost_eth = float(w3.from_wei(int(tx["gasPrice"]) * gas_used, "ether"))
        print(f"  ✓ {label} confirmed: gas {gas_used:,} @ {float(w3.from_wei(int(tx['gasPrice']), 'gwei')):.6f} gwei = {gas_cost_eth:.8f} ETH")
        return h.hex()
    except Exception as e:
        print(f"  ✗ {label} failed: {e}")
        return None


async def _get_balances(w3, account, usdc_contract) -> Tuple[float, float]:
    eth_wei = await w3.eth.get_balance(account.address)
    eth = float(w3.from_wei(eth_wei, "ether"))
    usdc_raw = await usdc_contract.functions.balanceOf(account.address).call()
    dec = await usdc_contract.functions.decimals().call()
    usdc = float(usdc_raw) / (10 ** int(dec))
    return eth, usdc


# ── Test flows ───────────────────────────────────────────────────────────


async def test_usdc_to_eth(amount_usdc: float, dry_run: bool) -> None:
    settings = load_settings()
    if amount_usdc > MAX_USDC:
        print(f"❌ Refuse: amount ${amount_usdc} > MAX_USDC ${MAX_USDC}")
        return

    stack = Web3Stack(settings)
    if not stack.account:
        print("❌ No PRIVATE_KEY in .env")
        return
    if not await stack.chain_ok():
        print("❌ Wrong chain or RPC unreachable")
        return

    w3 = stack.w3
    account = stack.account
    addr = account.address
    usdc = w3.eth.contract(address=AsyncWeb3.to_checksum_address(USDC_BASE), abi=ERC20_ABI)
    weth = w3.eth.contract(address=AsyncWeb3.to_checksum_address(WETH_BASE), abi=WETH_ABI)
    router = w3.eth.contract(address=AsyncWeb3.to_checksum_address(SWAP_ROUTER_02), abi=SWAP_ROUTER_ABI)
    quoter = w3.eth.contract(address=AsyncWeb3.to_checksum_address(QUOTER_V2), abi=QUOTER_ABI)

    _print_header()
    print(f"  Test: USDC → ETH")
    print(f"  Wallet: {addr}")
    print(f"  Mode: {'DRY-RUN (no tx)' if dry_run else 'LIVE (real tx)'}")
    print(f"  Amount: ${amount_usdc} USDC")

    # Pre-balance
    _print_section("Pre-balance")
    eth_before, usdc_before = await _get_balances(w3, account, usdc)
    print(f"  ETH  : {eth_before:.6f}")
    print(f"  USDC : ${usdc_before:.4f}")

    if usdc_before < amount_usdc:
        print(f"\n❌ Insufficient USDC: have ${usdc_before:.4f}, need ${amount_usdc}")
        return
    if eth_before < settings.min_eth_for_gas:
        print(f"\n❌ Insufficient ETH for gas: have {eth_before:.6f}, need {settings.min_eth_for_gas} reserve")
        return

    # Quote
    dec = await usdc.functions.decimals().call()
    amount_in_raw = int(amount_usdc * (10 ** int(dec)))
    _print_section("Quote")
    expected_out = await _quote_out(w3, quoter, USDC_BASE, WETH_BASE, amount_in_raw, settings.pool_fee)
    if expected_out is None or expected_out <= 0:
        print(f"❌ Quote failed")
        return
    expected_eth = float(w3.from_wei(expected_out, "ether"))
    rate = amount_usdc / max(expected_eth, 1e-9)
    print(f"  {amount_usdc} USDC → {expected_eth:.8f} ETH (rate ${rate:.2f}/ETH)")

    slip_bps = settings.slippage_bps
    min_out = int(expected_out * (10_000 - slip_bps) / 10_000)
    min_eth = float(w3.from_wei(min_out, "ether"))
    print(f"  Slippage tolerance: {slip_bps/100:.2f}% → min out {min_eth:.8f} ETH")

    # Gas estimate
    gas_price = await w3.eth.gas_price
    gas_gwei = float(w3.from_wei(gas_price, "gwei"))
    print(f"  Gas: {gas_gwei:.6f} gwei")

    # Confirm
    if dry_run:
        print(f"\n{'='*60}\n[DRY-RUN] No tx will be sent.\n{'='*60}")
        return

    if not _confirm(f"Proceed with REAL swap of ${amount_usdc} USDC → ETH?"):
        print("Cancelled by user.")
        return

    # Execute
    _print_section("Step 1/3: Approve USDC")
    router_addr = AsyncWeb3.to_checksum_address(SWAP_ROUTER_02)
    cur_allowance = await usdc.functions.allowance(addr, router_addr).call()
    approve_hash = None
    if cur_allowance < amount_in_raw:
        # Approve exact amount (per-swap, not infinite — safer)
        tx = await usdc.functions.approve(router_addr, amount_in_raw).build_transaction({"from": addr})
        approve_hash = await _send_tx(w3, account, tx, "Approve USDC")
        if approve_hash is None:
            print("❌ Approval failed, aborting swap")
            return
    else:
        print(f"  ✓ Already approved ({cur_allowance} >= {amount_in_raw})")

    _print_section("Step 2/3: Swap")
    deadline = int(time.time()) + settings.tx_deadline_seconds
    swap_params = (
        AsyncWeb3.to_checksum_address(USDC_BASE),
        AsyncWeb3.to_checksum_address(WETH_BASE),
        settings.pool_fee,
        AsyncWeb3.to_checksum_address(addr),
        deadline,
        amount_in_raw,
        min_out,
        0,
    )
    tx = await router.functions.exactInputSingle(swap_params).build_transaction({"from": addr, "value": 0})
    swap_hash = await _send_tx(w3, account, tx, "Swap USDC→WETH")
    if swap_hash is None:
        print("❌ Swap failed")
        return

    # Unwrap WETH to ETH
    _print_section("Step 3/3: Unwrap WETH → ETH")
    weth_balance = await weth.functions.balanceOf(addr).call()
    print(f"  WETH balance: {float(w3.from_wei(weth_balance, 'ether')):.8f}")
    if weth_balance > 0:
        tx = await weth.functions.withdraw(weth_balance).build_transaction({"from": addr})
        unwrap_hash = await _send_tx(w3, account, tx, "Unwrap WETH")
        if unwrap_hash is None:
            print("⚠ Unwrap failed but swap was successful. WETH stuck in wallet.")

    # Post-balance
    _print_section("Post-balance")
    eth_after, usdc_after = await _get_balances(w3, account, usdc)
    eth_delta = eth_after - eth_before
    usdc_delta = usdc_after - usdc_before
    print(f"  ETH  : {eth_after:.6f} ({eth_delta:+.6f})")
    print(f"  USDC : ${usdc_after:.4f} ({usdc_delta:+.4f})")

    # Slippage real
    actual_eth_received = eth_delta  # approx, gas already deducted
    slippage_pct = (expected_eth - actual_eth_received) / expected_eth * 100
    print(f"\n  Quote: {expected_eth:.8f} ETH | Got: {actual_eth_received:.8f} ETH | Slippage: {slippage_pct:+.4f}%")

    # Audit log
    log_audit(
        bot="manual_test", action="buy", reason="manual_test_usdc_to_eth",
        spot_price=rate,
        amount_in_raw=amount_usdc, amount_in_usd=amount_usdc,
        amount_out_raw=actual_eth_received, amount_out_usd=actual_eth_received * rate,
        slippage_pct=slippage_pct,
        gas_used=0,  # filled per tx kalau perlu detail
        gas_price_gwei=gas_gwei, gas_cost_eth=0,
        tx_hash=swap_hash,
        eth_before=eth_before, usdc_before=usdc_before,
        eth_after=eth_after, usdc_after=usdc_after,
        notes="manual_test_swap.py usdc-to-eth",
    )
    print(f"\n✓ Audit logged to logs/live_tx_audit.csv")
    print(f"\n{'='*60}\nTEST COMPLETE\n{'='*60}")


async def test_eth_to_usdc(amount_eth: float, dry_run: bool) -> None:
    settings = load_settings()
    if amount_eth > MAX_ETH:
        print(f"❌ Refuse: amount {amount_eth} ETH > MAX_ETH {MAX_ETH}")
        return

    stack = Web3Stack(settings)
    if not stack.account:
        print("❌ No PRIVATE_KEY in .env")
        return
    if not await stack.chain_ok():
        print("❌ Wrong chain or RPC unreachable")
        return

    w3 = stack.w3
    account = stack.account
    addr = account.address
    usdc = w3.eth.contract(address=AsyncWeb3.to_checksum_address(USDC_BASE), abi=ERC20_ABI)
    weth = w3.eth.contract(address=AsyncWeb3.to_checksum_address(WETH_BASE), abi=WETH_ABI)
    router = w3.eth.contract(address=AsyncWeb3.to_checksum_address(SWAP_ROUTER_02), abi=SWAP_ROUTER_ABI)
    quoter = w3.eth.contract(address=AsyncWeb3.to_checksum_address(QUOTER_V2), abi=QUOTER_ABI)

    _print_header()
    print(f"  Test: ETH → USDC")
    print(f"  Wallet: {addr}")
    print(f"  Mode: {'DRY-RUN (no tx)' if dry_run else 'LIVE (real tx)'}")
    print(f"  Amount: {amount_eth} ETH")

    # Pre-balance
    _print_section("Pre-balance")
    eth_before, usdc_before = await _get_balances(w3, account, usdc)
    print(f"  ETH  : {eth_before:.6f}")
    print(f"  USDC : ${usdc_before:.4f}")

    if eth_before < (amount_eth + settings.min_eth_for_gas):
        print(f"\n❌ Insufficient ETH: have {eth_before:.6f}, need {amount_eth} swap + {settings.min_eth_for_gas} reserve")
        return

    amount_wei = w3.to_wei(amount_eth, "ether")

    # Quote
    _print_section("Quote")
    expected_out = await _quote_out(w3, quoter, WETH_BASE, USDC_BASE, amount_wei, settings.pool_fee)
    if expected_out is None or expected_out <= 0:
        print(f"❌ Quote failed")
        return
    dec = await usdc.functions.decimals().call()
    expected_usdc = float(expected_out) / (10 ** int(dec))
    rate = expected_usdc / max(amount_eth, 1e-9)
    print(f"  {amount_eth} ETH → ${expected_usdc:.4f} USDC (rate ${rate:.2f}/ETH)")

    slip_bps = settings.slippage_bps
    min_out = int(expected_out * (10_000 - slip_bps) / 10_000)
    min_usdc = float(min_out) / (10 ** int(dec))
    print(f"  Slippage tolerance: {slip_bps/100:.2f}% → min out ${min_usdc:.4f}")

    gas_price = await w3.eth.gas_price
    gas_gwei = float(w3.from_wei(gas_price, "gwei"))
    print(f"  Gas: {gas_gwei:.6f} gwei")

    # Confirm
    if dry_run:
        print(f"\n{'='*60}\n[DRY-RUN] No tx will be sent.\n{'='*60}")
        return

    if not _confirm(f"Proceed with REAL swap of {amount_eth} ETH → USDC?"):
        print("Cancelled by user.")
        return

    # Step 1: Wrap ETH to WETH
    _print_section("Step 1/3: Wrap ETH → WETH")
    tx = await weth.functions.deposit().build_transaction({"from": addr, "value": amount_wei})
    wrap_hash = await _send_tx(w3, account, tx, "Wrap ETH")
    if wrap_hash is None:
        print("❌ Wrap failed")
        return

    # Step 2: Approve WETH
    _print_section("Step 2/3: Approve WETH")
    router_addr = AsyncWeb3.to_checksum_address(SWAP_ROUTER_02)
    cur_allowance = await weth.functions.allowance(addr, router_addr).call()
    if cur_allowance < amount_wei:
        tx = await weth.functions.approve(router_addr, amount_wei).build_transaction({"from": addr})
        approve_hash = await _send_tx(w3, account, tx, "Approve WETH")
        if approve_hash is None:
            print("❌ Approval failed")
            return
    else:
        print(f"  ✓ Already approved")

    # Step 3: Swap
    _print_section("Step 3/3: Swap")
    deadline = int(time.time()) + settings.tx_deadline_seconds
    swap_params = (
        AsyncWeb3.to_checksum_address(WETH_BASE),
        AsyncWeb3.to_checksum_address(USDC_BASE),
        settings.pool_fee,
        AsyncWeb3.to_checksum_address(addr),
        deadline,
        amount_wei,
        min_out,
        0,
    )
    tx = await router.functions.exactInputSingle(swap_params).build_transaction({"from": addr, "value": 0})
    swap_hash = await _send_tx(w3, account, tx, "Swap WETH→USDC")
    if swap_hash is None:
        print("❌ Swap failed")
        return

    # Post-balance
    _print_section("Post-balance")
    eth_after, usdc_after = await _get_balances(w3, account, usdc)
    eth_delta = eth_after - eth_before
    usdc_delta = usdc_after - usdc_before
    print(f"  ETH  : {eth_after:.6f} ({eth_delta:+.6f})")
    print(f"  USDC : ${usdc_after:.4f} ({usdc_delta:+.4f})")

    # Slippage real
    actual_usdc_received = usdc_delta
    slippage_pct = (expected_usdc - actual_usdc_received) / expected_usdc * 100
    print(f"\n  Quote: ${expected_usdc:.4f} USDC | Got: ${actual_usdc_received:.4f} | Slippage: {slippage_pct:+.4f}%")

    log_audit(
        bot="manual_test", action="sell", reason="manual_test_eth_to_usdc",
        spot_price=rate,
        amount_in_raw=amount_eth, amount_in_usd=amount_eth * rate,
        amount_out_raw=actual_usdc_received, amount_out_usd=actual_usdc_received,
        slippage_pct=slippage_pct,
        gas_used=0,
        gas_price_gwei=gas_gwei, gas_cost_eth=0,
        tx_hash=swap_hash,
        eth_before=eth_before, usdc_before=usdc_before,
        eth_after=eth_after, usdc_after=usdc_after,
        notes="manual_test_swap.py eth-to-usdc",
    )
    print(f"\n✓ Audit logged to logs/live_tx_audit.csv")
    print(f"\n{'='*60}\nTEST COMPLETE\n{'='*60}")


# ── Main ─────────────────────────────────────────────────────────────────


def main():
    p = argparse.ArgumentParser(description="Manual live swap test (Base mainnet)")
    sub = p.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("usdc-to-eth", help="Test BUY: USDC → ETH")
    p1.add_argument("--amount", type=float, default=DEFAULT_USDC_AMT, help="USDC amount (default $1, max $20)")
    p1.add_argument("--dry-run", action="store_true", help="Simulate, no actual tx")

    p2 = sub.add_parser("eth-to-usdc", help="Test SELL: ETH → USDC")
    p2.add_argument("--amount", type=float, default=DEFAULT_ETH_AMT, help="ETH amount (default 0.001, max 0.01)")
    p2.add_argument("--dry-run", action="store_true", help="Simulate, no actual tx")

    args = p.parse_args()

    if args.cmd == "usdc-to-eth":
        asyncio.run(test_usdc_to_eth(args.amount, args.dry_run))
    elif args.cmd == "eth-to-usdc":
        asyncio.run(test_eth_to_usdc(args.amount, args.dry_run))


if __name__ == "__main__":
    main()
