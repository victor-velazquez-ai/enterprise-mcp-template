"""
Tests for the configuration module.

Tests validate that:
- Default config values are correct
- Environment variables override defaults
- Config validation catches issues
- Singleton pattern works correctly
"""

import os
import pytest
from unittest.mock import patch

from my_mcp_server.config import (
    AppConfig,
    UpstreamAPIConfig,
    TokenStoreConfig,
    ServerConfig,
    get_config,
    set_config,
    reset_config,
    env_bool,
    env_int,
    env_float,
)


class TestEnvParsers:
    """Test environment variable parsing helpers."""

    def test_env_bool_true_values(self):
        for val in ["1", "true", "True", "TRUE", "yes", "Yes", "y", "on"]:
            with patch.dict(os.environ, {"TEST_BOOL": val}):
                assert env_bool("TEST_BOOL") is True

    def test_env_bool_false_values(self):
        for val in ["0", "false", "False", "no", "off", "anything"]:
            with patch.dict(os.environ, {"TEST_BOOL": val}):
                assert env_bool("TEST_BOOL") is False

    def test_env_bool_missing_returns_default(self):
        assert env_bool("NONEXISTENT_VAR", True) is True
        assert env_bool("NONEXISTENT_VAR", False) is False

    def test_env_int_valid(self):
        with patch.dict(os.environ, {"TEST_INT": "42"}):
            assert env_int("TEST_INT", 0) == 42

    def test_env_int_invalid_returns_default(self):
        with patch.dict(os.environ, {"TEST_INT": "not_a_number"}):
            assert env_int("TEST_INT", 99) == 99

    def test_env_float_valid(self):
        with patch.dict(os.environ, {"TEST_FLOAT": "3.14"}):
            assert env_float("TEST_FLOAT", 0.0) == pytest.approx(3.14)


class TestUpstreamAPIConfig:
    """Test upstream API configuration."""

    def test_build_api_base_url_from_account_id(self):
        config = UpstreamAPIConfig(account_id="test-123")
        url = config.build_api_base_url()
        assert "test-123" in url
        assert url.startswith("https://")

    def test_explicit_base_url_takes_precedence(self):
        config = UpstreamAPIConfig(
            base_url="https://custom.api.com/v1",
            account_id="test-123",
        )
        assert config.build_api_base_url() == "https://custom.api.com/v1"


class TestAppConfig:
    """Test top-level application configuration."""

    def test_default_config_creation(self):
        config = AppConfig()
        assert config.server.port == 8000
        assert config.server.host == "0.0.0.0"
        assert config.token_store.enable_caching is True

    def test_validate_returns_warnings_for_missing_url(self):
        config = AppConfig()
        warnings = config.validate()
        # Should warn about missing upstream URL
        assert len(warnings) >= 1


class TestSingleton:
    """Test the config singleton pattern."""

    def setup_method(self):
        reset_config()

    def test_get_config_returns_same_instance(self):
        config1 = get_config()
        config2 = get_config()
        assert config1 is config2

    def test_set_config_overrides(self):
        custom = AppConfig()
        custom.server.port = 9999
        set_config(custom)
        assert get_config().server.port == 9999

    def test_reset_config_clears(self):
        get_config()  # Create initial
        reset_config()
        # Next get_config creates a fresh instance
        config = get_config()
        assert config.server.port == 8000  # Back to default
