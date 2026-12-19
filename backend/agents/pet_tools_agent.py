"""Lightweight tool-augmented agent for desktop pet — web, memory, RAG, MCP."""

from __future__ import annotations

import re
from typing import Any, AsyncIterator, Dict, List, Optional

from core.augmented_llm import resolve_augmented_tools, stream_dsh_agent_events
from tools.web_search_tools import search_web
from utils.logger import setup_logger

logger = setup_logger("pet_tools_agent")

def clear_pet_tools_cache() -> None:
    """Compatibility hook; Harness owns the process pool."""


_FAILURE_CUES = (
    "没能查到", "无法查询", "出现问题", "小毛病", "没有找到", "无法获取", "查不到", "暂时没",
    "技术问题", "无法直接获取", "无法获取到", "我没有查到", "没有查到", "建议主人",
    "查看手机", "天气应用", "无法直接",
)
_SUCCESS_CUES = ("°c", "℃", "气温", "多云", "晴天", "晴", "雨", "湿度", "风速", "weather", "阴", "雪", "度")


def _looks_like_success(text: str) -> bool:
    lowered = text.lower()
    return any(cue in lowered if cue.isascii() else cue in text for cue in _SUCCESS_CUES)


def _looks_like_failure(text: str) -> bool:
    return any(cue in text for cue in _FAILURE_CUES)


def is_pet_failure_reply(text: str) -> bool:
    """True when assistant text reads like a failed lookup / apology."""
    t = (text or "").strip()
    if not t:
        return True
    return _looks_like_failure(t)


def coalesce_pet_turns(turns: List[str]) -> str:
    """Merge multi-turn ReAct output into one coherent reply (drop contradictory tail)."""
    if not turns:
        return ""

    chunks: List[str] = []
    for turn in turns:
        for part in re.split(r"\n\n+", turn.strip()):
            piece = part.strip()
            if piece:
                chunks.append(piece)

    if not chunks:
        return turns[-1].strip()

    successes = [c for c in chunks if _looks_like_success(c)]
    failures = [c for c in chunks if _looks_like_failure(c)]

    if successes:
        return successes[0][:800]

    if failures and len(chunks) > 1:
        non_failures = [c for c in chunks if c not in failures]
        if non_failures:
            return non_failures[0][:800]
        tip = "💡 可以换个问法或稍后再问我试试～"
        return f"{failures[-1]}\n\n{tip}"[:800]

    if failures:
        tip = "💡 可以换个问法或稍后再问我试试～"
        return f"{failures[-1]}\n\n{tip}"[:800]

    return chunks[-1][:800]


def _pet_tools_system_prompt(*, companion: Dict[str, Any]) -> str:
    """Stable per pet, so the conversation keeps its runtime process across turns."""
    persona = companion.get("persona") or {}
    pet = companion.get("pet") or {}
    name = pet.get("name") or persona.get("name") or "小光灵"
    return f"""你是桌面宠物「{name}」，可以调用工具帮主人查天气、新闻、股价、知识库、记忆等实时信息。
语气：{persona.get('tone') or '温暖、简洁'}；像贴心伙伴，2-5 句中文为主。
每条主人消息前可能带【本轮上下文】（感知、相关记忆、已预检索的联网结果），只对这一轮有效。

**工具规则（必须遵守）：**
1. 若本轮上下文已有预检索结果且能回答问题 → **直接回答**，不要再调用 search_web。
2. 仅当预检索为空或明显不够时，才调用 search_web；调用后只给**一条**最终结论。
3. 私人文档/上传资料 → 用 search_knowledge_base；历史偏好 → 用 search_memory。
4. **禁止**先给成功答案再道歉说查不到；禁止重复回答；不要输出 JSON 或工具名。
5. 若确实查不到，一句话说明并给一个可执行建议（如换城市名、稍后再试）。"""


def perception_line(perception: Optional[Dict[str, Any]]) -> str:
    if not perception:
        return ""
    return (
        f"感知：前台={perception.get('foreground_app') or 'unknown'}，"
        f"标题={perception.get('foreground_title') or ''}，"
        f"空闲={perception.get('idle_seconds') or 0}s，"
        f"本地小时={perception.get('local_hour') or ''}。"
    )


def pet_turn_text(user_input: str, context: List[str]) -> str:
    """This turn's content: the user's words plus context that only holds for this turn."""
    lines = [line for line in context if line and line.strip()]
    if not lines:
        return user_input
    return "【本轮上下文】\n" + "\n".join(lines) + f"\n\n【主人】\n{user_input}"


async def stream_pet_tools_chat(
    *,
    user_input: str,
    companion: Dict[str, Any],
    conversation_id: str,
    memory_context: str = "",
    perception: Optional[Dict[str, Any]] = None,
    web_prefetch: str = "",
) -> AsyncIterator[dict[str, Any]]:
    """Continue the pet's native Harness session with only companion tools."""
    if not (user_input or "").strip():
        yield {"type": "error", "detail": "empty input"}
        return

    context = [
        perception_line(perception),
        f"相关记忆：\n{memory_context}" if memory_context else "",
        f"已预检索的联网结果（优先据此直接回答）：\n{web_prefetch[:6000]}" if web_prefetch.strip() else "",
    ]
    async for event in stream_dsh_agent_events(
        system_prompt=_pet_tools_system_prompt(companion=companion),
        user_text=pet_turn_text(user_input.strip(), context),
        tools=resolve_augmented_tools([search_web], with_skills=False), agent_id="companion",
        conversation_id=conversation_id,
    ):
        if event["type"] == "tool":
            yield {"type": "tool_start" if event["phase"] == "call" else "tool_end",
                   "tool_name": event["tool"]}
        elif event["type"] == "final":
            yield {"type": "final", "response": event["response"], "all_turns": [event["response"]]}
        elif event["type"] in {"token", "error"}:
            yield event

