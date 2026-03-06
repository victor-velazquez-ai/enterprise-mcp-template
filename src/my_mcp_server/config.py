"""
Configuration management for {{PROJECT_NAME}}.

=============================================================================
MODULE OVERVIEW
=============================================================================

This module provides CENTRALIZED CONFIGURATION following the 12-Factor App
methodology (https://12factor.net/config). All values come from environment
variables with sensible defaults.

CONFIGURATION HIERARCHY:
    AppConfig (top-level)
    +-- UpstreamAPIConfig   - Upstream API connection settings
    |     +-- base_url, account_id          (API endpoint)
    |     +-- oauth_token_url               (OAuth token refresh endpoint)
    |     +-- client_id, client_secret      (OAuth credentials)
    |     +-- timeout_secs, max_retries     (HTTP behavior)
    |     +-- retry_backoff_factor          (Retry timing)
    +-- TokenStoreConfig    - Token caching settings
    |     +-- enable_caching, max_cached_tokens (LRU cache)
    |     +-- expiry_buffer_secs                (Pre-expire buffer)
    |     +-- auto_refresh                      (Auto-refresh on/off)
    +-- ServerConfig        - MCP server settings
          +-- server_name, transport, port, host  (Server identity)
          +-- debug                               (Debug mode)
          +-- log_level                           (Logging verbosity)

SINGLETON PATTERN:
    Uses a lazy-loaded singleton (get_config / set_config / reset_config)
    so the entire app shares one config instance.

TEMPLATE NOTE:
    - Rename "UpstreamAPIConfig" to match your upstream service (e.g., NetSuiteConfig,
      SalesforceConfig, StripeConfig, etc.)
    - Update environment variable names to match your project's naming convention
      (e.g., NETSUITE_ACCOUNT_ID, STRIPE_API_KEY, etc.)
    - Add/remove fields as needed for your upstream API
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional, List
from enum import Enum


# =============================================================================
# ENVIRONMENT VARIABLE PARSING HELPERS
# =============================================================================
# These safely parse env vars into typed Python values. They handle missing
# vars, whitespace, and invalid formats by returning defaults.
# =============================================================================

def env_bool(name: str, default: bool = False) -> bool:
    """
    Parse a boolean from an environment variable.
    Truthy: "1", "true", "yes", "y", "on" (case-insensitive).
    """
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "y", "on"}


def env_int(name: str, default: int) -> int:
    """Parse an integer from an environment variable."""
    val = os.getenv(name)
    if val is None:
        return default
    try:
        return int(val.strip())
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    """Parse a float from an environment variable."""
    val = os.getenv(name)
    if val is None:
        return default
    try:
        return float(val.strip())
    except ValueError:
        return default


# =============================================================================
# TRANSPORT TYPE ENUM
# =============================================================================

class TransportType(str, Enum):
    """
    Supported MCP transport types.
    
    - STDIO: stdin/stdout communication. Used by local MCP hosts (Claude Desktop).
    - SSE: Server-Sent Events over HTTP. Legacy remote transport.
    - HTTP: Streamable HTTP. Recommended for production/cloud deployments.
    """
    STDIO = "stdio"
    SSE = "sse"
    HTTP = "http"


# =============================================================================
# UPSTREAM API CONFIGURATION
# =============================================================================
# TEMPLATE: Rename this class to match your upstream service.
# For example: NetSuiteConfig, SalesforceConfig, StripeConfig, etc.
# =============================================================================

@dataclass
class UpstreamAPIConfig:
    """
    Upstream API connection configuration.
    
    Contains all settings needed to connect to your upstream service's API.
    
    TEMPLATE: Customize the fields, env var names, and URL patterns 
    for your specific upstream API.
    """

    # -------------------------------------------------------------------------
    # API Base URL
    # TEMPLATE: Update the env var name and default URL pattern.
    # Example for NetSuite: https://{ACCOUNT_ID}.suitetalk.api.netsuite.com/services/rest/record/v1
    # Example for Salesforce: https://{INSTANCE}.salesforce.com/services/data/v57.0
    # -------------------------------------------------------------------------
    base_url: str = field(
        default_factory=lambda: os.getenv("UPSTREAM_API_BASE_URL", "").strip()
    )

    # -------------------------------------------------------------------------
    # Account/Instance Identifier
    # TEMPLATE: Some APIs use account IDs, instance names, tenant IDs, etc.
    # -------------------------------------------------------------------------
    account_id: str = field(
        default_factory=lambda: os.getenv("UPSTREAM_ACCOUNT_ID", "").strip()
    )

    # -------------------------------------------------------------------------
    # OAuth2 Token Endpoint URL (for token refresh operations)
    # -------------------------------------------------------------------------
    oauth_token_url: str = field(
        default_factory=lambda: os.getenv("UPSTREAM_OAUTH_TOKEN_URL", "").strip()
    )

    # -------------------------------------------------------------------------
    # OAuth2 Client Credentials
    # -------------------------------------------------------------------------
    client_id: str = field(
        default_factory=lambda: os.getenv("UPSTREAM_OAUTH_CLIENT_ID", "").strip()
    )
    client_secret: str = field(
        default_factory=lambda: os.getenv("UPSTREAM_OAUTH_CLIENT_SECRET", "").strip()
    )

    # -------------------------------------------------------------------------
    # HTTP Behavior Settings
    # -------------------------------------------------------------------------
    timeout_secs: float = field(
        default_factory=lambda: env_float("UPSTREAM_TIMEOUT_SECS", 30.0)
    )
    max_retries: int = field(
        default_factory=lambda: env_int("UPSTREAM_MAX_RETRIES", 3)
    )
    retry_backoff_factor: float = field(
        default_factory=lambda: env_float("UPSTREAM_RETRY_BACKOFF", 0.5)
    )

    def build_api_base_url(self) -> str:
        """
        Build the API base URL from account_id if not explicitly set.
        
        TEMPLATE: Customize URL construction for your upstream API.
        """
        if self.base_url:
            return self.base_url.rstrip("/")
        if self.account_id:
            # TEMPLATE: Replace with your API's URL pattern
            return f"https://{self.account_id}.api.example.com/v1"
        return ""

    def build_oauth_token_url(self) -> str:
        """
        Build the OAuth token endpoint URL from account_id if not set.
        
        TEMPLATE: Customize for your upstream API's OAuth token endpoint.
        """
        if self.oauth_token_url:
            return self.oauth_token_url
        if self.account_id:
            # TEMPLATE: Replace with your API's token endpoint URL pattern
            return f"https://{self.account_id}.api.example.com/oauth2/token"
        return ""


# =============================================================================
# TOKEN STORE CONFIGURATION
# =============================================================================

@dataclass
class TokenStoreConfig:
    """
    Token caching and management settings.
    
    Controls how OAuth tokens are cached, when they're refreshed, and
    how many concurrent user sessions can be cached.
    """

    # Enable/disable the LRU token cache
    enable_caching: bool = field(
        default_factory=lambda: env_bool("TOKEN_CACHE_ENABLED", True)
    )

    # Maximum tokens in the LRU cache (one per user session)
    max_cached_tokens: int = field(
        default_factory=lambda: env_int("TOKEN_MAX_CACHED", 100)
    )

    # Seconds before actual expiry to proactively refresh the token.
    # Default 300 = 5 minutes buffer before expiry.
    expiry_buffer_secs: int = field(
        default_factory=lambda: env_int("TOKEN_EXPIRY_BUFFER_SECS", 300)
    )

    # Whether to automatically refresh tokens when they're near expiry
    auto_refresh: bool = field(
        default_factory=lambda: env_bool("TOKEN_AUTO_REFRESH", True)
    )


# =============================================================================
# SERVER CONFIGURATION
# =============================================================================

@dataclass
class ServerConfig:
    """MCP server configuration (identity, transport, network binding)."""

    server_name: str = field(
        default_factory=lambda: os.getenv("MCP_SERVER_NAME", "Enterprise MCP Server").strip()
    )
    transport: str = field(
        default_factory=lambda: os.getenv("MCP_TRANSPORT", TransportType.STDIO.value).strip().lower()
    )
    port: int = field(
        default_factory=lambda: env_int("MCP_PORT", 8000)
    )
    host: str = field(
        default_factory=lambda: os.getenv("MCP_HOST", "0.0.0.0").strip()
    )
    debug: bool = field(
        default_factory=lambda: env_bool("DEBUG", False)
    )
    log_level: str = field(
        default_factory=lambda: os.getenv("LOG_LEVEL", "INFO").strip().upper()
    )


# =============================================================================
# TOP-LEVEL APPLICATION CONFIG
# =============================================================================

@dataclass
class AppConfig:
    """
    Top-level application configuration. Aggregates all sub-configs.
    
    Usage:
        config = get_config()
        base_url = config.upstream.build_api_base_url()
        is_debug = config.server.debug
    """

    upstream: UpstreamAPIConfig = field(default_factory=UpstreamAPIConfig)
    token_store: TokenStoreConfig = field(default_factory=TokenStoreConfig)
    server: ServerConfig = field(default_factory=ServerConfig)

    def validate(self) -> List[str]:
        """
        Validate the configuration and return a list of warning messages.
        Returns empty list if everything looks good.
        """
        warnings = []
        if not self.upstream.build_api_base_url():
            warnings.append(
                "No upstream API URL configured. Set UPSTREAM_API_BASE_URL "
                "or UPSTREAM_ACCOUNT_ID environment variable."
            )
        if self.server.transport not in {t.value for t in TransportType}:
            warnings.append(
                f"Unknown transport '{self.server.transport}'. "
                f"Valid: {', '.join(t.value for t in TransportType)}"
            )
        return warnings


# =============================================================================
# SINGLETON PATTERN
# =============================================================================
# The global config is created once and shared across the entire application.
# This avoids re-reading environment variables on every function call.
# =============================================================================

_config: Optional[AppConfig] = None


def get_config() -> AppConfig:
    """Get the global application configuration (creates on first call)."""
    global _config
    if _config is None:
        _config = AppConfig()
    return _config


def set_config(config: AppConfig) -> None:
    """Override the global configuration (useful for testing)."""
    global _config
    _config = config


def reset_config() -> None:
    """Reset configuration to force re-read from environment (useful for testing)."""
    global _config
    _config = None
