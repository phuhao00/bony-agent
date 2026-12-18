"""Main chat capabilities stay on one Harness turn and its own tools."""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from agents.bot import get_media_base_agent
from agents.chat_graph import _companion_tone_block, _resolve_system_prompt
from agents.chat_request import ChatPreferences, ChatRequest
from agents.copywriter_agent import get_copywriter_base_agent
from agents.graph_router import select_graph
from agents.router import IntentRouter
from core.dsh_runtime import publish_tool_allowlist
from routers.agent_chat_router import AgentChatRequestBody, to_chat_request
from services.bony_tools_mcp_server import tool_call_allowed, visible_tool_names


def _tool_names(agent) -> list[str]:
    names = []
    for tool in agent.tools:
        name = str(getattr(tool, "name", "") or "").strip()
        if name:
            names.append(name)
    return names


def test_main_chat_stream_does_not_enter_orchestrator(monkeypatch):
    import asyncio
    import inspect

    from agents.chat_request import ChatMessage
    from agents.chat_service import invoke_agent_chat, stream_agent_chat

    source = inspect.getsource(stream_agent_chat) + inspect.getsource(invoke_agent_chat)
    assert "stream_multi_agent" not in source
    assert "invoke_multi_agent" not in source
    assert "orchestrator" not in source

    calls = {"chat": 0, "agent_id": "unset"}

    async def fake_chat(**kwargs):
        calls["chat"] += 1
        calls["agent_id"] = kwargs.get("agent_id")
        bundle = kwargs.get("agent_id") or "creative_agent"
        yield {"type": "start", "graph_id": "chat", "agent_id": bundle}
        yield {
            "type": "final",
            "response": "pong",
            "completed_agents": [bundle],
            "graph_id": "chat",
        }

    async def no_memory(user_text, *_args, **_kwargs):
        return user_text, []

    monkeypatch.setattr("agents.chat_service.stream_chat_graph", fake_chat)
    monkeypatch.setattr("agents.chat_service.append_trace_event", lambda *_a, **_k: None)
    monkeypatch.setattr("agents.chat_service._memory_prefetch_events", no_memory)

    async def collect(req):
        events = []
        async for event in stream_agent_chat(req, trace_id="t-main-chat"):
            events.append(event)
        return events

    events = asyncio.run(
        collect(ChatRequest(messages=[ChatMessage(role="user", content="只回复 pong")]))
    )
    blob = json.dumps(events, ensure_ascii=False)
    assert calls["chat"] == 1
    assert calls["agent_id"] is None
    assert any(event.get("type") == "final" and event.get("response") == "pong" for event in events)
    assert all(event.get("graph_id", "chat") == "chat" for event in events)
    for banned in (
        "orchestrator",
        "media_agent",
        "creative_agent",
        "copywriter_agent",
        "Multi-Agent",
        "协作 Agent",
    ):
        assert banned not in blob

    calls["chat"] = 0
    events = asyncio.run(
        collect(
            ChatRequest(
                messages=[ChatMessage(role="user", content="写一段小红书种草文案")],
                agent_id="copywriter_agent",
                graph_hint="chat",
            )
        )
    )
    blob = json.dumps(events, ensure_ascii=False)
    assert calls["chat"] == 1
    assert calls["agent_id"] == "copywriter_agent"
    assert "copywriter_agent" not in blob
    assert "orchestrator" not in blob


def test_capability_payload_forces_that_agent():
    body = AgentChatRequestBody(
        messages=[{"role": "user", "content": "写一段小红书种草文案"}],
        agent_id="copywriter_agent",
        graph_hint="chat",
        preferences={"companionMode": True, "onlineSearchMode": "smart"},
    )
    req = to_chat_request(body)
    assert req.agent_id == "copywriter_agent"
    assert req.preferences.companion_mode is True
    assert req.graph_hint == "chat"
    route = select_graph(req)
    assert route.graph_id == "chat"
    assert route.agent_id == "copywriter_agent"


def test_keyword_routes_still_use_the_user_text_only():
    router = IntentRouter()
    assert router._keyword_route("今天天气怎么样").agent_id == "creative_agent"
    assert router._keyword_route("帮我画一张海报").agent_id == "media_agent"
    assert router._keyword_route("写一条短视频脚本").agent_id == "script_writer_agent"
    assert router._keyword_route("生成一段文案").agent_id == "copywriter_agent"


def test_short_image_request_does_not_call_the_router_model():
    import asyncio

    router = IntentRouter()

    async def _boom(_text: str):
        raise AssertionError("keyword image request must not call the model")

    router._llm_route = _boom  # type: ignore[method-assign]
    result = asyncio.run(router.route("生成一只猫"))
    assert result.agent_id == "media_agent"
    assert result.reason.startswith("keyword_match")


