"""
WSGI/ASGI entry point for production deployment (Azure, AWS, GCP, etc.).

This module creates an ASGI application for gunicorn + uvicorn:

    gunicorn --bind=0.0.0.0:8000 \\
             --worker-class uvicorn.workers.UvicornWorker \\
             my_mcp_server.wsgi:app
"""

import os
import logging

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)

from .server import mcp


def create_app():
    """Create the ASGI application for deployment."""
    return mcp.sse_app()


app = create_app()
