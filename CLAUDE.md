# CLAUDE.md — AI Agent Instructions for Enterprise MCP Template

> **Purpose**: This file tells an AI coding agent (Claude, Copilot, etc.) everything it needs to know to create a new production MCP server from this template. Read this file completely before making any changes.

---

## What This Template Is

This is a **production-ready template** for building MCP (Model Context Protocol) servers. MCP is the standard protocol that lets AI assistants call "tools" (functions) on remote servers. This template implements OAuth 2.0 authentication, HTTP API client with retry logic, token management, and all the deployment infrastructure needed for production.

The template is based on battle-tested patterns from the Luxsant NetSuite MCP project that runs in production on Azure.

---

## Core Technology Stack

| Technology | Version | Role |
|-----------|---------|------|
| **Python** | 3.10+ | Runtime |
| **FastMCP** | >=3.0.0b2 | MCP server framework (handles protocol, OAuth proxy, transports) |
| **httpx** | >=0.27.0 | Async HTTP client (used for upstream API calls) |
| **Pydantic** | >=2.0.0 | Data validation models |
| **gunicorn** + **uvicorn** | latest | Production ASGI server |
| **Docker** | - | Container deployment |

---

## How to Create a New MCP Server from This Template

### Step-by-Step Process

#### 1. Rename Everything

The template uses placeholder names that MUST be replaced:

```
FIND                    -> REPLACE WITH (example for NetSuite)
────────────────────────────────────────────────────────────
my_mcp_server           -> netsuite_mcp          (Python package name, snake_case)
my-mcp-server           -> netsuite-mcp          (pip package name, kebab-case)
{{PROJECT_NAME}}        -> NetSuite MCP Enterprise  (display name)
{{AUTHOR}}              -> El Paso Labs           (author/org name)
UPSTREAM_               -> NETSUITE_              (env var prefix)
example.com             -> netsuite.com           (API domain)
```

**Files that need renaming/updating:**
- `src/my_mcp_server/` → rename directory
- `pyproject.toml` → update name, description, authors, entry points
- `docker-compose.yml` → update service name, image name
- `Dockerfile` → update package name in paths
- `startup.sh` → update module name
- `.env.example` → update variable names
- All Python files → update imports

#### 2. Configure OAuth Endpoints

In `server.py`, function `_build_auth_provider()`, update these values:

```python
# The URL where users log in (browser redirect)
auth_endpoint = f"https://{account_id}.app.YOUR_SERVICE.com/oauth2/authorize"

# The URL for server-to-server token exchange
token_endpoint = f"https://{account_id}.api.YOUR_SERVICE.com/oauth2/token"

# OAuth scopes your API requires
api_scopes = ["api_access", "read", "write"]
```

**CRITICAL OAuth settings:**
- `forward_pkce=False` — Set to `False` unless your upstream explicitly requires your server to forward PKCE parameters. Most OAuth providers handle PKCE between themselves and the browser. If you set this to `True` and the upstream handles its own PKCE, you'll get `invalid_grant` errors.
- `token_endpoint_auth_method` — Try `"client_secret_basic"` first. If you get `invalid_client`, switch to `"client_secret_post"`. These are the two ways to send client credentials during token exchange.
- `required_scopes` on `DebugTokenVerifier` — MUST include the scopes your tools need. Without this, dynamic client registration gives clients `scope=""` and ALL scope requests fail with `invalid_scope`.
- `jwt_signing_key` — Set `MCP_JWT_SIGNING_KEY` env var in production. Without it, the OAuthProxy generates a random key on each startup, invalidating all proxy tokens on container restart.

#### 3. Update API Base URL

In `config.py`, class `UpstreamAPIConfig`, method `build_api_base_url()`:

```python
def build_api_base_url(self) -> str:
    return f"https://{self.account_id}.api.YOUR_SERVICE.com/v1"
```

#### 4. Define Your MCP Tools

In `server.py`, replace the generic CRUD tools with domain-specific tools. Every tool MUST follow this pattern:

```python
@mcp.tool()
async def tool_name(
    param1: str,                           # Required parameter
    param2: Optional[str] = None,          # Optional parameter
    account_id: Optional[str] = None,      # Allow dynamic account targeting
    base_url: Optional[str] = None,        # Allow API URL override
) -> Dict[str, Any]:
    """
    Description that the AI reads to decide when to use this tool.
    Be specific about what the tool does, what inputs it expects,
    and what it returns.
    
    Args:
        param1: Clear description of this parameter.
        param2: Clear description. Defaults to X if not provided.
        account_id: Override the configured account ID.
        base_url: Override the configured API URL.
    
    Returns:
        Dict with ok (bool), status_code (int), data (dict/list), errors (list).
    """
    # Step 1: Get the OAuth access token from the MCP session
    token = _get_oauth_token()
    
    # Step 2: Create an API client instance (async context manager)
    async with _get_client(base_url, account_id) as client:
        # Step 3: Call the appropriate API client method
        response = await client.some_method(
            access_token=token,
            **kwargs,
        )
        # Step 4: Serialize to a plain dict and return
        return _serialize_response(response)
```