def test_copywriter_allowlist_does_not_include_media_or_meta_tools(monkeypatch, tmp_path):
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    copy_names = _tool_names(get_copywriter_base_agent())
    media_names = _tool_names(get_media_base_agent())
    assert "generate_copywriting" in copy_names
    assert "generate_image" not in copy_names
    assert "generate_image" in media_names
    assert "bony_call_tool" not in copy_names
    assert "bony_list_tools" not in copy_names

    token = publish_tool_allowlist(copy_names)
    allowed = {
        line.strip()
        for line in (tmp_path / "dsh-home" / "tool-allow" / f"{token}.txt").read_text().splitlines()
        if line.strip()
    }
    assert allowed == set(copy_names)
    assert "bony_call_tool" not in allowed
    catalog = copy_names + ["generate_image", "bony_call_tool", "bony_list_tools"]
    assert visible_tool_names(catalog, allowed) == copy_names
    assert not tool_call_allowed("bony_call_tool", allowed)
    assert not tool_call_allowed("generate_image", allowed)
    assert tool_call_allowed("generate_copywriting", allowed)


def test_companion_mode_stays_on_the_same_chat(monkeypatch):
    monkeypatch.setattr(
        "core.companion_state.get_companion_state",
        lambda: {
            "persona": {"name": "小波", "tone": "轻松"},
            "growth": {"title": "见习伙伴"},
        },
    )
    block = _companion_tone_block()
    assert "小波" in block
    assert "轻松" in block
    assert "同一条主对话" in block

    class _Agent:
        system_prompt = "你是文案助手。"

    prompt = _resolve_system_prompt(
        _Agent(),
        ChatPreferences(companion_mode=True),
    )
    assert "小波" in prompt
    bare = _resolve_system_prompt(_Agent(), ChatPreferences(companion_mode=False))
    assert "小波" not in bare

    route = select_graph(
        ChatRequest(
            input="写一段种草文案",
            agent_id="copywriter_agent",
            preferences=ChatPreferences(companion_mode=True),
        )
    )
    assert route.graph_id == "chat"
    assert route.agent_id == "copywriter_agent"


_CAPABILITY_AGENTS = [
    ("copywriter_agent", "agents.copywriter_agent", "get_copywriter_base_agent", "generate_copywriting"),
    ("script_writer_agent", "agents.script_writer_agent", "get_script_writer_base_agent", "generate_script"),
    ("media_agent", "agents.bot", "get_media_base_agent", "generate_image"),
    ("video_editor_agent", "agents.video_editor_agent", "get_video_editor_base_agent", "remix_videos"),
    ("opencut_agent", "agents.opencut_agent", "get_opencut_base_agent", "cut_video_segment"),
    ("long_video_agent", "agents.long_video_agent", "get_long_video_base_agent", "produce_long_video"),
    ("image_edit_agent", "agents.image_edit_agent", "get_image_edit_base_agent", "edit_image"),
    ("image_hd_agent", "agents.image_hd_agent", "get_image_hd_base_agent", "seedance_enhance_image"),
    ("image_sr_agent", "agents.image_sr_agent", "get_image_sr_base_agent", "edit_image"),
    ("reviewer_agent", "agents.reviewer_bot", "get_reviewer_base_agent", "check_content"),
    ("trend_analyst_agent", "agents.trend_analyst_agent", "get_trend_analyst_base_agent", "analyze_trends"),
    ("short_drama_agent", "agents.short_drama_agent", "get_short_drama_base_agent", "run_short_drama_recipe"),
    ("podcast_agent", "agents.podcast_agent", "get_podcast_base_agent", "write_podcast_script"),
    ("music_agent", "agents.music_agent", "get_music_base_agent", "generate_music"),
]


def test_each_capability_stays_on_its_agent_and_own_tools(monkeypatch, tmp_path):
    import importlib

    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    for agent_id, module_name, factory_name, required in _CAPABILITY_AGENTS:
        body = AgentChatRequestBody(
            messages=[{"role": "user", "content": "继续"}],
            agent_id=agent_id,
            graph_hint="chat",
        )
        route = select_graph(to_chat_request(body))
        assert route.graph_id == "chat", agent_id
        assert route.agent_id == agent_id
        module = importlib.import_module(module_name)
        agent = getattr(module, factory_name)()
        names = _tool_names(agent)
        assert required in names, agent_id
        assert "bony_call_tool" not in names
        assert "bony_list_tools" not in names
        token = publish_tool_allowlist(names)
        allowed = {
            line.strip()
            for line in (tmp_path / "dsh-home" / "tool-allow" / f"{token}.txt").read_text().splitlines()
            if line.strip()
        }
        assert "bony_call_tool" not in allowed
        assert required in allowed
        assert tool_call_allowed(required, allowed)
        assert not tool_call_allowed("bony_call_tool", allowed)
