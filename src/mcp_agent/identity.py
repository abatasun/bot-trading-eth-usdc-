"""ERC-8004 Identity module — on-chain identity registration and verification.

Handles agent identity registration on Base via ERC-8004, metadata updates,
peer verification, and request signing for inter-agent communication.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any

import aiohttp
from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import AsyncWeb3, Web3
from web3.exceptions import TransactionNotFound

from src.mcp_agent.models import AgentMetadata

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Result models
# ---------------------------------------------------------------------------


@dataclass
class RegistrationResult:
    """Result of an ERC-8004 identity registration."""

    success: bool
    tx_hash: str = ""
    block_number: int = 0
    error: str = ""
    degraded_mode: bool = False


@dataclass
class UpdateResult:
    """Result of an ERC-8004 metadata update."""

    success: bool
    tx_hash: str = ""
    block_number: int = 0
    error: str = ""


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass
class IdentityConfig:
    """Configuration for the AgentIdentity module."""

    # Private key for signing (hex string with or without 0x prefix)
    private_key: str = ""

    # Chain selection: 8453 = Base mainnet, 84532 = Base Sepolia
    chain_id: int = 8453

    # RPC endpoint for Base
    rpc_url: str = ""

    # ERC-8004 registry contract address
    registry_address: str = ""

    # Retry configuration for registration
    max_retries: int = 3
    retry_delays: list[float] = field(default_factory=lambda: [5.0, 15.0, 45.0])

    # Block confirmation settings
    required_confirmations: int = 2
    confirmation_timeout_seconds: float = 60.0

    # Telegram alert config
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    @classmethod
    def from_env(cls) -> IdentityConfig:
        """Load identity configuration from environment variables."""
        chain_id = int(os.getenv("CDP_CHAIN_ID", "8453"))

        # Default RPC URLs for Base
        default_rpc = (
            "https://mainnet.base.org"
            if chain_id == 8453
            else "https://sepolia.base.org"
        )

        return cls(
            private_key=os.getenv("AGENT_PRIVATE_KEY", ""),
            chain_id=chain_id,
            rpc_url=os.getenv("BASE_RPC_URL", default_rpc),
            registry_address=os.getenv("ERC8004_REGISTRY_ADDRESS", ""),
            max_retries=int(os.getenv("IDENTITY_MAX_RETRIES", "3")),
            retry_delays=[5.0, 15.0, 45.0],
            required_confirmations=int(
                os.getenv("IDENTITY_REQUIRED_CONFIRMATIONS", "2")
            ),
            confirmation_timeout_seconds=float(
                os.getenv("IDENTITY_CONFIRMATION_TIMEOUT", "60.0")
            ),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
        )


# ---------------------------------------------------------------------------
# Minimal ERC-8004 Registry ABI (for registration and lookup)
# ---------------------------------------------------------------------------

ERC8004_REGISTRY_ABI: list[dict[str, Any]] = [
    {
        "name": "registerAgent",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {"name": "metadata", "type": "string"},
        ],
        "outputs": [],
    },
    {
        "name": "updateMetadata",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {"name": "metadata", "type": "string"},
        ],
        "outputs": [],
    },
    {
        "name": "isRegistered",
        "type": "function",
        "stateMutability": "view",
        "inputs": [
            {"name": "agent", "type": "address"},
        ],
        "outputs": [
            {"name": "", "type": "bool"},
        ],
    },
    {
        "name": "getMetadata",
        "type": "function",
        "stateMutability": "view",
        "inputs": [
            {"name": "agent", "type": "address"},
        ],
        "outputs": [
            {"name": "", "type": "string"},
        ],
    },
]


# ---------------------------------------------------------------------------
# AgentIdentity implementation
# ---------------------------------------------------------------------------


class AgentIdentity:
    """ERC-8004 on-chain identity management.

    Provides:
    - Registration of agent identity on Base via ERC-8004 registry contract
    - Metadata updates (version, strategies) with block confirmation
    - Peer verification (signature check against registered address)
    - Request signing for inter-agent communication
    - Identity proof headers for outgoing requests
    - Retry with exponential backoff (5s, 15s, 45s) on registration failure
    - Degraded mode (no inter-agent communication) if all retries fail
    """

    def __init__(self, config: IdentityConfig | None = None) -> None:
        self._config = config or IdentityConfig.from_env()
        self._account: Account | None = None
        self._wallet_address: str = ""
        self._is_registered: bool = False
        self._degraded_mode: bool = False
        self._metadata: AgentMetadata | None = None
        self._w3: Web3 | None = None
        self._async_w3: AsyncWeb3 | None = None

        # Initialize account from private key
        if self._config.private_key:
            self._init_account()

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def is_registered(self) -> bool:
        """Whether the agent has successfully registered on-chain."""
        return self._is_registered

    @property
    def is_degraded(self) -> bool:
        """Whether the agent is operating in degraded mode (no inter-agent comms)."""
        return self._degraded_mode

    @property
    def wallet_address(self) -> str:
        """The agent's wallet address derived from the private key."""
        return self._wallet_address

    @property
    def identity_proof_headers(self) -> dict[str, str]:
        """Generate identity proof headers for outgoing requests.

        Returns headers containing:
        - X-Agent-Address: The agent's on-chain registered wallet address
        - X-Agent-Signature: Cryptographic signature of the address (proof of ownership)
        - X-Agent-Chain-Id: The chain ID where the agent is registered

        Returns empty dict if not registered or in degraded mode.
        """
        if not self._is_registered or self._degraded_mode:
            return {}

        if not self._account or not self._wallet_address:
            return {}

        # Sign the wallet address as proof of identity ownership
        proof_payload = self._wallet_address.encode("utf-8")
        signature = self.sign_request(proof_payload)

        return {
            "X-Agent-Address": self._wallet_address,
            "X-Agent-Signature": signature.hex(),
            "X-Agent-Chain-Id": str(self._config.chain_id),
        }

    # ------------------------------------------------------------------
    # Core methods
    # ------------------------------------------------------------------

    async def register(self, metadata: AgentMetadata) -> RegistrationResult:
        """Register agent identity on-chain via ERC-8004 registry.

        Submits a registration transaction with the agent's metadata, then
        waits for at least 2 block confirmations within a 60-second timeout.

        Retries up to 3 times with exponential backoff (5s, 15s, 45s) on failure.
        If all retries fail, logs the failure, sends a Telegram notification,
        and operates in degraded mode without inter-agent communication.

        Args:
            metadata: Agent metadata to register (name, strategies, version, etc.)

        Returns:
            RegistrationResult with success status, tx_hash, and block number.
        """
        if not self._account:
            return RegistrationResult(
                success=False,
                error="No private key configured. Cannot register identity.",
            )

        self._metadata = metadata
        metadata_json = self._encode_metadata(metadata)

        retry_delays = self._config.retry_delays[: self._config.max_retries]

        last_error = ""
        for attempt in range(1, self._config.max_retries + 1):
            logger.info(
                "ERC-8004 registration attempt %d/%d...",
                attempt,
                self._config.max_retries,
            )

            try:
                result = await self._submit_registration_tx(metadata_json)
                if result.success:
                    self._is_registered = True
                    self._degraded_mode = False
                    logger.info(
                        "ERC-8004 registration successful: tx=%s, block=%d",
                        result.tx_hash,
                        result.block_number,
                    )
                    return result
                last_error = result.error
            except Exception as e:
                last_error = str(e)
                logger.warning(
                    "Registration attempt %d failed: %s", attempt, last_error
                )

            # Apply backoff delay before next retry (if not last attempt)
            if attempt <= len(retry_delays):
                delay = retry_delays[attempt - 1]
                logger.info("Retrying in %.1f seconds...", delay)
                await asyncio.sleep(delay)

        # All retries exhausted — enter degraded mode
        logger.error(
            "ERC-8004 registration failed after %d attempts. "
            "Entering degraded mode (no inter-agent communication). "
            "Last error: %s",
            self._config.max_retries,
            last_error,
        )
        self._degraded_mode = True
        self._is_registered = False

        # Send Telegram notification
        await self._send_telegram_alert(
            f"[CRITICAL] ERC-8004 identity registration failed after "
            f"{self._config.max_retries} retries. Agent operating in DEGRADED "
            f"MODE (no inter-agent communication). Last error: {last_error}"
        )

        return RegistrationResult(
            success=False,
            error=f"Registration failed after {self._config.max_retries} retries: {last_error}",
            degraded_mode=True,
        )

    async def update_metadata(self, metadata: AgentMetadata) -> UpdateResult:
        """Update agent metadata on-chain (version/strategy changes).

        Applies the same confirmation and retry logic as initial registration:
        - Waits for 2 block confirmations within 60s timeout
        - Retries up to 3 times with exponential backoff (5s, 15s, 45s)

        Args:
            metadata: Updated agent metadata.

        Returns:
            UpdateResult with success status, tx_hash, and block number.
        """
        if not self._account:
            return UpdateResult(
                success=False,
                error="No private key configured. Cannot update metadata.",
            )

        if not self._is_registered:
            return UpdateResult(
                success=False,
                error="Agent is not registered. Call register() first.",
            )

        metadata_json = self._encode_metadata(metadata)
        retry_delays = self._config.retry_delays[: self._config.max_retries]

        last_error = ""
        for attempt in range(1, self._config.max_retries + 1):
            logger.info(
                "ERC-8004 metadata update attempt %d/%d...",
                attempt,
                self._config.max_retries,
            )

            try:
                result = await self._submit_update_tx(metadata_json)
                if result.success:
                    self._metadata = metadata
                    logger.info(
                        "ERC-8004 metadata update successful: tx=%s, block=%d",
                        result.tx_hash,
                        result.block_number,
                    )
                    return result
                last_error = result.error
            except Exception as e:
                last_error = str(e)
                logger.warning(
                    "Metadata update attempt %d failed: %s", attempt, last_error
                )

            # Apply backoff delay before next retry (if not last attempt)
            if attempt <= len(retry_delays):
                delay = retry_delays[attempt - 1]
                logger.info("Retrying in %.1f seconds...", delay)
                await asyncio.sleep(delay)

        logger.error(
            "ERC-8004 metadata update failed after %d attempts. Last error: %s",
            self._config.max_retries,
            last_error,
        )

        return UpdateResult(
            success=False,
            error=f"Update failed after {self._config.max_retries} retries: {last_error}",
        )

    async def verify_peer(
        self, address: str, signature: bytes, payload: bytes
    ) -> bool:
        """Verify a peer agent's identity by checking signature against registered address.

        Checks:
        1. The signature is valid for the given payload and claimed address
        2. The address is registered in the ERC-8004 registry contract

        Args:
            address: The claimed wallet address of the peer agent.
            signature: The cryptographic signature provided by the peer.
            payload: The original payload that was signed.

        Returns:
            True if signature is valid AND address is registered, False otherwise.
        """
        # Step 1: Verify the signature matches the claimed address
        try:
            recovered_address = self._recover_address(signature, payload)
        except Exception as e:
            logger.warning(
                "Signature verification failed for address %s: %s", address, e
            )
            return False

        if recovered_address.lower() != address.lower():
            logger.warning(
                "Signature mismatch: claimed=%s, recovered=%s",
                address,
                recovered_address,
            )
            return False

        # Step 2: Check if the address is registered in the ERC-8004 registry
        is_registered = await self._check_registry_registration(address)
        if not is_registered:
            logger.warning(
                "Address %s is not registered in ERC-8004 registry.", address
            )
            return False

        return True

    def sign_request(self, payload: bytes) -> bytes:
        """Produce a cryptographic signature of the request payload.

        Signs the payload using the agent's private key via eth_account.
        The signature can be verified by any party using the agent's
        public address.

        Args:
            payload: The request payload bytes to sign.

        Returns:
            The signature bytes (65 bytes: r + s + v).

        Raises:
            RuntimeError: If no private key is configured.
        """
        if not self._account:
            raise RuntimeError(
                "No private key configured. Cannot sign requests."
            )

        message = encode_defunct(primitive=payload)
        signed = self._account.sign_message(message)
        return signed.signature

    # ------------------------------------------------------------------
    # Private helpers — Initialization
    # ------------------------------------------------------------------

    def _init_account(self) -> None:
        """Initialize the eth_account Account from the configured private key."""
        private_key = self._config.private_key
        if not private_key:
            return

        # Ensure 0x prefix
        if not private_key.startswith("0x"):
            private_key = "0x" + private_key

        try:
            self._account = Account.from_key(private_key)
            self._wallet_address = self._account.address
            logger.info(
                "Agent identity initialized: address=%s", self._wallet_address
            )
        except Exception as e:
            logger.error("Failed to initialize account from private key: %s", e)
            self._account = None
            self._wallet_address = ""

    def _get_web3(self) -> Web3:
        """Get or create a synchronous Web3 instance."""
        if self._w3 is None:
            self._w3 = Web3(Web3.HTTPProvider(self._config.rpc_url))
        return self._w3

    # ------------------------------------------------------------------
    # Private helpers — Metadata encoding
    # ------------------------------------------------------------------

    def _encode_metadata(self, metadata: AgentMetadata) -> str:
        """Encode AgentMetadata as a JSON string for on-chain storage."""
        return metadata.model_dump_json()

    # ------------------------------------------------------------------
    # Private helpers — Transaction submission
    # ------------------------------------------------------------------

    async def _submit_registration_tx(
        self, metadata_json: str
    ) -> RegistrationResult:
        """Submit a registration transaction to the ERC-8004 registry.

        Builds and signs the transaction, submits it, then waits for
        the required number of block confirmations within the timeout.
        """
        try:
            tx_hash = await self._send_contract_tx("registerAgent", metadata_json)
            confirmed_block = await self._wait_for_confirmations(tx_hash)

            return RegistrationResult(
                success=True,
                tx_hash=tx_hash,
                block_number=confirmed_block,
            )
        except asyncio.TimeoutError:
            return RegistrationResult(
                success=False,
                error=f"Transaction confirmation timed out after "
                f"{self._config.confirmation_timeout_seconds}s",
            )
        except Exception as e:
            return RegistrationResult(
                success=False,
                error=str(e),
            )

    async def _submit_update_tx(self, metadata_json: str) -> UpdateResult:
        """Submit a metadata update transaction to the ERC-8004 registry.

        Same confirmation logic as registration.
        """
        try:
            tx_hash = await self._send_contract_tx("updateMetadata", metadata_json)
            confirmed_block = await self._wait_for_confirmations(tx_hash)

            return UpdateResult(
                success=True,
                tx_hash=tx_hash,
                block_number=confirmed_block,
            )
        except asyncio.TimeoutError:
            return UpdateResult(
                success=False,
                error=f"Transaction confirmation timed out after "
                f"{self._config.confirmation_timeout_seconds}s",
            )
        except Exception as e:
            return UpdateResult(
                success=False,
                error=str(e),
            )

    async def _send_contract_tx(
        self, function_name: str, metadata_json: str
    ) -> str:
        """Build, sign, and send a transaction to the ERC-8004 registry contract.

        Args:
            function_name: The contract function to call ('registerAgent' or 'updateMetadata').
            metadata_json: The JSON-encoded metadata string.

        Returns:
            The transaction hash as a hex string.
        """
        w3 = self._get_web3()

        if not self._config.registry_address:
            raise RuntimeError(
                "ERC8004_REGISTRY_ADDRESS not configured. "
                "Set the environment variable."
            )

        registry = w3.eth.contract(
            address=Web3.to_checksum_address(self._config.registry_address),
            abi=ERC8004_REGISTRY_ABI,
        )

        # Build the transaction
        nonce = w3.eth.get_transaction_count(self._wallet_address)
        chain_id = self._config.chain_id

        contract_fn = getattr(registry.functions, function_name)
        tx = contract_fn(metadata_json).build_transaction(
            {
                "from": self._wallet_address,
                "nonce": nonce,
                "chainId": chain_id,
                "gas": 200_000,
                "maxFeePerGas": w3.eth.gas_price * 2,
                "maxPriorityFeePerGas": w3.to_wei(0.001, "gwei"),
            }
        )

        # Sign and send
        signed_tx = self._account.sign_transaction(tx)
        tx_hash = w3.eth.send_raw_transaction(signed_tx.raw_transaction)

        return tx_hash.hex()

    async def _wait_for_confirmations(self, tx_hash: str) -> int:
        """Wait for the required number of block confirmations.

        Polls the chain until the transaction has at least
        `required_confirmations` blocks on top of it, or until
        the timeout is reached.

        Args:
            tx_hash: The transaction hash to monitor.

        Returns:
            The block number where the transaction was included.

        Raises:
            asyncio.TimeoutError: If confirmations not reached within timeout.
            RuntimeError: If the transaction reverts.
        """
        w3 = self._get_web3()
        timeout = self._config.confirmation_timeout_seconds
        required = self._config.required_confirmations
        start_time = time.time()

        while True:
            elapsed = time.time() - start_time
            if elapsed >= timeout:
                raise asyncio.TimeoutError(
                    f"Confirmation timeout: {timeout}s elapsed"
                )

            try:
                receipt = w3.eth.get_transaction_receipt(tx_hash)
            except (TransactionNotFound, Exception):
                # Transaction not yet mined
                await asyncio.sleep(2.0)
                continue

            if receipt is None:
                await asyncio.sleep(2.0)
                continue

            # Check if transaction reverted
            if receipt.get("status") == 0:
                raise RuntimeError(
                    f"Transaction reverted: tx_hash={tx_hash}"
                )

            # Check confirmations
            tx_block = receipt["blockNumber"]
            current_block = w3.eth.block_number
            confirmations = current_block - tx_block

            if confirmations >= required:
                return tx_block

            # Not enough confirmations yet, wait and retry
            await asyncio.sleep(2.0)

    # ------------------------------------------------------------------
    # Private helpers — Signature verification
    # ------------------------------------------------------------------

    def _recover_address(self, signature: bytes, payload: bytes) -> str:
        """Recover the signer address from a signature and payload.

        Uses eth_account to recover the address that produced the signature.

        Args:
            signature: The signature bytes (65 bytes).
            payload: The original payload that was signed.

        Returns:
            The recovered checksummed address.
        """
        message = encode_defunct(primitive=payload)
        recovered = Account.recover_message(message, signature=signature)
        return recovered

    # ------------------------------------------------------------------
    # Private helpers — Registry lookup
    # ------------------------------------------------------------------

    async def _check_registry_registration(self, address: str) -> bool:
        """Check if an address is registered in the ERC-8004 registry.

        Calls the `isRegistered` view function on the registry contract.

        Args:
            address: The address to check.

        Returns:
            True if the address is registered, False otherwise.
        """
        if not self._config.registry_address:
            # If no registry configured, cannot verify — reject
            logger.warning(
                "No ERC-8004 registry address configured. "
                "Cannot verify peer registration."
            )
            return False

        try:
            w3 = self._get_web3()
            registry = w3.eth.contract(
                address=Web3.to_checksum_address(self._config.registry_address),
                abi=ERC8004_REGISTRY_ABI,
            )
            is_registered = registry.functions.isRegistered(
                Web3.to_checksum_address(address)
            ).call()
            return bool(is_registered)
        except Exception as e:
            logger.error(
                "Failed to check registry for address %s: %s", address, e
            )
            return False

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
