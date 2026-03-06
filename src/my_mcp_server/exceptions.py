"""
Custom exceptions for {{PROJECT_NAME}}.

=============================================================================
EXCEPTION HIERARCHY PATTERN (Enterprise Best Practice)
=============================================================================

Every well-designed MCP server should have a structured exception hierarchy.
This provides:

  1. SPECIFICITY: Catch specific errors and handle each differently.
  2. STRUCTURED DATA: Each exception carries machine-readable error codes,
     status codes, request IDs for programmatic handling.
  3. SERIALIZATION: to_dict() converts any exception to JSON for API responses.
  4. DEBUGGABILITY: Clear error types make log analysis and troubleshooting fast.

EXCEPTION TREE:
    MCPServerError (base for ALL app errors)
    |
    +-- ConfigurationError
    |   +-- MissingConfigurationError      (required env var not set)
    |   +-- InvalidConfigurationError      (env var has bad value)
    |
    +-- AuthenticationError
    |   +-- TokenError
    |   |   +-- TokenExpiredError           (token expired, can't refresh)
    |   |   +-- TokenRefreshError           (refresh attempt failed)
    |   |   +-- TokenValidationError        (token invalid/malformed)
    |   +-- InvalidCredentialsError         (wrong client_id/secret)
    |
    +-- APIError
    |   +-- ConnectionError                 (can't reach upstream API)
    |   +-- TimeoutError                    (request timed out)
    |   +-- RateLimitError                  (429 Too Many Requests)
    |   +-- NotFoundError                   (404 record not found)
    |   +-- ValidationError                 (400 bad request data)
    |   +-- PermissionError                 (403 forbidden)
    |   +-- ServerError                     (5xx upstream error)
    |
    +-- RecordError
        +-- RecordNotFoundError             (record doesn't exist)
        +-- RecordValidationError           (record data invalid)
        +-- DuplicateRecordError            (record already exists)

USAGE:
    from .exceptions import TokenExpiredError, RateLimitError, APIError
    
    try:
        result = await client.get_record(...)
    except TokenExpiredError:
        # Re-authenticate the user
    except RateLimitError as e:
        # Wait and retry after e.retry_after seconds
    except APIError as e:
        # Generic API error handling
        logger.error(f"API Error {e.status_code}: {e.message}")

TEMPLATE NOTE:
    - Replace "MCPServerError" with "YourProjectNameError" if desired.
    - Add domain-specific exceptions under RecordError for your API's entities.
    - The to_dict() pattern is critical for returning structured errors through MCP.
"""

from __future__ import annotations
from typing import Any, Dict, Optional


# =============================================================================
# BASE EXCEPTION
# =============================================================================

class MCPServerError(Exception):
    """
    Base exception for ALL application errors.
    
    Every custom exception inherits from this class, allowing callers to 
    catch all application errors generically:
        except MCPServerError as e:
    
    Attributes:
        message (str): Human-readable error message
        code (str): Machine-readable error code (e.g., "TOKEN_EXPIRED")
        details (dict): Additional context as a dictionary
    """

    def __init__(
        self,
        message: str,
        code: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        """
        Convert this exception to a JSON-friendly dictionary.
        Useful for including error details in MCP tool responses.
        """
        return {
            "error_type": self.__class__.__name__,
            "message": self.message,
            "code": self.code,
            "details": self.details,
        }


# =============================================================================
# CONFIGURATION ERRORS
# =============================================================================

class ConfigurationError(MCPServerError):
    """Base class for configuration errors (bad env vars, missing settings)."""
    pass


class MissingConfigurationError(ConfigurationError):
    """A required configuration value is missing."""

    def __init__(self, config_key: str, message: Optional[str] = None):
        message = message or f"Required configuration '{config_key}' is missing"
        super().__init__(message, code="MISSING_CONFIG")
        self.config_key = config_key


class InvalidConfigurationError(ConfigurationError):
    """A configuration value exists but has an invalid value."""

    def __init__(self, config_key: str, value: Any, reason: str):
        message = f"Invalid configuration for '{config_key}': {reason}"
        super().__init__(message, code="INVALID_CONFIG")
        self.config_key = config_key
        self.value = value
        self.reason = reason


# =============================================================================
# AUTHENTICATION ERRORS
# =============================================================================

class AuthenticationError(MCPServerError):
    """Base class for all authentication-related errors."""
    pass


class TokenError(AuthenticationError):
    """Base class for token-specific errors (expired, refresh failed, invalid)."""
    pass


class TokenExpiredError(TokenError):
    """Token has expired and cannot be refreshed. User must re-authenticate."""

    def __init__(self, message: str = "Token has expired"):
        super().__init__(message, code="TOKEN_EXPIRED")


class TokenRefreshError(TokenError):
    """
    Failed to refresh an expired token.
    
    Attributes:
        status_code: HTTP status code from the refresh request
        response_body: Raw response body for debugging
    """

    def __init__(
        self,
        message: str = "Failed to refresh token",
        status_code: Optional[int] = None,
        response_body: Optional[str] = None,
    ):
        super().__init__(message, code="TOKEN_REFRESH_FAILED")
        self.status_code = status_code
        self.response_body = response_body


class TokenValidationError(TokenError):
    """Token validation failed (malformed, wrong issuer, bad signature)."""

    def __init__(self, message: str = "Token validation failed"):
        super().__init__(message, code="TOKEN_INVALID")


class InvalidCredentialsError(AuthenticationError):
    """Invalid OAuth client credentials (client_id or client_secret is wrong)."""

    def __init__(self, message: str = "Invalid OAuth credentials"):
        super().__init__(message, code="INVALID_CREDENTIALS")


# =============================================================================
# API ERRORS (Upstream API communication)
# =============================================================================

class APIError(MCPServerError):
    """
    Base class for all upstream API communication errors.
    
    Attributes:
        status_code: HTTP status code (400, 500, etc.)
        request_id: Upstream API's request tracking ID
        response_data: Parsed response body
    """

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        request_id: Optional[str] = None,
        response_data: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message, code="API_ERROR")
        self.status_code = status_code
        self.request_id = request_id
        self.response_data = response_data

    def to_dict(self) -> Dict[str, Any]:
        result = super().to_dict()
        result.update({
            "status_code": self.status_code,
            "request_id": self.request_id,
        })
        return result


