"""Map streamed tool names to the same activity keys the main chat displays."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_TABLE_PATH = Path(__file__).resolve().parents[2] / "web" / "lib" / "tool-activity.json"


def bare_tool_name(raw: str) -> str:
    name = (raw or "").strip()
    prefix = "mcp__bony__"
    if name.startswith(prefix):
        return name[len(prefix) :]
    parts = name.split("__")
    if len(parts) >= 3 and parts[0] == "mcp":
        return "__".join(parts[2:])
    return name


def _table() -> dict[str, dict[str, str]]:
    return json.loads(_TABLE_PATH.read_text(encoding="utf-8"))


_IMAGE_TOOLS = {"generate_image", "edit_image", "seedance_enhance_image"}
_VIDEO_TOOLS = {"generate_video", "generate_video_from_image", "produce_long_video"}
_IMAGE_URL = re.compile(
    r"A2UI_MEDIA:image:\S+|/api/media/[^\s\"'<>]+\.(?:png|jpe?g|gif|webp)|"
    r"storage[/\\]outputs[/\\][^\s\"'<>]+\.(?:png|jpe?g|gif|webp)|"
    r"https?://[^\s\"'<>]+\.(?:png|jpe?g|gif|webp)",
    re.I,
)
_VIDEO_URL = re.compile(
    r"A2UI_MEDIA:video:\S+|/api/media/[^\s\"'<>]+\.(?:mp4|webm|mov|avi)|"
    r"storage[/\\]outputs[/\\][^\s\"'<>]+\.(?:mp4|webm|mov|avi)|"
    r"https?://[^\s\"'<>]+\.(?:mp4|webm|mov|avi)",
    re.I,
)
_MEDIA_FAILURE = re.compile(
    r"出图失败|出视频失败|修图失败|高清或超分失败|长视频失败|没有图像或视频模型|"
    r"没有生成图片|没有生成视频|HTTP 401|身份验证失败|密钥被供应商拒绝|密钥未配置"
)


def media_result_delivered(tool_name: str, content: str) -> bool:
    """Success only when the reply contains a real image or video file."""
    bare = bare_tool_name(tool_name)
    text = content or ""
    if _MEDIA_FAILURE.search(text):
        return False
    if bare in _IMAGE_TOOLS:
        return _IMAGE_URL.search(text) is not None
    if bare in _VIDEO_TOOLS:
        return _VIDEO_URL.search(text) is not None
    return True


def _failed_media_key(bare: str) -> str:
    if bare in _VIDEO_TOOLS:
        return "chat.toolActivity.generateVideoFailed"
    if bare in {"edit_image", "seedance_enhance_image"}:
        return "chat.toolActivity.editImageFailed"
    return "chat.toolActivity.generateImageFailed"


def activity_key_for_event(event: dict[str, Any]) -> str:
    """Translate one SSE tool event. The raw ``tool`` field stays unchanged."""
    phase = "result" if event.get("phase") == "result" or event.get("type") == "tool_end" else "call"
    bare = bare_tool_name(str(event.get("tool") or event.get("tool_name") or ""))
    content = str(event.get("content") or "")
    if phase == "result" and bare in _IMAGE_TOOLS | _VIDEO_TOOLS and not media_result_delivered(bare, content):
        return _failed_media_key(bare)
    entry = _table().get(bare) or {}
    key = entry.get(phase)
    if key:
        return key
    return "chat.toolActivity.genericDone" if phase == "result" else "chat.toolActivity.generic"
