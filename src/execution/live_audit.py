"""Live transaction audit logger.

Catat detail setiap live swap untuk audit/forensic:
  - Timestamp (UTC ISO)
  - Bot (swing/dca)
  - Action (buy/sell)
  - Reason
  - Spot price reference
  - Amount in/out (raw + USD)
  - Slippage realisasi (vs quote)
  - Gas used (gwei + ETH)
  - Transaction hash
  - Wallet balance before/after

File: logs/live_tx_audit.csv (append-only)

Untuk paper mode: tidak dipakai (paper sudah punya log sendiri).
"""
from __future__ import annotations

import csv
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


AUDIT_PATH = Path("logs/live_tx_audit.csv")
HEADER = [
    "ts_utc",
    "bot", "action", "reason",
    "spot_price",
    "amount_in_raw", "amount_in_usd",
    "amount_out_raw", "amount_out_usd",
    "slippage_pct",
    "gas_used", "gas_price_gwei", "gas_cost_eth",
    "tx_hash",
    "eth_before", "usdc_before",
    "eth_after", "usdc_after",
    "notes",
]


def log_audit(
    bot: str,
    action: str,
    reason: str,
    spot_price: float,
    amount_in_raw: float,
    amount_in_usd: float,
    amount_out_raw: float,
    amount_out_usd: float,
    slippage_pct: float,
    gas_used: int,
    gas_price_gwei: float,
    gas_cost_eth: float,
    tx_hash: str,
    eth_before: float,
    usdc_before: float,
    eth_after: float,
    usdc_after: float,
    notes: str = "",
) -> None:
    AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
    new_file = not AUDIT_PATH.exists()
    try:
        with AUDIT_PATH.open("a", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            if new_file:
                w.writerow(HEADER)
            w.writerow([
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
                bot, action, reason[:200],
                f"{spot_price:.4f}",
                f"{amount_in_raw:.8f}", f"{amount_in_usd:.4f}",
                f"{amount_out_raw:.8f}", f"{amount_out_usd:.4f}",
                f"{slippage_pct:+.4f}",
                str(gas_used), f"{gas_price_gwei:.6f}", f"{gas_cost_eth:.8f}",
                tx_hash,
                f"{eth_before:.8f}", f"{usdc_before:.4f}",
                f"{eth_after:.8f}", f"{usdc_after:.4f}",
                notes[:200],
            ])
    except Exception as e:
        logger.warning("audit log failed: %s", e)