class ConnectionError(APIError):
    """Failed to connect to upstream API (DNS, TCP, SSL failure)."""

    def __init__(self, message: str = "Failed to connect to upstream API"):
        super().__init__(message)
        self.code = "CONNECTION_ERROR"


class TimeoutError(APIError):
    """Request timed out. This is retryable."""

    def __init__(self, message: str = "Request timed out", timeout_secs: Optional[float] = None):
        super().__init__(message)
        self.code = "TIMEOUT"
        self.timeout_secs = timeout_secs


class RateLimitError(APIError):
    """
    Rate limit exceeded (HTTP 429). Always retryable.
    
    Attributes:
        retry_after: Seconds to wait before retrying
    """

    def __init__(self, message: str = "Rate limit exceeded", retry_after: Optional[int] = None):
        super().__init__(message, status_code=429)
        self.code = "RATE_LIMIT"
        self.retry_after = retry_after


class NotFoundError(APIError):
    """Resource not found (HTTP 404)."""

    def __init__(self, message: str = "Resource not found", resource_id: Optional[str] = None):
        super().__init__(message, status_code=404)
        self.code = "NOT_FOUND"
        self.resource_id = resource_id


class ValidationError(APIError):
    """Bad request data (HTTP 400)."""

    def __init__(self, message: str = "Validation failed", fields: Optional[Dict[str, str]] = None):
        super().__init__(message, status_code=400)
        self.code = "VALIDATION_ERROR"
        self.fields = fields or {}


class PermissionError(APIError):
    """Forbidden (HTTP 403). User doesn't have permission."""

    def __init__(self, message: str = "Permission denied"):
        super().__init__(message, status_code=403)
        self.code = "PERMISSION_DENIED"


class ServerError(APIError):
    """Upstream server error (HTTP 5xx). May be retryable."""

    def __init__(self, message: str = "Upstream server error", status_code: int = 500):
        super().__init__(message, status_code=status_code)
        self.code = "SERVER_ERROR"


# =============================================================================
# RECORD/ENTITY ERRORS (Domain-specific)
# =============================================================================

class RecordError(MCPServerError):
    """Base class for record/entity-level errors."""
    pass


class RecordNotFoundError(RecordError):
    """Specific record doesn't exist."""

    def __init__(self, record_type: str, record_id: str):
        message = f"{record_type} with ID '{record_id}' not found"
        super().__init__(message, code="RECORD_NOT_FOUND")
        self.record_type = record_type
        self.record_id = record_id


class RecordValidationError(RecordError):
    """Record data failed validation."""

    def __init__(self, message: str, errors: Optional[Dict[str, str]] = None):
        super().__init__(message, code="RECORD_VALIDATION_ERROR")
        self.validation_errors = errors or {}


class DuplicateRecordError(RecordError):
    """Record already exists (duplicate key/unique constraint)."""

    def __init__(self, record_type: str, identifier: str):
        message = f"Duplicate {record_type}: '{identifier}' already exists"
        super().__init__(message, code="DUPLICATE_RECORD")
        self.record_type = record_type
        self.identifier = identifier
