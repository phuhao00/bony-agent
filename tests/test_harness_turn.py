"""One main-chat request is one DeepSeek Harness turn with a Harness-shaped trace."""

import asyncio
import json
import os
import shutil
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from agents.chat_request import ChatMessage, ChatPreferences, ChatRequest
from agents import chat_service
from utils import trace_store

ROOT = Path(__file__).resolve().parents[1]

_BANNED_TRACE_TEXT = (
    "multi",
    "graph_selected",
    "graph_id",
    "orchestrator",
    "supervisor",
    "completed_agents",
    "next_agent",
)


@pytest.fixture()
def trace_dir(monkeypatch):
    path = ROOT / "storage" / "temp" / f"test-traces-{uuid.uuid4().hex}"
    path.mkdir(parents=True)
    monkeypatch.setattr(trace_store, "TRACE_DIR", path)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _fake_harness(events):
    seen = {}

    async def fake_stream(**kwargs):
        seen["calls"] = seen.get("calls", 0) + 1
        seen["tools"] = [getattr(tool, "name", "") for tool in kwargs.get("tools") or []]
        seen["system_prompt"] = kwargs.get("system_prompt", "")
        seen["user_text"] = kwargs.get("user_text", "")
        seen["conversation_id"] = kwargs.get("conversation_id")
        for event in events:
            yield event

    return fake_stream, seen


def _run(req):
    trace_id = chat_service.create_chat_trace(req)

    async def collect():
        return [event async for event in chat_service.stream_agent_chat(req, trace_id=trace_id)]

    return trace_id, asyncio.run(collect())


_IMAGE_TURN = [
    {"type": "status", "status": "running"},
    {"type": "token", "content": "好的，"},
    {"type": "tool", "phase": "call", "tool": "mcp__bony__generate_image", "content": '{"prompt":"cat"}', "call_id": "c1"},
    {"type": "tool", "phase": "result", "tool": "mcp__bony__generate_image", "content": "图片已生成", "call_id": "c1"},
    {"type": "token", "content": "画好了。"},
    {"type": "final", "response": "好的，画好了。"},
]


def test_one_turn_trace_has_harness_events_only(monkeypatch, trace_dir):
    fake, seen = _fake_harness(_IMAGE_TURN)
    monkeypatch.setattr("agents.chat_service.stream_dsh_agent_events", fake)
    req = ChatRequest(
        messages=[ChatMessage(role="user", content="画一只猫")],
        preferences=ChatPreferences(chat_memory_recall=False),
    )
    trace_id, events = _run(req)

    assert seen["calls"] == 1
    trace = trace_store.get_trace(trace_id)
    types = [event["type"] for event in trace["events"]]
    assert types == ["turn_start", "text", "tool_call", "tool_result", "text", "turn_end"]
    assert types.count("turn_start") == 1
    assert trace["kind"] == "harness_turn"
    assert trace["events"][0]["toolset"] == "creative_agent"
    assert trace["events"][0]["capability"] is None
    assert trace["events"][2]["tool"] == "generate_image"
    assert trace["events"][3]["ok"] is True
    assert trace["events"][-1]["status"] == "completed"
    assert all("t_ms" in event for event in trace["events"])
    assert trace["metadata"]["tools_used"] == ["generate_image"]

    for blob in (json.dumps(trace, ensure_ascii=False), json.dumps(events, ensure_ascii=False)):
        for banned in _BANNED_TRACE_TEXT:
            assert banned not in blob, banned

    sse_types = [event["type"] for event in events]
    assert sse_types[0] == "metadata"
    assert "graph_selected" not in sse_types and "start" not in sse_types
    assert sse_types.index("tool_start") < sse_types.index("tool_end") < sse_types.index("final")
    assert sse_types.count("final") == 1
    assert next(e for e in events if e["type"] == "tool_start")["tool_name"] == "generate_image"


def test_selected_capability_only_changes_the_tool_set(monkeypatch, trace_dir):
    fake, seen = _fake_harness([{"type": "final", "response": "ok"}])
    monkeypatch.setattr("agents.chat_service.stream_dsh_agent_events", fake)
    prefs = ChatPreferences(chat_memory_recall=False)

    _run(ChatRequest(input="写一段种草文案", capability="copywriting", preferences=prefs))
    selected_tools = set(seen["tools"])
    _run(ChatRequest(input="写一段种草文案", preferences=prefs))
    default_tools = set(seen["tools"])

    assert "generate_copywriting" in selected_tools
    assert "generate_image" not in selected_tools
    assert "generate_image" in default_tools
    assert not (selected_tools | default_tools) & {"bony_call_tool", "bony_list_tools", "bash", "publish_content"}
    assert seen["calls"] == 2


