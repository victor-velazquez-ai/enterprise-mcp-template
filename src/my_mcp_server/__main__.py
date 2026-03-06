"""
CLI entry point for running {{PROJECT_NAME}} as a Python module.

=============================================================================
WHAT IS THIS FILE?
=============================================================================

__main__.py is the MODULE ENTRY POINT. It runs when you execute:
    python -m my_mcp_server [transport]

This is the Python convention for making a package executable:
    python -m <package_name>  ->  runs <package_name>/__main__.py

=============================================================================
USAGE EXAMPLES
=============================================================================

    # Default (stdio transport, for local MCP hosts like Claude Desktop)
    python -m my_mcp_server
    
    # Explicit transport selection
    python -m my_mcp_server stdio
    python -m my_mcp_server sse
    python -m my_mcp_server http
    
    # Via environment variable
    MCP_TRANSPORT=http python -m my_mcp_server

=============================================================================
CONFIGURATION PRIORITY
=============================================================================

    Transport: CLI argument  >  MCP_TRANSPORT env var  >  "stdio" (default)
    Host:      HOST env var  >  UVICORN_HOST env var   >  "0.0.0.0" (default)
    Port:      PORT env var  >  UVICORN_PORT env var   >  8000 (default)

FastMCP 3.0 Transport Documentation:
    https://gofastmcp.com/deployment/running-server#transport-protocols
"""

import os
import sys
from .server import run_server


def main():
    """
    Main entry point - parse arguments and start the MCP server.
    
    This function:
    1. Determines the transport type (stdio/sse/http)
    2. Reads host/port configuration
    3. Validates the transport choice
    4. Starts the server via run_server()
    """
    # =========================================================================
    # STEP 1: Determine transport type
    # Priority: CLI argument > environment variable > default ("stdio")
    # =========================================================================
    transport = "stdio"

    if len(sys.argv) > 1:
        transport = sys.argv[1].lower()
    elif os.getenv("MCP_TRANSPORT"):
        transport = os.getenv("MCP_TRANSPORT", "stdio").lower()

    # =========================================================================
    # STEP 2: Read host and port from environment
    # =========================================================================
    host = os.getenv("HOST", os.getenv("UVICORN_HOST", "0.0.0.0"))
    port = int(os.getenv("PORT", os.getenv("UVICORN_PORT", "8000")))

    # =========================================================================
    # STEP 3: Normalize transport names
    # =========================================================================
    if transport == "streamable-http":
        transport = "http"

    # =========================================================================
    # STEP 4: Validate transport choice
    # =========================================================================
    if transport not in ("stdio", "sse", "http"):
        print(f"Invalid transport: {transport}", file=sys.stderr)
        print("Valid options: stdio, sse, http", file=sys.stderr)
        print("  - stdio: Standard I/O (for local/desktop use)", file=sys.stderr)
        print("  - sse:   Server-Sent Events (legacy HTTP transport)", file=sys.stderr)
        print("  - http:  Streamable HTTP (recommended for production)", file=sys.stderr)
        sys.exit(1)

    # =========================================================================
    # STEP 5: Start the server!
    # =========================================================================
    run_server(transport=transport, host=host, port=port)


# Allows: python -m my_mcp_server
if __name__ == "__main__":
    main()
