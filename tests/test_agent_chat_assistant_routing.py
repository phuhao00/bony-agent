"""Tests for the assistant catalog and workspace context. Main chat has no routing."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from agents.chat_request import WorkspaceContext
from agents.workspace_context import augment_input_with_workspace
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

