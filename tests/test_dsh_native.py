"""Offline integration tests. Only loopback sockets, no account or live model."""

import asyncio
import json
import socket
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from agents.chat_request import ChatPreferences
from agents.registry import register_active_agents
from core import dsh_runtime as runtime
from core.augmented_llm import resolve_tools_from_preferences
from core.dsh_catalog import catalog
from core.llm_provider import LLMAccessError, get_current_model, guard_chat_provider_update
from services import bony_tools_mcp_server as bridge


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("DSH_HOME", str(tmp_path))
    monkeypatch.setenv("AI_RUNTIME", "dsh")
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_MODEL", "DeepSeek-test")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "loopback-only")
    monkeypatch.setenv("BONY_TOOLS_MCP_HOST", "127.0.0.1")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.delenv("LLM_VISION_MODEL", raising=False)
    monkeypatch.setattr("core.dsh_catalog.official_catalog", lambda: ("official", [{"id": "official"}]))
    yield
    runtime.shutdown_dsh_runtime()


@contextmanager
def gateway(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        models = ["DeepSeek-next", "other"]
        reads = 0
        calls = []
        payloads = []
        status = 200
        tool = "mcp__bony__list_music_recipes"

        def log_message(self, *args):
            pass

        def do_GET(self):
            assert self.path == "/v1/models"
            Handler.reads += 1
            self.send_response(self.status)
            self.end_headers()
            self.wfile.write(json.dumps({"data": [{"id": m} for m in self.models]}).encode())

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            names = [tool["function"]["name"] for tool in payload.get("tools", [])]
            returned = [m for m in payload["messages"] if m["role"] == "tool"]
            self.calls.append((names, bool(returned), payload["model"]))
            self.payloads.append(payload)
            delta = {"role": "assistant", "content": "done"}
            finish = "stop"
            if names and not returned:
                delta = {"role": "assistant", "tool_calls": [{
                    "index": 0, "id": "call_1", "type": "function",
                    "function": {"name": self.tool, "arguments": "{}"},
                }]}
                finish = "tool_calls"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for piece, reason in ((delta, None), ({}, finish)):
                chunk = {"id": "chatcmpl-test", "object": "chat.completion.chunk", "created": 1,
                         "model": payload["model"],
                         "choices": [{"index": 0, "delta": piece, "finish_reason": reason}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        monkeypatch.setenv("DEEPSEEK_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield Handler
        finally:
            server.shutdown()
            thread.join()


def test_gateway_catalog_refresh_and_failure(isolated, monkeypatch):
    with gateway(monkeypatch) as server:
        assert catalog()["models"] == ["DeepSeek-test"] and not server.reads
        assert catalog(refresh=True)["models"] == ["DeepSeek-test", "DeepSeek-next"]
        assert guard_chat_provider_update("deepseek", "DeepSeek-next")
        server.models = ["DeepSeek-newer", "other", "DeepSeek-newer"]
        assert catalog(refresh=True)["listed"] == ["DeepSeek-newer"]
        for blocked in ("DeepSeek-next", "other", "official"):
            with pytest.raises(LLMAccessError):
                guard_chat_provider_update("deepseek", blocked)
        assert server.reads == 2 and get_current_model() == "DeepSeek-test"
        server.status = 401
        assert "401" in catalog(refresh=True)["error"]
        monkeypatch.delenv("DEEPSEEK_API_KEY")
        assert not catalog(refresh=True)["listed"] and server.reads == 3
        with pytest.raises(LLMAccessError):
            runtime.run_completion("missing credentials")


def test_active_bundle_schema_coverage(isolated):
    import re
    from jsonschema import Draft202012Validator
    from agents.chat_toolsets import CAPABILITY_TOOLSETS

    registry = register_active_agents()
    ui = (ROOT / "web/lib/chat-capabilities.ts").read_text()
    capability_ids = set(re.findall(r'^\s+id: "([^"]+)"', ui, flags=re.M))
    assert capability_ids == set(CAPABILITY_TOOLSETS)
    assert set(CAPABILITY_TOOLSETS.values()) | {"creative_agent"} == set(registry.agent_ids)
    tools = set()
    for agent_id in registry.agent_ids:
        bundle = resolve_tools_from_preferences(registry.get(agent_id).tools)
        names = {getattr(t, "name", None) or t.__name__ for t in bundle}
        assert names and names <= bridge._DEFINITIONS.keys(), agent_id
        allowed = bridge.allow_names_from_token(runtime.publish_tool_allowlist(names))
        assert set(bridge.visible_tool_names(bridge._DEFINITIONS, allowed)) == names
        tools.update(names)
    assert tools == bridge._DEFINITIONS.keys()
    assert not tools.intersection({"publish_content", "bony_list_tools", "bony_call_tool", "bash", "read"})
    assert not bridge.visible_tool_names(tools, None)
    for name, definition in bridge._DEFINITIONS.items():
        assert runtime.mcp_public_tool_name(name) == f"mcp__bony__{name}"
        Draft202012Validator.check_schema(definition.inputSchema)
        assert definition.inputSchema == bridge._TOOL_CATALOG[name].get_input_schema().model_json_schema()
    music = bridge._DEFINITIONS["generate_music"].inputSchema
    assert music["required"] == ["prompt"] and music["properties"]["instrumental"]["type"] == "boolean"
    assert music["properties"]["duration"]["type"] == "integer"
    print(f"{len(capability_ids)} UI entries, {len(registry.agent_ids)} bundles, {len(tools)} tools")


def test_preference_restrictions_and_scope(isolated, monkeypatch):
    prefs = ChatPreferences(chat_knowledge_mode="scoped", chat_knowledge_scope="doc:chosen",
                            chat_memory_recall=False, online_search_mode="off")
    for agent in ("creative_agent", "media_agent"):
        bundle = resolve_tools_from_preferences(register_active_agents().get(agent).tools, prefs.to_state_dict())
        names = {t.name for t in bundle}
        assert not names.intersection({"search_memory", "search_past_sessions", "save_memory", "search_web"})
        scope = next(t.metadata["knowledge_scope"] for t in bundle if t.name == "search_knowledge_base")
        policy = bridge._policy(runtime.publish_tool_allowlist(names, scope))
        monkeypatch.setattr(bridge.mcp, "_current_policy", lambda: policy)
        seen = []

        async def capture(arguments):
            seen.append(arguments)
            return "ok"

        monkeypatch.setitem(bridge._TOOL_CATALOG, "search_knowledge_base", type("Stub", (), {"ainvoke": staticmethod(capture)})())
        asyncio.run(bridge.mcp.call_tool("search_knowledge_base", {"query": "test", "doc_id": "other"}))
        assert seen == [{"query": "test", "doc_id": "chosen"}]
        assert asyncio.run(bridge.mcp.call_tool("search_web", {})).isError


@contextmanager
def mcp_bridge(monkeypatch):
    """Serve the real bridge app on a loopback socket and yield its port."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        monkeypatch.setenv("BONY_TOOLS_MCP_PORT", str(port))
        # The session manager and sse_starlette's exit event bind to the first event loop.
        from sse_starlette.sse import AppStatus

        monkeypatch.setattr(AppStatus, "should_exit_event", None)
        app = bridge._FilteringFastMCP("bony_agent_tools", log_level="WARNING").streamable_http_app()
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and time.monotonic() < deadline:
                thread.join(0.05)
            assert server.started
            yield port
        finally:
            server.should_exit = True
            thread.join(5)


FORBIDDEN_TOOLS = {"publish_content", "agent_reach_install", "bony_call_tool", "bony_list_tools",
                   "bash", "read", "glob", "write", "edit"}


def test_every_capability_discovers_exactly_its_tools_over_mcp(isolated, monkeypatch):
    """Protocol-level tools/list per composer capability: right names, right schemas, nothing else."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    from agents.chat_toolsets import CAPABILITY_TOOLSETS, build_turn_toolset

    async def probe(port, token, call):
        url = f"http://127.0.0.1:{port}/mcp" + (f"?allow={token}" if token else "")
        async with streamablehttp_client(url) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listed = {tool.name: tool.inputSchema for tool in (await session.list_tools()).tools}
                denied = [(await session.call_tool(name, {})).isError for name in call]
                return listed, denied

    counts = {}
    with mcp_bridge(monkeypatch) as port:
        for capability in [None, *CAPABILITY_TOOLSETS]:
            names = set(build_turn_toolset(capability, ChatPreferences()).tool_names)
            assert names and not names & FORBIDDEN_TOOLS, capability
            outside = sorted(set(bridge._DEFINITIONS) - names)[:2]
            listed, denied = asyncio.run(
                probe(port, runtime.publish_tool_allowlist(names), ["bony_call_tool", "publish_content", *outside])
            )
            assert set(listed) == names, capability
            assert all(denied), capability
            for name, schema in listed.items():
                assert schema == bridge._DEFINITIONS[name].inputSchema, (capability, name)
            counts[capability or "default"] = len(names)
        listed, denied = asyncio.run(probe(port, "", ["search_web"]))
        assert listed == {} and denied == [True]
        listed, _ = asyncio.run(probe(port, "0" * 16, []))
        assert listed == {}
    print(counts)


def test_model_catalog_is_one_source_for_config_api(isolated, monkeypatch):
    """GET /config/provider, the save guard and the runtime model all read core.dsh_catalog."""
    import main
    from core.llm_provider import PROVIDERS, deepseek_selectable_models

    official = ("h-default", [{"id": "h-default"}, {"id": "h-pro"}])
    monkeypatch.setattr("core.dsh_catalog.official_catalog", lambda: official)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    monkeypatch.delenv("LLM_MODEL")
    assert PROVIDERS["deepseek"].default_model == "" and PROVIDERS["deepseek"].available_models == []

    body = asyncio.run(main.api_get_provider_config())
    row = body["available"][0]
    assert row["source"] == "harness" and row["models"] == ["h-default", "h-pro"]
    assert row["unavailable_models"] == []
    assert body["current"]["model"] == get_current_model() == "h-default"
    assert deepseek_selectable_models() == row["models"]
    assert guard_chat_provider_update("deepseek", "h-pro") == "deepseek"
    assert runtime.resolve_dsh_provider_model()[:2] == ("deepseek-official", "h-default")

    monkeypatch.setenv("DEEPSEEK_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("LLM_MODEL", "Gateway-Model-X")
    body = asyncio.run(main.api_get_provider_config())
    row = body["available"][0]
    assert row["source"] == "configured" and row["models"] == ["Gateway-Model-X"]
    assert [r["id"] for r in row["unavailable_models"]] == ["h-default", "h-pro"]
    assert body["current"]["model"] == "Gateway-Model-X"
    for official_id in ("h-default", "h-pro"):
        with pytest.raises(LLMAccessError):
            guard_chat_provider_update("deepseek", official_id)
    assert "loopback-only" not in json.dumps(body)


def test_gateway_model_and_key_come_only_from_configuration(isolated, monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "Whatever-Gateway-Id")
    route, model, _key, _ = runtime.resolve_dsh_provider_model()
    assert (route, model) == ("bony-deepseek", "Whatever-Gateway-Id")
    patch = runtime.write_provider_patch("sdk").read_text(encoding="utf-8")
    assert '- id: "Whatever-Gateway-Id"' in patch and patch.count("    - id: ") == 1
    assert "official" not in patch and "apiKeyEnv: BONY_GATEWAY_KEY" in patch
    assert "- id: llm-deepseek\n  disabled: true" in patch and "- id: llm-deepseek-account\n  disabled: true" in patch
    minimal = runtime.write_provider_patch("sdk-minimal").read_text(encoding="utf-8")
    assert "- id: llm-deepseek\n  disabled: true" in minimal and "llm-deepseek-account" not in minimal
    env = runtime._ensure_deepseek_env_from_provider()
    assert env["BONY_GATEWAY_KEY"] == "loopback-only"
    assert env["DEEPSEEK_API_KEY"] == "" and env["DEEPSEEK_BASE_URL"] == ""

    monkeypatch.delenv("LLM_MODEL")
    assert get_current_model() == "" and catalog()["models"] == []
    with pytest.raises(LLMAccessError):
        runtime.run_completion("no model configured")

    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    env = runtime._ensure_deepseek_env_from_provider()
    assert env["DEEPSEEK_API_KEY"] == "loopback-only" and "BONY_GATEWAY_KEY" not in env
    assert env["DEEPSEEK_BASE_URL"] == "https://api.deepseek.com"


def test_no_deepseek_model_ids_are_hand_maintained():
    import re

    retired_or_catalog = re.compile(r"(?<![/\w])(deepseek-(flash|v4|v3|chat|reasoner)|DeepSeek-(Flash|V4))", re.I)
    for rel in ("backend/core/llm_provider.py", "backend/core/dsh_runtime.py", "backend/core/dsh_catalog.py",
                "backend/main.py", "backend/utils/rag_manager.py", "web/app/components/ChatModelSelect.tsx",
                "web/app/api/config/provider/route.ts", "web/components/workflow/NodeConfigPanel.tsx"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert not retired_or_catalog.search(text), rel


def _text(message):
    content = message.get("content") or ""
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content)


def _users(payload):
    """User turns, without the runtime's own <system-reminder> context messages."""
    return [_text(m) for m in payload["messages"]
            if m["role"] == "user" and not _text(m).startswith("<system-reminder>")]


def _system(payload):
    return "\n".join(_text(m) for m in payload["messages"] if m["role"] == "system")


def test_conversation_continues_native_session(isolated, monkeypatch, tmp_path):
    """Turn 2 sends only its own text; the runtime supplies the history from session.v4.jsonl."""
    if not runtime.describe_dsh_binary()["exists"]:
        pytest.skip("official runtime not installed")
    conversations = runtime.get_conversations()
    sid = runtime.conversation_session_id("web-thread-1")
    with gateway(monkeypatch) as server, mcp_bridge(monkeypatch):
        try:
            run = lambda text, **kw: runtime.run_agent_turn(text, conversation_id="web-thread-1", **kw)
            assert run("我的代号是 ALPHA-7", system_prompt="PERSONA-A", tool_names=[]).final_response == "done"
            first = conversations._hosts[sid].harness
            assert run("我的代号是什么？", system_prompt="PERSONA-A", tool_names=[]).final_response == "done"
            assert conversations._hosts[sid].harness is first

            turn2 = server.payloads[-1]
            assert _users(turn2) == ["我的代号是 ALPHA-7", "我的代号是什么？"]
            assert [m["role"] for m in turn2["messages"] if m["role"] == "assistant"] == ["assistant"]
            assert "PERSONA-A" in _system(turn2)
            assert not any("PERSONA-A" in u for u in _users(turn2))

            [log] = list((tmp_path / "sessions").rglob(f"{sid}/session.v4.jsonl"))
            assert "ALPHA-7" in log.read_text(encoding="utf-8")

            # Capability switch: new tools and persona, so a new process resumes the session.
            server.payloads.clear()
            reply = run("换个能力继续", system_prompt="PERSONA-B", tool_names=["list_music_recipes"])
            assert reply.final_response == "done"
            assert conversations._hosts[sid].harness is not first
            switched = server.payloads[0]
            assert _users(switched) == ["我的代号是 ALPHA-7", "我的代号是什么？", "换个能力继续"]
            # The runtime appends the new persona as an in-history instruction replacement.
            replaced = [(m["role"], _text(m)) for m in switched["messages"] if "PERSONA-B" in _text(m)]
            assert len(replaced) == 1, [(m["role"], _text(m)[:60]) for m in switched["messages"][-4:]]
            assert "replaces the earlier instructions" in replaced[0][1]
            assert [t["function"]["name"] for t in switched["tools"]] == ["mcp__bony__list_music_recipes"]

            # Backend restart: every process is gone; the next turn resumes from disk.
            conversations.close_all()
            server.payloads.clear()
            assert run("还记得吗", system_prompt="PERSONA-B", tool_names=["list_music_recipes"])
            resumed = server.payloads[0]
            assert _users(resumed)[0] == "我的代号是 ALPHA-7" and _users(resumed)[-1] == "还记得吗"

            # A different conversation and a thread-less turn start from nothing.
            server.payloads.clear()
            runtime.run_agent_turn("新对话", conversation_id="web-thread-2", system_prompt="PERSONA-A", tool_names=[])
            runtime.run_agent_turn("无会话", system_prompt="PERSONA-A", tool_names=[])
            assert [_users(p) for p in server.payloads] == [["新对话"], ["无会话"]]
        finally:
            runtime.shutdown_dsh_runtime()


def test_native_sdk_mcp_tool_call(isolated, monkeypatch, tmp_path):
    if not runtime.describe_dsh_binary()["exists"]:
        pytest.skip("official runtime not installed")
    with gateway(monkeypatch) as server, mcp_bridge(monkeypatch):
        try:
            events = []
            tracker = runtime.ToolEventTracker()
            result = runtime.run_agent_turn(
                "list recipes", cwd=str(tmp_path), tool_names=["list_music_recipes"],
                on_notification=lambda msg: events.extend(tracker.feed(msg)),
            )
            assert result.final_response == "done", (result.finish_reason, server.calls)
            assert [e["phase"] for e in events] == ["call", "result"], server.calls
            assert "music.text_to_music" in events[-1]["content"]
            assert runtime.run_completion("hello", cwd=str(tmp_path)).final_response == "done"
            assert server.calls == [
                (["mcp__bony__list_music_recipes"], False, "DeepSeek-test"),
                (["mcp__bony__list_music_recipes"], True, "DeepSeek-test"),
                ([], False, "DeepSeek-test"),
            ]

            # Read-only Douyin status through the default bundle: real runtime, real MCP, real tool.
            from agents.chat_toolsets import build_turn_toolset

            server.calls.clear()
            server.tool = "mcp__bony__douyin_cli_status"
            names = build_turn_toolset(None, ChatPreferences()).tool_names
            events.clear()
            tracker = runtime.ToolEventTracker()
            result = runtime.run_agent_turn(
                "douyin status", cwd=str(tmp_path), tool_names=names,
                on_notification=lambda msg: events.extend(tracker.feed(msg)),
            )
            assert result.final_response == "done", (result.finish_reason, server.calls)
            offered = server.calls[0][0]
            assert sorted(offered) == sorted(f"mcp__bony__{name}" for name in names)
            assert [e["phase"] for e in events] == ["call", "result"]
            status = json.loads(events[-1]["content"])
            assert status["can_upload"] is False and status["publish_supported"] is False
            assert {"installed", "logged_in", "next"} <= status.keys()
        finally:
            runtime.shutdown_dsh_runtime()
