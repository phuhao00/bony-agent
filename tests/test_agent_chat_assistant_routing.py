"""Tests for main-chat assistant routing and workspace context."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from agents.chat_request import ChatRequest, WorkspaceContext
from agents.graph_router import select_graph
from agents.workspace_context import augment_input_with_workspace
from core.assistant_intent_resolver import resolve_assistant_intent
from core.assistant_catalog import get_by_agent_id, list_assistants


def test_assistant_catalog_contains_main_chat_targets():
    assistants = list_assistants()
    agent_ids = {item["agent_id"] for item in assistants}
    assert "image_edit_agent" in agent_ids
    assert "image_sr_agent" in agent_ids
    assert "short_drama_agent" in agent_ids
    assert "podcast_agent" in agent_ids
    assert "music_agent" in agent_ids
    removed = {
        "product_manager_agent",
        "legal_agent",
        "game_art_agent",
        "desktop_operator_agent",
        "system_assistant",
        "programmer_agent",
        "code_analyst_agent",
    }
    assert agent_ids.isdisjoint(removed)


def test_forced_agent_id_prefers_chat_graph():
    req = ChatRequest(input="帮我把水印去掉", agent_id="image_edit_agent")
    route = select_graph(req)
    assert route.graph_id == "chat"
    assert route.agent_id == "image_edit_agent"
    assert route.reason == "forced_agent_id"


def test_catalog_keyword_routes_to_specialist_chat_graph():
    req = ChatRequest(input="帮我把这张图片的水印去掉")
    route = select_graph(req)
    assert route.graph_id == "chat"
    assert route.agent_id == "image_edit_agent"
    assert route.reason.startswith("assistant_intent_resolver:")


def test_market_talk_does_not_route_to_removed_agents():
    candidate = resolve_assistant_intent("帮我分析下mod游戏市场")
    assert candidate is None or candidate.agent_id not in {
        "product_manager_agent",
        "game_art_agent",
        "game_design_agent",
        "code_analyst_agent",
    }


def test_smart_resolver_does_not_send_code_talk_to_product_or_code_agents():
    candidate = resolve_assistant_intent("帮我分析下这段代码的调用关系和 bug 风险")
    assert candidate is None or candidate.agent_id not in {
        "code_analyst_agent",
        "architect_agent",
        "programmer_agent",
        "product_manager_agent",
    }


def test_weather_utterance_routes_to_creative_agent():
    from agents.router import IntentRouter

    result = IntentRouter()._keyword_route("今天天气怎么样")
    assert result is not None
    assert result.agent_id == "creative_agent"


def test_main_utterances_stay_on_media_agents():
    """Local keyword score only. These three must not call a model or a removed agent."""
    from agents.router import IntentRouter

    removed = {
        "product_manager_agent",
        "legal_agent",
        "game_art_agent",
        "game_design_agent",
        "desktop_operator_agent",
        "system_assistant",
        "programmer_agent",
        "code_analyst_agent",
        "ad_campaign_agent",
        "business_partnership_agent",
        "procurement_agent",
    }
    expected = {
        "今天天气怎么样": "creative_agent",
        "帮我画一张海报": "media_agent",
        "写一条短视频脚本": "script_writer_agent",
        "帮我做一期播客策划": "podcast_agent",
        "生成一首 BGM": "music_agent",
        "写一个甜宠短剧": "short_drama_agent",
        "把这张图做高清增强": "image_hd_agent",
        "把这张图超分到 4K": "image_sr_agent",
    }
    router = IntentRouter()
    for text, agent_id in expected.items():
        result = router._keyword_route(text)
        assert result is not None, text
        assert result.agent_id == agent_id, (text, result)
        assert result.agent_id not in removed


def test_image_edit_request_routes_to_image_edit_agent():
    req = ChatRequest(input="帮我把这张图片右下角水印去掉，并保持背景自然")
    route = select_graph(req)
    assert route.graph_id == "chat"
    assert route.agent_id == "image_edit_agent"
    assert route.reason.startswith("assistant_intent_resolver:")


def test_smart_resolver_routes_reference_image_edit():
    candidate = resolve_assistant_intent("用参考图的风格帮我修一下这张照片，顺便换背景")
    assert candidate is not None
    assert candidate.agent_id == "image_edit_agent"


def test_workspace_context_does_not_ask_to_analyze_codebase():
    text = augment_input_with_workspace(
        "今天天气怎么样",
        {
            "root": "/repo",
            "branch": "main",
            "attached_files": ["web/app/page.tsx"],
        },
    )
    assert text == "今天天气怎么样"
    for banned in (
        "search_code_symbols",
        "search_code_text",
        "read_workspace_file",
        "分析代码库",
        "工作区根目录",
        "当前分支",
        "请优先分析",
    ):
        assert banned not in text


def test_workspace_context_preserves_media_attachments_only():
    ctx = WorkspaceContext.from_raw(
        {
            "root": "/repo",
            "branch": "main",
            "attached_files": ["web/app/page.tsx"],
            "attachments": [{"name": "brief.png", "type": "image/png", "size": 12}],
            "source_message_id": "user-1",
        }
    )
    state = ctx.to_state_dict()
    assert state["attachments"][0]["name"] == "brief.png"
    text = augment_input_with_workspace("请分析", state)
    assert "brief.png" in text
    assert "web/app/page.tsx" not in text
    assert "工作区根目录" not in text
    assert "当前分支" not in text
    assert text.endswith("请分析")

