"""
Token management and caching for {{PROJECT_NAME}}.

=============================================================================
MODULE OVERVIEW
=============================================================================

This module handles the FULL LIFECYCLE of OAuth 2.0 tokens:
  1. Caching tokens in an LRU (Least Recently Used) cache
  2. Checking token expiry with configurable buffer time
  3. Refreshing expired tokens using the refresh_token grant
  4. Thread-safe global singleton for the token store

TOKEN LIFECYCLE:
  +-----------+     +-------------+     +----------+     +-----------+
  |  User     | --> |  OAuthProxy | --> |  Token   | --> |  API Call |
  |  Login    |     |  (server.py)|     |  Cache   |     |  (client) |
  +-----------+     +-------------+     +----------+     +-----------+
                         |                   |
                         v                   v
                    Stores token       Checks expiry
                    in cache           Refreshes if needed

LRU CACHE EXPLAINED:
  "Least Recently Used" means when the cache is full and a new token needs
  to be stored, the token that hasn't been accessed for the longest time
  is evicted. This ensures active users keep their tokens cached while
  inactive sessions are cleaned up automatically.

WHY NOT JUST USE functools.lru_cache?
  functools.lru_cache caches based on function arguments. Our needs are
  different - we cache tokens keyed by user/session with expiry checking
  and refresh logic. A custom implementation gives us:
  - Expiry-aware eviction
  - Per-token metadata (issued_at, expires_at)
  - Async token refresh integration
  - Thread-safe access for concurrent requests

TEMPLATE NOTE:
  This module is designed to be generic. The only upstream-specific part
  is the refresh_token() method in TokenStore, which makes an HTTP call
  to the upstream OAuth token endpoint. Update that URL pattern for your API.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, Optional, Tuple

import httpx

from .config import get_config, TokenStoreConfig, UpstreamAPIConfig
from .exceptions import TokenExpiredError, TokenRefreshError

logger = logging.getLogger(__name__)


# =============================================================================
# CACHED TOKEN DATA CLASS
# =============================================================================

@dataclass
class CachedToken:
    """
    A single cached OAuth token with metadata.
    
    Stores the token value along with timing information needed to
    determine if the token is still valid or needs refreshing.
    """
    access_token: str                # The actual token string
    refresh_token: Optional[str]     # For refreshing when expired
    expires_at: Optional[float]      # Unix timestamp when token expires
    issued_at: float = field(        # When we cached this token
        default_factory=time.time
    )
    last_accessed: float = field(    # Last time this token was used
        default_factory=time.time
    )
    scope: Optional[str] = None      # OAuth scopes granted

    def is_expired(self, buffer_secs: int = 300) -> bool:
        """
        Check if this token has expired or will expire within the buffer period.
        
        Args:
            buffer_secs: Seconds before actual expiry to consider it expired.
                Default 300 = 5 minutes. This prevents using a token that
                will expire during a long API request.
        """
        if self.expires_at is None:
            return False  # No expiry info = assume valid
        return time.time() >= (self.expires_at - buffer_secs)

    def touch(self) -> None:
        """Update the last_accessed timestamp (marks token as recently used)."""
        self.last_accessed = time.time()


# =============================================================================
# LRU TOKEN CACHE
# =============================================================================

class LRUTokenCache:
    """
    Thread-safe LRU cache for OAuth tokens.
    
    Uses OrderedDict to maintain access order. When a token is accessed,
    it moves to the end. When the cache is full, the first item (least
    recently used) is evicted.
    
    CONCURRENCY:
    Uses asyncio.Lock for thread safety in async contexts. All public
    methods are async to support this.
    """

    def __init__(self, max_size: int = 100):
        self._cache: OrderedDict[str, CachedToken] = OrderedDict()
        self._max_size = max_size
        self._lock = asyncio.Lock()

    async def get(self, key: str) -> Optional[CachedToken]:
        """
        Get a cached token by key. Returns None if not found.
        Moves the token to the end (most recently used).
        """
        async with self._lock:
            if key not in self._cache:
                return None
            # Move to end = most recently used
            self._cache.move_to_end(key)
            token = self._cache[key]
            token.touch()
            return token

    async def put(self, key: str, token: CachedToken) -> None:
        """
        Store a token in the cache. Evicts LRU entry if cache is full.
        """
        async with self._lock:
            if key in self._cache:
                # Update existing entry and move to end
                self._cache[key] = token
                self._cache.move_to_end(key)
            else:
                # Evict LRU entry if at capacity
                if len(self._cache) >= self._max_size:
                    evicted_key, _ = self._cache.popitem(last=False)
                    logger.debug(f"LRU eviction: cache key {evicted_key[:8]}...")
                self._cache[key] = token

    async def remove(self, key: str) -> bool:
        """Remove a token from the cache. Returns True if found and removed."""
        async with self._lock:
            if key in self._cache:
                del self._cache[key]
                return True
            return False

    async def clear(self) -> None:
        """Clear all cached tokens."""
        async with self._lock:
            self._cache.clear()

    @property
    def size(self) -> int:
        """Current number of cached tokens."""
        return len(self._cache)


# =============================================================================
# TOKEN STORE (Main Token Management Class)
# =============================================================================

class TokenStore:
    """
    High-level token manager with caching and automatic refresh.
    
    This is the main class that the rest of the application uses for
    token operations. It combines the LRU cache with refresh logic.
    
    USAGE:
        store = TokenStore()
        
        # Get a valid access token (refreshes automatically if expired)
        token = await store.get_access_token(
            raw_token="user's_access_token",
            refresh_token="user's_refresh_token",
        )
    """

    def __init__(
        self,
        config: Optional[TokenStoreConfig] = None,
        api_config: Optional[UpstreamAPIConfig] = None,
    ):
        self._config = config or get_config().token_store
        self._api_config = api_config or get_config().upstream
        
        # Initialize the LRU cache
        self._cache = LRUTokenCache(
            max_size=self._config.max_cached_tokens
        )
        
        # HTTP client for token refresh requests (created lazily)
        self._http_client: Optional[httpx.AsyncClient] = None

    def _cache_key(self, token: str) -> str:
        """
        Generate a cache key from a token string.
        
        Uses SHA-256 hash so we don't store raw tokens as dictionary keys
        (which could leak via debugging tools or memory dumps).
        """
        return hashlib.sha256(token.encode()).hexdigest()

    async def _get_http_client(self) -> httpx.AsyncClient:
        """Get or lazily create the HTTP client for token refresh."""
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=30.0)
        return self._http_client

    async def close(self) -> None:
        """Close the HTTP client and clear the cache."""
        if self._http_client is not None:
            await self._http_client.aclose()
            self._http_client = None
        await self._cache.clear()

    async def get_access_token(
        self,
        raw_token: str,
        refresh_token: Optional[str] = None,
        force_refresh: bool = False,
    ) -> str:
        """
        Get a valid access token, refreshing if necessary.
        
        FLOW:
        1. If caching disabled -> return raw_token as-is
        2. Check cache for existing token
        3. If cached and not expired -> return cached token
        4. If expired or force_refresh -> attempt refresh
        5. If refresh succeeds -> cache new token and return it
        6. If refresh fails -> raise TokenRefreshError
        
        Args:
            raw_token: The current access token
            refresh_token: Optional refresh token for automatic renewal
            force_refresh: If True, skip cache and force a refresh
        
        Returns:
            A valid access token string
        
        Raises:
            TokenExpiredError: Token expired and no refresh_token available
            TokenRefreshError: Refresh attempt failed
        """
        # If caching is disabled, just return the raw token
        if not self._config.enable_caching:
            return raw_token

        cache_key = self._cache_key(raw_token)

        # Check cache first (unless force_refresh)
        if not force_refresh:
            cached = await self._cache.get(cache_key)
            if cached and not cached.is_expired(self._config.expiry_buffer_secs):
                logger.debug("Using cached token (still valid)")
                return cached.access_token

        # Token is expired or not cached - try to refresh
        if refresh_token and self._config.auto_refresh:
            try:
                new_token = await self.refresh_token(refresh_token)
                return new_token
            except TokenRefreshError:
                logger.warning("Token refresh failed")
                raise
        elif refresh_token is None:
            # No refresh token available - can't refresh
            logger.debug("No refresh token available, returning raw token")
            return raw_token
        
        return raw_token

    async def refresh_token(self, refresh_token: str) -> str:
        """
        Refresh an access token using the refresh_token grant.
        
        Makes an HTTP POST to the upstream OAuth token endpoint with:
          grant_type=refresh_token
          refresh_token=<the_refresh_token>
          client_id=<our_client_id>
          client_secret=<our_client_secret>
        
        TEMPLATE: The token endpoint URL is built from your UpstreamAPIConfig.
        Update build_oauth_token_url() in config.py for your API.
        
        Args:
            refresh_token: The refresh token to exchange
        
        Returns:
            New access token string
        
        Raises:
            TokenRefreshError: If the refresh request fails
        """
        token_url = self._api_config.build_oauth_token_url()
        if not token_url:
            raise TokenRefreshError("No OAuth token URL configured")

        client = await self._get_http_client()

        try:
            response = await client.post(
                token_url,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": self._api_config.client_id,
                    "client_secret": self._api_config.client_secret,
                },
            )

            if response.status_code != 200:
                raise TokenRefreshError(
                    f"Token refresh failed with status {response.status_code}",
                    status_code=response.status_code,
                    response_body=response.text,
                )

            data = response.json()
            new_access_token = data.get("access_token")
            if not new_access_token:
                raise TokenRefreshError("No access_token in refresh response")

            # Cache the new token
            expires_in = data.get("expires_in")
            cached = CachedToken(
                access_token=new_access_token,
                refresh_token=data.get("refresh_token", refresh_token),
                expires_at=time.time() + expires_in if expires_in else None,
                scope=data.get("scope"),
            )
            cache_key = self._cache_key(new_access_token)
            await self._cache.put(cache_key, cached)

            logger.info("Token refreshed successfully")
            return new_access_token

        except httpx.HTTPError as e:
            raise TokenRefreshError(f"HTTP error during token refresh: {e}") from e


# =============================================================================
# GLOBAL SINGLETON
# =============================================================================
# The application uses a single TokenStore instance shared across all requests.
# =============================================================================

_global_store: Optional[TokenStore] = None
_store_lock = asyncio.Lock()


async def get_token_store() -> TokenStore:
    """
    Get the global TokenStore singleton (creates on first call).
    Uses double-checked locking for thread safety.
    """
    global _global_store
    if _global_store is None:
        async with _store_lock:
            if _global_store is None:
                _global_store = TokenStore()
    return _global_store
