"""Tests for the health endpoint and related models."""

from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from src.dashboard.backend.main import create_app
from src.dashboard.backend.models import ErrorResponse, FileError, HealthResponse


@pytest.fixture
def app():
    return create_app()


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


class TestHealthEndpoint:
    """Tests for GET /api/health."""

    async def test_returns_200(self, client: AsyncClient):
        resp = await client.get("/api/health")
        assert resp.status_code == 200

    async def test_response_has_status_ok(self, client: AsyncClient):
        resp = await client.get("/api/health")
        body = resp.json()
        assert body["status"] == "ok"

    async def test_response_has_iso8601_timestamp(self, client: AsyncClient):
        resp = await client.get("/api/health")
        body = resp.json()
        # Should be parseable as ISO 8601 and end with Z (UTC)
        ts = body["timestamp"]
        assert ts.endswith("Z")
        # Parse to verify format
        parsed = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")
        assert parsed.year >= 2024

    async def test_timestamp_is_recent(self, client: AsyncClient):
        before = datetime.now(timezone.utc).replace(microsecond=0)
        resp = await client.get("/api/health")
        after = datetime.now(timezone.utc).replace(microsecond=0)
        ts = resp.json()["timestamp"]
        parsed = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
        assert before <= parsed <= after


class TestHealthResponseModel:
    """Tests for the HealthResponse Pydantic model."""

    def test_default_status(self):
        resp = HealthResponse(timestamp="2024-01-15T10:30:00Z")
        assert resp.status == "ok"

    def test_custom_status(self):
        resp = HealthResponse(status="degraded", timestamp="2024-01-15T10:30:00Z")
        assert resp.status == "degraded"

    def test_timestamp_field(self):
        resp = HealthResponse(timestamp="2024-01-15T10:30:00Z")
        assert resp.timestamp == "2024-01-15T10:30:00Z"


class TestErrorResponseModel:
    """Tests for the ErrorResponse Pydantic model."""

    def test_error_only(self):
        resp = ErrorResponse(error="something went wrong")
        assert resp.error == "something went wrong"
        assert resp.details is None

    def test_error_with_details(self):
        resp = ErrorResponse(
            error="file read failed", details={"file": "state.json"}
        )
        assert resp.error == "file read failed"
        assert resp.details == {"file": "state.json"}


class TestFileErrorModel:
    """Tests for the FileError Pydantic model."""

    def test_not_found(self):
        err = FileError(path="/logs/state.json", reason="not_found")
        assert err.path == "/logs/state.json"
        assert err.reason == "not_found"

    def test_permission_denied(self):
        err = FileError(path="/logs/state.json", reason="permission_denied")
        assert err.reason == "permission_denied"

    def test_invalid_json(self):
        err = FileError(path="/logs/state.json", reason="invalid_json")
        assert err.reason == "invalid_json"

    def test_invalid_reason_rejected(self):
        with pytest.raises(Exception):
            FileError(path="/logs/state.json", reason="unknown_reason")
