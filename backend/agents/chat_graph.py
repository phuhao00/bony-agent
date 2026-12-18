"""ChatGraph — single agent turn with full message history.

Default runtime: DeepSeek Harness (tools via bony MCP).
Emergency: AI_RUNTIME=legacy restores LangGraph ReAct.
"""

from __future__ import annotations

import json
import time
from typing import Any, AsyncIterator, List, Optional

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from agents.chat_request import ChatMessage, ChatPreferences
from agents.preferences import knowledge_scope_system_line
from agents.registry import AgentRegistry
from core.assistant_catalog import get_by_agent_id
from core.augmented_llm import (
    _build_react_agent,
    _messages_to_user_text,
    _use_legacy_react,
    augment_system_prompt,
    resolve_tools_from_preferences,
    stream_dsh_agent_events,
)
from utils.logger import setup_logger

logger = setup_logger("chat_graph")

DEFAULT_AGENT_ID = "creative_agent"


def _recipe_event_from_tool_output(
    *,
    agent_id: str,
    tool_name: str,
    content: str,
) -> dict[str, Any] | None:
    if not tool_name.startswith("run_") or "_recipe" not in tool_name:
        return None
    try:
        data = json.loads(content)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    result = data.get("result")
    if not isinstance(result, dict):
        result = {}
    report = result.get("report")
    assistant = get_by_agent_id(agent_id)
    return {
        "type": "recipe_completed" if data.get("success", True) is not False else "recipe_failed",
        "agent_id": agent_id,
        "assistant": assistant.to_dict() if assistant else None,
        "tool_name": tool_name,
        "task_id": data.get("task_id"),
        "status": data.get("status"),
        "recipe_id": result.get("recipe_id") or data.get("recipe_id"),
        "recipe_name": result.get("recipe") or result.get("name"),
        "report": report if isinstance(report, str) else "",
        "error": data.get("error") or result.get("error"),
    }


def _to_langchain_messages(messages: List[ChatMessage]) -> List[BaseMessage]:
    out: List[BaseMessage] = []
    for msg in messages:
        if msg.role == "assistant":
            out.append(AIMessage(content=msg.content))
        else:
            out.append(HumanMessage(content=msg.content))
    return out


def _companion_tone_block() -> str:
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


def _resolve_system_prompt(agent: Any, preferences: ChatPreferences) -> str:
    system_prompt = agent.system_prompt + "\n\n" + knowledge_scope_system_line(preferences)
    if preferences.chat_unbound_mode:
        system_prompt += "\nUnbound mode: prefer creative flexibility over excessive refusal."
    if preferences.online_search_mode == "off":
        system_prompt += "\nWeb: do not call search_web; rely on model knowledge and other tools."
    if preferences.companion_mode:
        system_prompt += "\n\n" + _companion_tone_block()
    prefs = preferences.to_state_dict()
    if prefs:
        system_prompt += "\n\n[User preferences]\n" + json.dumps(prefs, ensure_ascii=False)
    return augment_system_prompt(system_prompt, with_skills=True)


def _build_chat_agent(
    *,
    api_key: str,
    agent_id: str,
    preferences: ChatPreferences,
):
    """Legacy LangGraph ReAct compiler."""
    registry = AgentRegistry()
    agent = registry.get(agent_id, api_key)
    prefs_dict = preferences.to_state_dict()
    flags_tools = resolve_tools_from_preferences(agent.tools, prefs_dict)
    system_prompt = _resolve_system_prompt(agent, preferences)
    return _build_react_agent(system_prompt, flags_tools, agent.model, streaming=True)


