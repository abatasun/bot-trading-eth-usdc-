"""Agentic Wallet module — CDP Agentic Wallet wrapper with spending policy enforcement.

Wraps `coinbase-agentkit` to provide transaction execution with spending policies,
session management, and dual-chain support (Base mainnet / Base Sepolia).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import aiohttp
from pydantic import BaseModel

from src.mcp_agent.models import (
    PolicyCheckResult,
    SpendingPolicy,
    TransactionRequest,
    TransactionResult,
    WalletSession,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Conditional import for coinbase-agentkit (may not be installed yet)
# ---------------------------------------------------------------------------
try:
    from coinbase_agentkit import AgentKit, AgentKitConfig  # type: ignore[import-untyped]

    _HAS_AGENTKIT = True
except ImportError:
    _HAS_AGENTKIT = False
    AgentKit = None  # type: ignore[assignment,misc]
    AgentKitConfig = None  # type: ignore[assignment,misc]


# ---------------------------------------------------------------------------
# Additional models specific to wallet module
# ---------------------------------------------------------------------------


class WalletBalance(BaseModel):
    """ETH and USDC balances for the agentic wallet."""

    eth_balance: float = 0.0
    usdc_balance: float = 0.0
    chain_id: int = 8453


@dataclass
class WalletConfig:
    """Configuration for the AgenticWallet."""

    # CDP credentials
    cdp_api_key_name: str = ""
    cdp_api_key_private_key: str = ""

    # Chain selection: 8453 = Base mainnet, 84532 = Base Sepolia
    chain_id: int = 8453

    # Spending policy defaults
    max_per_transaction_usdc: float = 500.0
    max_daily_usdc: float = 2000.0

    # Session retry config
    max_retries: int = 5
    retry_base_delay_seconds: float = 5.0

    # Telegram alert config
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    # Event log path
    event_log_file: Path = field(default_factory=lambda: Path("./logs/events.csv"))

    @classmethod
    def from_env(cls) -> WalletConfig:
        """Load wallet configuration from environment variables."""
        return cls(
            cdp_api_key_name=os.getenv("CDP_API_KEY_NAME", ""),
            cdp_api_key_private_key=os.getenv("CDP_API_KEY_PRIVATE_KEY", ""),
            chain_id=int(os.getenv("CDP_CHAIN_ID", "8453")),
            max_per_transaction_usdc=float(
                os.getenv("CDP_MAX_PER_TX_USDC", "500.0")
            ),
            max_daily_usdc=float(os.getenv("CDP_MAX_DAILY_USDC", "2000.0")),
            max_retries=int(os.getenv("CDP_MAX_RETRIES", "5")),
            retry_base_delay_seconds=float(
                os.getenv("CDP_RETRY_BASE_DELAY_SEC", "5.0")
            ),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
            event_log_file=Path(
                os.getenv("EVENT_LOG_FILE", "./logs/events.csv")
            ),
        )


# ---------------------------------------------------------------------------
# AgenticWallet implementation
# ---------------------------------------------------------------------------


class AgenticWallet:
    """CDP Agentic Wallet wrapper with spending policy enforcement.

    Provides:
    - Authentication with Coinbase CDP API
    - Transaction submission through CDP Agentic Wallet API
    - Spending policy enforcement (per-transaction and daily limits)
    - Session monitoring with exponential backoff retry
    - Read-only fallback on max retry exhaustion
    - Dual-chain support (Base mainnet 8453 / Base Sepolia 84532)
    - Event logging for all transactions
    """

    def __init__(self, config: WalletConfig | None = None) -> None:
        self._config = config or WalletConfig.from_env()
        self._session: WalletSession | None = None
        self._spending_policy = SpendingPolicy(
            max_per_transaction_usdc=self._config.max_per_transaction_usdc,
            max_daily_usdc=self._config.max_daily_usdc,
        )
        self._read_only: bool = False
        self._agent_kit: Any = None  # AgentKit instance when available

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def is_session_valid(self) -> bool:
        """Check if the current wallet session is valid and not expired."""
        if self._session is None:
            return False
        if not self._session.is_valid:
            return False
        now_epoch = int(time.time())
        return now_epoch < self._session.expires_at

    @property
    def chain_id(self) -> int:
        """Return configured chain ID (8453 for mainnet, 84532 for testnet)."""
        return self._config.chain_id

    @property
    def is_read_only(self) -> bool:
        """True if wallet has transitioned to read-only fallback mode."""
        return self._read_only

    @property
    def spending_policy(self) -> SpendingPolicy:
        """Return the current spending policy (for external inspection/testing)."""
        return self._spending_policy

    # ------------------------------------------------------------------
    # Core methods
    # ------------------------------------------------------------------

    async def authenticate(self) -> WalletSession:
        """Authenticate with Coinbase CDP API and obtain a wallet session.

        Returns a WalletSession on success. Raises RuntimeError on failure.
        """
        logger.info(
            "Authenticating with CDP API (chain_id=%d)...", self._config.chain_id
        )

        if _HAS_AGENTKIT:
            session = await self._authenticate_via_agentkit()
        else:
            # Fallback: simulate authentication for environments without agentkit
            session = await self._authenticate_fallback()

        self._session = session
        self._read_only = False
        logger.info(
            "Wallet session established: address=%s, expires_at=%d",
            session.wallet_address,
            session.expires_at,
        )
        return session

    async def submit_transaction(
        self, tx: TransactionRequest
    ) -> TransactionResult:
        """Submit a transaction through the CDP Agentic Wallet API.

        Validates spending policy before submission. Records tx_hash, gas_used,
        and execution status in the event log.

        Raises:
            RuntimeError: If wallet is in read-only mode or session is invalid.
        """
        if self._read_only:
            raise RuntimeError(
                "Wallet is in read-only mode. Cannot submit transactions."
            )

        if not self.is_session_valid:
            raise RuntimeError(
                "Wallet session is invalid or expired. Call authenticate() or "
                "refresh_session() first."
            )

        # Check spending policy before submitting
        policy_check = await self.check_spending_policy(tx.amount_in)
        if not policy_check.allowed:
            result = TransactionResult(
                tx_hash="",
                gas_used=0,
                status="failed",
                amount_out=0.0,
                error=f"Spending policy violated: {policy_check.violated_constraint}",
            )
            self._record_event(result, tx)
            return result

        # Execute transaction
        if _HAS_AGENTKIT and self._agent_kit is not None:
            result = await self._submit_via_agentkit(tx)
        else:
            result = await self._submit_fallback(tx)

        # Record spending if successful
        if result.status == "success":
            self._spending_policy.daily_spent_usdc += tx.amount_in

        # Record in event log
        self._record_event(result, tx)

        return result

    async def check_spending_policy(
        self, amount_usdc: float
    ) -> PolicyCheckResult:
        """Check if a transaction amount is allowed by the spending policy.

        Enforces:
        - Per-transaction maximum (default 500 USDC)
        - Daily cumulative maximum (default 2000 USDC)

        Resets daily counter if a new UTC day has started.
        """
        self._reset_daily_if_new_day()

        # Check per-transaction limit
        if amount_usdc > self._spending_policy.max_per_transaction_usdc:
            return PolicyCheckResult(
                allowed=False,
                violated_constraint="per_transaction",
                current_daily_spent=self._spending_policy.daily_spent_usdc,
                remaining_daily=(
                    self._spending_policy.max_daily_usdc
                    - self._spending_policy.daily_spent_usdc
                ),
            )

        # Check daily limit
        projected_daily = self._spending_policy.daily_spent_usdc + amount_usdc
        if projected_daily > self._spending_policy.max_daily_usdc:
            return PolicyCheckResult(
                allowed=False,
                violated_constraint="daily_limit",
                current_daily_spent=self._spending_policy.daily_spent_usdc,
                remaining_daily=(
                    self._spending_policy.max_daily_usdc
                    - self._spending_policy.daily_spent_usdc
                ),
            )

        # All checks passed
        return PolicyCheckResult(
            allowed=True,
            violated_constraint="",
            current_daily_spent=self._spending_policy.daily_spent_usdc,
            remaining_daily=(
                self._spending_policy.max_daily_usdc
                - self._spending_policy.daily_spent_usdc
            ),
        )

    async def get_balance(self) -> WalletBalance:
        """Return ETH and USDC balances for the wallet.

        Requires a valid session. Returns zeros if session is invalid.
        """
        if not self.is_session_valid:
            logger.warning("Cannot get balance: session is invalid.")
            return WalletBalance(chain_id=self._config.chain_id)

        if _HAS_AGENTKIT and self._agent_kit is not None:
            return await self._get_balance_via_agentkit()

        return await self._get_balance_fallback()

    async def refresh_session(self) -> bool:
        """Attempt to refresh the wallet session with exponential backoff.

        Retries up to max_retries (default 5) with exponential backoff
        starting at retry_base_delay_seconds (default 5s).

        On max retries exhausted:
        - Logs the failure
        - Sends a Telegram alert
        - Transitions to read-only mode

        Returns True if session was successfully refreshed, False otherwise.
        """
        max_retries = self._config.max_retries
        base_delay = self._config.retry_base_delay_seconds

        for attempt in range(1, max_retries + 1):
            delay = base_delay * (2 ** (attempt - 1))
            logger.info(
                "Session refresh attempt %d/%d (delay=%.1fs)...",
                attempt,
                max_retries,
                delay,
            )

            try:
                await self.authenticate()
                logger.info("Session refreshed successfully on attempt %d.", attempt)
                return True
            except Exception as e:
                logger.warning(
                    "Session refresh attempt %d failed: %s", attempt, e
                )
                if attempt < max_retries:
                    await asyncio.sleep(delay)

        # Max retries exhausted — transition to read-only
        logger.error(
            "Max retries (%d) exhausted. Transitioning to read-only mode.",
            max_retries,
        )
        self._read_only = True

        # Send Telegram alert
        await self._send_telegram_alert(
            "[CRITICAL] Agentic Wallet session refresh failed after "
            f"{max_retries} retries. Bot is now in READ-ONLY mode. "
            "Manual intervention required."
        )

        return False

    # ------------------------------------------------------------------
    # Private helpers — Authentication
    # ------------------------------------------------------------------

    async def _authenticate_via_agentkit(self) -> WalletSession:
        """Authenticate using the real coinbase-agentkit SDK."""
        try:
            config = AgentKitConfig(
                cdp_api_key_name=self._config.cdp_api_key_name,
                cdp_api_key_private_key=self._config.cdp_api_key_private_key,
                network_id=(
                    "base-mainnet"
                    if self._config.chain_id == 8453
                    else "base-sepolia"
                ),
            )
            self._agent_kit = AgentKit(config)

            # Get wallet address from the agent kit
            wallet_address = self._agent_kit.wallet.default_address.address_id

            return WalletSession(
                session_id=f"cdp-{int(time.time())}",
                wallet_address=wallet_address,
                chain_id=self._config.chain_id,
                expires_at=int(time.time()) + 3600,  # 1 hour session
                is_valid=True,
            )
        except Exception as e:
            raise RuntimeError(f"CDP authentication failed: {e}") from e

    async def _authenticate_fallback(self) -> WalletSession:
        """Fallback authentication when agentkit is not available.

        Used for testing and development environments.
        """
        # Validate that we have credentials configured
        if not self._config.cdp_api_key_name:
            raise RuntimeError(
                "CDP_API_KEY_NAME not configured. Set environment variable or "
                "provide config."
            )

        return WalletSession(
            session_id=f"fallback-{int(time.time())}",
            wallet_address="0x" + "0" * 40,  # placeholder
            chain_id=self._config.chain_id,
            expires_at=int(time.time()) + 3600,  # 1 hour session
            is_valid=True,
        )

    # ------------------------------------------------------------------
    # Private helpers — Transaction submission
    # ------------------------------------------------------------------

    async def _submit_via_agentkit(self, tx: TransactionRequest) -> TransactionResult:
        """Submit transaction via the real agentkit SDK."""
        try:
            # Use agentkit to execute the swap
            result = await asyncio.to_thread(
                self._agent_kit.wallet.trade,
                amount=str(tx.amount_in),
                from_asset_id=tx.token_in,
                to_asset_id=tx.token_out,
            )

            return TransactionResult(
                tx_hash=result.transaction_hash or "",
                gas_used=int(result.gas_used or 0),
                status="success",
                amount_out=float(result.amount_out or 0.0),
            )
        except Exception as e:
            logger.error("Transaction submission failed: %s", e)
            return TransactionResult(
                tx_hash="",
                gas_used=0,
                status="failed",
                error=str(e),
            )

    async def _submit_fallback(self, tx: TransactionRequest) -> TransactionResult:
        """Fallback transaction submission (for testing without agentkit).

        In production, this would route through the CDP REST API directly.
        """
        logger.warning(
            "Using fallback transaction submission (agentkit not available)."
        )
        # Simulate a pending transaction for testing
        return TransactionResult(
            tx_hash=f"0x{'a' * 64}",
            gas_used=21000,
            status="pending",
            amount_out=tx.min_amount_out,
        )

    # ------------------------------------------------------------------
    # Private helpers — Balance
    # ------------------------------------------------------------------

    async def _get_balance_via_agentkit(self) -> WalletBalance:
        """Get balance via the real agentkit SDK."""
        try:
            eth_balance = float(
                await asyncio.to_thread(
                    self._agent_kit.wallet.balance, "eth"
                )
            )
            usdc_balance = float(
                await asyncio.to_thread(
                    self._agent_kit.wallet.balance, "usdc"
                )
            )
            return WalletBalance(
                eth_balance=eth_balance,
                usdc_balance=usdc_balance,
                chain_id=self._config.chain_id,
            )
        except Exception as e:
            logger.error("Failed to get balance via agentkit: %s", e)
            return WalletBalance(chain_id=self._config.chain_id)

    async def _get_balance_fallback(self) -> WalletBalance:
        """Fallback balance retrieval (for testing without agentkit)."""
        return WalletBalance(
            eth_balance=0.0,
            usdc_balance=0.0,
            chain_id=self._config.chain_id,
        )

    # ------------------------------------------------------------------
    # Private helpers — Spending policy
    # ------------------------------------------------------------------

    def _reset_daily_if_new_day(self) -> None:
        """Reset daily spending counter if a new UTC day has started."""
        today_str = date.today().isoformat()
        if self._spending_policy.last_reset_date != today_str:
            self._spending_policy.daily_spent_usdc = 0.0
            self._spending_policy.last_reset_date = today_str

    # ------------------------------------------------------------------
    # Private helpers — Event logging
    # ------------------------------------------------------------------

    def _record_event(
        self, result: TransactionResult, tx: TransactionRequest
    ) -> None:
        """Record transaction in the event log (CSV format).

        Fields: timestamp, tx_hash, gas_used, status, action, token_in,
        token_out, amount_in, amount_out, error
        """
        log_file = self._config.event_log_file
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)

            # Write header if file doesn't exist
            write_header = not log_file.exists()

            with open(log_file, "a", encoding="utf-8") as f:
                if write_header:
                    f.write(
                        "timestamp,tx_hash,gas_used,status,action,"
                        "token_in,token_out,amount_in,amount_out,error\n"
                    )
                timestamp = datetime.now(timezone.utc).isoformat()
                # Escape commas in error field
                error_safe = result.error.replace(",", ";") if result.error else ""
                f.write(
                    f"{timestamp},{result.tx_hash},{result.gas_used},"
                    f"{result.status},{tx.action},{tx.token_in},{tx.token_out},"
                    f"{tx.amount_in},{result.amount_out},{error_safe}\n"
                )
        except Exception as e:
            logger.error("Failed to record event: %s", e)

    # ------------------------------------------------------------------
    # Private helpers — Telegram alerts
    # ------------------------------------------------------------------

    async def _send_telegram_alert(self, message: str) -> None:
        """Send a Telegram alert to the configured chat."""
        token = self._config.telegram_bot_token
        chat_id = self._config.telegram_chat_id

        if not token or not chat_id:
            logger.warning(
                "Telegram not configured — alert not sent: %s", message
            )
            return

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    url,
                    json={"chat_id": chat_id, "text": message[:4000]},
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as resp:
                    if resp.status >= 400:
                        body = await resp.text()
                        logger.warning(
                            "Telegram alert HTTP %s: %s", resp.status, body
                        )
        except Exception as e:
            logger.warning("Telegram alert send failed: %s", e)
