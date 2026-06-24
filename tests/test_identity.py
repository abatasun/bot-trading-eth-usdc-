"""Unit tests for the ERC-8004 AgentIdentity module."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from eth_account import Account

from src.mcp_agent.identity import (
    AgentIdentity,
    IdentityConfig,
    RegistrationResult,
    UpdateResult,
)
from src.mcp_agent.models import AgentMetadata


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

# Well-known test private key (DO NOT use in production)
TEST_PRIVATE_KEY = "0x4c0883a69102937d6231471b5dbb6204fe512961708279f3e6a3b2c1484c9e5e"
TEST_ADDRESS = "0x3ADfFC04972C5a25fA4ae25Edc0569C18De4229c"


@pytest.fixture
def identity_config():
    """Create a test identity config."""
    return IdentityConfig(
        private_key=TEST_PRIVATE_KEY,
        chain_id=84532,
        rpc_url="https://sepolia.base.org",
        registry_address="0x" + "1" * 40,
        max_retries=3,
        retry_delays=[0.01, 0.02, 0.03],  # Fast retries for testing
        required_confirmations=2,
        confirmation_timeout_seconds=5.0,
    )


@pytest.fixture
def identity(identity_config):
    """Create an AgentIdentity instance for testing."""
    return AgentIdentity(identity_config)


@pytest.fixture
def sample_metadata():
    """Create sample agent metadata."""
    return AgentMetadata(
        name="TestBot",
        strategies=["swing_accumulator", "bottom_detection"],
        version="1.0.0",
        operator_contact="test@example.com",
        creation_timestamp=1700000000,
    )


# ---------------------------------------------------------------------------
# Tests — Initialization
# ---------------------------------------------------------------------------


class TestAgentIdentityInit:
    """Tests for AgentIdentity initialization."""

    def test_init_with_valid_private_key(self, identity):
        """Agent identity initializes correctly with a valid private key."""
        assert identity.wallet_address == TEST_ADDRESS
        assert not identity.is_registered
        assert not identity.is_degraded

    def test_init_without_private_key(self):
        """Agent identity handles missing private key gracefully."""
        config = IdentityConfig(private_key="", chain_id=84532)
        identity = AgentIdentity(config)
        assert identity.wallet_address == ""
        assert not identity.is_registered

    def test_init_with_key_without_0x_prefix(self):
        """Agent identity handles private key without 0x prefix."""
        key_no_prefix = TEST_PRIVATE_KEY[2:]  # Remove 0x
        config = IdentityConfig(private_key=key_no_prefix, chain_id=84532)
        identity = AgentIdentity(config)
        assert identity.wallet_address == TEST_ADDRESS


# ---------------------------------------------------------------------------
# Tests — sign_request
# ---------------------------------------------------------------------------


class TestSignRequest:
    """Tests for the sign_request method."""

    def test_sign_request_produces_valid_signature(self, identity):
        """sign_request produces a 65-byte signature that can be verified."""
        payload = b"hello world"
        signature = identity.sign_request(payload)

        assert isinstance(signature, bytes)
        assert len(signature) == 65

    def test_sign_request_signature_verifiable(self, identity):
        """Signature produced by sign_request can be recovered to the correct address."""
        payload = b"test payload for signing"
        signature = identity.sign_request(payload)

        recovered = identity._recover_address(signature, payload)
        assert recovered.lower() == identity.wallet_address.lower()

    def test_sign_request_different_payloads_different_signatures(self, identity):
        """Different payloads produce different signatures."""
        sig1 = identity.sign_request(b"payload one")
        sig2 = identity.sign_request(b"payload two")
        assert sig1 != sig2

    def test_sign_request_without_key_raises(self):
        """sign_request raises RuntimeError when no private key is configured."""
        config = IdentityConfig(private_key="", chain_id=84532)
        identity = AgentIdentity(config)

        with pytest.raises(RuntimeError, match="No private key configured"):
            identity.sign_request(b"test")


# ---------------------------------------------------------------------------
# Tests — verify_peer (signature verification part)
# ---------------------------------------------------------------------------


class TestVerifyPeer:
    """Tests for the verify_peer method."""

    @pytest.mark.asyncio
    async def test_verify_peer_valid_signature_registered(self, identity):
        """verify_peer returns True for valid signature from registered address."""
        payload = b"peer request payload"
        signature = identity.sign_request(payload)

        # Mock the registry check to return True (address is registered)
        with patch.object(
            identity, "_check_registry_registration", new_callable=AsyncMock
        ) as mock_check:
            mock_check.return_value = True
            result = await identity.verify_peer(
                identity.wallet_address, signature, payload
            )
            assert result is True

    @pytest.mark.asyncio
    async def test_verify_peer_invalid_signature(self, identity):
        """verify_peer returns False for invalid signature."""
        payload = b"peer request payload"
        bad_signature = b"\x00" * 65

        result = await identity.verify_peer(
            identity.wallet_address, bad_signature, payload
        )
        assert result is False

    @pytest.mark.asyncio
    async def test_verify_peer_wrong_address(self, identity):
        """verify_peer returns False when signature doesn't match claimed address."""
        payload = b"peer request payload"
        signature = identity.sign_request(payload)

        # Use a different address than the one that signed
        wrong_address = "0x" + "a" * 40

        # Mock registry to return True (so we test the signature check)
        with patch.object(
            identity, "_check_registry_registration", new_callable=AsyncMock
        ) as mock_check:
            mock_check.return_value = True
            result = await identity.verify_peer(wrong_address, signature, payload)
            assert result is False

    @pytest.mark.asyncio
    async def test_verify_peer_unregistered_address(self, identity):
        """verify_peer returns False for valid signature from unregistered address."""
        payload = b"peer request payload"
        signature = identity.sign_request(payload)

        # Mock the registry check to return False (address not registered)
        with patch.object(
            identity, "_check_registry_registration", new_callable=AsyncMock
        ) as mock_check:
            mock_check.return_value = False
            result = await identity.verify_peer(
                identity.wallet_address, signature, payload
            )
            assert result is False


