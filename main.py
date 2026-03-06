"""
Root-level main.py - Smoke test / hello world.

This is NOT the MCP server entry point. The real entry points are:
    - src/my_mcp_server/__main__.py  (CLI: python -m my_mcp_server)
    - src/my_mcp_server/wsgi.py      (ASGI: gunicorn deployment)
    - src/my_mcp_server/server.py    (Server definition)
"""

def main():
    print("Hello from enterprise-mcp-template!")

if __name__ == "__main__":
    main()