**Tool rules:**
- Always return `Dict[str, Any]` (plain Python dicts, lists, strings, numbers)
- Always use `async with` for the API client (ensures HTTP cleanup)
- Always include `account_id` and `base_url` optional parameters
- Write detailed docstrings — the AI reads them verbatim to decide tool usage
- Use specific type hints — FastMCP generates JSON Schema from them
- Keep tools focused — one action per tool, not swiss-army knives

#### 5. Update Models

In `models.py`, update or add Pydantic models for your domain. The template provides:

- `TokenInfo` — OAuth token data (usually keep as-is)
- `EntityRef` — Reference to another entity (customize field names)
- `LineItem` — Line item in a parent record (customize for your domain)
- `RecordPayload` — Generic record with line items (customize)
- `APIResponse` — Standard API response wrapper (usually keep as-is)
- `RecordResponse` — Record-specific response (customize)

#### 6. Update API Client Methods

In `api_client.py`, the template provides generic CRUD:
- `create_record(token, record_type, payload)`
- `get_record(token, record_type, record_id, fields)`
- `update_record(token, record_type, record_id, payload)`
- `delete_record(token, record_type, record_id)`
- `execute_query(token, query, limit, offset)`

You can keep these as-is if your upstream API follows REST conventions, or add domain-specific methods:

```python
async def get_customer_with_orders(self, access_token: str, customer_id: str) -> APIResponse:
    """Custom method that fetches a customer and their orders."""
    url = f"{self.base_url}/customers/{customer_id}?expand=orders"
    return await self._request_with_retry("GET", url, access_token=access_token)
```

#### 7. Write Tests

Add tests in `tests/`. The template provides test patterns for:
- Configuration parsing and validation
- Model creation and serialization
- Token caching and expiry

Add integration tests that mock the upstream API:

```python
@pytest.mark.asyncio
async def test_create_customer():
    async with APIClient(base_url="https://mock.api.com") as client:
        response = await client.create_record(
            access_token="test-token",
            record_type="customer",
            payload={"name": "Test"},
        )
        assert response.ok
```

---

## File-by-File Reference

### `src/my_mcp_server/server.py` — THE MAIN FILE

This is where 80% of customization happens. Contains:

1. **`_build_auth_provider()`** — Constructs the OAuthProxy. Update OAuth endpoints here.
2. **`_get_oauth_token()`** — Extracts the OAuth token from the current MCP session. Usually keep as-is.
3. **`_get_client()`** — Async context manager factory for `APIClient`. Usually keep as-is.
4. **`_serialize_response()`** — Converts `APIResponse` to plain dict. Usually keep as-is.
5. **`health()` route** — HTTP health check endpoint.
6. **`debug_logs()` route** — Debug endpoint for viewing server logs.
7. **`debug_server_info()` route** — Debug endpoint for instance info.
8. **`debug_token_test()` route** — Debug endpoint for testing OAuth token exchange.
9. **MCP tools** (the `@mcp.tool()` functions) — **REPLACE THESE** with your domain tools.
10. **`run_server()`** — Entry point that creates and runs the server.

### `src/my_mcp_server/api_client.py` — HTTP Client

Handles all HTTP communication with the upstream API:

- `APIClient` class with `httpx.AsyncClient` under the hood
- Automatic retry with exponential backoff for `429`, `500`, `502`, `503`, `504`
- Connection pooling, timeout management
- `create_client()` factory function
- **Customize**: Add domain-specific API methods, update URL patterns

### `src/my_mcp_server/auth.py` — Token Management

Manages OAuth token caching and refresh:

- `CachedToken` dataclass with `is_expired()` check (includes buffer)
- `LRUTokenCache` with async-safe locking and size limit
- `TokenStore` singleton with `get_access_token()` (cache → refresh → fail)
- **Usually keep as-is** unless your token flow is non-standard

### `src/my_mcp_server/config.py` — Configuration

Environment variable management:

- Helper functions: `env_bool()`, `env_int()`, `env_float()`
- `UpstreamAPIConfig` — API URL, credentials, timeouts
- `TokenStoreConfig` — Cache settings
- `ServerConfig` — MCP server settings
- `AppConfig` — Top-level config combining all sections
- Singleton: `get_config()`, `set_config()`, `reset_config()`
- **Customize**: Rename `UPSTREAM_` prefix, update `build_api_base_url()`

