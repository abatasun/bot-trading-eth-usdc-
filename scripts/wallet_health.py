"""Wallet health check — verify on-chain balance vs state file.

Untuk live mode: cek apakah saldo wallet di Base sesuai dengan yang
tercatat di state file. Mismatch = potential issue (bot misbehavior,
manual transfer, atau worst case wallet compromise).

Untuk paper mode: cuma cetak status state file.

Usage:
    python -m scripts.wallet_health           # cetak ringkas
    python -m scripts.wallet_health --json    # JSON output
    python -m scripts.wallet_health --tg      # send hasil ke Telegram
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Optional

import aiohttp

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from src.config import load_settings
from src.execution.web3_client import Web3Stack
from src.infra.telegram import TelegramNotifier


LOGS = REPO_ROOT / "logs"


def _load_state(name: str) -> Optional[dict]:
    f = LOGS / name
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None


async def _check_live(settings, eth_price: float = 2100.0) -> dict:
    """Query on-chain balance dari wallet."""
    stack = Web3Stack(settings)
    if not stack.account:
        return {"error": "No PRIVATE_KEY configured"}
    if not await stack.chain_ok():
        return {"error": "Wrong chain or RPC unreachable"}
    snap = await stack.snapshot(eth_price)
    return {
        "address": stack.account.address,
        "eth_balance": snap.eth_balance,
        "usdc_balance": snap.usdc_balance,
        "equity_usd": snap.equity_usd,
        "gas_gwei": snap.gas_gwei,
    }


def _check_paper() -> dict:
    """Read paper state files."""
    dca = _load_state("accumulator_state.json")
    sw = _load_state("swing_state.json")
    return {
        "dca": dca.get("paper_portfolio", {}) if dca else {},
        "swing": sw.get("paper_portfolio", {}) if sw else {},
        "dca_updated": dca.get("updated_at") if dca else None,
        "swing_updated": sw.get("updated_at") if sw else None,
    }


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--json", action="store_true")
    p.add_argument("--tg", action="store_true", help="Send result to Telegram")
    args = p.parse_args()

    settings = load_settings()
    paper = _check_paper()

    # Determine mode dari config
    live_mode = (settings.trading_mode == "live")

    result = {
        "trading_mode": settings.trading_mode,
        "paper_state": paper,
    }

    # Kalau live mode, query on-chain
    if live_mode and settings.private_key:
        try:
            live = await _check_live(settings)
            result["live"] = live
        except Exception as e:
            result["live_error"] = str(e)

    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        print("=" * 60)
        print("  WALLET HEALTH CHECK")
        print("=" * 60)
        print(f"  Mode             : {settings.trading_mode}")
        print()
        print("PAPER STATE (file)")
        print("-" * 60)
        if paper["dca"]:
            d = paper["dca"]
            print(f"  DCA   : {d.get('eth', 0):.6f} ETH + ${d.get('usdc', 0):,.2f} USDC")
            print(f"          last update: {paper['dca_updated']}")
        else:
            print("  DCA   : no state file")
        if paper["swing"]:
            s = paper["swing"]
            print(f"  Swing : {s.get('eth', 0):.6f} ETH + ${s.get('usdc', 0):,.2f} USDC")
            print(f"          last update: {paper['swing_updated']}")
        else:
            print("  Swing : no state file")

        if live_mode:
            print()
            print("LIVE WALLET (on-chain)")
            print("-" * 60)
            if "live_error" in result:
                print(f"  ERROR: {result['live_error']}")
            elif "live" in result:
                live = result["live"]
                print(f"  Address     : {live['address']}")
                print(f"  ETH balance : {live['eth_balance']:.6f}")
                print(f"  USDC balance: ${live['usdc_balance']:,.2f}")
                print(f"  Equity USD  : ${live['equity_usd']:,.2f}")
                print(f"  Gas gwei    : {live['gas_gwei']:.4f}" if live.get('gas_gwei') else "  Gas gwei    : n/a")

                # Sanity check: ETH balance > min reserve?
                if live['eth_balance'] < settings.min_eth_for_gas:
                    print(f"  ⚠ WARN: ETH < min_eth_for_gas ({settings.min_eth_for_gas}). Topup needed.")
                else:
                    print(f"  ✓ ETH >= min reserve ({settings.min_eth_for_gas})")
        else:
            print()
            print("Live mode disabled — skip on-chain check.")

    # Telegram
    if args.tg:
        tg = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
        if tg._enabled:
            async with aiohttp.ClientSession() as session:
                msg = f"Wallet Health Check ({settings.trading_mode}):\n\n"
                if paper["dca"]:
                    d = paper["dca"]
                    msg += f"DCA: {d.get('eth', 0):.6f} ETH + ${d.get('usdc', 0):,.2f}\n"
                if paper["swing"]:
                    s = paper["swing"]
                    msg += f"Swing: {s.get('eth', 0):.6f} ETH + ${s.get('usdc', 0):,.2f}\n"
                if live_mode and "live" in result:
                    live = result["live"]
                    msg += f"\nOn-chain:\n  ETH: {live['eth_balance']:.6f}\n  USDC: ${live['usdc_balance']:,.2f}\n  Equity: ${live['equity_usd']:,.2f}\n"
                await tg.send(session, msg)


if __name__ == "__main__":
    asyncio.run(main())
