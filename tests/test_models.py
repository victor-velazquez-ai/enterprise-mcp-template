"""
Tests for the data models module.

Tests validate that:
- Models serialize and deserialize correctly
- Validation catches invalid data
- Factory methods create correct response types
- Token expiry checking works as expected
"""

import pytest
from datetime import datetime, timezone, timedelta

from my_mcp_server.models import (
    TokenInfo,
    EntityRef,
    APIResponse,
    ResponseStatus,
    RecordResponse,
    HealthStatus,
)


class TestTokenInfo:
    """Test OAuth token model."""

    def test_token_not_expired_without_expiry_info(self):
        token = TokenInfo(access_token="test")
        assert token.is_expired() is False

    def test_token_expired(self):
        past = datetime.now(timezone.utc) - timedelta(hours=1)
        token = TokenInfo(access_token="test", expires_at=past)
        assert token.is_expired() is True

    def test_token_not_yet_expired(self):
        future = datetime.now(timezone.utc) + timedelta(hours=1)
        token = TokenInfo(access_token="test", expires_at=future)
        assert token.is_expired() is False

    def test_token_expired_within_buffer(self):
        # Expires in 2 minutes, but buffer is 5 minutes
        near_future = datetime.now(timezone.utc) + timedelta(minutes=2)
        token = TokenInfo(access_token="test", expires_at=near_future)
        assert token.is_expired(buffer_secs=300) is True


class TestEntityRef:
    """Test entity reference model."""

    def test_basic_ref(self):
        ref = EntityRef(id="123")
        assert ref.id == "123"
        assert ref.refName is None

    def test_ref_with_name(self):
        ref = EntityRef(id="123", refName="Test Entity")
        assert ref.refName == "Test Entity"

    def test_ref_allows_extra_fields(self):
        ref = EntityRef(id="123", customField="value")
        assert ref.customField == "value"


class TestAPIResponse:
    """Test standardized API response model."""

    def test_success_factory(self):
        response = APIResponse.success(data={"id": "123"}, status_code=200)
        assert response.ok is True
        assert response.status_code == 200
        assert response.status == ResponseStatus.SUCCESS
        assert response.data == {"id": "123"}

    def test_error_factory(self):
        response = APIResponse.error(
            message="Not found",
            status_code=404,
            code="NOT_FOUND",
        )
        assert response.ok is False
        assert response.status_code == 404
        assert response.status == ResponseStatus.ERROR
        assert len(response.errors) == 1
        assert response.errors[0].code == "NOT_FOUND"

    def test_response_has_timestamp(self):
        response = APIResponse.success(data=None)
        assert response.timestamp is not None


class TestRecordResponse:
    """Test extended record response."""

    def test_record_response_with_id(self):
        response = RecordResponse(
            ok=True,
            status_code=201,
            status=ResponseStatus.SUCCESS,
            internal_id="456",
            record_link="https://api.example.com/records/456",
        )
        assert response.internal_id == "456"
        assert response.record_link is not None
