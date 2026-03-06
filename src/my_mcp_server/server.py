"""
MCP Server for {{PROJECT_NAME}}.
===============================================

This is the MAIN FILE of the application - the "brain" of the MCP server.
It defines the MCP (Model Context Protocol) server that exposes tools (functions)
that AI assistants (Claude, Copilot, etc.) can call to interact with your upstream API.

=============================================================================
KEY CONCEPTS
=============================================================================

- MCP (Model Context Protocol): A standard protocol that lets AI assistants call
  "tools" (functions) on remote servers. Think of it as a standardized API that
  AI models know how to use.

- FastMCP: A Python framework that makes it easy to build MCP servers. It handles
  all the protocol details so we just write Python functions decorated with @mcp.tool().

- OAuth 2.0: An authentication standard. Users log in via a browser, and the server
  gets a token to make API calls on their behalf.

=============================================================================
WHAT THIS FILE DOES
=============================================================================

1. Sets up OAuth 2.0 authentication with the upstream API
2. Creates the FastMCP server instance
3. Defines HTTP health check routes (for load balancers and browser access)
4. Defines debug routes (for troubleshooting OAuth issues)
5. Defines MCP tools (the functions AI assistants can call):
   - health() / ping()     - server status checks
   - create_record()       - create a record in the upstream API
   - get_record()          - fetch a record by ID
   - update_record()       - modify an existing record
   - delete_record()       - remove a record
   - execute_query()       - run queries against the upstream API
   - get_record_schema()   - get payload format documentation
6. Provides the run_server() entry point to start the server

=============================================================================
ARCHITECTURE OVERVIEW
=============================================================================

    AI Client (Claude/Copilot)
        | MCP Protocol (stdio/SSE/HTTP)
    This Server (server.py)
        | Uses api_client.py
    Upstream REST API
        | Returns data
    Back to AI Client

=============================================================================
TEMPLATE NOTE
=============================================================================

1. Replace {{PROJECT_NAME}} with your project name
2. Replace all "UPSTREAM_" env var prefixes with your service name
3. Replace the example MCP tools with your domain-specific operations
4. Update the OAuth endpoint URLs in _build_auth_provider()
5. Add domain-specific tools as @mcp.tool() decorated async functions

Uses FastMCP 3.0 standalone framework which natively supports host/port in run().
See: https://gofastmcp.com/deployment/running-server
"""

# ---------------------------------------------------------------------------
# IMPORTS
# ---------------------------------------------------------------------------
from __future__ import annotations

import os
import sys
import logging
import collections
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import fastmcp
from dotenv import load_dotenv
from fastmcp import FastMCP
from fastmcp.server.auth import OAuthProxy
from fastmcp.server.auth.providers.debug import DebugTokenVerifier
from fastmcp.server.dependencies import get_access_token
from key_value.aio.stores.memory import MemoryStore
from starlette.responses import JSONResponse

from .config import get_config, AppConfig
from .api_client import APIClient, create_client
from .models import (
    HealthCheckResponse,
    HealthStatus,
    APIResponse,
    RecordResponse,
)
from . import __version__

# ---------------------------------------------------------------------------
# ENVIRONMENT & LOGGING SETUP
# ---------------------------------------------------------------------------
load_dotenv()

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# IN-MEMORY DEBUG LOG BUFFER
# ---------------------------------------------------------------------------
# Captures recent logs in memory for the /debug/logs endpoint.
# Extremely useful for debugging OAuth on deployed servers.
# ---------------------------------------------------------------------------
_debug_log_buffer = collections.deque(maxlen=200)


class _DebugLogHandler(logging.Handler):
    """Custom handler that captures logs into an in-memory buffer."""
    def emit(self, record):
        try:
            _debug_log_buffer.append(self.format(record))
        except Exception:
            pass


