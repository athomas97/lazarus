# Lazarus Parts MCP server (read-only, simulated data), served over Streamable HTTP at :8001/mcp.
# Build context: parts-mcp/
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1

WORKDIR /app/parts-mcp
COPY . .
RUN uv sync --frozen --no-dev

EXPOSE 8001
HEALTHCHECK --interval=3s --timeout=3s --start-period=5s --retries=20 \
  CMD ["/app/parts-mcp/.venv/bin/python", "-c", "import socket; socket.create_connection(('127.0.0.1', 8001), 2)"]
CMD ["/app/parts-mcp/.venv/bin/python", "-m", "parts.server", "--http", "--host", "0.0.0.0", "--port", "8001"]
