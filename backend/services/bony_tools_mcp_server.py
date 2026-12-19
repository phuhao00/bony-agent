"""Expose only registered business bundles to Harness over Streamable HTTP."""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent, Tool

from agents.registry import register_active_agents
from agents.tool_wrap import as_langchain_tool
from core.augmented_llm import resolve_augmented_tools
from core.dsh_runtime import bony_tools_mcp_port, dsh_home, mcp_public_tool_name
from core.llm_provider import scrub_secrets
from tools.media_auth import user_visible_terminal_failure
from utils.logger import setup_logger

logger = setup_logger("bony_tools_mcp")
MCP_PORT = bony_tools_mcp_port()
MCP_HOST = os.environ.get("BONY_TOOLS_MCP_HOST") or "127.0.0.1"


def _policy(token: str) -> tuple[set[str], dict]:
    if not re.fullmatch(r"[a-f0-9]{16}", token or ""):
        return set(), {}
    try:
        lines = (dsh_home() / "tool-allow" / f"{token}.txt").read_text(encoding="utf-8").splitlines()
        scope = json.loads(lines.pop()) if lines and lines[-1].startswith("{") else {}
        if not isinstance(scope, dict) or scope.keys() - {"category", "doc_id"}:
            return set(), {}
        return {name for name in lines if mcp_public_tool_name(name)}, scope
    except (OSError, ValueError):
        return set(), {}


def allow_names_from_token(token: str) -> set[str]:
    return _policy(token)[0]


def _request_token(request: Any) -> str:
    if request is None:
        return ""
    return request.query_params.get("allow") or request.headers.get("x-bony-tool-allow", "")


def allow_names_from_request(request: Any) -> set[str]:
    return allow_names_from_token(_request_token(request))


def tool_call_allowed(name: str, allowed: set[str] | None) -> bool:
    return bool(allowed and name in allowed and mcp_public_tool_name(name))


def visible_tool_names(names: Iterable[str], allowed: set[str] | None) -> list[str]:
    return [name for name in names if tool_call_allowed(name, allowed)]


def discover_langchain_tools() -> dict[str, Any]:
    """Do not scan imports, disabled modules, external servers or a second list."""
    registry = register_active_agents()
    tools = resolve_augmented_tools()
    for agent_id in registry.agent_ids:
        tools.extend(registry.get(agent_id).tools)
    found = {}
    for raw in tools:
        tool = as_langchain_tool(raw)
        name = tool.name
        if not mcp_public_tool_name(name):
            raise ValueError(f"Invalid MCP business tool name: {name}")
        if name in found and getattr(tool, "func", tool) is not getattr(found[name], "func", found[name]):
            raise ValueError(f"Conflicting MCP tool definitions: {name}")
        found[name] = tool
    return found


def make_async_tool_handler(bound_tool: Any):
    async def handler(**arguments: Any):
        if hasattr(bound_tool, "ainvoke"):
            return await bound_tool.ainvoke(arguments)
        return await asyncio.to_thread(bound_tool.invoke, arguments)

    return handler


_TOOL_CATALOG = discover_langchain_tools()
_DEFINITIONS = {
    name: Tool(name=name, description=tool.description, inputSchema=tool.get_input_schema().model_json_schema())
    for name, tool in _TOOL_CATALOG.items()
}


def _response(text: str, failed: bool = False) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=scrub_secrets(text))], isError=failed)


class _FilteringFastMCP(FastMCP):
    def _current_policy(self) -> tuple[set[str], dict]:
        try:
            return _policy(_request_token(self.get_context().request_context.request))
        except (AttributeError, ValueError, LookupError):
            return set(), {}

    async def list_tools(self) -> list[Tool]:
        allowed, _ = self._current_policy()
        return [_DEFINITIONS[name] for name in visible_tool_names(_DEFINITIONS, allowed)]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        allowed, scope = self._current_policy()
        if name not in _TOOL_CATALOG or not tool_call_allowed(name, allowed):
            return _response("ERROR: unknown tool or not enabled for this conversation", True)
        if scope and name == "search_knowledge_base":
            arguments = {"query": arguments.get("query"), **scope}
        try:
            output = await make_async_tool_handler(_TOOL_CATALOG[name])(**arguments)
            text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False, default=str)
            failed = not text or output is None or text.startswith(("❌", "ERROR:", "Error:"))
            if text.lstrip().startswith("{"):
                try:
                    obj = json.loads(text)
                    failed |= obj.get("success") is False or obj.get("ok") is False
                except ValueError:
                    pass
            return _response(text, failed or bool(user_visible_terminal_failure(text)))
        except Exception as exc:
            logger.warning("MCP tool %s failed: %s", name, type(exc).__name__)
            return _response(f"ERROR: {exc}", True)


mcp = _FilteringFastMCP("bony_agent_tools", host=MCP_HOST, port=MCP_PORT, log_level="WARNING")


def main() -> None:
    logger.info(
        "Starting bony tools MCP server on %s:%s/mcp (%d tools)",
        MCP_HOST,
        MCP_PORT,
        len(_TOOL_CATALOG),
    )
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
