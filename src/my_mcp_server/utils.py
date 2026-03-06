"""
Utility functions for {{PROJECT_NAME}}.

=============================================================================
MODULE OVERVIEW
=============================================================================

This module provides cross-cutting utility functions used throughout the
application. It's the "toolbox" - small, focused functions that don't belong
in any specific module.

CONTENTS:
  - Logging configuration
  - Data sanitization (for secure logging)
  - Date/time parsing
  - Deep dictionary merging
  - Custom JSON encoding

BEST PRACTICES:
  - Keep functions PURE (no side effects) when possible
  - Each function should do ONE thing well
  - Always sanitize sensitive data before logging
  - Use UTC for all timestamps
"""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timezone, date
from typing import Any, Dict, List, Optional, Set, Union


# =============================================================================
# LOGGING CONFIGURATION
# =============================================================================

def configure_logging(
    level: str = "INFO",
    format_string: Optional[str] = None,
) -> logging.Logger:
    """
    Configure application-wide logging.
    
    WHY STDERR?
    In MCP stdio mode, stdout is used for the MCP protocol messages.
    If we log to stdout, our log messages would corrupt the MCP protocol.
    Always log to stderr in MCP servers.
    
    Args:
        level: Log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)
        format_string: Custom format string (uses sensible default if None)
    
    Returns:
        The root logger instance
    """
    if format_string is None:
        format_string = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    
    # Configure the root logger
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format=format_string,
        stream=sys.stderr,  # CRITICAL: Use stderr, not stdout (stdout = MCP protocol)
    )
    
    return logging.getLogger()


# =============================================================================
# DATA SANITIZATION (Security)
# =============================================================================
# NEVER log raw tokens, passwords, or API keys. Always sanitize first.
# =============================================================================

# Fields that should always be masked in logs
SENSITIVE_FIELDS: Set[str] = {
    "access_token", "refresh_token", "token", "password", "secret",
    "client_secret", "api_key", "authorization", "cookie",
    "x-api-key", "bearer",
}


def sanitize_for_logging(data: Any, sensitive_fields: Optional[Set[str]] = None) -> Any:
    """
    Recursively sanitize sensitive data for safe logging.
    
    Replaces values of sensitive keys with "***REDACTED***".
    Works on dicts, lists, and nested structures.
    
    Args:
        data: The data to sanitize (dict, list, or primitive)
        sensitive_fields: Override the default sensitive field names
    
    Returns:
        Sanitized copy of the data (original is NOT modified)
    
    Example:
        >>> sanitize_for_logging({"access_token": "secret123", "name": "John"})
        {'access_token': '***REDACTED***', 'name': 'John'}
    """
    fields = sensitive_fields or SENSITIVE_FIELDS
    
    if isinstance(data, dict):
        return {
            k: "***REDACTED***" if k.lower() in fields else sanitize_for_logging(v, fields)
            for k, v in data.items()
        }
    elif isinstance(data, (list, tuple)):
        return [sanitize_for_logging(item, fields) for item in data]
    elif isinstance(data, str) and len(data) > 50:
        # Truncate very long strings that might be tokens
        return data[:20] + "...[truncated]"
    return data


def mask_token(token: str) -> str:
    """
    Mask a token for logging (show first 8 and last 4 characters).
    
    Example:
        >>> mask_token("eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.longtoken")
        'eyJhbGci...oken'
    """
    if not token or len(token) < 16:
        return "***"
    return f"{token[:8]}...{token[-4:]}"


# =============================================================================
# DATE/TIME UTILITIES
# =============================================================================

def parse_date(date_string: Optional[str]) -> Optional[date]:
    """
    Parse a date string in common formats.
    
    Supports: YYYY-MM-DD, MM/DD/YYYY, DD/MM/YYYY
    Returns None if parsing fails.
    """
    if not date_string:
        return None
    
    formats = ["%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y"]
    for fmt in formats:
        try:
            return datetime.strptime(date_string.strip(), fmt).date()
        except ValueError:
            continue
    return None


def parse_datetime(dt_string: Optional[str]) -> Optional[datetime]:
    """
    Parse a datetime string, returning a timezone-aware datetime in UTC.
    
    Supports ISO 8601 format and common variations.
    Returns None if parsing fails.
    """
    if not dt_string:
        return None
    try:
        dt = datetime.fromisoformat(dt_string.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, TypeError):
        return None


def utc_now() -> datetime:
    """Get current UTC datetime (timezone-aware)."""
    return datetime.now(timezone.utc)


# =============================================================================
# DATA MANIPULATION
# =============================================================================

def deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """
    Deep merge two dictionaries. Override values take precedence.
    
    Unlike {**base, **override} which only merges the top level,
    this function recursively merges nested dictionaries.
    
    Example:
        >>> deep_merge(
        ...     {"a": 1, "b": {"x": 10, "y": 20}},
        ...     {"b": {"y": 99, "z": 30}, "c": 3}
        ... )
        {'a': 1, 'b': {'x': 10, 'y': 99, 'z': 30}, 'c': 3}
    """
    result = base.copy()
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def chunk_list(items: List[Any], chunk_size: int) -> List[List[Any]]:
    """
    Split a list into chunks of specified size.
    
    Useful for batch API operations that have size limits.
    
    Example:
        >>> chunk_list([1, 2, 3, 4, 5], 2)
        [[1, 2], [3, 4], [5]]
    """
    return [items[i:i + chunk_size] for i in range(0, len(items), chunk_size)]


# =============================================================================
# JSON ENCODING
# =============================================================================

class EnhancedJSONEncoder(json.JSONEncoder):
    """
    JSON encoder that handles common Python types that json.dumps() can't.
    
    Handles:
    - datetime -> ISO 8601 string
    - date -> ISO 8601 date string
    - Enum -> .value
    - set -> list
    - bytes -> base64 string
    - Pydantic models -> dict via .model_dump()
    """

    def default(self, obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, date):
            return obj.isoformat()
        if hasattr(obj, "value"):  # Enum
            return obj.value
        if isinstance(obj, set):
            return list(obj)
        if isinstance(obj, bytes):
            import base64
            return base64.b64encode(obj).decode("ascii")
        if hasattr(obj, "model_dump"):  # Pydantic model
            return obj.model_dump()
        return super().default(obj)


def to_json(data: Any, pretty: bool = False) -> str:
    """
    Serialize data to JSON string using the enhanced encoder.
    
    Args:
        data: Any serializable data
        pretty: If True, format with indentation
    """
    return json.dumps(
        data,
        cls=EnhancedJSONEncoder,
        indent=2 if pretty else None,
        ensure_ascii=False,
    )
