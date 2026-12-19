"""Main-chat service: one request is one DeepSeek Harness turn.

There is no router, supervisor, planner, or second agent. The only choice
made before the turn is which restricted tool set it carries
(``agents.chat_toolsets``).

A request with ``thread_id`` continues that conversation's native Harness
session (``core.dsh_runtime.DshConversationHosts``): only this turn's input
is sent, and the history lives in ``DSH_HOME/sessions``. Earlier entries in
``messages`` are not re-sent. A request without ``thread_id`` runs on a
fresh session. The trace records the Harness turn itself:

    turn_start -> [text] -> tool_call -> tool_result -> ... -> text -> turn_end

``text`` frames are coalesced per stretch of streamed tokens, so a trace file
is not rewritten once per token.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, AsyncIterator

from agents.chat_request import ChatRequest
from agents.chat_toolsets import TurnToolset, build_turn_toolset
from agents.sse_adapter import metadata_event
from agents.workspace_context import augment_input_with_workspace
from core.augmented_llm import stream_dsh_agent_events
from core.llm_provider import get_current_model, get_provider_id
from services.memory_coordinator import augment_input_with_memory, get_memory_coordinator
from utils.logger import setup_logger
from utils.trace_store import append_trace_event, create_trace, update_trace_metadata

logger = setup_logger("chat_service")

TRACE_KIND = "harness_turn"
_PREVIEW_LIMIT = 300


def _preview(value: Any, limit: int = _PREVIEW_LIMIT) -> str:
    text = str(value or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def conversation_id(req: ChatRequest) -> str | None:
    return (req.thread_id or "").strip() or None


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
        augment_input_with_memory,
        user_text,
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


async def _prepare_turn_text(req: ChatRequest, trace_id: str) -> tuple[str, list[dict[str, Any]]]:
    """This turn's input only: the latest user text plus this turn's memory and media context."""
    user_text = req.resolved_input()
    agent_input, mem_events = await _memory_prefetch_events(
        user_text,
        req.preferences,
        trace_id,
        session_id=req.thread_id or trace_id,
    )
    agent_input = augment_input_with_workspace(agent_input, req.workspace_context.to_state_dict())
    return agent_input, mem_events


def _recipe_event_from_tool_output(*, tool_name: str, content: str) -> dict[str, Any] | None:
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
    return {
        "type": "recipe_completed" if data.get("success", True) is not False else "recipe_failed",
        "tool_name": tool_name,
        "task_id": data.get("task_id"),
        "status": data.get("status"),
        "recipe_id": result.get("recipe_id") or data.get("recipe_id"),
        "recipe_name": result.get("recipe") or result.get("name"),
        "report": report if isinstance(report, str) else "",
        "error": data.get("error") or result.get("error"),
    }


def _tool_result_ok(content: str, tool_name: str = "") -> bool:
    del tool_name
    text = content or ""
    head = text.lstrip()[:12]
    if head.startswith("❌") or head.upper().startswith("ERROR"):
        return False
    from core.tool_activity import _MEDIA_FAILURE

    if _MEDIA_FAILURE.search(text):
        return False
    return True


class _TurnTrace:
    """Writes Harness turn events to the trace file."""

    def __init__(self, trace_id: str) -> None:
        self.trace_id = trace_id
        self.t0 = time.monotonic()
        self.text = ""
        self.tools_used: list[str] = []

    def _elapsed_ms(self) -> int:
        return int((time.monotonic() - self.t0) * 1000)

    def emit(self, event_type: str, **fields: Any) -> None:
        append_trace_event(
            self.trace_id,
            {"type": event_type, "t_ms": self._elapsed_ms(), **fields},
        )

    def add_text(self, piece: str) -> None:
        self.text += piece

    def flush_text(self) -> None:
        if self.text.strip():
            self.emit("text", chars=len(self.text), preview=_preview(self.text))
        self.text = ""

    def finish(self, status: str, **fields: Any) -> None:
        self.flush_text()
        self.emit("turn_end", status=status, duration_ms=self._elapsed_ms(), **fields)
        update_trace_metadata(
            self.trace_id,
            {"tools_used": self.tools_used, "duration_ms": self._elapsed_ms()},
        )


async def stream_agent_chat(
    req: ChatRequest,
    *,
    api_key: str = "",
    trace_id: str,
) -> AsyncIterator[dict[str, Any]]:
    """Run one Harness turn and yield SSE events for the main chat."""
    from core.dsh_runtime import MCP_PUBLIC_PREFIX
    from utils.a2ui_media import build_a2ui_media_lines

    provider = get_provider_id()
    model = get_current_model()
    user_text = req.resolved_input()
    if not user_text and not req.messages:
        yield {"type": "error", "detail": "No messages provided"}
        return

    toolset: TurnToolset = build_turn_toolset(req.capability, req.preferences, api_key=api_key)
    thread = conversation_id(req)
    update_trace_metadata(
        trace_id,
        {"capability": toolset.capability, "toolset": toolset.toolset_id, "tools": toolset.tool_names,
         "thread_id": thread},
    )
    yield metadata_event(trace_id=trace_id, provider=provider, model=model, capability=toolset.capability)

    agent_input, mem_events = await _prepare_turn_text(req, trace_id)
    for ev in mem_events:
        yield ev

    turn = _TurnTrace(trace_id)
    turn.emit(
        "turn_start",
        input=_preview(user_text),
        capability=toolset.capability,
        toolset=toolset.toolset_id,
        toolset_reason=toolset.reason,
        tools=toolset.tool_names,
        provider=provider,
        model=model,
    )

    full_text = ""
    media_lines: list[str] = []
    pending_calls: dict[str, str] = {}
    async for event in stream_dsh_agent_events(
        system_prompt=toolset.system_prompt,
        user_text=agent_input,
        agent_id=toolset.toolset_id,
        session_id=trace_id,
        tools=toolset.tools,
        conversation_id=thread,
    ):
        etype = event.get("type")
        if etype == "token":
            content = str(event.get("content") or "")
            full_text += content
            turn.add_text(content)
            yield {"type": "token", "content": content}
        elif etype == "tool":
            tool_name = str(event.get("tool") or "").removeprefix(MCP_PUBLIC_PREFIX)
            call_id = str(event.get("call_id") or "")
            content = str(event.get("content") or "")
            if event.get("phase") == "call":
                pending_calls[call_id or tool_name] = tool_name
                turn.flush_text()
                turn.emit("tool_call", tool=tool_name, call_id=call_id, arguments=_preview(content))
                if tool_name not in turn.tools_used:
                    turn.tools_used.append(tool_name)
                yield {"type": "tool_start", "tool_name": tool_name, "call_id": call_id}
                if tool_name.startswith("run_") and "_recipe" in tool_name:
                    yield {"type": "recipe_started", "tool_name": tool_name}
            else:
                pending_calls.pop(call_id or tool_name, None)
                ok = _tool_result_ok(content, tool_name)
                turn.emit(
                    "tool_result",
                    tool=tool_name,
                    call_id=call_id,
                    ok=ok,
                    preview=_preview(content),
                )
                recipe_event = _recipe_event_from_tool_output(tool_name=tool_name, content=content)
                if recipe_event:
                    yield recipe_event
                for line in build_a2ui_media_lines(content):
                    if line not in media_lines:
                        media_lines.append(line)
                    block = f"\n{line}\n"
                    full_text += block
                    yield {"type": "token", "content": block}
                yield {
                    "type": "tool_end",
                    "tool_name": tool_name,
                    "call_id": call_id,
                    "ok": ok,
                    "content": _preview(content, 600),
                }
        elif etype == "final":
            response = str(event.get("response") or full_text)
            try:
                from tools.image_tools import materialize_inline_images_in_text

                response, extra_media = materialize_inline_images_in_text(response)
                for line in extra_media:
                    if line not in media_lines:
                        media_lines.append(line)
            except Exception as mat_exc:
                logger.warning("inline image materialization skipped: %s", mat_exc)
            for line in media_lines:
                if line not in response:
                    response = f"{response.rstrip()}\n{line}" if response.strip() else line
            turn.finish("completed", chars=len(response))
            yield {"type": "final", "response": response or full_text}
            return
        elif etype == "error":
            detail = str(event.get("detail") or event.get("error") or "对话失败，没有返回具体原因。")
            stage = str(event.get("stage") or "")
            # Calls still open when the turn stops never get a Harness result: close them as failed.
            for call_id, tool_name in list(pending_calls.items()):
                turn.emit("tool_result", tool=tool_name, call_id=call_id, ok=False, preview=_preview(detail))
                yield {
                    "type": "tool_end",
                    "tool_name": tool_name,
                    "call_id": call_id,
                    "ok": False,
                    "content": _preview(detail, 600),
                }
            pending_calls.clear()
            turn.finish("failed", error=_preview(detail), **({"stage": stage} if stage else {}))
            append_trace_event(trace_id, {"type": "error", "detail": detail, **({"stage": stage} if stage else {})})
            yield {"type": "error", "detail": detail, **({"stage": stage} if stage else {})}
            return
        # Harness ``status`` frames are not part of the chat or the trace.

    if full_text:
        turn.finish("completed", chars=len(full_text))
        yield {"type": "final", "response": full_text}


async def invoke_agent_chat(req: ChatRequest, *, api_key: str = "", trace_id: str = "") -> dict[str, Any]:
    """Non-streaming Harness turn. Provider errors keep their HTTP status."""
    from core.augmented_llm import _ainvoke_dsh_agent

    user_text = req.resolved_input()
    toolset = build_turn_toolset(req.capability, req.preferences, api_key=api_key)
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

    turn = _TurnTrace(trace_id) if trace_id else None
    if turn:
        update_trace_metadata(
            trace_id,
            {"capability": toolset.capability, "toolset": toolset.toolset_id, "tools": toolset.tool_names},
        )
        turn.emit(
            "turn_start",
            input=_preview(user_text),
            capability=toolset.capability,
            toolset=toolset.toolset_id,
            toolset_reason=toolset.reason,
            tools=toolset.tool_names,
        )
    result = await _ainvoke_dsh_agent(
        system_prompt=toolset.system_prompt,
        user_text=agent_input,
        model=None,
        agent_id=toolset.toolset_id,
        session_id=trace_id or None,
        tools=toolset.tools,
        conversation_id=conversation_id(req),
    )
    content = str(result.get("final_response") or "")
    try:
        from tools.image_tools import materialize_inline_images_in_text

        content, extra_media = materialize_inline_images_in_text(content)
        for line in extra_media:
            if line not in content:
                content = f"{content.rstrip()}\n{line}" if content.strip() else line
    except Exception as mat_exc:
        logger.warning("inline image materialization skipped: %s", mat_exc)
    if turn:
        turn.finish("completed", chars=len(content))
    return {"response": content}


def create_chat_trace(req: ChatRequest) -> str:
    return create_trace(
        TRACE_KIND,
        req.resolved_input(),
        metadata={
            "provider": get_provider_id(),
            "model": get_current_model(),
            "capability": (req.capability or "").strip() or None,
        },
    )


def after_chat_turn(req: ChatRequest, response: str, trace_id: str) -> None:
    get_memory_coordinator().after_turn(req.resolved_input(), response, trace_id=trace_id)
