"""Unified LangGraph chat service — Graph Router entry + SSE streaming."""

from __future__ import annotations

import asyncio
import os
from typing import Any, AsyncIterator, List

from agents.chat_request import ChatMessage, ChatRequest
from agents.workspace_context import augment_input_with_workspace
from agents.graph_router import GraphRouteResult, select_graph
from agents.chat_graph import invoke_chat_graph, stream_chat_graph
from agents.sse_adapter import metadata_event
from core.llm_provider import get_current_model, get_provider_id
from services.memory_coordinator import augment_input_with_memory, get_memory_coordinator
from utils.logger import setup_logger
from utils.trace_store import append_trace_event, create_trace, finalize_trace, update_trace_metadata

logger = setup_logger("chat_service")

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# These fields name a collaborating agent. The main-chat stream must not carry them.
_AGENT_LABEL_KEYS = ("agent_id", "next_agent", "assistant", "completed_agents")
_ORCHESTRATION_EVENT_TYPES = frozenset({"assistant_selected", "decision", "agent_result"})


def _public_chat_event(event: dict[str, Any]) -> dict[str, Any] | None:
    """Drop orchestration labels before an event reaches the chat client."""
    if event.get("type") in _ORCHESTRATION_EVENT_TYPES:
        return None
    public = {key: value for key, value in event.items() if key not in _AGENT_LABEL_KEYS}
    if public.get("graph_id") not in (None, "", "chat"):
        public["graph_id"] = "chat"
    return public


def _graph_selected_event(route: GraphRouteResult) -> dict[str, Any]:
    return {
        "type": "graph_selected",
        "graph_id": "chat",
        "reason": route.reason,
        "confidence": route.confidence,
    }


def _resolve_chat_messages(req: ChatRequest) -> list[ChatMessage]:
    """Map legacy `input`-only requests to a single user message for ChatGraph."""
    if req.messages:
        return req.messages
    text = req.resolved_input()
    if text:
        return [ChatMessage(role="user", content=text)]
    return []


async def _memory_prefetch_events(
    user_text: str,
    preferences: Any,
    trace_id: str,
    session_id: str = "",
    priority_ids: list | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    events: list[dict[str, Any]] = []
    agent_input = user_text
    if not preferences.chat_memory_recall:
        return agent_input, events

    # Phase 3C: 从 companion state 读取 memory_tag_ids，作为 priority_ids 基础
    if priority_ids is None:
        try:
            from core.companion_state import get_companion_state
            companion = get_companion_state()
            priority_ids = companion.get("memory_tag_ids") or []
        except Exception:
            priority_ids = []

    memory_prefetch = await asyncio.to_thread(
        augment_input_with_memory, user_text,
        trace_id=trace_id,
        session_id=session_id or trace_id,
        priority_ids=priority_ids or None,
    )
    agent_input = str(memory_prefetch.get("input") or user_text)
    if memory_prefetch.get("hit_count"):
        ev = {
            "type": "memory_prefetch",
            "hit_count": memory_prefetch.get("hit_count"),
            "hit_ids": [hit.get("id") for hit in memory_prefetch.get("hits", [])],
        }
        update_trace_metadata(
            trace_id,
            {
                "memory_hit_count": ev["hit_count"],
                "memory_hit_ids": ev["hit_ids"],
            },
        )
        append_trace_event(trace_id, ev)
        events.append(ev)
    return agent_input, events


def _messages_for_harness_turn(req: ChatRequest, latest_user_text: str) -> list[ChatMessage]:
    """Keep history, and send the augmented latest user text into the one Harness turn."""
    messages = _resolve_chat_messages(req)
    if not messages or not latest_user_text:
        return messages
    updated = list(messages)
    for index in range(len(updated) - 1, -1, -1):
        if updated[index].role == "user":
            updated[index] = ChatMessage(role="user", content=latest_user_text)
            break
    return updated


async def _prepare_turn_text(req: ChatRequest, trace_id: str) -> tuple[str, list[dict[str, Any]]]:
    user_text = req.resolved_input()
    agent_input, mem_events = await _memory_prefetch_events(
        user_text,
        req.preferences,
        trace_id,
        session_id=req.thread_id or trace_id,
    )
    agent_input = augment_input_with_workspace(agent_input, req.workspace_context.to_state_dict())
    return agent_input, mem_events


async def stream_agent_chat(
    req: ChatRequest,
    *,
    api_key: str = "",
    trace_id: str,
) -> AsyncIterator[dict[str, Any]]:
    """One DeepSeek Harness turn. Tool bundle comes from the selected capability or keywords."""
    route = select_graph(req)
    provider = get_provider_id()
    model = get_current_model()
    user_text = req.resolved_input()

    meta = metadata_event(
        trace_id=trace_id,
        graph_id="chat",
        provider=provider,
        model=model,
        mode="chat",
        agent_id=None,
    )
    append_trace_event(trace_id, meta)
    yield meta

    selected = _graph_selected_event(route)
    append_trace_event(trace_id, selected)
    yield selected

    agent_input, mem_events = await _prepare_turn_text(req, trace_id)
    for ev in mem_events:
        yield ev

    append_trace_event(trace_id, {"type": "start", "input": user_text, "graph_id": "chat"})

    async for event in stream_chat_graph(
        messages=_messages_for_harness_turn(req, agent_input),
        preferences=req.preferences,
        agent_id=route.agent_id,
        api_key=api_key,
    ):
        public = _public_chat_event(event)
        if public is None:
            continue
        append_trace_event(trace_id, public)
        yield public


async def invoke_agent_chat(req: ChatRequest, *, api_key: str = "", trace_id: str = "") -> dict[str, Any]:
    route = select_graph(req)
    user_text = req.resolved_input()
    agent_input = user_text
    if req.preferences.chat_memory_recall:
        prefetch = await asyncio.to_thread(
            augment_input_with_memory,
            user_text,
            trace_id=trace_id or "",
            session_id=req.thread_id or trace_id or "",
        )
        agent_input = str(prefetch.get("input") or user_text)
    agent_input = augment_input_with_workspace(agent_input, req.workspace_context.to_state_dict())

    result = await invoke_chat_graph(
        messages=_messages_for_harness_turn(req, agent_input),
        preferences=req.preferences,
        agent_id=route.agent_id,
        api_key=api_key,
    )
    public = _public_chat_event(result) or {}
    public["graph_id"] = "chat"
    return public


def create_chat_trace(req: ChatRequest) -> str:
    return create_trace(
        "agent_chat",
        req.resolved_input(),
        metadata={
            "mode": req.mode,
            "graph_hint": req.graph_hint,
            "provider": get_provider_id(),
            "model": get_current_model(),
        },
    )


def after_chat_turn(req: ChatRequest, response: str, trace_id: str) -> None:
    get_memory_coordinator().after_turn(req.resolved_input(), response, trace_id=trace_id)
