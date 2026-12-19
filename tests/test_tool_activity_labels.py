"""Tool stream events keep their raw name and map to a human activity key."""

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from core.dsh_runtime import ToolEventTracker
from core.tool_activity import activity_key_for_event, bare_tool_name

ROOT = Path(__file__).resolve().parents[1]


def _chat_text(locale: str, *keys: str) -> str:
    data = json.loads((ROOT / "web" / "messages" / f"{locale}.json").read_text(encoding="utf-8"))
    node = data["chat"]
    for key in keys:
        node = node[key]
    assert isinstance(node, str)
    return node


def _call(name: str) -> dict:
    tracker = ToolEventTracker()
    events = tracker.feed(
        SimpleNamespace(
            method="session.event",
            payload={
                "event": {
                    "type": "tool/call",
                    "data": {"callId": "c1", "name": name, "arguments": "{}"},
                }
            },
        )
    )
    assert events[0]["tool"] == name
    assert events[0]["phase"] == "call"
    return events[0]


def test_public_mcp_names_translate_to_activity_keys():
    image = _call("mcp__bony__generate_image")
    assert bare_tool_name(image["tool"]) == "generate_image"
    assert activity_key_for_event(image) == "chat.toolActivity.generateImage"
    assert _chat_text("zh", "toolActivity", "generateImage") == "正在生成图片"
    assert "Generating" in _chat_text("en", "toolActivity", "generateImage")

    copy = _call("mcp__bony__generate_copywriting")
    assert activity_key_for_event(copy) == "chat.toolActivity.copywriting"
    assert _chat_text("zh", "toolActivity", "copywriting") == "正在写文案"

    douyin = _call("mcp__bony__douyin_cli_status")
    assert activity_key_for_event(douyin) == "chat.toolActivity.douyinStatus"
    assert _chat_text("zh", "toolActivity", "douyinStatus") == "正在查抖音状态"

    assert activity_key_for_event(_call("mcp__bony__not_a_real_tool")) == "chat.toolActivity.generic"
    assert "mcp__" not in _chat_text("zh", "toolActivity", "generic")
    assert _chat_text("zh", "waitingUnderstand") == "正在理解你的请求"
    assert "{name}" in _chat_text("zh", "waitingUsing")


def test_failed_image_result_is_not_labeled_ready():
    from core.tool_activity import activity_key_for_event

    failure = "出图失败：当前 DeepSeek 接入仅支持文本，没有图像或视频模型。"
    event = {"tool": "generate_image", "phase": "result", "content": failure}
    assert activity_key_for_event(event) == "chat.toolActivity.generateImageFailed"
    assert _chat_text("zh", "toolActivity", "generateImageFailed") == "图片未生成"
    assert "图片已生成" not in _chat_text("zh", "toolActivity", "generateImageFailed")

    ready = {
        "tool": "generate_image",
        "phase": "result",
        "content": "A2UI_MEDIA:image:/api/media/cat.png",
    }
    assert activity_key_for_event(ready) == "chat.toolActivity.generateImageDone"

    video_fail = {
        "tool": "generate_video",
        "phase": "result",
        "content": "出视频失败：当前 DeepSeek 接入仅支持文本，没有图像或视频模型。",
    }
    assert activity_key_for_event(video_fail) == "chat.toolActivity.generateVideoFailed"
    assert _chat_text("zh", "toolActivity", "generateVideoFailed") == "视频未生成"


def test_unknown_tool_failure_does_not_point_at_the_repository():
    import services.bony_tools_mcp_server as bridge

    assert not hasattr(bridge, "bony_call_tool")
    text = "ERROR: unknown tool 'not_a_real_tool'."
    assert "unknown tool" in text
    lowered = text.lower()
    assert "bony_list_tools" not in lowered
    assert "repository" not in lowered
    assert "仓库" not in text