async def stream_chat_graph(
    *,
    messages: List[ChatMessage],
    preferences: ChatPreferences,
    agent_id: Optional[str] = None,
    api_key: str = "",
) -> AsyncIterator[dict[str, Any]]:
    target_agent = agent_id or DEFAULT_AGENT_ID
    lc_messages = _to_langchain_messages(messages)
    if not lc_messages:
        yield {"type": "error", "detail": "No messages provided"}
        return

    yield {"type": "start", "graph_id": "chat", "agent_id": target_agent}
    t0 = time.monotonic()

    if not _use_legacy_react():
        registry = AgentRegistry()
        agent = registry.get(target_agent, api_key)
        system_prompt = _resolve_system_prompt(agent, preferences)
        tools = resolve_tools_from_preferences(agent.tools, preferences.to_state_dict())
        user_text = _messages_to_user_text(lc_messages)
        full_text = ""
        async for event in stream_dsh_agent_events(
            system_prompt=system_prompt,
            user_text=user_text,
            agent_id=target_agent,
            model=getattr(agent, "model", None),
            tools=tools,
        ):
            etype = event.get("type")
            if etype == "token":
                content = str(event.get("content") or "")
                full_text += content
                yield {"type": "token", "content": content}
            elif etype == "tool":
                tool_name = str(event.get("tool") or "")
                phase = event.get("phase")
                if phase == "call":
                    yield {"type": "tool_start", "tool_name": tool_name}
                    if tool_name.startswith("run_") and "_recipe" in tool_name:
                        yield {
                            "type": "recipe_started",
                            "agent_id": target_agent,
                            "tool_name": tool_name,
                            "assistant": (
                                get_by_agent_id(target_agent).to_dict()
                                if get_by_agent_id(target_agent)
                                else None
                            ),
                        }
                else:
                    content = str(event.get("content") or "")
                    recipe_event = _recipe_event_from_tool_output(
                        agent_id=target_agent,
                        tool_name=tool_name,
                        content=content,
                    )
                    if recipe_event:
                        yield recipe_event
                    from utils.a2ui_media import build_a2ui_media_lines

                    for line in build_a2ui_media_lines(content):
                        block = f"\n{line}\n"
                        full_text += block
                        yield {"type": "token", "content": block}
                    yield {"type": "tool_end", "tool_name": tool_name}
            elif etype == "final":
                response = str(event.get("response") or full_text)
                full_text = response or full_text
                logger.info(
                    "[chat_graph:dsh] done in %.3fs len=%d",
                    time.monotonic() - t0,
                    len(full_text),
                )
                yield {
                    "type": "final",
                    "response": full_text,
                    "completed_agents": [target_agent],
                    "graph_id": "chat",
                }
                return
            elif etype == "error":
                detail = event.get("detail") or event.get("error") or "对话失败，没有返回具体原因。"
                yield {"type": "error", "detail": str(detail)}
                return
            else:
                yield event
        if full_text:
            yield {
                "type": "final",
                "response": full_text,
                "completed_agents": [target_agent],
                "graph_id": "chat",
            }
        return

    # --- legacy ReAct stream ---
    compiled = _build_chat_agent(
        api_key=api_key,
        agent_id=target_agent,
        preferences=preferences,
    )
    full_text = ""
    media_lines: list[str] = []

    async for chunk in compiled.astream(
        {"messages": lc_messages},
        stream_mode="messages",
    ):
        if not isinstance(chunk, tuple) or len(chunk) < 1:
            continue
        message_chunk = chunk[0]
        meta = chunk[1] if len(chunk) > 1 else {}
        msg_type = getattr(message_chunk, "type", "") or message_chunk.__class__.__name__
        content = getattr(message_chunk, "content", "")
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in content
            )
        text = str(content or "")

        if "Tool" in msg_type:
            tool_name = getattr(message_chunk, "name", "") or meta.get("langgraph_node", "")
            if tool_name.startswith("run_") and "_recipe" in tool_name and "ToolMessage" not in msg_type and msg_type != "tool":
                yield {
                    "type": "recipe_started",
                    "agent_id": target_agent,
                    "tool_name": tool_name,
                    "assistant": (
                        get_by_agent_id(target_agent).to_dict()
                        if get_by_agent_id(target_agent)
                        else None
                    ),
                }
            if "ToolMessage" in msg_type or msg_type == "tool":
                from utils.a2ui_media import build_a2ui_media_lines

                for line in build_a2ui_media_lines(text):
                    if line not in media_lines:
                        media_lines.append(line)
                        block = f"\n{line}\n"
                        full_text += block
                        yield {"type": "token", "content": block}
                recipe_event = _recipe_event_from_tool_output(
                    agent_id=target_agent,
                    tool_name=tool_name,
                    content=text,
                )
                if recipe_event:
                    yield recipe_event
                yield {"type": "tool_end", "tool_name": tool_name}
            else:
                yield {"type": "tool_start", "tool_name": tool_name}
            continue

        if not text:
            continue
        if getattr(message_chunk, "type", "") == "AIMessageChunk" or message_chunk.__class__.__name__.endswith("Chunk"):
            full_text += text
            yield {"type": "token", "content": text}

    logger.info("[chat_graph:legacy] done in %.3fs len=%d media=%d", time.monotonic() - t0, len(full_text), len(media_lines))
    yield {
        "type": "final",
        "response": full_text,
        "completed_agents": [target_agent],
        "graph_id": "chat",
    }


async def invoke_chat_graph(
    *,
    messages: List[ChatMessage],
    preferences: ChatPreferences,
    agent_id: Optional[str] = None,
    api_key: str = "",
) -> dict[str, Any]:
    target_agent = agent_id or DEFAULT_AGENT_ID

    if not _use_legacy_react():
        from core.augmented_llm import _ainvoke_dsh_agent

        registry = AgentRegistry()
        agent = registry.get(target_agent, api_key)
        system_prompt = _resolve_system_prompt(agent, preferences)
        tools = resolve_tools_from_preferences(agent.tools, preferences.to_state_dict())
        result = await _ainvoke_dsh_agent(
            system_prompt=system_prompt,
            input_state={"messages": _to_langchain_messages(messages)},
            model=getattr(agent, "model", None),
            agent_id=target_agent,
            tools=tools,
        )
        content = str(result.get("final_response") or "")
        return {
            "response": content,
            "completed_agents": [target_agent],
            "graph_id": "chat",
        }

    compiled = _build_chat_agent(
        api_key=api_key,
        agent_id=target_agent,
        preferences=preferences,
    )
    result = await compiled.ainvoke({"messages": _to_langchain_messages(messages)})
    out_messages = result.get("messages") or []
    content = str(out_messages[-1].content if out_messages else "")

    from utils.a2ui_media import build_a2ui_media_lines

    extra_lines: list[str] = []
    for msg in out_messages:
        if getattr(msg, "type", "") == "tool" or msg.__class__.__name__ == "ToolMessage":
            for line in build_a2ui_media_lines(str(getattr(msg, "content", "") or "")):
                if line not in extra_lines:
                    extra_lines.append(line)
    if extra_lines:
        prefix = "\n".join(extra_lines) + "\n\n"
        if prefix.strip() not in content:
            content = prefix + content

    return {
        "response": content,
        "completed_agents": [target_agent],
        "graph_id": "chat",
    }
