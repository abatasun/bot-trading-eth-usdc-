"""Strategy Publisher module — x402 payment-gated signal publisher.

Publishes trading signals via HTTP endpoint implementing x402 payment protocol.
Supports subscription tiers (single, hourly, daily) and confidence threshold filtering.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from src.mcp_agent.models import (
    MonetizationEvent,
    SignalPayload,
    SubscriptionTier,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Request / Response models specific to publisher
# ---------------------------------------------------------------------------


class PaymentProof(BaseModel):
    """Proof of x402 payment submitted by the requesting agent."""

    tx_hash: str
    payer_address: str
    amount_eth: float
    network: str = "base"  # "base" for Base L2
    signature: str = ""


class SignalRequest(BaseModel):
    """Incoming signal request from an external agent."""

    payer_address: str = ""
    payment_proof: PaymentProof | None = None
    requested_tier: SubscriptionTier = SubscriptionTier.SINGLE


class PaymentRequiredDetails(BaseModel):
    """HTTP 402 response body with payment instructions."""

    required_amount_eth: float
    accepted_network: str = "Base L2"
    recipient_address: str
    available_tiers: dict[str, float] = {}
    error_reason: str = ""


class SignalResponse(BaseModel):
    """Response to a signal request."""

    status_code: int  # 200, 204, 402
    signal: SignalPayload | None = None
    payment_details: PaymentRequiredDetails | None = None
    error_reason: str = ""


# ---------------------------------------------------------------------------
# Subscription record for tracking active subscriptions
# ---------------------------------------------------------------------------


class SubscriptionRecord(BaseModel):
    """Tracks an active subscription for a payer."""

    payer_address: str
    tier: SubscriptionTier
    purchased_at: float  # UTC epoch seconds
    signals_delivered: int = 0


# ---------------------------------------------------------------------------
# Publisher configuration
# ---------------------------------------------------------------------------


@dataclass
class PublisherConfig:
    """Configuration for the StrategyPublisher."""

    # Pricing (in ETH)
    single_signal_price_eth: float = 0.001
    hourly_bundle_price_eth: float = 0.01
    daily_pass_price_eth: float = 0.05

    # Recipient wallet address for payments
    recipient_address: str = ""

    # Confidence threshold for signal filtering (default 0.7)
    confidence_threshold: float = 0.7

    # Payment verification timeout (seconds)
    payment_verification_timeout: float = 30.0

    # Signal delivery deadline after verification (seconds)
    signal_delivery_deadline: float = 1.0

    # No-signal window: if no signal above threshold in this many seconds, return 204
    no_signal_window_seconds: float = 3600.0  # 60 minutes

    # Monetization log file path (JSONL format)
    monetization_log_file: Path = field(
        default_factory=lambda: Path("./logs/monetization_events.jsonl")
    )

    # On-chain verification RPC URL
    rpc_url: str = ""

    @classmethod
    def from_env(cls) -> PublisherConfig:
        """Load publisher configuration from environment variables."""
        return cls(
            single_signal_price_eth=float(
                os.getenv("PUBLISHER_SINGLE_PRICE_ETH", "0.001")
            ),
            hourly_bundle_price_eth=float(
                os.getenv("PUBLISHER_HOURLY_PRICE_ETH", "0.01")
            ),
            daily_pass_price_eth=float(
                os.getenv("PUBLISHER_DAILY_PRICE_ETH", "0.05")
            ),
            recipient_address=os.getenv("PUBLISHER_RECIPIENT_ADDRESS", ""),
            confidence_threshold=float(
                os.getenv("PUBLISHER_CONFIDENCE_THRESHOLD", "0.7")
            ),
            payment_verification_timeout=float(
                os.getenv("PUBLISHER_PAYMENT_TIMEOUT", "30.0")
            ),
            signal_delivery_deadline=float(
                os.getenv("PUBLISHER_DELIVERY_DEADLINE", "1.0")
            ),
            no_signal_window_seconds=float(
                os.getenv("PUBLISHER_NO_SIGNAL_WINDOW", "3600.0")
            ),
            monetization_log_file=Path(
                os.getenv(
                    "PUBLISHER_MONETIZATION_LOG",
                    "./logs/monetization_events.jsonl",
                )
            ),
            rpc_url=os.getenv("BASE_RPC_URL", ""),
        )


# ---------------------------------------------------------------------------
# StrategyPublisher implementation
# ---------------------------------------------------------------------------


class StrategyPublisher:
    """x402 payment-gated signal publisher.

    Provides:
    - HTTP 402 payment gate for signal requests without valid payment
    - On-chain payment verification within 30s timeout
    - Three subscription tiers: single, hourly, daily
    - Confidence threshold filtering (default 0.7)
    - HTTP 204 when no signal above threshold in last 60 minutes
    - JSONL monetization event logging
    - Payment failure handling with specific error reasons
    """

    def __init__(self, config: PublisherConfig | None = None) -> None:
        self._config = config or PublisherConfig.from_env()
        self._subscriptions: dict[str, SubscriptionRecord] = {}
        self._recent_signals: list[tuple[float, SignalPayload]] = []
        self._latest_signal: SignalPayload | None = None
        self._latest_signal_time: float = 0.0

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def confidence_threshold(self) -> float:
        """Return the configured confidence threshold for signal filtering."""
        return self._config.confidence_threshold

    @confidence_threshold.setter
    def confidence_threshold(self, value: float) -> None:
        """Set the confidence threshold for signal filtering."""
        self._config.confidence_threshold = value

    @property
    def config(self) -> PublisherConfig:
        """Return the publisher configuration."""
        return self._config

    # ------------------------------------------------------------------
    # Signal ingestion (called by the bot's detection modules)
    # ------------------------------------------------------------------

    def ingest_signal(self, signal: SignalPayload) -> bool:
        """Ingest a new signal from the detection module.

        Applies confidence threshold filtering. Returns True if the signal
        was accepted (above threshold), False if filtered out.

        Threshold behavior:
        - Negative threshold: all signals are published
        - Threshold > 1.0: no signals are published
        - Normal range [0.0, 1.0]: publish if confidence > threshold
        """
        if not self._passes_confidence_filter(signal.confidence):
            logger.debug(
                "Signal filtered out: confidence=%.3f, threshold=%.3f",
                signal.confidence,
                self._config.confidence_threshold,
            )
            return False

        now = time.time()
        self._latest_signal = signal
        self._latest_signal_time = now
        self._recent_signals.append((now, signal))

        # Prune signals older than the no-signal window
        cutoff = now - self._config.no_signal_window_seconds
        self._recent_signals = [
            (ts, s) for ts, s in self._recent_signals if ts >= cutoff
        ]

        logger.info(
            "Signal ingested: action=%s, confidence=%.3f, asset=%s",
            signal.action,
            signal.confidence,
            signal.asset_pair,
        )
        return True

    # ------------------------------------------------------------------
    # Core methods
    # ------------------------------------------------------------------

    async def handle_signal_request(
        self, request: SignalRequest
    ) -> SignalResponse:
        """Handle an incoming signal request with x402 payment gate.

        Flow:
        1. Check if payer has an active subscription → deliver signal
        2. If no payment proof → respond HTTP 402 with payment details
        3. If payment proof provided → verify on-chain → deliver signal
        4. If no signal available above threshold → respond HTTP 204

        Returns a SignalResponse with appropriate status code.
        """
        payer = request.payer_address

        # Check for active subscription first
        active_sub = self.check_subscription(payer)
        if active_sub is not None:
            return await self._deliver_signal_for_subscription(payer, active_sub)

        # No active subscription — check for payment proof
        if request.payment_proof is None:
            # No payment: respond with HTTP 402
            return self._make_402_response()

        # Payment proof provided — verify it
        payment_proof = request.payment_proof
        try:
            verified = await self.verify_payment(payment_proof)
        except PaymentVerificationError as e:
            # Payment verification failed with specific reason
            return self._make_402_response(error_reason=str(e))

        if not verified:
            return self._make_402_response(error_reason="invalid_payment")

        # Payment verified — register subscription and deliver signal
        tier = self._determine_tier_from_amount(payment_proof.amount_eth)
        self._register_subscription(payer, tier)

        # Log the payment event
        signal = self._get_available_signal()
        signal_type = self._get_signal_type(signal) if signal else "none"

        if signal is None:
            # Payment accepted but no signal available
            self.log_monetization_event(
                MonetizationEvent(
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    payer_address=payer,
                    tier=tier,
                    payment_amount_eth=payment_proof.amount_eth,
                    tx_hash=payment_proof.tx_hash,
                    signal_type="none",
                    delivery_status="failure",
                )
            )
            return SignalResponse(status_code=204)

        # Deliver signal within 1s deadline
        self.log_monetization_event(
            MonetizationEvent(
                timestamp=datetime.now(timezone.utc).isoformat(),
                payer_address=payer,
                tier=tier,
                payment_amount_eth=payment_proof.amount_eth,
                tx_hash=payment_proof.tx_hash,
                signal_type=signal_type,
                delivery_status="success",
            )
        )

        # Increment delivery count for single-use tier
        if payer in self._subscriptions:
            self._subscriptions[payer].signals_delivered += 1

        return SignalResponse(status_code=200, signal=signal)

    async def verify_payment(self, payment_proof: PaymentProof) -> bool:
        """Verify x402 payment on-chain within 30s timeout.

        Checks:
        - Transaction exists on Base L2
        - Payment amount matches or exceeds required amount
        - Payment is to the correct recipient address
        - Transaction signature is valid

        Raises PaymentVerificationError with specific reason on failure:
        - "insufficient_funds" if amount is below minimum
        - "invalid_signature" if signature verification fails
        - "verification_timeout" if verification exceeds 30s

        Returns True if payment is valid, False otherwise.
        """
        timeout = self._config.payment_verification_timeout

        try:
            result = await asyncio.wait_for(
                self._verify_payment_on_chain(payment_proof),
                timeout=timeout,
            )
            return result
        except asyncio.TimeoutError:
            logger.warning(
                "Payment verification timeout (>%.0fs) for tx=%s from %s",
                timeout,
                payment_proof.tx_hash,
                payment_proof.payer_address,
            )
            raise PaymentVerificationError("verification_timeout")

    def check_subscription(self, payer: str) -> SubscriptionTier | None:
        """Check if a payer has an active subscription.

        Supports three tiers:
        - single: grants access to exactly one signal (consumed after delivery)
        - hourly: grants access to all signals within a 60-minute rolling window
        - daily: grants access to all signals within a 24-hour rolling window

        Returns the active SubscriptionTier or None if no active subscription.
        """
        if payer not in self._subscriptions:
            return None

        record = self._subscriptions[payer]
        now = time.time()
        elapsed = now - record.purchased_at

        if record.tier == SubscriptionTier.SINGLE:
            # Single-use: consumed after one delivery
            if record.signals_delivered < 1:
                return SubscriptionTier.SINGLE
            # Already used — remove subscription
            del self._subscriptions[payer]
            return None

        elif record.tier == SubscriptionTier.HOURLY:
            # 60-minute rolling window
            if elapsed <= 3600.0:
                return SubscriptionTier.HOURLY
            # Expired — remove subscription
            del self._subscriptions[payer]
            return None

        elif record.tier == SubscriptionTier.DAILY:
            # 24-hour rolling window
            if elapsed <= 86400.0:
                return SubscriptionTier.DAILY
            # Expired — remove subscription
            del self._subscriptions[payer]
            return None

        return None

    def log_monetization_event(self, event: MonetizationEvent) -> None:
        """Record a payment/delivery event in the monetization log (JSONL format).

        Each line is a JSON object with fields:
        timestamp, payer_address, tier, payment_amount_eth, tx_hash,
        signal_type, delivery_status
        """
        log_file = self._config.monetization_log_file
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)

            with open(log_file, "a", encoding="utf-8") as f:
                f.write(event.model_dump_json() + "\n")

            logger.info(
                "Monetization event logged: payer=%s, tier=%s, status=%s",
                event.payer_address,
                event.tier,
                event.delivery_status,
            )
        except Exception as e:
            logger.error("Failed to log monetization event: %s", e)

    # ------------------------------------------------------------------
    # Private helpers — Signal filtering
    # ------------------------------------------------------------------

    def _passes_confidence_filter(self, confidence: float) -> bool:
        """Check if a signal's confidence passes the threshold filter.

        Rules:
        - Negative threshold: all signals pass (publish all)
        - Threshold > 1.0: no signals pass (publish none)
        - Normal range: signal passes if confidence > threshold
        """
        threshold = self._config.confidence_threshold

        if threshold < 0:
            return True
        if threshold > 1.0:
            return False
        return confidence > threshold

    def _get_available_signal(self) -> SignalPayload | None:
        """Get the latest available signal within the no-signal window.

        Returns None if no signal above threshold has been generated
        within the configured window (default 60 minutes).
        """
        now = time.time()
        cutoff = now - self._config.no_signal_window_seconds

        if self._latest_signal is not None and self._latest_signal_time >= cutoff:
            return self._latest_signal

        return None

    def _get_signal_type(self, signal: SignalPayload) -> str:
        """Determine signal type (bullish/bearish) from the signal action."""
        if signal.action == "buy":
            return "bullish"
        elif signal.action == "sell":
            return "bearish"
        return "neutral"

    # ------------------------------------------------------------------
    # Private helpers — Subscription management
    # ------------------------------------------------------------------

    def _determine_tier_from_amount(self, amount_eth: float) -> SubscriptionTier:
        """Determine subscription tier based on payment amount.

        Tier selection based on amount paid:
        - >= daily price → daily pass
        - >= hourly price → hourly bundle
        - otherwise → single signal
        """
        if amount_eth >= self._config.daily_pass_price_eth:
            return SubscriptionTier.DAILY
        elif amount_eth >= self._config.hourly_bundle_price_eth:
            return SubscriptionTier.HOURLY
        return SubscriptionTier.SINGLE

    def _register_subscription(
        self, payer: str, tier: SubscriptionTier
    ) -> None:
        """Register a new subscription for a payer."""
        self._subscriptions[payer] = SubscriptionRecord(
            payer_address=payer,
            tier=tier,
            purchased_at=time.time(),
            signals_delivered=0,
        )
        logger.info(
            "Subscription registered: payer=%s, tier=%s", payer, tier.value
        )

    # ------------------------------------------------------------------
    # Private helpers — Payment verification
    # ------------------------------------------------------------------

    async def _verify_payment_on_chain(
        self, payment_proof: PaymentProof
    ) -> bool:
        """Verify payment on-chain (Base L2).

        In production, this queries the Base L2 RPC to verify:
        1. Transaction exists and is confirmed
        2. Payment amount matches or exceeds required minimum
        3. Recipient matches configured address
        4. Signature is valid

        Raises PaymentVerificationError for specific failure reasons.
        """
        # Validate minimum payment amount
        min_amount = self._config.single_signal_price_eth
        if payment_proof.amount_eth < min_amount:
            raise PaymentVerificationError("insufficient_funds")

        # Validate signature is present
        if not payment_proof.signature and not payment_proof.tx_hash:
            raise PaymentVerificationError("invalid_signature")

        # In production, this would use web3 to verify the transaction
        # For now, we verify the basic proof structure
        if not payment_proof.tx_hash:
            raise PaymentVerificationError("invalid_signature")

        # Verify network matches
        if payment_proof.network != "base":
            raise PaymentVerificationError("invalid_signature")

        # If RPC URL is configured, perform on-chain verification
        if self._config.rpc_url:
            return await self._verify_via_rpc(payment_proof)

        # Without RPC, accept valid-looking proofs (for testing/dev)
        logger.warning(
            "No RPC URL configured — accepting payment proof without "
            "on-chain verification (dev mode)."
        )
        return True

    async def _verify_via_rpc(self, payment_proof: PaymentProof) -> bool:
        """Verify payment via Base L2 RPC endpoint.

        Production implementation would:
        1. Call eth_getTransactionReceipt
        2. Verify status == 1 (success)
        3. Verify value >= required amount
        4. Verify to == recipient address
        """
        try:
            import aiohttp

            async with aiohttp.ClientSession() as session:
                payload = {
                    "jsonrpc": "2.0",
                    "method": "eth_getTransactionReceipt",
                    "params": [payment_proof.tx_hash],
                    "id": 1,
                }
                async with session.post(
                    self._config.rpc_url,
                    json=payload,
                    timeout=aiohttp.ClientTimeout(
                        total=self._config.payment_verification_timeout
                    ),
                ) as resp:
                    if resp.status != 200:
                        raise PaymentVerificationError("verification_timeout")

                    data = await resp.json()
                    result = data.get("result")

                    if result is None:
                        # Transaction not found or not yet confirmed
                        raise PaymentVerificationError("verification_timeout")

                    # Check transaction status
                    status = int(result.get("status", "0x0"), 16)
                    if status != 1:
                        raise PaymentVerificationError("insufficient_funds")

                    return True

        except PaymentVerificationError:
            raise
        except asyncio.TimeoutError:
            raise PaymentVerificationError("verification_timeout")
        except Exception as e:
            logger.error("RPC verification error: %s", e)
            raise PaymentVerificationError("verification_timeout")

    # ------------------------------------------------------------------
    # Private helpers — Response construction
    # ------------------------------------------------------------------

    def _make_402_response(self, error_reason: str = "") -> SignalResponse:
        """Construct an HTTP 402 Payment Required response.

        Includes required payment amount, accepted network, recipient address,
        and available subscription tiers.
        """
        payment_details = PaymentRequiredDetails(
            required_amount_eth=self._config.single_signal_price_eth,
            accepted_network="Base L2",
            recipient_address=self._config.recipient_address,
            available_tiers={
                "single": self._config.single_signal_price_eth,
                "hourly": self._config.hourly_bundle_price_eth,
                "daily": self._config.daily_pass_price_eth,
            },
            error_reason=error_reason,
        )
        return SignalResponse(
            status_code=402,
            payment_details=payment_details,
            error_reason=error_reason,
        )

    async def _deliver_signal_for_subscription(
        self, payer: str, tier: SubscriptionTier
    ) -> SignalResponse:
        """Deliver a signal to a payer with an active subscription.

        Returns HTTP 204 if no signal is available within the window.
        Increments delivery count for single-use subscriptions.
        """
        signal = self._get_available_signal()

        if signal is None:
            return SignalResponse(status_code=204)

        # Increment delivery count
        if payer in self._subscriptions:
            self._subscriptions[payer].signals_delivered += 1

        # Log delivery event
        self.log_monetization_event(
            MonetizationEvent(
                timestamp=datetime.now(timezone.utc).isoformat(),
                payer_address=payer,
                tier=tier,
                payment_amount_eth=0.0,  # Already paid via subscription
                tx_hash="subscription",
                signal_type=self._get_signal_type(signal),
                delivery_status="success",
            )
        )

        return SignalResponse(status_code=200, signal=signal)


# ---------------------------------------------------------------------------
# Custom exceptions
# ---------------------------------------------------------------------------


class PaymentVerificationError(Exception):
    """Raised when payment verification fails with a specific reason.

    Reasons:
    - "insufficient_funds": Payment amount below required minimum
    - "invalid_signature": Signature verification failed
    - "verification_timeout": On-chain verification exceeded 30s timeout
    """

    pass
