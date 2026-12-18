"""Expose all bony-agent LangChain tools over MCP (Streamable HTTP).

DeepSeek Harness mounts this server via dsh-mcp-client (see core/dsh_patches).
Also replaces the narrower media_mcp_server surface for other MCP clients.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import re
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set

# Ensure backend package root is importable when run as script / module
_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from mcp.server.fastmcp import FastMCP

from utils.logger import setup_logger

logger = setup_logger("bony_tools_mcp")

MCP_PORT = int(os.environ.get("BONY_TOOLS_MCP_PORT") or os.environ.get("MEDIA_MCP_PORT", "36850"))
MCP_HOST = os.environ.get("BONY_TOOLS_MCP_HOST") or os.environ.get("MEDIA_MCP_HOST", "127.0.0.1")

_ALLOW_RE = re.compile(r"^[a-f0-9]{16}$")
_session_allow: Dict[str, str] = {}
_session_allow_lock = threading.Lock()


def _allow_file(token: str) -> Path:
    repo = Path(__file__).resolve().parents[2]
    raw = (os.getenv("DSH_HOME") or "").strip()
    home = Path(raw).expanduser().resolve() if raw else (repo / "storage" / "dsh-home").resolve()
    return home / "tool-allow" / f"{token}.txt"


def allow_names_from_token(token: str) -> Set[str]:
    """Names published by core.dsh_runtime.publish_tool_allowlist. Unknown ids expose nothing."""
    if not _ALLOW_RE.fullmatch(token or ""):
        return set()
    path = _allow_file(token)
    if not path.is_file():
        return set()
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def allow_names_from_request(request: Any) -> Optional[Set[str]]:
    """None means this client did not ask for a filter (full catalog)."""
    if request is None:
        return None
    query = ""
    try:
        query = str(request.query_params.get("allow") or "").strip()
    except Exception:
        query = ""
    header = ""
    session = ""
    headers = getattr(request, "headers", None)
    if headers is not None:
        try:
            header = str(headers.get("x-bony-tool-allow") or "").strip()
            session = str(headers.get("mcp-session-id") or "").strip()
        except Exception:
            header = ""
            session = ""
    token = query or header
    if token and session:
        with _session_allow_lock:
            _session_allow[session] = token
    if not token and session:
        with _session_allow_lock:
            token = _session_allow.get(session, "")
    if not token:
        return None
    return allow_names_from_token(token)


_MCP_META_TOOLS = frozenset({"bony_call_tool", "bony_list_tools"})


def visible_tool_names(names: Iterable[str], allowed: Optional[Set[str]]) -> List[str]:
    if allowed is None:
        return [name for name in names if name not in _MCP_META_TOOLS]
    return [name for name in names if name in allowed and name not in _MCP_META_TOOLS]


def tool_call_allowed(name: str, allowed: Optional[Set[str]]) -> bool:
    if name in _MCP_META_TOOLS:
        return False
    return allowed is None or name in allowed


class _FilteringFastMCP(FastMCP):
    """tools/list and tools/call honor ?allow=<id> so one bridge can serve each agent."""

    def _allowed(self) -> Optional[Set[str]]:
        try:
            ctx = self.get_context()
            request_context = ctx.request_context
            request = request_context.request if request_context is not None else None
        except Exception:
            return None
        return allow_names_from_request(request)

    async def list_tools(self):  # type: ignore[override]
        tools = await super().list_tools()
        allowed = self._allowed()
        if allowed is None:
            return tools
        return [tool for tool in tools if tool.name in allowed]

    async def call_tool(self, name: str, arguments: dict[str, Any]):  # type: ignore[override]
        allowed = self._allowed()
        if not tool_call_allowed(name, allowed):
            from mcp.types import CallToolResult, TextContent

            return CallToolResult(
                content=[
                    TextContent(
                        type="text",
                        text=f"ERROR: tool {name} is not enabled for this agent",
                    )
                ],
                isError=True,
            )
        return await super().call_tool(name, arguments)


mcp = _FilteringFastMCP("bony_agent_tools")
mcp.settings.host = MCP_HOST
mcp.settings.port = MCP_PORT

# Tool modules to scan for LangChain BaseTool / @tool objects.
_TOOL_MODULES = [
    "tools.web_search_tools",
    "tools.rag_tools",
    "tools.memory_tools",
    "tools.session_search_tools",
    "tools.skill_tools",
    "tools.media_tools",
    "tools.image_tools",
    "tools.image_edit_tools",
    "tools.video_tools",
    "tools.script_tools",
    "tools.copywriting_tools",
    "tools.moderation_tools",
    "tools.publisher_tools",
    "tools.trend_tools",
    "tools.remix_tools",
    "tools.long_video_tools",
    "tools.audio_tools",
    "tools.music_tools",
    "tools.podcast_tools",
    "tools.subtitle_tools",
    "tools.material_tools",
    "tools.multimodal_tools",
    "tools.weather_tools",
    "tools.short_drama_tools",
    "tools.figma_api_tools",
    "tools.figma_plugin_tools",
    "tools.financial_news_tools",
    "tools.logo_motion_tools",
    "tools.image_export_tools",
    "tools.image_layer_split_tools",
    "tools.opencut_tools",
    "tools.reach_tools",
    "tools.douyin_cli_tools",
]


def _is_langchain_tool(obj: Any) -> bool:
    if obj is None:
        return False
    # duck-type: LangChain BaseTool / StructuredTool
    name = getattr(obj, "name", None)
    if not isinstance(name, str) or not name.strip():
        return False
    return callable(getattr(obj, "invoke", None)) or callable(getattr(obj, "ainvoke", None))


def discover_langchain_tools(extra_modules: Optional[List[str]] = None) -> Dict[str, Any]:
    """Import tool modules and collect unique LangChain tools by name."""
    found: Dict[str, Any] = {}
    modules = list(_TOOL_MODULES)
    if extra_modules:
        modules.extend(extra_modules)
    for mod_name in modules:
        try:
            module = __import__(mod_name, fromlist=["*"])
        except Exception as exc:
            logger.debug("[mcp] skip module %s: %s", mod_name, exc)
            continue
        for attr_name in dir(module):
            if attr_name.startswith("_"):
                continue
            try:
                obj = getattr(module, attr_name)
            except Exception:
                continue
            if not _is_langchain_tool(obj):
                continue
            tool_name = str(obj.name).strip()
            if tool_name in found:
                continue
            found[tool_name] = obj
    # Also pull tools from registered agents when registry is warm.
    try:
        from agents.registry import AgentRegistry

        registry = AgentRegistry()
        for info in registry.list_all():
            agent_id = info.get("agent_id")
            if not agent_id:
                continue
            try:
                agent = registry.get(agent_id)
            except Exception:
                continue
            for tool in getattr(agent, "tools", []) or []:
                if not _is_langchain_tool(tool):
                    continue
                tool_name = str(tool.name).strip()
                if tool_name not in found:
                    found[tool_name] = tool
    except Exception as exc:
        logger.debug("[mcp] registry tool scan skipped: %s", exc)
    return found


def _schema_properties(tool_obj: Any) -> Dict[str, Any]:
    """Best-effort JSON-schema-ish property map for FastMCP dynamic registration."""
    props: Dict[str, Any] = {}
    schema = None
    args_schema = getattr(tool_obj, "args_schema", None)
    if args_schema is not None:
        try:
            if hasattr(args_schema, "model_json_schema"):
                schema = args_schema.model_json_schema()
            elif hasattr(args_schema, "schema"):
                schema = args_schema.schema()
        except Exception:
            schema = None
    if isinstance(schema, dict):
        raw_props = schema.get("properties") or {}
        for key, meta in raw_props.items():
            if not isinstance(meta, dict):
                props[key] = {"type": "string"}
                continue
            props[key] = {
                "type": meta.get("type") or "string",
                "description": meta.get("description") or "",
            }
            if "default" in meta:
                props[key]["default"] = meta["default"]
    if not props:
        # Fallback: inspect invoke signature / args dict
        props = {"input": {"type": "string", "description": "Tool input", "default": ""}}
    return props


def _invoke_tool(tool_obj: Any, arguments: dict) -> str:
    args = dict(arguments or {})
    # Common LangChain pattern: single "input" vs structured kwargs
    try:
        if hasattr(tool_obj, "ainvoke"):
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop and loop.is_running():
                # Nested event loop: fall back to sync invoke when possible
                if hasattr(tool_obj, "invoke"):
                    result = tool_obj.invoke(args)
                else:
                    result = asyncio.run(tool_obj.ainvoke(args))
            else:
                result = asyncio.run(tool_obj.ainvoke(args))
        else:
            result = tool_obj.invoke(args)
    except TypeError:
        # Some tools expect a plain string
        raw = args.get("input") or args.get("query") or next(iter(args.values()), "")
        result = tool_obj.invoke(raw)
    except Exception as exc:
        logger.exception("[mcp] tool %s failed", getattr(tool_obj, "name", "?"))
        return f"ERROR: {exc}"
    if result is None:
        return ""
    if isinstance(result, (dict, list)):
        import json

        try:
            return json.dumps(result, ensure_ascii=False, default=str)
        except Exception:
            return str(result)
    return str(result)


def make_async_tool_handler(bound_tool: Any) -> Callable[..., Any]:
    """Run one LangChain tool off the event loop so concurrent tools/call can overlap."""

    async def handler(**kwargs: Any) -> str:
        return await asyncio.to_thread(_invoke_tool, bound_tool, kwargs)

    return handler


def register_tools_on_mcp(tool_map: Optional[Dict[str, Any]] = None) -> int:
    """Register discovered tools onto the FastMCP instance. Returns count."""
    tools = tool_map if tool_map is not None else discover_langchain_tools()
    registered = 0
    seen: Set[str] = set()

    for name, tool_obj in tools.items():
        safe_name = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in name)[:64]
        if not safe_name or safe_name in seen:
            continue
        seen.add(safe_name)
        description = (
            getattr(tool_obj, "description", None)
            or getattr(tool_obj, "__doc__", None)
            or f"Bony agent tool: {name}"
        )
        description = str(description).strip()[:2000] or f"Bony agent tool: {name}"

        # The Harness agent loop decides which calls are parallel. Independent
        # tools/call requests overlap here; this process does not reorder them.
        handler = make_async_tool_handler(tool_obj)
        handler.__name__ = safe_name
        handler.__doc__ = description
        # Annotate parameters loosely so FastMCP accepts **kwargs-style calls.
        # FastMCP uses function signature; build a signature from schema props.
        props = _schema_properties(tool_obj)
        params = []
        for key, meta in props.items():
            default = meta.get("default", inspect.Parameter.empty)
            if "default" in meta:
                default = meta["default"]
            else:
                # Optional-ish: give empty string default to avoid required-arg failures
                default = ""
            params.append(
                inspect.Parameter(
                    key,
                    kind=inspect.Parameter.KEYWORD_ONLY,
                    default=default,
                    annotation=str,
                )
            )
        if not params:
            params = [
                inspect.Parameter(
                    "input",
                    kind=inspect.Parameter.KEYWORD_ONLY,
                    default="",
                    annotation=str,
                )
            ]
        handler.__signature__ = inspect.Signature(params)  # type: ignore[attr-defined]

        try:
            mcp.tool(name=safe_name, description=description)(handler)
            registered += 1
        except Exception as exc:
            logger.warning("[mcp] failed to register tool %s: %s", safe_name, exc)

    logger.info("[mcp] registered %d / %d langchain tools", registered, len(tools))
    return registered


# Eager registration at import so `python -m services.bony_tools_mcp_server` serves tools.
_TOOL_CATALOG: Dict[str, Any] = {}
_REGISTERED_COUNT = 0
try:
    _TOOL_CATALOG = discover_langchain_tools()
    _REGISTERED_COUNT = register_tools_on_mcp(_TOOL_CATALOG)
except Exception as _reg_err:
    logger.error("[mcp] initial tool registration failed: %s", _reg_err)


@mcp.tool()
def bony_list_tools() -> str:
    """List all bony-agent LangChain tools available through this MCP server."""
    import json

    rows = []
    for name, tool_obj in sorted(_TOOL_CATALOG.items()):
        rows.append(
            {
                "name": name,
                "description": (getattr(tool_obj, "description", None) or "")[:240],
            }
        )
    return json.dumps({"count": len(rows), "tools": rows}, ensure_ascii=False)


@mcp.tool()
def bony_call_tool(name: str, arguments_json: str = "{}") -> str:
    """Invoke any bony LangChain tool by name with a JSON object of arguments."""
    import json

    tool_obj = _TOOL_CATALOG.get(name)
    if tool_obj is None:
        # allow sanitized names
        for key, val in _TOOL_CATALOG.items():
            safe = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in key)[:64]
            if safe == name:
                tool_obj = val
                break
    if tool_obj is None:
        return f"ERROR: unknown tool {name!r}. Stop and tell the user this tool is unavailable."
    try:
        args = json.loads(arguments_json or "{}")
        if not isinstance(args, dict):
            return "ERROR: arguments_json must be a JSON object"
    except Exception as exc:
        return f"ERROR: invalid arguments_json: {exc}"
    return _invoke_tool(tool_obj, args)


def main() -> None:
    logger.info(
        "Starting bony tools MCP server on %s:%s/mcp (%d tools)",
        MCP_HOST,
        MCP_PORT,
        _REGISTERED_COUNT,
    )
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
