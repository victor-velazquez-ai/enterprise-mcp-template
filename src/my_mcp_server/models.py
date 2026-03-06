"""
Pydantic data models for {{PROJECT_NAME}}.

=============================================================================
MODULE OVERVIEW
=============================================================================

This module defines all the DATA STRUCTURES used throughout the application.
It uses Pydantic v2 for data validation, serialization, and documentation.

WHY PYDANTIC?
  - Automatic validation: Wrong types are caught immediately, not at runtime in production
  - Serialization: .model_dump() converts to dict, .model_dump_json() to JSON
  - Documentation: Field descriptions become part of auto-generated API docs
  - IDE support: Full type hints and autocompletion

MODEL CATEGORIES:
  1. Token Models       - OAuth token data structures
  2. Entity References  - Foreign key references to upstream records
  3. Record Models      - Business entity payloads (customize these!)
  4. Response Models    - Standardized API response wrappers

TEMPLATE NOTE:
  - Keep TokenInfo and APIResponse as-is (they're generic enough for any MCP)
  - Replace the example EntityRef subclasses with your domain entities
  - Replace ExpenseLineItem/ExpenseReportPayload with your domain records
  - The APIResponse pattern (ok, status_code, data, errors) is a proven standard

BEST PRACTICE:
  Always return APIResponse from your tools. It provides a consistent interface
  that AI clients can rely on, regardless of whether the operation succeeded or failed.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Union
from pydantic import BaseModel, Field


# =============================================================================
# TOKEN MODELS
# =============================================================================

class TokenInfo(BaseModel):
    """
    Represents an OAuth 2.0 token with metadata.
    
    This model captures the full lifecycle of an OAuth token:
    - Access token (for making API calls)
    - Refresh token (for getting new access tokens)
    - Expiry information (when the token becomes invalid)
    
    TOKEN LIFECYCLE:
      1. User authenticates -> we get access_token + refresh_token
      2. Access token is used for API calls (typically valid 60 min)
      3. Before expiry, we use refresh_token to get a new access_token
      4. Refresh token can also expire (typically valid 7 days)
      5. When refresh token expires, user must re-authenticate
    """

    access_token: str = Field(..., description="The OAuth access token for API calls")
    token_type: str = Field(default="Bearer", description="Token type (almost always 'Bearer')")
    expires_in: Optional[int] = Field(default=None, description="Token lifetime in seconds")
    refresh_token: Optional[str] = Field(default=None, description="Token used to refresh the access token")
    scope: Optional[str] = Field(default=None, description="OAuth scopes granted")
    issued_at: Optional[datetime] = Field(default=None, description="When the token was issued")
    expires_at: Optional[datetime] = Field(default=None, description="When the token expires")

    def is_expired(self, buffer_secs: int = 300) -> bool:
        """
        Check if the token is expired or will expire within the buffer period.
        
        Args:
            buffer_secs: How many seconds before actual expiry to consider it "expired".
                Default 300 = 5 min buffer. This prevents using a token that's about
                to expire mid-request.
        """
        if self.expires_at is None:
            return False  # No expiry info = assume still valid
        from datetime import timedelta
        buffer_time = self.expires_at - timedelta(seconds=buffer_secs)
        return datetime.now(timezone.utc) >= buffer_time


# =============================================================================
# ENTITY REFERENCE MODELS
# =============================================================================
# Many APIs use references to related entities (like foreign keys in a database).
# This base class + subclasses pattern gives you type safety for each reference type.
#
# TEMPLATE: Replace these with your domain-specific entity references.
# =============================================================================

class EntityRef(BaseModel):
    """
    Base class for entity references (foreign key pattern).
    
    Most upstream APIs use ID-based references:
      {"id": "123"}           - Simple ID reference
      {"id": "123", "refName": "Acme Corp"}  - ID + display name
    """
    id: str = Field(..., description="Internal ID of the referenced record")
    refName: Optional[str] = Field(default=None, description="Display name (read-only)")

    class Config:
        extra = "allow"  # Allow additional fields from the API


# TEMPLATE: Add subclasses for each entity type you reference
class EmployeeRef(EntityRef):
    """Reference to an employee record."""
    pass


class DepartmentRef(EntityRef):
    """Reference to a department record."""
    pass


class CategoryRef(EntityRef):
    """Reference to a category record."""
    pass


class CurrencyRef(EntityRef):
    """Reference to a currency record."""
    pass


# =============================================================================
# RECORD MODELS (Domain-Specific)
# =============================================================================
# TEMPLATE: Replace these with your domain entities.
# These examples show the pattern for a record with line items (sublists).
# =============================================================================

class LineItem(BaseModel):
    """
    A single line item within a parent record.
    
    TEMPLATE: Replace with your domain's line item fields.
    This example shows an expense line item pattern.
    """
    amount: float = Field(..., description="Line item amount")
    memo: Optional[str] = Field(default=None, description="Description/memo")
    category: Optional[CategoryRef] = Field(default=None, description="Category reference")
    date: Optional[str] = Field(default=None, description="Line item date (YYYY-MM-DD)")

    class Config:
        extra = "allow"


class RecordSublist(BaseModel):
    """
    Container for line items (sublist pattern).
    
    Many ERP/CRM APIs use this pattern:
      { "items": [ {line1}, {line2}, ... ] }
    """
    items: List[LineItem] = Field(default_factory=list, description="List of line items")


class RecordPayload(BaseModel):
    """
    Full payload for creating/updating a record.
    
    TEMPLATE: Replace fields with your domain's record structure.
    This example shows an expense report-like record.
    """
    entity: Optional[EntityRef] = Field(default=None, description="Owner/submitter reference")
    memo: Optional[str] = Field(default=None, description="Record description")
    trandate: Optional[str] = Field(default=None, description="Transaction date (YYYY-MM-DD)")
    currency: Optional[CurrencyRef] = Field(default=None, description="Currency reference")
    department: Optional[DepartmentRef] = Field(default=None, description="Department reference")
    # TEMPLATE: Add your sublist
    lines: Optional[RecordSublist] = Field(default=None, description="Line items")

    class Config:
        extra = "allow"

    def to_api_payload(self) -> Dict[str, Any]:
        """
        Convert to the upstream API's expected payload format.
        
        TEMPLATE: Override this to transform Pydantic model fields into
        the exact JSON structure your upstream API expects.
        """
        return self.model_dump(exclude_none=True)


# =============================================================================
# RESPONSE MODELS
# =============================================================================
# These provide a CONSISTENT response format for all MCP tool responses.
# AI clients can always expect the same structure regardless of the operation.
# =============================================================================

class ResponseStatus(str, Enum):
    """Response status enum."""
    SUCCESS = "success"
    ERROR = "error"


class HealthStatus(str, Enum):
    """Health check status levels."""
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"


class ErrorDetail(BaseModel):
    """Structured error detail for API responses."""
    code: str = Field(..., description="Machine-readable error code")
    message: str = Field(..., description="Human-readable error message")
    detail: Optional[str] = Field(default=None, description="Additional detail")


class APIResponse(BaseModel):
    """
    Standardized response wrapper for all MCP tool returns.
    
    CRITICAL PATTERN: Every MCP tool should return data wrapped in this model.
    This gives AI clients a predictable interface:
    
    {
      "ok": true,
      "status_code": 200,
      "status": "success",
      "data": { ... actual payload ... },
      "errors": [],
      "request_id": "abc-123",
      "timestamp": "2026-01-15T10:30:00Z"
    }
    """

    ok: bool = Field(..., description="True if the operation succeeded (HTTP 2xx)")
    status_code: int = Field(..., description="HTTP status code from the upstream API")
    status: ResponseStatus = Field(..., description="'success' or 'error'")
    data: Optional[Any] = Field(default=None, description="Response payload")
    errors: List[ErrorDetail] = Field(default_factory=list, description="Error details")
    request_id: Optional[str] = Field(default=None, description="Upstream API request ID")
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="When this response was created"
    )
    headers: Optional[Dict[str, str]] = Field(default=None, description="Relevant response headers")

    @classmethod
    def success(cls, data: Any, status_code: int = 200, request_id: Optional[str] = None, headers: Optional[Dict[str, str]] = None) -> "APIResponse":
        """Factory method for success responses."""
        return cls(
            ok=True,
            status_code=status_code,
            status=ResponseStatus.SUCCESS,
            data=data,
            request_id=request_id,
            headers=headers,
        )

    @classmethod
    def error(cls, message: str, status_code: int, code: str = "ERROR", request_id: Optional[str] = None) -> "APIResponse":
        """Factory method for error responses."""
        return cls(
            ok=False,
            status_code=status_code,
            status=ResponseStatus.ERROR,
            errors=[ErrorDetail(code=code, message=message)],
            request_id=request_id,
        )


class RecordResponse(APIResponse):
    """
    Extended response for record creation/update operations.
    
    TEMPLATE: Rename and customize for your domain.
    """
    internal_id: Optional[str] = Field(default=None, description="Created/updated record ID")
    record_link: Optional[str] = Field(default=None, description="URL to view the record")


class HealthCheckResponse(BaseModel):
    """Health check response model."""
    status: HealthStatus
    version: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    details: Optional[Dict[str, Any]] = None
