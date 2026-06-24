"""ProfitMonitor — checks swing bot paper trades and sends Telegram alerts."""

from __future__ import annotations

import asyncio
import csv
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import aiohttp

logger = logging.getLogger(__name__)

STATE_FILE = Path("logs/accumulator_state.json")
CSV_FILE = Path("logs/swing_paper.csv")
ALERT_TIMESTAMP_FILE = Path("logs/swing_wrapper_last_alert.json")

RATE_LIMIT_HOURS = 4.0
PROFIT_THRESHOLD = 1.05  # 5%


class ProfitMonitor:
    def __init__(self, telegram_token: str, telegram_chat_id: str, bot_dir: Path | None = None):
        self.bot_dir = bot_dir or Path.cwd()
        self.state_file = self.bot_dir / STATE_FILE
        self.csv_file = self.bot_dir / CSV_FILE
        self.alert_file = self.bot_dir / ALERT_TIMESTAMP_FILE
        self.tg_token = telegram_token
        self.tg_chat_id = telegram_chat_id
        self.tg_enabled = bool(telegram_token and telegram_chat_id)

    # -------------------------------------------------------------------------
    # Data loading
    # -------------------------------------------------------------------------

    def _load_state(self) -> Optional[dict]:
        """Load eth balance from accumulator_state.json."""
        try:
            with open(self.state_file) as f:
                data = json.load(f)
            return data.get("paper_portfolio", {}).get("eth", 0.0)
        except (FileNotFoundError, json.JSONDecodeError, KeyError):
            return None

    def _load_avg_entry(self) -> Optional[float]:
        """Compute weighted average buy price from swing_paper.csv.

        avg_entry = Σ(price * eth_delta) / Σ(eth_delta)
        """
        try:
            with open(self.csv_file) as f:
                reader = csv.DictReader(f)
                rows = list(reader)
        except FileNotFoundError:
            return None

        if not rows:
            return None

        total_weighted = 0.0
        total_eth_delta = 0.0

        for row in rows:
            action = row.get("action", "").strip().lower()
            if action != "buy":
                continue
            try:
                price = float(row["price"])
                eth_delta = float(row["eth_delta"])
            except (KeyError, ValueError):
                continue
            if eth_delta <= 0:
                continue
            total_weighted += price * eth_delta
            total_eth_delta += eth_delta

        if total_eth_delta <= 0:
            return None

        return total_weighted / total_eth_delta

    # -------------------------------------------------------------------------
    # Price fetching
    # -------------------------------------------------------------------------

    async def _fetch_price(self, session: aiohttp.ClientSession) -> Optional[float]:
        """Fetch current ETH price from Binance 1h candles via fetch_binance."""
        try:
            # Import locally so the module stays usable without Binance access
            from src.ml_scalper_cli import fetch_binance

            # fetch_binance is a sync wrapper around an async coroutine
            import asyncio
            candles = await fetch_binance(days=1, interval="1h")
            if not candles:
                logger.warning("No candles returned from fetch_binance")
                return None
            return candles[-1].close
        except Exception as e:
            logger.error("Failed to fetch ETH price: %s", e)
            return None

    # -------------------------------------------------------------------------
    # Rate limiting
    # -------------------------------------------------------------------------

    def _last_alert_ts(self) -> float:
        """Return timestamp of last alert, or 0 if none or file missing."""
        try:
            with open(self.alert_file) as f:
                data = json.load(f)
            return float(data.get("ts", 0))
        except (FileNotFoundError, json.JSONDecodeError):
            return 0.0

    def _save_alert_ts(self) -> None:
        """Save current UTC timestamp after sending an alert."""
        self.alert_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.alert_file, "w") as f:
            json.dump({"ts": time.time()}, f)

    def _rate_limited(self) -> bool:
        """Return True if an alert was sent within the last RATE_LIMIT_HOURS hours."""
        elapsed = time.time() - self._last_alert_ts()
        return elapsed < (RATE_LIMIT_HOURS * 3600)

    # -------------------------------------------------------------------------
    # Telegram
    # -------------------------------------------------------------------------

    async def _send_telegram(self, session: aiohttp.ClientSession, text: str) -> None:
        """Send a Telegram message; silently skip if not configured."""
        if not self.tg_enabled:
            logger.info("Telegram not configured — skipping notification")
            return

        url = f"https://api.telegram.org/bot{self.tg_token}/sendMessage"
        try:
            async with session.post(
                url,
                json={"chat_id": self.tg_chat_id, "text": text[:4000]},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    logger.warning("Telegram HTTP %s: %s", resp.status, body)
        except Exception as e:
            logger.warning("Telegram send failed: %s", e)

    # -------------------------------------------------------------------------
    # Core check
    # -------------------------------------------------------------------------

    async def check_and_alert(self, session: aiohttp.ClientSession) -> dict:
        """
        Run one monitoring cycle.

        Returns a summary dict:
            has_position: bool
            eth_balance: float
            avg_entry: float or None
            current_price: float or None
            pnl_pct: float or None
            profit_usd: float or None
            suggested_sell_usd: float or None
            alert_sent: bool
            rate_limited: bool
            equity: float
        """
        result = {
            "has_position": False,
            "eth_balance": 0.0,
            "avg_entry": None,
            "current_price": None,
            "pnl_pct": None,
            "profit_usd": None,
            "suggested_sell_usd": None,
            "alert_sent": False,
            "rate_limited": False,
            "equity": 0.0,
        }

        # 1. Load ETH balance
        eth_balance = self._load_state()
        if eth_balance is None or eth_balance <= 0:
            logger.debug("No ETH position found")
            return result

        result["has_position"] = True
        result["eth_balance"] = eth_balance

        # 2. Compute avg entry from CSV
        avg_entry = self._load_avg_entry()
        if avg_entry is None or avg_entry <= 0:
            logger.debug("No buy rows found in swing_paper.csv")
            return result

        result["avg_entry"] = avg_entry

        # 3. Fetch current ETH price
        current_price = await self._fetch_price(session)
        if current_price is None or current_price <= 0:
            logger.warning("Could not fetch current ETH price")
            return result

        result["current_price"] = current_price

        # 4. Equity
        result["equity"] = eth_balance * current_price

        # 5. Check profit threshold
        threshold_price = avg_entry * PROFIT_THRESHOLD
        if current_price <= threshold_price:
            pnl_pct = (current_price - avg_entry) / avg_entry * 100
            logger.info(
                "Equity=%.2f PnL=%.2f%% ETH=%.4f — below 5%% threshold, no alert",
                result["equity"], pnl_pct, eth_balance,
            )
            return result

        # 6. Compute profit metrics
        pnl_pct = (current_price - avg_entry) / avg_entry * 100
        profit_usd = eth_balance * (current_price - avg_entry)
        suggested_sell_usd = profit_usd * 0.25

        result["pnl_pct"] = pnl_pct
        result["profit_usd"] = profit_usd
        result["suggested_sell_usd"] = suggested_sell_usd

        # 7. Rate limit check
        if self._rate_limited():
            result["rate_limited"] = True
            logger.info(
                "Equity=%.2f PnL=+%.2f%% ETH=%.4f — rate limited, no alert sent",
                result["equity"], pnl_pct, eth_balance,
            )
            return result

        # 8. Send Telegram alert
        msg = (
            f"🎯 Swing Bot — Take Profit Signal\n"
            f"Avg Entry : ${avg_entry:.2f}\n"
            f"Current   : ${current_price:.2f}\n"
            f"Profit    : +{pnl_pct:.2f}% (${profit_usd:.2f})\n"
            f"💡 Recommendation: SELL 25% of profit = ${suggested_sell_usd:.2f}"
        )
        await self._send_telegram(session, msg)
        self._save_alert_ts()
        result["alert_sent"] = True

        logger.info(
            "Equity=%.2f PnL=+%.2f%% ETH=%.4f — ALERT SENT: sell 25%% = $%.2f",
            result["equity"], pnl_pct, eth_balance, suggested_sell_usd,
        )
        return result