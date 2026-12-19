"""FastAPI routes for the main chat. One request is one DeepSeek Harness turn."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from agents.chat_request import ChatMessage, ChatPreferences, ChatRequest, WorkspaceContext
from agents.chat_service import (
    after_chat_turn,
    create_chat_trace,
    invoke_agent_chat,
    stream_agent_chat,
)
from agents.sse_adapter import format_sse_event
from core.llm_provider import get_api_key, get_current_model, get_provider_id
from utils.logger import setup_logger
from utils.trace_store import append_trace_event, finalize_trace

logger = setup_logger("agent_chat_router")


def _exception_detail(exc: BaseException) -> str:
    """Return a human-readable, non-empty exception description for SSE/HTTP errors."""
    msg = str(exc).strip()
    class_name = type(exc).__name__
    if msg:
        return f"{class_name}: {msg}"
    if isinstance(exc, TimeoutError):
        return (
            "Agent execution timed out. "
            "The selected operation took too long — try again with a shorter request, "
            "or verify that the model/provider is responsive."
        )
    return f"{class_name}: an unexpected error occurred (no additional details available)."


def _llm_http_exception(exc: BaseException) -> Optional[HTTPException]:
    from core.llm_provider import as_llm_access_error

    mapped = as_llm_access_error(exc)
    if mapped is not None:
        return HTTPException(status_code=mapped.status_code, detail=mapped.safe_message)
    return None


def _attach_provider_notice(event: Dict[str, Any], notice: Optional[str]) -> tuple[Dict[str, Any], Optional[str]]:
    if not notice or event.get("type") != "final":
        return event, notice
    response = str(event.get("response") or "")
    updated = dict(event)
    updated["response"] = f"{notice}\n\n{response}".strip()
    return updated, None


def _public_error_detail(exc: BaseException) -> str:
    from core.llm_provider import scrub_secrets

    http_exc = _llm_http_exception(exc)
    if http_exc is not None:
        return str(http_exc.detail)
    return scrub_secrets(_exception_detail(exc))


def _record_trace_reflection(trace_id: str) -> None:
    if not trace_id:
        return
    try:
        from services.reflection_loop import reflect_trace

        reflect_trace(trace_id)
    except Exception as exc:
        logger.warning("Trace reflection skipped for %s: %s", trace_id, exc)


class AgentChatMessage(BaseModel):
    role: str
    content: str


class AgentChatRequestBody(BaseModel):
    messages: List[AgentChatMessage] = Field(default_factory=list)
    input: Optional[str] = None
    preferences: Optional[Dict[str, Any]] = None
    workspace_context: Optional[Dict[str, Any]] = None
    # Composer capability id. It only selects this turn's tool set.
    capability: Optional[str] = None
    # Deprecated alias of ``capability`` for older clients and saved settings.
    agent_id: Optional[str] = None
    # Conversation id. Turns with the same id continue one native Harness session.
    thread_id: Optional[str] = Field(default=None, max_length=200)
    stream: bool = True


def to_chat_request(body: AgentChatRequestBody) -> ChatRequest:
    return ChatRequest(
        messages=[ChatMessage(role=m.role, content=m.content) for m in body.messages],
        input=body.input,
        preferences=ChatPreferences.from_camel(body.preferences),
        workspace_context=WorkspaceContext.from_raw(body.workspace_context),
        capability=(body.capability or body.agent_id or None),
        thread_id=body.thread_id,
        stream=body.stream,
    )


async def api_agent_chat_invoke(body: AgentChatRequestBody) -> dict:
    from core.llm_provider import prepare_chat_provider

    req = to_chat_request(body)
    trace_id = create_chat_trace(req)
    try:
        notice = prepare_chat_provider()
        result = await invoke_agent_chat(req, api_key=get_api_key() or "", trace_id=trace_id)
        if notice:
            result["response"] = f"{notice}\n\n{str(result.get('response') or '')}".strip()
        finalize_trace(
            trace_id,
            status="completed",
            final_response=str(result.get("response") or ""),
        )
        _record_trace_reflection(trace_id)
        after_chat_turn(req, str(result.get("response") or ""), trace_id)
        result["provider"] = get_provider_id()
        result["model"] = get_current_model()
        result["trace_id"] = trace_id
        return result
    except Exception as exc:
        http_exc = _llm_http_exception(exc)
        detail = str(http_exc.detail) if http_exc is not None else _public_error_detail(exc)
        append_trace_event(trace_id, {"type": "error", "detail": detail})
        finalize_trace(trace_id, status="failed", error=detail)
        _record_trace_reflection(trace_id)
        if http_exc is not None:
            logger.warning("agent chat invoke rejected: %s", detail)
            raise http_exc from exc
        logger.error("agent chat invoke failed: %s", detail)
        raise HTTPException(status_code=500, detail=detail) from exc


async def api_agent_chat_stream(body: AgentChatRequestBody) -> StreamingResponse:
    from core.llm_provider import prepare_chat_provider

    try:
        notice = prepare_chat_provider()
    except Exception as exc:
        http_exc = _llm_http_exception(exc)
        if http_exc is not None:
            raise http_exc from exc
        raise

    req = to_chat_request(body)
    trace_id = create_chat_trace(req)
    api_key = get_api_key() or ""

    async def event_generator():
        nonlocal notice
        final_response = ""
        failed_detail = ""
        finalized = False
        try:
            async for event in stream_agent_chat(req, api_key=api_key, trace_id=trace_id):
                event, notice = _attach_provider_notice(event, notice)
                if event.get("type") == "final":
                    final_response = str(event.get("response") or "")
                    finalize_trace(trace_id, status="completed", final_response=final_response)
                    finalized = True
                elif event.get("type") == "error":
                    failed_detail = str(event.get("detail") or "")
                    finalize_trace(trace_id, status="failed", error=failed_detail)
                    finalized = True
                yield format_sse_event(event)
            if failed_detail:
                if not finalized:
                    finalize_trace(trace_id, status="failed", error=failed_detail)
                _record_trace_reflection(trace_id)
                yield format_sse_event({"type": "done"})
                return
            if not finalized:
                finalize_trace(trace_id, status="completed", final_response=final_response)
            _record_trace_reflection(trace_id)
            after_chat_turn(req, final_response, trace_id)
            yield format_sse_event({"type": "done"})
        except Exception as exc:
            http_exc = _llm_http_exception(exc)
            detail = str(http_exc.detail) if http_exc is not None else _public_error_detail(exc)
            append_trace_event(trace_id, {"type": "error", "detail": detail})
            finalize_trace(trace_id, status="failed", error=detail)
            _record_trace_reflection(trace_id)
            if http_exc is not None:
                logger.warning("agent chat stream rejected: %s", detail)
            else:
                logger.error("agent chat stream failed: %s", detail)
            yield format_sse_event({"type": "error", "detail": detail})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
