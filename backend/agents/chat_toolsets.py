"""Main-chat tool sets for one DeepSeek Harness turn.

A main-chat request is exactly one Harness session turn. This module does
not route, classify, or pick a collaborating agent. It only answers one
question: which restricted tool set and prompt context does this turn carry?

* A capability the user selected in the composer names its tool set.
* With no capability, the turn carries ``DEFAULT_TOOLSET_ID`` and the model
  chooses among those tools itself. Nothing parses the user's text.

Why ``creative_agent`` is the default: it is the smallest existing set that
covers everyday main-chat work (web lookup, image generate/edit, video,
script, copywriting, content check, read-only Douyin CLI). It carries no
publish, shell, repository, ``bony_call_tool`` or ``bony_list_tools`` tool.
Memory, knowledge base and web search are added or removed only by the
user's chat preferences.

The tool lists and their prompts live in the ``agents/*_agent.py`` modules.
They are tool bundles read through ``AgentRegistry``. They are not run as
agents.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Optional

from agents.chat_request import ChatPreferences
from agents.preferences import knowledge_scope_system_line
from agents.registry import AgentRegistry, register_active_agents
from core.augmented_llm import augment_system_prompt, resolve_tools_from_preferences
from utils.logger import setup_logger

logger = setup_logger("chat_toolsets")

DEFAULT_TOOLSET_ID = "creative_agent"

# Composer capability id -> tool bundle id. This is data, not routing.
CAPABILITY_TOOLSETS: dict[str, str] = {
    "copywriting": "copywriter_agent",
    "poster": "media_agent",
    "script": "script_writer_agent",
    "video": "media_agent",
    "remix": "video_editor_agent",
    "opencut": "opencut_agent",
    "longVideo": "long_video_agent",
    "imageEdit": "image_edit_agent",
    "imageHd": "image_hd_agent",
    "imageSr": "image_sr_agent",
    "review": "reviewer_agent",
    "trends": "trend_analyst_agent",
    "shortDrama": "short_drama_agent",
    "podcast": "podcast_agent",
    "music": "music_agent",
}


@dataclass(frozen=True)
class TurnToolset:
    """Everything the single Harness turn carries besides the user's text."""

    capability: Optional[str]
    toolset_id: str
    reason: str
    system_prompt: str
    tools: list[Any] = field(default_factory=list)

    @property
    def tool_names(self) -> list[str]:
        return [str(getattr(tool, "name", "") or getattr(tool, "__name__", "")) for tool in self.tools]


def resolve_toolset_id(capability: Optional[str]) -> tuple[str, str]:
    """Return ``(toolset_id, reason)``. Never reads the user's message."""
    key = (capability or "").strip()
    if not key:
        return DEFAULT_TOOLSET_ID, "default_toolset"
    mapped = CAPABILITY_TOOLSETS.get(key)
    if mapped:
        return mapped, "selected_capability"
    registry = register_active_agents()
    # Scheduler and chat-platform settings may still carry a bundle id.
    if key in registry.agent_ids:
        return key, "selected_toolset"
    logger.warning("[chat_toolsets] unknown capability %r; using default tool set", key)
    return DEFAULT_TOOLSET_ID, "unknown_capability_default"


def companion_tone_block() -> str:
    """Same chat, companion voice. Reads the existing companion state store."""
    try:
        from core.companion_state import get_companion_state

        state = get_companion_state() or {}
    except Exception:
        state = {}
    persona = state.get("persona") if isinstance(state.get("persona"), dict) else {}
    growth = state.get("growth") if isinstance(state.get("growth"), dict) else {}
    name = str(persona.get("name") or "伙伴").strip() or "伙伴"
    tone = str(persona.get("tone") or "友好、简洁").strip() or "友好、简洁"
    title = str(growth.get("title") or "").strip()
    title_bit = f"（{title}）" if title else ""
    return (
        "[Companion]\n"
        f"你现在用伙伴「{name}」{title_bit}的语气和用户说话。语气：{tone}。\n"
        "这仍是同一条主对话。继续使用当前能力的工具完成文案、图片、视频等多媒体任务。"
        "不要建议用户换到另一个聊天产品。"
    )


def compose_system_prompt(base_prompt: str, preferences: ChatPreferences) -> str:
    system_prompt = base_prompt + "\n\n" + knowledge_scope_system_line(preferences)
    if preferences.chat_unbound_mode:
        system_prompt += "\nUnbound mode: prefer creative flexibility over excessive refusal."
    if preferences.online_search_mode == "off":
        system_prompt += "\nWeb: do not call search_web; rely on model knowledge and other tools."
    if preferences.companion_mode:
        system_prompt += "\n\n" + companion_tone_block()
    prefs = preferences.to_state_dict()
    if prefs:
        system_prompt += "\n\n[User preferences]\n" + json.dumps(prefs, ensure_ascii=False)
    return augment_system_prompt(system_prompt, with_skills=True)


def build_turn_toolset(
    capability: Optional[str],
    preferences: ChatPreferences,
    *,
    api_key: str = "",
) -> TurnToolset:
    toolset_id, reason = resolve_toolset_id(capability)
    register_active_agents()
    bundle = AgentRegistry().get(toolset_id, api_key)
    tools = resolve_tools_from_preferences(bundle.tools, preferences.to_state_dict())
    return TurnToolset(
        capability=(capability or "").strip() or None,
        toolset_id=toolset_id,
        reason=reason,
        system_prompt=compose_system_prompt(bundle.system_prompt, preferences),
        tools=tools,
    )