### `src/my_mcp_server/models.py` — Data Models

Pydantic v2 models for request/response data:

- `TokenInfo` — OAuth token fields (keep as-is)
- `EntityRef`, `LineItem`, `RecordPayload` — Domain models (**customize**)
- `APIResponse` — Standard wrapper (keep as-is)
- `RecordResponse` — Record-specific response (**customize**)

### `src/my_mcp_server/exceptions.py` — Error Hierarchy

Full exception tree with `to_dict()` serialization:

- `MCPServerError` → `ConfigurationError` → `MissingConfigurationError`, `InvalidConfigurationError`
- `MCPServerError` → `AuthenticationError` → `TokenError` (Expired, Refresh, Validation)
- `MCPServerError` → `APIError` → Connection, Timeout, RateLimit, NotFound, Validation, Permission, Server
- `MCPServerError` → `RecordError` → NotFound, Validation, Duplicate
- **Usually keep as-is**, just add domain-specific exceptions if needed

### `src/my_mcp_server/utils.py` — Utilities

Helper functions:

- `setup_logging()` — Configure logger (stderr only!)
- `sanitize_for_logging()` — Redact sensitive fields
- `mask_token()` — Show first/last 4 chars of tokens
- `parse_date_flexible()` — Parse various date formats
- `deep_merge()` — Merge nested dicts
- `SafeJSONEncoder` — Handle Pydantic, datetime, Decimal
- **Usually keep as-is**

### `src/my_mcp_server/__init__.py` — Package Init

Deferred imports for performance. Update `__all__` if you add/remove modules.

### `src/my_mcp_server/__main__.py` — CLI Entry Point

Handles `python -m my_mcp_server [transport]`. Usually keep as-is.

### `src/my_mcp_server/wsgi.py` — ASGI Entry

Entry point for `gunicorn`. Update `from my_mcp_server.server import run_server`.

### `main.py` — Smoke Test

Root-level script for quick testing. Not the production entry point.

### `pyproject.toml` — Project Configuration

Python project metadata, dependencies, entry points, tool configs. **Must update** names and descriptions.

### `Dockerfile` — Container Build

Multi-stage build. **Must update** package name in paths.

### `docker-compose.yml` — Local Development

Docker Compose for local testing. **Must update** service name and env vars.

### `startup.sh` — Azure Startup

Azure Web App startup script. **Must update** module name.

---

## Architecture Patterns

### Pattern 1: Async Context Managers for Cleanup

```python
# CORRECT - ensures cleanup
async with APIClient(base_url) as client:
    result = await client.get_record(...)

# WRONG - may leak connections
client = APIClient(base_url)
result = await client.get_record(...)
# forgot to close!
```

### Pattern 2: Token from MCP Session

```python
def _get_oauth_token() -> str:
    """Extract OAuth token from the current MCP request context."""
    try:
        token = mcp.get_access_token()
    except Exception:
        raise AuthenticationError("No authenticated session")
    if not token:
        raise AuthenticationError("Empty access token")
    return token
```

FastMCP's `get_access_token()` returns the real upstream token (not the proxy token). The OAuthProxy handles the proxy→real token lookup automatically.

### Pattern 3: Singleton Configuration

```python
_config: Optional[AppConfig] = None

def get_config() -> AppConfig:
    global _config
    if _config is None:
        _config = AppConfig()  # Reads env vars
    return _config
```

### Pattern 4: LRU Token Cache with Expiry

The token cache uses `OrderedDict` for LRU ordering + `asyncio.Lock` for thread safety + SHA-256 hashing for cache keys. Tokens are proactively refreshed 5 minutes before expiry.

### Pattern 5: Structured Exception Handling

```python
try:
    response = await client.get_record(token, "customer", "123")
except NotFoundError as e:
    return {"ok": False, "error": "Customer not found", "details": e.to_dict()}
except RateLimitError as e:
    # Retry logic handles this automatically, but if all retries fail:
    return {"ok": False, "error": "Rate limited", "details": e.to_dict()}
except APIError as e:
    return {"ok": False, "error": str(e), "details": e.to_dict()}
```

---

## Critical Gotchas

### 1. stdout vs stderr

In stdio transport mode, MCP communicates via stdin/stdout. **ALL logging MUST go to stderr**. If you print to stdout, you corrupt the MCP protocol and the AI client disconnects.

```python
# CORRECT
import sys
print("debug info", file=sys.stderr)
logger.info("This goes to stderr")  # loguru defaults to stderr

# WRONG
print("debug info")  # Goes to stdout, corrupts MCP protocol!
```

### 2. OAuth Token Endpoint Authentication

