"""
{{PROJECT_NAME}} - Package Initialization.

=============================================================================
WHAT IS THIS FILE?
=============================================================================

__init__.py is the PACKAGE INITIALIZER. When Python imports this package
("import my_mcp_server"), this file runs first.

It does THREE things:
  1. Defines package metadata (version, author)
  2. Provides LAZY (deferred) import functions
  3. Declares __all__ for controlled exports

WHY DEFERRED IMPORTS?
  The modules in this package import each other:
    - server.py imports from api_client.py
    - api_client.py imports from auth.py
    - auth.py imports from config.py
  
  If we imported everything here at the top level, we'd create CIRCULAR
  IMPORTS (A imports B which imports A -> crash). Deferred imports solve
  this by only importing when the function is actually called.

TEMPLATE NOTE:
  Replace "my_mcp_server" with your actual package name throughout the project.
  Replace {{PROJECT_NAME}} with your project's display name.
  Replace {{AUTHOR}} with your name/org.

USAGE:
    # Option 1: Deferred import (safe, no circular dependency risk)
    import my_mcp_server
    mcp = my_mcp_server.get_mcp()
    
    # Option 2: Direct import (use when you know there's no circular risk)
    from my_mcp_server.server import mcp
"""

# =============================================================================
# PACKAGE METADATA
# =============================================================================

__version__ = "0.1.0"  # Semantic version: MAJOR.MINOR.PATCH
__author__ = "{{AUTHOR}}"


# =============================================================================
# DEFERRED (LAZY) IMPORT FUNCTIONS
# =============================================================================
# These functions delay the import until they're called, preventing
# circular import issues that would occur with top-level imports.
# =============================================================================

def get_mcp():
    """
    Get the MCP server instance (FastMCP object).
    
    This is the main server object defined in server.py.
    Import is deferred to avoid circular dependencies.
    """
    from .server import mcp
    return mcp


def get_client(*args, **kwargs):
    """
    Create a new API client instance.
    
    Deferred import of APIClient from api_client.py.
    Passes through any constructor arguments.
    """
    from .api_client import APIClient
    return APIClient(*args, **kwargs)


def get_token_store(*args, **kwargs):
    """
    Create a new token store instance.
    
    Deferred import of TokenStore from auth.py.
    Passes through any constructor arguments.
    """
    from .auth import TokenStore
    return TokenStore(*args, **kwargs)


# =============================================================================
# PUBLIC API DECLARATION
# =============================================================================

__all__ = [
    "__version__",
    "__author__",
    "get_mcp",
    "get_client",
    "get_token_store",
]