# ---------------------------------------------------------------------------
# Tests — identity_proof_headers
# ---------------------------------------------------------------------------


class TestIdentityProofHeaders:
    """Tests for the identity_proof_headers property."""

    def test_headers_empty_when_not_registered(self, identity):
        """identity_proof_headers returns empty dict when not registered."""
        assert identity.identity_proof_headers == {}

    def test_headers_empty_in_degraded_mode(self, identity):
        """identity_proof_headers returns empty dict in degraded mode."""
        identity._degraded_mode = True
        assert identity.identity_proof_headers == {}

    def test_headers_populated_when_registered(self, identity):
        """identity_proof_headers returns proper headers when registered."""
        identity._is_registered = True

        headers = identity.identity_proof_headers
        assert "X-Agent-Address" in headers
        assert "X-Agent-Signature" in headers
        assert "X-Agent-Chain-Id" in headers
        assert headers["X-Agent-Address"] == TEST_ADDRESS
        assert headers["X-Agent-Chain-Id"] == "84532"

        # Verify the signature in headers is valid
        sig_hex = headers["X-Agent-Signature"]
        sig_bytes = bytes.fromhex(sig_hex)
        payload = TEST_ADDRESS.encode("utf-8")
        recovered = identity._recover_address(sig_bytes, payload)
        assert recovered.lower() == TEST_ADDRESS.lower()


# ---------------------------------------------------------------------------
# Tests — register (with mocked blockchain)
# ---------------------------------------------------------------------------


