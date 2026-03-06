"""
Tests for the auth/token management module.
"""

import time
import pytest
import asyncio

from my_mcp_server.auth import CachedToken, LRUTokenCache


class TestCachedToken:
    """Test cached token data class."""

    def test_token_not_expired_by_default(self):
        token = CachedToken(access_token="test", refresh_token=None, expires_at=None)
        assert token.is_expired() is False

    def test_token_expired(self):
        token = CachedToken(
            access_token="test",
            refresh_token=None,
            expires_at=time.time() - 3600,  # 1 hour ago
        )
        assert token.is_expired() is True

    def test_token_expired_within_buffer(self):
        token = CachedToken(
            access_token="test",
            refresh_token=None,
            expires_at=time.time() + 120,  # Expires in 2 min
        )
        assert token.is_expired(buffer_secs=300) is True  # 5 min buffer

    def test_touch_updates_last_accessed(self):
        token = CachedToken(access_token="test", refresh_token=None, expires_at=None)
        old_time = token.last_accessed
        time.sleep(0.01)
        token.touch()
        assert token.last_accessed > old_time


class TestLRUTokenCache:
    """Test LRU token cache."""

    @pytest.fixture
    def cache(self):
        return LRUTokenCache(max_size=3)

    @pytest.mark.asyncio
    async def test_put_and_get(self, cache):
        token = CachedToken(access_token="abc", refresh_token=None, expires_at=None)
        await cache.put("key1", token)
        result = await cache.get("key1")
        assert result is not None
        assert result.access_token == "abc"

    @pytest.mark.asyncio
    async def test_get_missing_returns_none(self, cache):
        result = await cache.get("nonexistent")
        assert result is None

    @pytest.mark.asyncio
    async def test_lru_eviction(self, cache):
        # Fill cache to capacity (max_size=3)
        for i in range(3):
            await cache.put(f"key{i}", CachedToken(access_token=f"token{i}", refresh_token=None, expires_at=None))

        # Add one more - should evict key0 (least recently used)
        await cache.put("key3", CachedToken(access_token="token3", refresh_token=None, expires_at=None))

        assert await cache.get("key0") is None  # Evicted
        assert await cache.get("key3") is not None  # New entry

    @pytest.mark.asyncio
    async def test_remove(self, cache):
        await cache.put("key1", CachedToken(access_token="abc", refresh_token=None, expires_at=None))
        removed = await cache.remove("key1")
        assert removed is True
        assert await cache.get("key1") is None

    @pytest.mark.asyncio
    async def test_clear(self, cache):
        await cache.put("key1", CachedToken(access_token="abc", refresh_token=None, expires_at=None))
        await cache.clear()
        assert cache.size == 0