def test_thread_turn_sends_only_this_turn_and_continues_the_session(monkeypatch, trace_dir):
    fake, seen = _fake_harness([{"type": "final", "response": "ALPHA-7"}])
    monkeypatch.setattr("agents.chat_service.stream_dsh_agent_events", fake)
    req = ChatRequest(
        messages=[
            ChatMessage(role="user", content="我的代号是 ALPHA-7"),
            ChatMessage(role="assistant", content="记住了"),
            ChatMessage(role="user", content="我的代号是什么？"),
        ],
        thread_id="web-thread-9",
        preferences=ChatPreferences(chat_memory_recall=False),
    )
    trace_id, _ = _run(req)

    assert seen["conversation_id"] == "web-thread-9"
    assert seen["user_text"] == "我的代号是什么？"
    assert "Assistant previously" not in seen["user_text"]
    assert trace_store.get_trace(trace_id)["metadata"]["thread_id"] == "web-thread-9"

    _run(ChatRequest(input="另起一轮", preferences=ChatPreferences(chat_memory_recall=False)))
    assert seen["conversation_id"] is None and seen["user_text"] == "另起一轮"


def test_provider_error_is_reported_unchanged_and_trace_fails(monkeypatch, trace_dir):
    fake, _ = _fake_harness(
        [
            {"type": "token", "content": "x"},
            {"type": "error", "detail": "DeepSeek 返回 HTTP 401，密钥被供应商拒绝"},
        ]
    )
    monkeypatch.setattr("agents.chat_service.stream_dsh_agent_events", fake)
    req = ChatRequest(input="只回复 pong", preferences=ChatPreferences(chat_memory_recall=False))
    trace_id, events = _run(req)

    assert events[-1] == {"type": "error", "detail": "DeepSeek 返回 HTTP 401，密钥被供应商拒绝"}
    types = [event["type"] for event in trace_store.get_trace(trace_id)["events"]]
    assert types[0] == "turn_start" and types.count("turn_start") == 1
    assert "turn_end" in types and "error" in types


def test_turn_timeout_closes_running_tool_as_failed(monkeypatch, trace_dir):
    detail = "工具「生成图片」运行超过 630 秒仍未返回，本轮已停止。请稍后重试。"
    fake, _ = _fake_harness(
        [
            {"type": "token", "content": "我理解您想画一只小狗，现在直接为您生成。"},
            {"type": "tool", "phase": "call", "tool": "mcp__bony__generate_image", "content": "{}", "call_id": "c9"},
            {"type": "error", "detail": detail, "stage": "tool", "tool": "mcp__bony__generate_image"},
        ]
    )
    monkeypatch.setattr("agents.chat_service.stream_dsh_agent_events", fake)
    req = ChatRequest(input="画一只小狗", preferences=ChatPreferences(chat_memory_recall=False))
    trace_id, events = _run(req)

    tool_end = next(e for e in events if e["type"] == "tool_end")
    assert tool_end == {
        "type": "tool_end",
        "tool_name": "generate_image",
        "call_id": "c9",
        "ok": False,
        "content": detail,
    }
    assert events.index(tool_end) < len(events) - 1
    assert events[-1] == {"type": "error", "detail": detail, "stage": "tool"}
    trace_events = trace_store.get_trace(trace_id)["events"]
    result = next(e for e in trace_events if e["type"] == "tool_result")
    assert result["ok"] is False and result["tool"] == "generate_image"
    assert next(e for e in trace_events if e["type"] == "turn_end")["stage"] == "tool"


def test_removed_routing_modules_have_no_importable_residue():
    import importlib

    for name in (
        "agents.router",
        "agents.orchestrator",
        "agents.planning_bot",
        "agents.chat_graph",
        "agents.graph_router",
        "core.assistant_intent_resolver",
    ):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(name)

    backend = ROOT / "backend"
    stale = (
        "agents.router",
        "agents.orchestrator",
        "agents.planning_bot",
        "agents.chat_graph",
        "agents.graph_router",
        "assistant_intent_resolver",
        "graph_selected",
        "graph_hint",
    )
    offenders = []
    for path in backend.rglob("*.py"):
        if ".venv" in path.parts or "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for token in stale:
            if token in text:
                offenders.append((str(path.relative_to(ROOT)), token))
    assert not offenders, offenders


def test_main_import_has_no_multi_agent_routes():
    import main

    paths = {getattr(route, "path", "") for route in main.app.routes}
    assert "/agent/chat/stream" in paths
    assert "/agent/traces/{trace_id}" in paths
    assert not [path for path in paths if path.startswith(("/multi-agent", "/planning"))]