class TestRegister:
    """Tests for the register method."""

    @pytest.mark.asyncio
    async def test_register_success(self, identity, sample_metadata):
        """register succeeds when transaction confirms within timeout."""
        with patch.object(
            identity, "_submit_registration_tx", new_callable=AsyncMock
        ) as mock_submit:
            mock_submit.return_value = RegistrationResult(
                success=True, tx_hash="0x" + "a" * 64, block_number=12345
            )

            result = await identity.register(sample_metadata)

            assert result.success is True
            assert result.tx_hash == "0x" + "a" * 64
            assert result.block_number == 12345
            assert identity.is_registered is True
            assert identity.is_degraded is False

    @pytest.mark.asyncio
    async def test_register_retries_on_failure(self, identity, sample_metadata):
        """register retries up to 3 times with exponential backoff."""
        call_count = 0

        async def mock_submit(metadata_json):
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                return RegistrationResult(
                    success=False, error="tx reverted"
                )
            return RegistrationResult(
                success=True, tx_hash="0x" + "b" * 64, block_number=99999
            )

        with patch.object(
            identity, "_submit_registration_tx", side_effect=mock_submit
        ):
            result = await identity.register(sample_metadata)

            assert result.success is True
            assert call_count == 3  # Failed twice, succeeded on third

    @pytest.mark.asyncio
    async def test_register_degraded_mode_after_all_retries_fail(
        self, identity, sample_metadata
    ):
        """register enters degraded mode after all retries fail."""
        with patch.object(
            identity, "_submit_registration_tx", new_callable=AsyncMock
        ) as mock_submit:
            mock_submit.return_value = RegistrationResult(
                success=False, error="network error"
            )

            # Mock telegram to avoid real HTTP calls
            with patch.object(
                identity, "_send_telegram_alert", new_callable=AsyncMock
            ):
                result = await identity.register(sample_metadata)

                assert result.success is False
                assert result.degraded_mode is True
                assert identity.is_degraded is True
                assert identity.is_registered is False
                assert mock_submit.call_count == 3

    @pytest.mark.asyncio
    async def test_register_without_private_key(self, sample_metadata):
        """register fails immediately without a private key."""
        config = IdentityConfig(private_key="", chain_id=84532)
        identity = AgentIdentity(config)

        result = await identity.register(sample_metadata)
        assert result.success is False
        assert "No private key" in result.error


# ---------------------------------------------------------------------------
# Tests — update_metadata (with mocked blockchain)
# ---------------------------------------------------------------------------


class TestUpdateMetadata:
    """Tests for the update_metadata method."""

    @pytest.mark.asyncio
    async def test_update_metadata_success(self, identity, sample_metadata):
        """update_metadata succeeds when registered and tx confirms."""
        identity._is_registered = True

        with patch.object(
            identity, "_submit_update_tx", new_callable=AsyncMock
        ) as mock_submit:
            mock_submit.return_value = UpdateResult(
                success=True, tx_hash="0x" + "c" * 64, block_number=55555
            )

            new_metadata = AgentMetadata(
                name="TestBot",
                strategies=["swing_accumulator", "rsi_divergence"],
                version="1.1.0",
                operator_contact="test@example.com",
                creation_timestamp=1700000000,
            )
            result = await identity.update_metadata(new_metadata)

            assert result.success is True
            assert result.tx_hash == "0x" + "c" * 64

    @pytest.mark.asyncio
    async def test_update_metadata_fails_when_not_registered(
        self, identity, sample_metadata
    ):
        """update_metadata fails if agent is not registered."""
        assert identity.is_registered is False

        result = await identity.update_metadata(sample_metadata)
        assert result.success is False
        assert "not registered" in result.error

    @pytest.mark.asyncio
    async def test_update_metadata_retries_on_failure(
        self, identity, sample_metadata
    ):
        """update_metadata retries up to 3 times with backoff."""
        identity._is_registered = True
        call_count = 0

        async def mock_submit(metadata_json):
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                return UpdateResult(success=False, error="timeout")
            return UpdateResult(
                success=True, tx_hash="0x" + "d" * 64, block_number=77777
            )

        with patch.object(identity, "_submit_update_tx", side_effect=mock_submit):
            result = await identity.update_metadata(sample_metadata)

            assert result.success is True
            assert call_count == 2
