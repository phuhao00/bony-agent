"""Backward-compatible entry: AI Media MCP now serves the full bony tools surface."""

from __future__ import annotations

from services.bony_tools_mcp_server import main, mcp

__all__ = ["mcp", "main"]


if __name__ == "__main__":
    main()
