#!/bin/bash

# Azure Web App startup script for {{PROJECT_NAME}}
# Executed by Azure Web App on container startup

set -e

echo "Starting {{PROJECT_NAME}}..."

# Install the package with azure extras
pip install -e ".[azure]" --quiet

# Set default port
PORT=${PORT:-8000}

echo "Starting server on port $PORT with SSE transport..."

# TEMPLATE: Update the module path to match your package
exec python -m my_mcp_server http
