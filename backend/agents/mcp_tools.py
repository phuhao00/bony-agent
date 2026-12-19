"""
Shared MCP tool injection and agent cache refresh after MCP lifecycle changes.
"""

from __future__ import annotations

from typing import Any, List

from utils.logger import setup_logger

logger = setup_logger("mcp_tools")


def attach_mcp_tools(tools: List[Any]) -> List[Any]:
    """Never inject unrelated external MCP servers into a restricted DSH turn."""
    return tools


def refresh_agents_after_mcp_change() -> None:
    """Invalidate cached tool bundles so the next Harness turn sees the new MCP tools."""
    try:
        from agents.pet_tools_agent import clear_pet_tools_cache

        clear_pet_tools_cache()
    except Exception as exc:
        logger.debug("[MCP] pet tools cache invalidate skipped: %s", exc)
    try:
        from services.mcp_client import invalidate_mcp_tools_cache

        invalidate_mcp_tools_cache()
    except Exception as exc:
        logger.debug("[MCP] tools cache invalidate skipped: %s", exc)
    try:
        from agents.registry import AgentRegistry

        AgentRegistry().invalidate_all()
    except Exception as exc:
        logger.warning("[MCP] registry invalidate failed: %s", exc)
