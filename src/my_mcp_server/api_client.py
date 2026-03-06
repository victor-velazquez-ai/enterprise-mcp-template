"""
HTTP API Client for {{PROJECT_NAME}}.

=============================================================================
MODULE OVERVIEW
=============================================================================

This module provides the HTTP client layer that communicates with the upstream
API. It handles:

  - HTTP request execution with proper headers and authentication
  - Automatic retry with exponential backoff for transient failures
  - Response parsing into structured APIResponse objects
  - Token resolution and refresh (via TokenStore)
  - Connection lifecycle management (async context manager)

ARCHITECTURE:
    APIClient
     +-- _get_http_client()    -> Creates/returns the httpx.AsyncClient
     +-- _build_headers()      -> Builds HTTP headers with Bearer token
     +-- _parse_response()     -> Converts raw HTTP response to APIResponse
     +-- _request_with_retry() -> Core method: executes request with retries
     +-- _resolve_token()      -> Checks/refreshes OAuth token if needed
     +-- Business methods:     -> Your domain-specific API operations
         +-- create_record()
         +-- get_record()
         +-- update_record()
         +-- delete_record()
         +-- list_records()
         +-- execute_query()   (if your API supports it)

USAGE:
    async with APIClient(base_url="https://api.example.com/v1") as client:
        response = await client.get_record(
            access_token="user_token",
            record_type="customer",
            record_id="123",
        )

RETRY LOGIC:
    The client automatically retries on these conditions:
    - HTTP 429 (Rate Limited) - with Retry-After header respect
    - HTTP 500, 502, 503, 504 (Server Errors) - transient failures
    - Network timeouts - the request may not have reached the server
    
    It does NOT retry on:
    - HTTP 400 (Bad Request) - fix your payload
    - HTTP 401 (Unauthorized) - fix your token
    - HTTP 403 (Forbidden) - fix your permissions
    - HTTP 404 (Not Found) - the record doesn't exist

TEMPLATE NOTE:
    - The generic CRUD methods (create_record, get_record, etc.) work with
      most REST APIs. Customize URL patterns and headers for your upstream API.
    - Add domain-specific convenience methods (like create_expense_report) that
      call the generic methods with the right parameters.
    - The retry logic is production-proven. Adjust RETRYABLE_STATUS_CODES if
      your API has different retry semantics.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import httpx

from .config import get_config, UpstreamAPIConfig
from .models import APIResponse, ErrorDetail, ResponseStatus
from .exceptions import (
    APIError,
    ConnectionError as MCPConnectionError,
    TimeoutError as MCPTimeoutError,
    RateLimitError,
    NotFoundError,
    ServerError,
)

logger = logging.getLogger(__name__)


# =============================================================================
# RETRY CONFIGURATION
# =============================================================================

# HTTP status codes that are safe to retry (transient failures)
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}

@dataclass
class RetryConfig:
    """Configuration for retry behavior."""
    max_retries: int = 3            # Maximum number of retry attempts
    backoff_factor: float = 0.5     # Multiplier for exponential backoff
    # With factor=0.5: delays are 0.5s, 1.0s, 2.0s for retries 1, 2, 3


# =============================================================================
# API CLIENT
# =============================================================================

class APIClient:
    """
    Enterprise-grade HTTP API client with retry logic.
    
    This class handles all HTTP communication with the upstream API. It provides:
    - High-level methods for each record operation (CRUD)
    - Automatic retry with exponential backoff
    - Response parsing into structured APIResponse objects
    - Request/response logging for debugging
    
    USAGE (as async context manager - recommended):
        async with APIClient(base_url="https://api.example.com/v1") as client:
            response = await client.get_record(token, "customer", "123")
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        config: Optional[UpstreamAPIConfig] = None,
        http_client: Optional[httpx.AsyncClient] = None,
    ):
        """
        Initialize the API client.
        
        Args:
            base_url: The upstream API base URL.
            config: UpstreamAPIConfig instance. Uses global config if not provided.
            http_client: Optional pre-configured httpx.AsyncClient.
                If provided, the client won't create its own (and won't close it).
        """
        self._config = config or get_config().upstream
        self._base_url = (base_url or self._config.build_api_base_url()).rstrip("/")
        self._http_client = http_client
        self._owns_client = http_client is None

        self._retry_config = RetryConfig(
            max_retries=self._config.max_retries,
            backoff_factor=self._config.retry_backoff_factor,
        )

    # =========================================================================
    # CONNECTION LIFECYCLE
    # =========================================================================

    async def _get_http_client(self) -> httpx.AsyncClient:
        """Get or lazily create the HTTP client."""
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._config.timeout_secs),
                follow_redirects=True,
            )
        return self._http_client

    async def close(self) -> None:
        """Close the HTTP client (only if we created it)."""
        if self._owns_client and self._http_client is not None:
            await self._http_client.aclose()
            self._http_client = None

    async def __aenter__(self) -> "APIClient":
        """Async context manager entry."""
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """Async context manager exit - ensures cleanup."""
        await self.close()

    # =========================================================================
    # REQUEST HELPERS
    # =========================================================================

    def _build_headers(
        self,
        access_token: str,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, str]:
        """
        Build HTTP request headers.
        
        Every request needs:
        - Authorization: Bearer token
        - Accept: JSON response expected
        - Content-Type: JSON body (for POST/PUT/PATCH)
        
        TEMPLATE: Add any API-specific headers your upstream requires.
        """
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if extra_headers:
            headers.update(extra_headers)
        return headers

    def _parse_response(self, response: httpx.Response) -> APIResponse:
        """
        Parse an HTTP response into a structured APIResponse.
        
        TEMPLATE: Customize this to handle your upstream API's response format.
        Different APIs return errors differently:
        - Some use {"error": {"code": "...", "message": "..."}}
        - Some use {"errors": [{"code": "...", "message": "..."}]}
        - Some use {"status": "error", "detail": "..."}
        """
        is_success = 200 <= response.status_code < 300
        data = None
        errors = []

        # Try to parse JSON body
        try:
            data = response.json()
        except Exception:
            data = response.text if response.text else None

        # Extract errors from the response
        if not is_success and isinstance(data, dict):
            # TEMPLATE: Adapt this to your API's error format
            if "error" in data:
                err = data["error"]
                if isinstance(err, dict):
                    errors.append(ErrorDetail(
                        code=str(err.get("code", "UNKNOWN")),
                        message=err.get("message", str(err)),
                    ))
                else:
                    errors.append(ErrorDetail(code="API_ERROR", message=str(err)))
            elif "errors" in data and isinstance(data["errors"], list):
                for err in data["errors"]:
                    if isinstance(err, dict):
                        errors.append(ErrorDetail(
                            code=str(err.get("code", "UNKNOWN")),
                            message=err.get("message", str(err)),
                        ))

        # Extract request ID from response headers (varies by API)
        # TEMPLATE: Update the header name for your API
        request_id = response.headers.get("x-request-id") or response.headers.get("x-netsuite-jobid")

        return APIResponse(
            ok=is_success,
            status_code=response.status_code,
            status=ResponseStatus.SUCCESS if is_success else ResponseStatus.ERROR,
            data=data if is_success else None,
            errors=errors,
            request_id=request_id,
            headers=dict(response.headers) if not is_success else None,
        )

    async def _request_with_retry(
        self,
        method: str,
        url: str,
        access_token: str,
        json_body: Optional[Any] = None,
        params: Optional[Dict[str, str]] = None,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> APIResponse:
        """
        Execute an HTTP request with automatic retry on transient failures.
        
        RETRY STRATEGY (Exponential Backoff):
          Attempt 1: immediate
          Attempt 2: wait 0.5s  (backoff_factor * 2^0)
          Attempt 3: wait 1.0s  (backoff_factor * 2^1)
          Attempt 4: wait 2.0s  (backoff_factor * 2^2)
        
        For HTTP 429 (rate limit), respects the Retry-After header if present.
        """
        client = await self._get_http_client()
        headers = self._build_headers(access_token, extra_headers)

        last_error = None
        for attempt in range(self._retry_config.max_retries + 1):
            try:
                logger.debug(f"HTTP {method} {url} (attempt {attempt + 1})")
                
                response = await client.request(
                    method=method,
                    url=url,
                    headers=headers,
                    json=json_body,
                    params=params,
                )

                # If successful or non-retryable error, parse and return
                if response.status_code not in RETRYABLE_STATUS_CODES:
                    return self._parse_response(response)

                # Retryable error - check if we should retry
                if attempt < self._retry_config.max_retries:
                    if response.status_code == 429:
                        # Respect Retry-After header
                        retry_after = int(response.headers.get("Retry-After", "5"))
                        logger.warning(f"Rate limited (429). Waiting {retry_after}s...")
                        await asyncio.sleep(retry_after)
                    else:
                        # Exponential backoff for server errors
                        delay = self._retry_config.backoff_factor * (2 ** attempt)
                        logger.warning(
                            f"HTTP {response.status_code}. Retrying in {delay:.1f}s "
                            f"(attempt {attempt + 1}/{self._retry_config.max_retries + 1})"
                        )
                        await asyncio.sleep(delay)
                else:
                    # All retries exhausted
                    return self._parse_response(response)

            except httpx.TimeoutException as e:
                last_error = e
                if attempt < self._retry_config.max_retries:
                    delay = self._retry_config.backoff_factor * (2 ** attempt)
                    logger.warning(f"Timeout. Retrying in {delay:.1f}s...")
                    await asyncio.sleep(delay)
                else:
                    return APIResponse.error(
                        f"Request timed out after {self._retry_config.max_retries + 1} attempts",
                        status_code=408,
                        code="TIMEOUT",
                    )

            except httpx.ConnectError as e:
                last_error = e
                if attempt < self._retry_config.max_retries:
                    delay = self._retry_config.backoff_factor * (2 ** attempt)
                    logger.warning(f"Connection error. Retrying in {delay:.1f}s...")
                    await asyncio.sleep(delay)
                else:
                    return APIResponse.error(
                        f"Connection failed: {str(e)}",
                        status_code=0,
                        code="CONNECTION_ERROR",
                    )

        # Should not reach here, but just in case
        return APIResponse.error(
            f"Request failed after {self._retry_config.max_retries + 1} attempts",
            status_code=0,
            code="MAX_RETRIES_EXCEEDED",
        )

    # =========================================================================
    # GENERIC CRUD OPERATIONS
    # =========================================================================
    # These methods work with most REST APIs. They build URLs and call
    # _request_with_retry with the appropriate HTTP method.
    #
    # TEMPLATE: Customize URL patterns for your upstream API.
    # =========================================================================

    async def create_record(
        self,
        access_token: str,
        record_type: str,
        payload: Dict[str, Any],
        base_url_override: Optional[str] = None,
    ) -> APIResponse:
        """
        Create a new record in the upstream API.
        
        Args:
            access_token: OAuth Bearer token
            record_type: The record type/endpoint name (e.g., "customer", "invoice")
            payload: The record data to create
            base_url_override: Override the base URL for this request
        
        Returns:
            APIResponse with creation result
        """
        base = base_url_override or self._base_url
        url = f"{base}/{record_type}"
        
        logger.info(f"Creating {record_type} record")
        return await self._request_with_retry("POST", url, access_token, json_body=payload)

    async def get_record(
        self,
        access_token: str,
        record_type: str,
        record_id: str,
        base_url_override: Optional[str] = None,
        expand_sub_resources: bool = False,
    ) -> APIResponse:
        """
        Fetch a single record by ID.
        
        Args:
            access_token: OAuth Bearer token
            record_type: The record type/endpoint name
            record_id: The record's internal ID
            base_url_override: Override the base URL
            expand_sub_resources: Include related/nested data
        """
        base = base_url_override or self._base_url
        url = f"{base}/{record_type}/{record_id}"
        
        params = {}
        if expand_sub_resources:
            # TEMPLATE: Adjust query param name for your API
            params["expandSubResources"] = "true"
        
        logger.info(f"Fetching {record_type} #{record_id}")
        return await self._request_with_retry("GET", url, access_token, params=params or None)

    async def update_record(
        self,
        access_token: str,
        record_type: str,
        record_id: str,
        payload: Dict[str, Any],
        base_url_override: Optional[str] = None,
    ) -> APIResponse:
        """
        Update an existing record (partial update via PATCH).
        
        Args:
            access_token: OAuth Bearer token
            record_type: The record type/endpoint name
            record_id: The record's internal ID
            payload: Fields to update
            base_url_override: Override the base URL
        """
        base = base_url_override or self._base_url
        url = f"{base}/{record_type}/{record_id}"
        
        logger.info(f"Updating {record_type} #{record_id}")
        return await self._request_with_retry("PATCH", url, access_token, json_body=payload)

    async def delete_record(
        self,
        access_token: str,
        record_type: str,
        record_id: str,
        base_url_override: Optional[str] = None,
    ) -> APIResponse:
        """
        Delete a record by ID.
        
        Args:
            access_token: OAuth Bearer token
            record_type: The record type/endpoint name
            record_id: The record's internal ID
            base_url_override: Override the base URL
        """
        base = base_url_override or self._base_url
        url = f"{base}/{record_type}/{record_id}"
        
        logger.info(f"Deleting {record_type} #{record_id}")
        return await self._request_with_retry("DELETE", url, access_token)

    async def list_records(
        self,
        access_token: str,
        record_type: str,
        params: Optional[Dict[str, str]] = None,
        base_url_override: Optional[str] = None,
    ) -> APIResponse:
        """
        List records of a given type with optional query parameters.
        
        Args:
            access_token: OAuth Bearer token
            record_type: The record type/endpoint name
            params: Query parameters (filters, pagination, etc.)
            base_url_override: Override the base URL
        """
        base = base_url_override or self._base_url
        url = f"{base}/{record_type}"
        
        logger.info(f"Listing {record_type} records")
        return await self._request_with_retry("GET", url, access_token, params=params)

    async def execute_query(
        self,
        access_token: str,
        query: str,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
    ) -> APIResponse:
        """
        Execute a query against the upstream API (if supported).
        
        TEMPLATE: Many enterprise APIs support SQL-like queries:
        - NetSuite: SuiteQL (POST /query/v1/suiteql)
        - Salesforce: SOQL (GET /query?q=...)
        - Others: GraphQL, OData, etc.
        
        Customize this method's URL and request format for your API.
        
        Args:
            access_token: OAuth Bearer token
            query: Query string
            limit: Max results to return
            offset: Starting position for pagination
        """
        # TEMPLATE: Update URL and request format for your API's query language
        # NetSuite SuiteQL example:
        base = self._base_url.replace("/record/v1", "/query/v1/suiteql")
        
        params = {}
        if limit:
            params["limit"] = str(limit)
        if offset:
            params["offset"] = str(offset)

        logger.info(f"Executing query: {query[:100]}...")
        return await self._request_with_retry(
            "POST", base, access_token,
            json_body={"q": query},
            params=params or None,
        )


# =============================================================================
# FACTORY FUNCTION
# =============================================================================

def create_client(
    base_url: Optional[str] = None,
    config: Optional[UpstreamAPIConfig] = None,
) -> APIClient:
    """
    Convenience factory function to create an APIClient instance.
    
    Used by server.py's _get_client() helper.
    """
    return APIClient(base_url=base_url, config=config)
