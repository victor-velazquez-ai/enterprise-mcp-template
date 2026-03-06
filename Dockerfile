# =============================================================================
# Enterprise MCP Template - Docker Configuration
# Multi-stage build for production optimization
#
# TEMPLATE: This Dockerfile is production-ready. Main things to customize:
#   1. The package name in CMD (my_mcp_server -> your_package_name)
#   2. Additional system dependencies (if your API client needs them)
#   3. The health check URL format (if you changed the endpoint)
# =============================================================================

FROM python:3.11-slim as builder

WORKDIR /app

# Install system dependencies (add any your project needs)
RUN apt-get update && apt-get install -y \
    gcc \
    g++ \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better Docker layer caching
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir --user -r requirements.txt

# --- Final stage (smaller image, no build tools) ---
FROM python:3.11-slim

# Environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/src \
    MCP_TRANSPORT=http \
    HOST=0.0.0.0 \
    UVICORN_HOST=0.0.0.0 \
    PORT=8000 \
    PATH=/home/appuser/.local/bin:$PATH

# Create non-root user (security best practice)
RUN useradd -m -u 1000 appuser && \
    mkdir -p /app/logs && \
    chown -R appuser:appuser /app

WORKDIR /app

# Copy Python dependencies from builder
COPY --from=builder --chown=appuser:appuser /root/.local /home/appuser/.local

# Copy application code
COPY --chown=appuser:appuser . .

# Switch to non-root user
USER appuser

EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

# TEMPLATE: Update the module name to match your package
CMD ["python", "-m", "my_mcp_server"]
