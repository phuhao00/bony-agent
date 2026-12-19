"""Main-chat capabilities only choose the tool set of one Harness turn."""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from agents.bot import get_media_base_agent
from agents.chat_request import ChatPreferences
from agents.chat_toolsets import (
    CAPABILITY_TOOLSETS,
    DEFAULT_TOOLSET_ID,
    build_turn_toolset,
    companion_tone_block,
    compose_system_prompt,
    resolve_toolset_id,
)
from agents.copywriter_agent import get_copywriter_base_agent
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


def test_capability_payload_only_names_a_toolset():
    body = AgentChatRequestBody(
        messages=[{"role": "user", "content": "写一段小红书种草文案"}],
        capability="copywriting",
        preferences={"companionMode": True, "onlineSearchMode": "smart"},
    )
    req = to_chat_request(body)
    assert req.capability == "copywriting"
    assert req.preferences.companion_mode is True
    assert not hasattr(req, "graph_hint") and not hasattr(req, "agent_id")
    assert resolve_toolset_id(req.capability) == ("copywriter_agent", "selected_capability")


def test_no_capability_uses_default_toolset_without_reading_text():
    assert resolve_toolset_id(None) == (DEFAULT_TOOLSET_ID, "default_toolset")
    assert resolve_toolset_id("") == (DEFAULT_TOOLSET_ID, "default_toolset")
    # Unknown ids fall back to the same least-privilege default.
    assert resolve_toolset_id("not-a-capability")[0] == DEFAULT_TOOLSET_ID
    assert DEFAULT_TOOLSET_ID == "creative_agent"


def test_default_toolset_is_least_privilege():
    names = set(build_turn_toolset(None, ChatPreferences()).tool_names)
    assert {"generate_image", "search_web", "douyin_cli_status"} <= names
    assert not names & {
        "publish_content",
        "bony_call_tool",
        "bony_list_tools",
        "bash",
        "read",
        "write",
        "shell",
    }
    # Preferences narrow the same set: no web, no memory, no knowledge base.
    narrowed = set(
        build_turn_toolset(
            None,
            ChatPreferences(online_search_mode="off", chat_memory_recall=False, chat_knowledge_mode="off"),
        ).tool_names
    )
    assert "search_web" not in narrowed
    assert "search_memory" not in narrowed
    assert "search_knowledge_base" not in narrowed
    assert "generate_image" in narrowed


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
    block = companion_tone_block()
    assert "小波" in block
    assert "轻松" in block
    assert "同一条主对话" in block

    prompt = compose_system_prompt("你是文案助手。", ChatPreferences(companion_mode=True))
    assert "小波" in prompt
    bare = compose_system_prompt("你是文案助手。", ChatPreferences(companion_mode=False))
    assert "小波" not in bare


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


def test_each_capability_stays_on_its_toolset_and_own_tools(monkeypatch, tmp_path):
    import importlib

    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    for toolset_id, module_name, factory_name, required in _CAPABILITY_AGENTS:
        capabilities = [cap for cap, target in CAPABILITY_TOOLSETS.items() if target == toolset_id]
        assert capabilities, toolset_id
        for capability in capabilities:
            assert resolve_toolset_id(capability)[0] == toolset_id
        module = importlib.import_module(module_name)
        agent = getattr(module, factory_name)()
        names = _tool_names(agent)
        assert required in names, toolset_id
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


def test_selected_capability_toolset_is_narrower_than_everything():
    copy = set(build_turn_toolset("copywriting", ChatPreferences()).tool_names)
    media = set(build_turn_toolset("poster", ChatPreferences()).tool_names)
    assert "generate_copywriting" in copy and "generate_image" not in copy
    assert "generate_image" in media and "generate_copywriting" not in media