_debug_handler = _DebugLogHandler()
_debug_handler.setLevel(logging.DEBUG)
_debug_handler.setFormatter(logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s"))
logging.getLogger().addHandler(_debug_handler)

# Capture third-party library logs for debugging
logging.getLogger("authlib").setLevel(logging.DEBUG)
logging.getLogger("fastmcp").setLevel(logging.DEBUG)
logging.getLogger("httpx").setLevel(logging.DEBUG)

# =============================================================================
# SERVER STARTUP TRACKING
# =============================================================================
_server_start_time = datetime.now(timezone.utc)
_server_instance_id = os.urandom(4).hex()

logger.warning(f"[STARTUP] Server instance {_server_instance_id} starting at {_server_start_time.isoformat()}")


# =============================================================================
# OAUTH 2.0 AUTHENTICATION SETUP
# =============================================================================
# This is the production-proven pattern for MCP OAuth authentication.
# The OAuthProxy sits between MCP clients and your upstream OAuth provider:
#
#   Client <-> OAuthProxy (our server) <-> Upstream OAuth endpoints
#
# FLOW:
#   1. User connects from AI client (Claude Desktop, VS Code, etc.)
#   2. Server redirects to upstream login page
#   3. User logs in with their credentials
#   4. Upstream redirects back with authorization code
#   5. Server exchanges code for access token
#   6. Token is used for subsequent API calls
#
# =============================================================================

def _build_auth_provider() -> Optional[OAuthProxy]:
    """
    Build the OAuth proxy for upstream API authentication.
    
    Returns:
        OAuthProxy if all required env vars are set, None otherwise.
    
    TEMPLATE: Update the environment variable names and OAuth endpoint URLs
    for your specific upstream service.
    
    REQUIRED ENVIRONMENT VARIABLES:
        UPSTREAM_OAUTH_CLIENT_ID:     OAuth2 Client ID from your upstream service
        UPSTREAM_OAUTH_CLIENT_SECRET: OAuth2 Client Secret
        UPSTREAM_ACCOUNT_ID:          Account/tenant identifier
        MCP_SERVER_BASE_URL:          Public URL of this MCP server
    
    CRITICAL OAUTH GOTCHAS (lessons learned from production):
    
    1. forward_pkce=False:
       If your upstream API handles PKCE between itself and the browser,
       do NOT forward your own PKCE params. The server's code_verifier
       won't match the browser's code_challenge, causing "invalid_grant".
    
    2. token_endpoint_auth_method:
       - "client_secret_basic": Credentials in Authorization header (most common)
       - "client_secret_post": Credentials in POST body
       Test both with the /debug/token-test endpoint if unsure.
    
    3. valid_scopes and required_scopes:
       Without setting required_scopes on the token_verifier, clients registered
       via DCR (Dynamic Client Registration) get scope="" and ALL scope requests
       are rejected with "invalid_scope".
    
    4. MemoryStore for client_storage:
       Resets on deployment. This is actually GOOD - ensures clean state.
       No stale client registrations from previous deployments.
    
    5. MCP_JWT_SIGNING_KEY:
       Without it, a random key is generated per startup. Container restarts
       invalidate all proxy tokens. Set in production for stable sessions.
    """
    # Read OAuth config from environment variables
    # TEMPLATE: Update these env var names for your upstream service
    client_id = os.getenv("UPSTREAM_OAUTH_CLIENT_ID", "").strip()
    client_secret = os.getenv("UPSTREAM_OAUTH_CLIENT_SECRET", "").strip()
    account_id = os.getenv("UPSTREAM_ACCOUNT_ID", "").strip()
    base_url = os.getenv("MCP_SERVER_BASE_URL", "").strip()

    # Check for missing required vars
    missing = []
    if not client_id:
        missing.append("UPSTREAM_OAUTH_CLIENT_ID")
    if not client_secret:
        missing.append("UPSTREAM_OAUTH_CLIENT_SECRET")
    if not account_id:
        missing.append("UPSTREAM_ACCOUNT_ID")
    if not base_url:
        missing.append("MCP_SERVER_BASE_URL")

    if missing:
        logger.warning(
            f"OAuth not configured - missing: {', '.join(missing)}. "
            "Server will run without MCP-level authentication."
        )
        return None

    # -------------------------------------------------------------------------
    # TEMPLATE: Build your upstream's OAuth endpoint URLs
    # These are the URLs for your upstream service's OAuth 2.0 endpoints.
    #
    # Examples for common services:
    #   NetSuite:
    #     auth: https://{account_id}.app.netsuite.com/app/login/oauth2/authorize.nl
    #     token: https://{account_id}.suitetalk.api.netsuite.com/services/rest/auth/oauth2/v1/token
    #   Salesforce:
    #     auth: https://login.salesforce.com/services/oauth2/authorize
    #     token: https://login.salesforce.com/services/oauth2/token
    #   Microsoft:
    #     auth: https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize
    #     token: https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token
    # -------------------------------------------------------------------------
    auth_endpoint = f"https://{account_id}.app.example.com/oauth2/authorize"
    token_endpoint = f"https://{account_id}.api.example.com/oauth2/token"

    # TEMPLATE: Define the OAuth scopes your upstream API requires
    api_scopes = ["api_access"]

    # Token verifier
    # IMPORTANT: Many enterprise APIs don't expose JWKS endpoints for external
    # token verification. DebugTokenVerifier accepts any non-empty token.
    # Real validation happens when you call the upstream API (401 = bad token).
    token_verifier = DebugTokenVerifier(
        client_id="mcp-user",
        scopes=api_scopes,
        required_scopes=api_scopes,  # CRITICAL: sets default scopes for DCR clients
    )

    # JWT signing key for stable sessions across container restarts
    jwt_signing_key = os.getenv("MCP_JWT_SIGNING_KEY")

    # In-memory storage for registered OAuth clients
    client_storage = MemoryStore()

    # Create the OAuthProxy
    auth = OAuthProxy(
        upstream_authorization_endpoint=auth_endpoint,
        upstream_token_endpoint=token_endpoint,
        upstream_client_id=client_id,
        upstream_client_secret=client_secret,
        token_verifier=token_verifier,
        base_url=base_url,
        # TEMPLATE: Choose auth method for your API:
        #   "client_secret_basic" = credentials in Authorization header (most common)
        #   "client_secret_post"  = credentials in POST body
        token_endpoint_auth_method="client_secret_basic",
        # TEMPLATE: Set to False if upstream handles PKCE with browser directly
        forward_pkce=False,
        valid_scopes=api_scopes,
        allowed_client_redirect_uris=None,  # Accept any MCP client redirect URI
        jwt_signing_key=jwt_signing_key,
        require_authorization_consent=False,  # Upstream has its own consent screen
        client_storage=client_storage,
    )
    
    logger.warning(
        f"OAuth configured for account {account_id}. "
        f"Auth callback: {base_url}/auth/callback"
    )

    return auth


# Build auth provider at module load time
_auth_provider = _build_auth_provider()

# Initialize FastMCP server
# TEMPLATE: Replace the server name with your project name
mcp = FastMCP("{{PROJECT_NAME}}", auth=_auth_provider)


# =============================================================================
# HEALTH CHECK ROUTES (HTTP, not MCP)
# =============================================================================
# These are regular HTTP endpoints for load balancers and browser verification.
# Azure/AWS load balancers hit /health to check if the server is alive.
# =============================================================================

@mcp.custom_route("/", methods=["GET"])
@mcp.custom_route("/health", methods=["GET"])
async def health_check(request):
    """Health check endpoint for load balancers and browser verification."""
    oauth_debug = {}
    if _auth_provider is not None:
        oauth_debug = {
            "upstream_auth_endpoint": getattr(_auth_provider, '_upstream_authorization_endpoint', 'N/A'),
            "base_url": str(getattr(_auth_provider, 'base_url', 'N/A')),
            "valid_scopes": getattr(_auth_provider, '_default_scope_str', 'N/A'),
        }

    now = datetime.now(timezone.utc)
    uptime_seconds = (now - _server_start_time).total_seconds()

    return JSONResponse({
        "status": "healthy",
        "service": "{{PROJECT_NAME}}",
        "version": __version__,
        "fastmcp_version": fastmcp.__version__,
        "instance_id": _server_instance_id,
        "uptime_seconds": round(uptime_seconds, 2),
        "started_at": _server_start_time.isoformat(),
        "mcp_endpoint": "/mcp",
        "transport": os.getenv("MCP_TRANSPORT", "stdio"),
        "oauth_enabled": _auth_provider is not None,
        "oauth_debug": oauth_debug,
        "env_vars": {
            "MCP_TRANSPORT": os.getenv("MCP_TRANSPORT", "NOT SET"),
            "HOST": os.getenv("HOST", "NOT SET"),
            "PORT": os.getenv("PORT", "NOT SET"),
            "UPSTREAM_ACCOUNT_ID": os.getenv("UPSTREAM_ACCOUNT_ID", "NOT SET"),
            "MCP_SERVER_BASE_URL": os.getenv("MCP_SERVER_BASE_URL", "NOT SET"),
            "OAUTH_CONFIGURED": str(_auth_provider is not None),
        }
    })


# =============================================================================
# DEBUG ROUTES
# =============================================================================

@mcp.custom_route("/debug/logs", methods=["GET"])
async def debug_logs(request):
    """Return captured debug logs. Use ?filter=keyword to filter."""
    keyword = request.query_params.get("filter", "").lower()
    logs = list(_debug_log_buffer)
    if keyword:
        logs = [l for l in logs if keyword in l.lower()]
    return JSONResponse({
        "total_logs": len(_debug_log_buffer),
        "filtered": len(logs),
        "filter": keyword or "(none)",
        "logs": logs[-100:],
    })


@mcp.custom_route("/debug/server-info", methods=["GET"])
async def debug_server_info(request):
    """Show server instance info to diagnose container restarts."""
    now = datetime.now(timezone.utc)
    uptime_seconds = (now - _server_start_time).total_seconds()
    
    oauth_state_info = {}
    if _auth_provider is not None:
        try:
            tx_store = getattr(_auth_provider, '_transaction_store', None)
            if tx_store and hasattr(tx_store, '_data'):
                oauth_state_info["transaction_count"] = len(tx_store._data)
            jti_store = getattr(_auth_provider, '_jti_store', None)
            if jti_store and hasattr(jti_store, '_data'):
                oauth_state_info["jti_mapping_count"] = len(jti_store._data)
            client_store = getattr(_auth_provider, '_client_storage', None)
            if client_store and hasattr(client_store, '_data'):
                oauth_state_info["registered_clients"] = len(client_store._data)
        except Exception as e:
            oauth_state_info["error"] = str(e)
    
    return JSONResponse({
        "instance_id": _server_instance_id,
        "started_at": _server_start_time.isoformat(),
        "uptime_seconds": round(uptime_seconds, 2),
        "oauth_configured": _auth_provider is not None,
        "oauth_state": oauth_state_info,
        "jwt_signing_key_set": bool(os.getenv("MCP_JWT_SIGNING_KEY")),
    })


@mcp.custom_route("/debug/token-test", methods=["GET"])
async def debug_token_test(request):
    """
    Test token exchange with upstream API.
    Sends a FAKE auth code to see what error format comes back.
    Helps diagnose auth method issues (Basic vs POST).
    
    Expected: "invalid_grant" = auth method is correct, fake code is rejected.
    Problem:  "invalid_client" = wrong auth method or bad credentials.
    """
    import httpx as httpx_lib
    import base64

    if _auth_provider is None:
        return JSONResponse({"error": "OAuth not configured"}, status_code=400)

    client_id = os.getenv("UPSTREAM_OAUTH_CLIENT_ID", "")
    client_secret = os.getenv("UPSTREAM_OAUTH_CLIENT_SECRET", "")
    account_id = os.getenv("UPSTREAM_ACCOUNT_ID", "")
    base_url = os.getenv("MCP_SERVER_BASE_URL", "").rstrip("/")

    # TEMPLATE: Update token endpoint URL for your API
    token_endpoint = f"https://{account_id}.api.example.com/oauth2/token"
    redirect_uri = f"{base_url}/auth/callback"

    results = {}

    # Test client_secret_basic (credentials in header)
    try:
        credentials = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        headers = {"Authorization": f"Basic {credentials}", "Content-Type": "application/x-www-form-urlencoded"}
        body = f"grant_type=authorization_code&code=FAKE_DEBUG_CODE&redirect_uri={redirect_uri}"
        async with httpx_lib.AsyncClient(timeout=30) as ac:
            r = await ac.post(token_endpoint, headers=headers, content=body)
            results["client_secret_basic"] = {"status": r.status_code, "response": r.text[:500]}
    except Exception as e:
        results["client_secret_basic"] = {"error": str(e)}

    # Test client_secret_post (credentials in body)
    try:
        headers2 = {"Content-Type": "application/x-www-form-urlencoded"}
        body2 = f"grant_type=authorization_code&code=FAKE_DEBUG_CODE&redirect_uri={redirect_uri}&client_id={client_id}&client_secret={client_secret}"
        async with httpx_lib.AsyncClient(timeout=30) as ac:
            r2 = await ac.post(token_endpoint, headers=headers2, content=body2)
            results["client_secret_post"] = {"status": r2.status_code, "response": r2.text[:500]}
    except Exception as e:
        results["client_secret_post"] = {"error": str(e)}

    return JSONResponse({
        "token_endpoint": token_endpoint,
        "redirect_uri": redirect_uri,
        "results": results,
        "analysis": "Both should return 'invalid_grant' (fake code). "
                    "'invalid_client' means wrong auth method or bad credentials.",
    })


# =============================================================================
# INTERNAL HELPER FUNCTIONS
# =============================================================================

def _get_client(base_url_override: Optional[str] = None, account_id_override: Optional[str] = None) -> APIClient:
    """
    Create a configured API client instance.
    
    Priority: base_url_override > account_id_override > environment config.
    
    TEMPLATE: Update URL construction for your upstream API.
    """
    config = get_config()

    if base_url_override:
        base_url = base_url_override
    elif account_id_override:
        # TEMPLATE: Update URL pattern for your API
        base_url = f"https://{account_id_override}.api.example.com/v1"
    else:
        base_url = config.upstream.build_api_base_url()

    if not base_url:
        raise ValueError(
            "Upstream API not configured. Please provide either:\n"
            "1. 'account_id' parameter to this tool, or\n"
            "2. 'base_url' parameter with the full API URL, or\n"
            "3. Set UPSTREAM_ACCOUNT_ID environment variable on the server"
        )

    return create_client(base_url=base_url)


def _get_oauth_token() -> str:
    """
    Get the upstream OAuth access token from the current MCP session.
    
    When a user connects with OAuth:
    1. They log in via browser redirect
    2. Upstream gives us an access token
    3. FastMCP stores it in the session
    4. This function retrieves it for API calls
    """
    access_token = get_access_token()
    
    if access_token is None:
        raise ValueError(
            "No authenticated session. Please connect using an MCP client "
            "that supports OAuth (e.g., Claude Desktop, VS Code)."
        )
    
    return access_token.token


def _serialize_response(response: APIResponse) -> Dict[str, Any]:
    """Serialize an APIResponse to a plain dictionary for MCP tool return."""
    return {
        "ok": response.ok,
        "status_code": response.status_code,
        "status": response.status.value,
        "data": response.data,
        "errors": [
            {"code": e.code, "message": e.message, "detail": e.detail}
            for e in response.errors
        ] if response.errors else [],
        "request_id": response.request_id,
        "timestamp": response.timestamp.isoformat(),
        "headers": response.headers,
    }


# =============================================================================
# MCP TOOLS: HEALTH & STATUS
# =============================================================================
# Every MCP tool is a function decorated with @mcp.tool().
# The docstring becomes the tool description (AI reads it to decide when to use it).
# Function parameters become the tool's input schema.
# Return value MUST be a simple Python object (dict, list, string, number).
# =============================================================================

@mcp.tool()
def health() -> Dict[str, Any]:
    """
    Health check for the MCP server.
    Returns server status, configuration validity, and version information.
    """
    config = get_config()
    oauth_ready = _auth_provider is not None
    account_preconfigured = bool(config.upstream.build_api_base_url())

    return {
        "status": HealthStatus.HEALTHY.value,
        "server": config.server.server_name,
        "version": __version__,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "oauth_enabled": oauth_ready,
        "api_preconfigured": account_preconfigured,
        "authentication_mode": "oauth" if oauth_ready else ("preconfigured" if account_preconfigured else "not_configured"),
        "ready_for_use": oauth_ready or account_preconfigured,
    }


@mcp.tool()
def ping() -> str:
    """Simple ping/pong health check. Returns 'pong' if the server is responsive."""
    return "pong"


# =============================================================================
# MCP TOOLS: CRUD OPERATIONS
# =============================================================================
# TEMPLATE: Replace these example tools with your domain-specific operations.
#
# PATTERN: Every tool follows the same structure:
#   1. Get the OAuth token from the MCP session
#   2. Create an API client
#   3. Call the appropriate client method
#   4. Serialize and return the response
# =============================================================================

@mcp.tool()
async def create_record(
    record_type: str,
    payload: Dict[str, Any],
    account_id: Optional[str] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Create a new record in the upstream API.

    TEMPLATE: Replace this docstring with your domain-specific documentation.
    The docstring is shown to AI clients to help them understand when and how
    to use this tool.

    Args:
        record_type: The type of record to create (e.g., "customer", "invoice")
        payload: JSON payload for the record.
        account_id: Account ID (required if not configured on server).
        base_url: Optional full API URL (overrides account_id).

    Returns:
        Structured response with ok, status_code, data, errors, request_id.
    """
    token = _get_oauth_token()

    async with _get_client(base_url, account_id) as client:
        response = await client.create_record(
            access_token=token,
            record_type=record_type,
            payload=payload,
            base_url_override=base_url,
        )
        result = _serialize_response(response)
        
        if isinstance(response, RecordResponse):
            result["internal_id"] = response.internal_id
            result["record_link"] = response.record_link
        
        return result


@mcp.tool()
async def get_record(
    record_type: str,
    record_id: str,
    account_id: Optional[str] = None,
    base_url: Optional[str] = None,
    expand_sub_resources: bool = False,
) -> Dict[str, Any]:
    """
    Fetch a record from the upstream API by ID.

    Args:
        record_type: The type of record (e.g., "customer", "invoice")
        record_id: Internal ID of the record.
        account_id: Account ID (required if not configured on server).
        base_url: Optional full API URL (overrides account_id).
        expand_sub_resources: Include full sublist/related data.

    Returns:
        Structured response with record data.
    """
    token = _get_oauth_token()

    async with _get_client(base_url, account_id) as client:
        response = await client.get_record(
            access_token=token,
            record_type=record_type,
            record_id=record_id,
            base_url_override=base_url,
            expand_sub_resources=expand_sub_resources,
        )
        return _serialize_response(response)


@mcp.tool()
async def update_record(
    record_type: str,
    record_id: str,
    updates: Dict[str, Any],
    account_id: Optional[str] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Update an existing record in the upstream API.

    Args:
        record_type: The type of record (e.g., "customer", "invoice")
        record_id: Internal ID of the record.
        updates: Dictionary of fields to update.
        account_id: Account ID (required if not configured on server).
        base_url: Optional full API URL (overrides account_id).

    Returns:
        Structured response with update result.
    """
    token = _get_oauth_token()

    async with _get_client(base_url, account_id) as client:
        response = await client.update_record(
            access_token=token,
            record_type=record_type,
            record_id=record_id,
            payload=updates,
            base_url_override=base_url,
        )
        return _serialize_response(response)


@mcp.tool()
async def delete_record(
    record_type: str,
    record_id: str,
    account_id: Optional[str] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Delete a record from the upstream API.

    Args:
        record_type: The type of record (e.g., "customer", "invoice")
        record_id: Internal ID of the record.
        account_id: Account ID (required if not configured on server).
        base_url: Optional full API URL (overrides account_id).

    Returns:
        Structured response with deletion result.
    """
    token = _get_oauth_token()

    async with _get_client(base_url, account_id) as client:
        response = await client.delete_record(
            access_token=token,
            record_type=record_type,
            record_id=record_id,
            base_url_override=base_url,
        )
        return _serialize_response(response)


@mcp.tool()
async def execute_query(
    query: str,
    account_id: Optional[str] = None,
    base_url: Optional[str] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Execute a query against the upstream API.

    TEMPLATE: Replace with your API's query language documentation.
    Examples: SuiteQL (NetSuite), SOQL (Salesforce), GraphQL, OData, etc.

    Args:
        query: Query string in the upstream API's query language.
        account_id: Account ID (required if not configured on server).
        base_url: Optional full API URL (overrides account_id).
        limit: Maximum number of results.
        offset: Starting offset for pagination.

    Returns:
        Structured response with query results.
    """
    token = _get_oauth_token()

    async with _get_client(base_url, account_id) as client:
        response = await client.execute_query(
            access_token=token,
            query=query,
            limit=limit,
            offset=offset,
        )
        return _serialize_response(response)


@mcp.tool()
def get_record_schema() -> Dict[str, Any]:
    """
    Get the schema/structure for record payloads.
    Returns documentation about expected payload formats.
    
    TEMPLATE: Replace with your domain-specific schema documentation.
    This helps AI clients construct correct payloads.
    """
    return {
        "description": "Record payload schema for {{PROJECT_NAME}}",
        "note": "TEMPLATE: Replace this with your actual record schema",
        "required_fields": {
            "entity": {
                "type": "object",
                "description": "Reference to the owning entity",
                "example": {"id": "123"},
            },
        },
        "optional_fields": {
            "memo": {"type": "string", "description": "Description"},
            "date": {"type": "string", "format": "YYYY-MM-DD"},
        },
        "example": {
            "memo": "Example record",
            "entity": {"id": "123"},
            "date": "2026-01-15",
        },
    }


# =============================================================================
# SERVER ENTRY POINT
# =============================================================================
# FastMCP supports THREE transport protocols:
#   1. STDIO: stdin/stdout, used by local desktop apps (Claude Desktop, VS Code)
#   2. SSE: Server-Sent Events, legacy HTTP transport
#   3. HTTP: Streamable HTTP, recommended for production/cloud
# =============================================================================

def run_server(transport: str = "stdio", host: str = "0.0.0.0", port: int = 8000):
    """
    Run the MCP server with specified transport.

    Args:
        transport: 'stdio', 'sse', or 'http'
        host: Host to bind (default "0.0.0.0" for container access)
        port: Port for HTTP/SSE (default 8000 for Azure)
    """
    config = get_config()
    errors = config.validate()
    if errors:
        logger.warning(f"Configuration warnings: {errors}")

    if transport == "stdio":
        mcp.run(transport="stdio")
    elif transport == "sse":
        mcp.run(transport="sse", host=host, port=port)
    elif transport in ("http", "streamable-http"):
        mcp.run(transport="http", host=host, port=port, stateless_http=True)
    else:
        logger.error(f"Unknown transport: {transport}, falling back to stdio")
        mcp.run(transport="stdio")


if __name__ == "__main__":
    transport = "stdio"
    if len(sys.argv) > 1:
        transport = sys.argv[1].lower()
    run_server(transport=transport)