There are exactly two ways to send client credentials to a token endpoint:

```
client_secret_basic: Authorization: Basic base64(client_id:client_secret)
client_secret_post:  POST body: client_id=xxx&client_secret=yyy
```

If you use the wrong one, you get `invalid_client`. The template includes a `/debug/token-test` endpoint that tests both methods to help diagnose this.

### 3. FastMCP `get_access_token()` Context

`mcp.get_access_token()` only works inside an MCP request context (inside a `@mcp.tool()` function). Calling it outside gives `None` or raises an error.

### 4. Container Restart Token Loss

When using OAuthProxy, proxy tokens are signed with a JWT key. If the server restarts:
- Without `MCP_JWT_SIGNING_KEY`: New random key → ALL existing proxy tokens invalid
- With `MCP_JWT_SIGNING_KEY`: Same key → existing tokens still work

Always set `MCP_JWT_SIGNING_KEY` in production.

### 5. Connection Pooling

`httpx.AsyncClient` maintains a connection pool. Create ONE client per request context (via `async with`), not one per API call. The `_get_client()` pattern handles this correctly.

### 6. Pydantic v2 Serialization

Use `model.model_dump()` (v2) not `model.dict()` (v1 deprecated). The template uses v2 consistently.

---

## Environment Variables Reference

### Required for OAuth

```env
UPSTREAM_ACCOUNT_ID=your-account-id
UPSTREAM_OAUTH_CLIENT_ID=your-client-id
UPSTREAM_OAUTH_CLIENT_SECRET=your-client-secret
MCP_SERVER_BASE_URL=https://your-server.azurewebsites.net
```

### Server Configuration

```env
MCP_TRANSPORT=http          # stdio | sse | http
MCP_PORT=8000               # Server port
MCP_HOST=0.0.0.0            # Bind address
MCP_SERVER_NAME=My MCP      # Display name
MCP_JWT_SIGNING_KEY=hex32   # python -c "import secrets; print(secrets.token_hex(32))"
```

### Token Cache

```env
TOKEN_CACHE_ENABLED=true
TOKEN_CACHE_MAX_SIZE=100
TOKEN_EXPIRY_BUFFER_SECS=300
TOKEN_STORE_BASE_URL=        # Override for token refresh endpoint
```

### Logging & Debug

```env
LOG_LEVEL=INFO              # DEBUG | INFO | WARNING | ERROR
DEBUG=false                 # Enable debug mode
```

---

## Testing Checklist for New MCP Servers

Before deploying, verify:

- [ ] All placeholder names replaced (my_mcp_server, UPSTREAM_, etc.)
- [ ] OAuth endpoints configured correctly
- [ ] `/health` endpoint returns 200 with correct config
- [ ] `/debug/token-test` successfully exchanges tokens
- [ ] Each MCP tool works with a real OAuth token
- [ ] Error handling returns structured responses (not raw exceptions)
- [ ] Logging goes to stderr (test with stdio transport)
- [ ] `MCP_JWT_SIGNING_KEY` set in production
- [ ] Docker build succeeds
- [ ] Tests pass: `pytest`

---

## Common Customization Scenarios

### Adding a new tool

1. Define the tool in `server.py` with `@mcp.tool()` decorator
2. Write a clear docstring (AI reads this)
3. Add type hints for all parameters
4. Use `_get_oauth_token()` + `_get_client()` pattern
5. Return `_serialize_response(response)`

### Adding a new API endpoint

1. Add a method to `APIClient` in `api_client.py`
2. Use `self._request_with_retry()` for automatic retry
3. Return `APIResponse`

### Adding a new Pydantic model

1. Define in `models.py` with `BaseModel`
2. Use `Field(...)` for required fields with descriptions
3. Use `Field(default=None)` for optional fields
4. Add `model_config = ConfigDict(populate_by_name=True)` if using aliases

### Adding a new exception

1. Inherit from the appropriate parent in `exceptions.py`
2. Add a unique `code` field (e.g., `"CUSTOM_ERROR"`)
3. Override `to_dict()` if extra fields needed

### Adding a new config section

1. Add a new dataclass in `config.py`
2. Add it as a field in `AppConfig`
3. Use `env_bool/int/float` helpers for type parsing
4. Document the env vars in `.env.example`

---

## Summary

This template gives you:
- Complete MCP server with OAuth 2.0 authentication
- Async HTTP client with retry logic
- Token management with LRU caching
- Environment-based configuration
- Pydantic data models
- Full exception hierarchy
- Docker deployment ready
- Azure Web App deployment ready
- Debug endpoints for troubleshooting
- Test patterns

To create a new MCP server: rename, configure OAuth endpoints, define your tools, update models, test, deploy.
