"""Augmented agent execution — DeepSeek Harness by default.

Replaces LangGraph ``create_react_agent`` as the primary agent loop.
LangChain tools are exposed to DSH via the bony tools MCP server.
Emergency fallback: ``AI_RUNTIME=legacy`` restores the previous ReAct path.
"""

from __future__ import annotations

import asyncio
import contextvars
import queue
import time
from typing import Any, AsyncIterator, Iterable, List, Optional

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableLambda

from agents.base.message import AgentMessage
from agents.preferences import preferences_to_augment_flags
from core.llm_provider import get_api_key
from tools._envelope import safe_tool
from tools.memory_tools import save_memory, search_memory
from tools.rag_tools import search_knowledge_base
from tools.session_search_tools import search_past_sessions
from tools.skill_tools import skill_index_prompt_block, skill_view, skills_list
from utils.logger import setup_logger

logger = setup_logger("augmented_llm")

# LangGraph nodes block until they return. This sink lets the SSE reader
# yield Harness tool and token events while that node is still running.
_LIVE_SINK: contextvars.ContextVar[Optional[queue.Queue]] = contextvars.ContextVar(
    "dsh_live_event_sink",
    default=None,
)


_LONG_RUNNING_AGENT_IDS = frozenset({
    "media_agent",
    "video_editor_agent",
    "opencut_agent",
    "long_video_agent",
    "image_edit_agent",
})


def _agent_timeout(agent_id: Optional[str], default: float = 75.0) -> float:
    return 600.0 if agent_id in _LONG_RUNNING_AGENT_IDS else default


def _tool_name(tool: Any) -> str:
    return getattr(tool, "name", getattr(tool, "__name__", str(tool)))


def _dedupe_tools(tools: Iterable[Any]) -> List[Any]:
    unique_tools: List[Any] = []
    seen = set()
    for tool in tools:
        name = _tool_name(tool)
        if name in seen:
            continue
        seen.add(name)
        unique_tools.append(tool)
    return unique_tools


def augment_system_prompt(system_prompt: str, *, with_skills: bool = True) -> str:
    """Append compact skill index block (Hermes progressive disclosure)."""
    if not with_skills:
        return system_prompt
    block = skill_index_prompt_block()
    if not block:
        return system_prompt
    return f"{system_prompt.rstrip()}\n\n{block}\n"


def resolve_augmented_tools(
    extra_tools: Optional[Iterable[Any]] = None,
    *,
    with_memory: bool = True,
    with_rag: bool = True,
    with_history: bool = True,
    with_web: bool = True,
    with_skills: bool = True,
    knowledge_scope: Optional[dict[str, str]] = None,
) -> List[Any]:
    """Resolve LangChain tools for legacy path / MCP registration hints."""
    tools = list(extra_tools or [])

    if with_skills:
        tools.extend([skills_list, skill_view])

    if with_memory:
        tools.extend([search_memory, save_memory, search_past_sessions])
    if with_rag:
        scope = knowledge_scope or {}
        if scope.get("category") or scope.get("doc_id"):
            from langchain.tools import tool

            @tool
            def search_knowledge_base_scoped(query: str) -> str:
                """Search private knowledge base within the user's selected scope."""
                return search_knowledge_base.invoke(
                    {
                        "query": query,
                        "category": scope.get("category"),
                        "doc_id": scope.get("doc_id"),
                    }
                )

            tools.append(search_knowledge_base_scoped)
        else:
            tools.append(search_knowledge_base)

    if with_web:
        try:
            from tools.web_search_tools import search_web

            tools.append(search_web)
        except Exception:
            pass

    if with_history:
        logger.debug("with_history enabled, but history injection is not wired yet")

    return [safe_tool(tool) for tool in _dedupe_tools(tools)]


def resolve_tools_from_preferences(
    extra_tools: Optional[Iterable[Any]] = None,
    preferences: Optional[dict] = None,
) -> List[Any]:
    from agents.chat_request import ChatPreferences

    prefs = ChatPreferences(**preferences) if preferences else ChatPreferences()
    flags = preferences_to_augment_flags(prefs)
    return resolve_augmented_tools(
        extra_tools,
        with_memory=flags["with_memory"],
        with_rag=flags["with_rag"],
        with_web=flags["with_web"],
        knowledge_scope=flags.get("knowledge_scope"),
    )


def _append_tool_allowlist(system_prompt: str, tools: Optional[Iterable[Any]]) -> tuple[str, int]:
    """Tell the model the public MCP names. Raw names are not registered."""
    from core.dsh_runtime import mcp_public_tool_name

    names: list[str] = []
    seen = set()
    for tool in tools or []:
        public = mcp_public_tool_name(_tool_name(tool))
        if not public or public in seen:
            continue
        seen.add(public)
        names.append(public)
    if not names:
        return system_prompt, 0
    listing = ", ".join(names)
    prompt = (
        f"{system_prompt.rstrip()}\n\n"
        "[Allowed tools]\n"
        f"{listing}\n"
        "Call only these exact names. A raw name such as generate_image is not registered. "
        "If a call returns unknown tool, HTTP 401, 身份验证失败, or 密钥未配置, stop immediately. "
        "Show that error once. Do not describe an image or video instead, do not retry the same call, "
        "and do not search the repository."
    )
    return prompt, len(names)


def _messages_to_user_text(messages: list) -> str:
    parts: list[str] = []
    for msg in messages:
        content = getattr(msg, "content", None)
        if content is None and isinstance(msg, dict):
            content = msg.get("content")
        text = str(content or "").strip()
        if not text:
            continue
        role = getattr(msg, "type", None) or getattr(msg, "role", None)
        if isinstance(msg, dict):
            role = msg.get("type") or msg.get("role") or role
        role_s = str(role or "user").lower()
        if role_s in {"human", "user"}:
            parts.append(text)
        elif role_s in {"ai", "assistant"}:
            parts.append(f"Assistant previously: {text}")
        elif role_s == "system":
            parts.append(f"(context) {text}")
        else:
            parts.append(text)
    return "\n\n".join(parts).strip()


def _notification_to_sse_events(notification: Any, agent_id: Optional[str] = None) -> list[dict]:
    """Map DSH status notifications to bony SSE dicts.

    Tool call and result frames are owned by ``ToolEventTracker``, which reads
    the harness ``callId`` / ``message.content`` shape.
    """
    events: list[dict] = []
    try:
        method = getattr(notification, "method", None) or (
            notification.get("method") if isinstance(notification, dict) else None
        )
        payload = getattr(notification, "payload", None) or (
            notification.get("payload") if isinstance(notification, dict) else {}
        )
        if not isinstance(payload, dict):
            return events
        if method == "session.status":
            events.append(
                {
                    "type": "status",
                    "status": payload.get("status"),
                    "agent_id": agent_id,
                }
            )
    except Exception as exc:
        logger.debug("[dsh] notification map failed: %s", exc)
    return events


def _use_legacy_react() -> bool:
    import os

    from core.dsh_runtime import use_dsh

    return (os.getenv("AI_RUNTIME") or "dsh").strip().lower() == "legacy" or not use_dsh()


def _build_react_agent(system_prompt: str, tools: List[Any], model: Optional[str], *, streaming: bool):
    """Legacy LangGraph ReAct path (AI_RUNTIME=legacy only)."""
    from langgraph.prebuilt import create_react_agent

    from core.llm_provider import get_chat_llm

    current_api_key = get_api_key()
    target_model = model if model and model != "glm-4-plus" else None
    tool_names = [_tool_name(t) for t in tools]
    logger.info(
        "[build_react_agent:legacy] model=%s streaming=%s tools=%s",
        target_model or "<provider_default>",
        streaming,
        tool_names,
    )
    t0 = time.monotonic()
    # Force legacy ChatOpenAI inside this branch
    import os

    prev = os.environ.get("AI_RUNTIME")
    os.environ["AI_RUNTIME"] = "legacy"
    try:
        llm = get_chat_llm(
            temperature=0.7,
            streaming=streaming,
            api_key=current_api_key,
            model=target_model,
        )
    finally:
        if prev is None:
            os.environ.pop("AI_RUNTIME", None)
        else:
            os.environ["AI_RUNTIME"] = prev
    agent = create_react_agent(llm, tools, prompt=system_prompt)
    logger.debug(
        "[build_react_agent:legacy] compiled in %.3fs | prompt_len=%d chars",
        time.monotonic() - t0,
        len(system_prompt),
    )
    return agent


async def _ainvoke_dsh_agent(
    *,
    system_prompt: str,
    input_state: Any,
    model: Optional[str],
    agent_id: Optional[str],
    session_id: Optional[str] = None,
    event_sink: Optional[queue.Queue] = None,
    tools: Optional[Iterable[Any]] = None,
) -> dict:
    from core.dsh_runtime import arun_agent_turn

    system_prompt, tool_count = _append_tool_allowlist(system_prompt, tools)
    msgs = input_state.get("messages", []) if isinstance(input_state, dict) else []
    user_text = _messages_to_user_text(msgs)
    if not user_text and isinstance(input_state, dict):
        user_text = str(input_state.get("input") or input_state.get("query") or "").strip()
    if not user_text:
        user_text = str(input_state)

    from core.dsh_runtime import StreamTextTracker, ToolEventTracker

    names = [_tool_name(tool) for tool in tools or []]
    tracker = StreamTextTracker()
    tool_tracker = ToolEventTracker()
    terminal = {"text": ""}

    sink = event_sink if event_sink is not None else _LIVE_SINK.get()

    def _on_notification(notification: Any) -> None:
        if sink is None:
            return
        try:
            from tools.media_auth import user_visible_terminal_failure

            for ev in tool_tracker.feed(notification):
                sink.put_nowait({**ev, "agent_id": agent_id})
                if ev.get("phase") == "result" and not terminal["text"]:
                    locked = user_visible_terminal_failure(str(ev.get("content") or ""))
                    if locked:
                        terminal["text"] = locked
            if terminal["text"]:
                return
            for piece in tracker.feed(notification):
                sink.put_nowait(
                    {"type": "token", "content": piece, "agent_id": agent_id}
                )
            for ev in _notification_to_sse_events(notification, agent_id=agent_id):
                if ev.get("type") == "token":
                    continue
                sink.put_nowait(ev)
        except Exception:
            pass

    timeout = _agent_timeout(agent_id)
    logger.info(
        "[dsh_agent] ▶ path=deepseek-harness profile=sdk agent_id=%s model=%s prompt_len=%d tools=%d timeout=%.0fs",
        agent_id,
        model,
        len(user_text),
        tool_count,
        timeout,
    )
    t0 = time.monotonic()

    async def _run_once():
        from core.llm_provider import access_failure_from_result

        result = await asyncio.wait_for(
            arun_agent_turn(
                user_text,
                session_id=session_id or (f"{agent_id or 'agent'}-{int(time.time())}"),
                system_prompt=system_prompt,
                on_notification=_on_notification,
                tool_names=names,
            ),
            timeout=timeout,
        )
        failure = access_failure_from_result(result)
        if failure is not None:
            raise failure
        return result

    notice = ""
    try:
        result = await _run_once()
    except Exception as exc:
        from core.llm_provider import LLMAccessError, as_llm_access_error, recover_from_access_error

        access_exc = exc if isinstance(exc, LLMAccessError) else as_llm_access_error(exc)
        if access_exc is None:
            raise
        notice = recover_from_access_error(access_exc) or ""
        if not notice:
            raise access_exc from exc
        try:
            result = await _run_once()
        except Exception as second:
            second_access = second if isinstance(second, LLMAccessError) else as_llm_access_error(second)
            if second_access is None:
                raise
            raise LLMAccessError(
                second_access.status_code,
                f"{notice}\n{second_access.safe_message}",
            ) from second
    text = terminal["text"] or (getattr(result, "final_response", None) or "").strip()
    if notice and not terminal["text"]:
        text = f"{notice}\n\n{text}".strip()
    logger.info(
        "[dsh_agent] ✔ agent_id=%s in %.3fs len=%d finish=%s",
        agent_id,
        time.monotonic() - t0,
        len(text),
        getattr(result, "finish_reason", None),
    )
    return {
        "messages": [AIMessage(content=text)],
        "dsh_result": result,
        "final_response": text,
    }


def build_augmented_executor(
    *,
    system_prompt: str,
    extra_tools: Optional[Iterable[Any]] = None,
    model: Optional[str] = None,
    with_memory: bool = True,
    with_rag: bool = True,
    with_history: bool = True,
    with_skills: bool = True,
    agent_id: Optional[str] = None,
) -> RunnableLambda:
    tools = resolve_augmented_tools(
        extra_tools,
        with_memory=with_memory,
        with_rag=with_rag,
        with_history=with_history,
        with_skills=with_skills,
    )
    prompt = augment_system_prompt(system_prompt, with_skills=with_skills)

    async def run_augmented_agent(input_state):
        msgs = input_state.get("messages", []) if isinstance(input_state, dict) else []
        logger.info("[executor] invoking | msg_count=%d runtime=%s", len(msgs), "legacy" if _use_legacy_react() else "dsh")
        t0 = time.monotonic()
        if _use_legacy_react():
            agent = _build_react_agent(prompt, tools, model, streaming=True)
            timeout = _agent_timeout(agent_id)
            result = await asyncio.wait_for(agent.ainvoke(input_state), timeout=timeout)
        else:
            result = await _ainvoke_dsh_agent(
                system_prompt=prompt,
                input_state=input_state,
                model=model,
                agent_id=agent_id,
                tools=tools,
            )
        elapsed = time.monotonic() - t0
        out_msgs = result.get("messages", []) if isinstance(result, dict) else []
        last_content = str(getattr(out_msgs[-1], "content", "")) if out_msgs else ""
        logger.info(
            "[executor] done in %.3fs | response_len=%d chars | preview=%.80r",
            elapsed, len(last_content), last_content,
        )
        return result

    return RunnableLambda(run_augmented_agent)


def build_preferences_augmented_node(
    *,
    agent_id: str,
    system_prompt: str,
    extra_tools: Optional[Iterable[Any]] = None,
    model: Optional[str] = None,
    with_memory: bool = True,
    with_rag: bool = True,
    with_history: bool = True,
):
    """Worker node that resolves tools from state['preferences'] (cached per prefs key)."""
    import json

    compiled_cache: dict[str, Any] = {}
    prompt = augment_system_prompt(system_prompt, with_skills=True)

    def _cache_key(prefs: dict) -> str:
        return json.dumps(prefs or {}, sort_keys=True, default=str)

    def _get_compiled(prefs: dict):
        key = _cache_key(prefs)
        if key not in compiled_cache:
            tools = resolve_tools_from_preferences(extra_tools, prefs or None)
            compiled_cache[key] = _build_react_agent(prompt, tools, model, streaming=False)
        return compiled_cache[key]

    if _use_legacy_react():
        _get_compiled({})

    async def _node_fn(state: dict) -> dict:
        messages = state.get("messages", [])
        prefs = state.get("preferences") or {}
        logger.info(
            "[node:%s] ▶ start | msg_count=%d | prefs_keys=%s",
            agent_id,
            len(messages),
            list(prefs.keys()),
        )
        t0 = time.monotonic()
        timeout = _agent_timeout(agent_id)
        if _use_legacy_react():
            compiled_agent = _get_compiled(prefs)
            result = await asyncio.wait_for(
                compiled_agent.ainvoke({"messages": messages}),
                timeout=timeout,
            )
            response_content = result["messages"][-1].content if result.get("messages") else ""
        else:
            # Preferences narrow this agent's MCP allowlist. The bridge filters
            # tools/list and tools/call to those names.
            prefs_note = ""
            if prefs:
                prefs_note = f"\n\n[User preferences]\n{json.dumps(prefs, ensure_ascii=False)}"
            tools = resolve_tools_from_preferences(extra_tools, prefs or None)
            result = await asyncio.wait_for(
                _ainvoke_dsh_agent(
                    system_prompt=prompt + prefs_note,
                    input_state={"messages": messages, "preferences": prefs},
                    model=model,
                    agent_id=agent_id,
                    tools=tools,
                ),
                timeout=timeout,
            )
            response_content = result.get("final_response") or (
                result["messages"][-1].content if result.get("messages") else ""
            )
        elapsed = time.monotonic() - t0
        logger.info(
            "[node:%s] ✔ done in %.3fs | response_len=%d",
            agent_id,
            elapsed,
            len(str(response_content)),
        )
        msg = AgentMessage(sender=agent_id, content=response_content)
        return {
            "messages": [msg.to_langchain_message()],
            "completed_agents": [agent_id],
        }

    return _node_fn


def build_augmented_node(
    *,
    agent_id: str,
    system_prompt: str,
    extra_tools: Optional[Iterable[Any]] = None,
    model: Optional[str] = None,
    with_memory: bool = True,
    with_rag: bool = True,
    with_history: bool = True,
    with_skills: bool = True,
):
    tools = resolve_augmented_tools(
        extra_tools,
        with_memory=with_memory,
        with_rag=with_rag,
        with_history=with_history,
        with_skills=with_skills,
    )
    prompt = augment_system_prompt(system_prompt, with_skills=with_skills)
    compiled_agent = None
    if _use_legacy_react():
        t_compile = time.monotonic()
        compiled_agent = _build_react_agent(prompt, tools, model, streaming=False)
        logger.info(
            "[node:%s] pre-compiled legacy react in %.3fs | tools=%s",
            agent_id,
            time.monotonic() - t_compile,
            [_tool_name(t) for t in tools],
        )
    else:
        logger.info(
            "[node:%s] DSH executor ready | hint_tools=%s",
            agent_id,
            [_tool_name(t) for t in tools],
        )

    async def _node_fn(state: dict) -> dict:
        messages = state.get("messages", [])
        logger.info(
            "[node:%s] ▶ start | msg_count=%d | last_human=%.60r",
            agent_id,
            len(messages),
            str(getattr(messages[-1], "content", ""))[:60] if messages else "",
        )
        t0 = time.monotonic()
        timeout = _agent_timeout(agent_id)
        if compiled_agent is not None:
            result = await asyncio.wait_for(
                compiled_agent.ainvoke({"messages": messages}),
                timeout=timeout,
            )
            response_content = result["messages"][-1].content if result.get("messages") else ""
        else:
            result = await asyncio.wait_for(
                _ainvoke_dsh_agent(
                    system_prompt=prompt,
                    input_state={"messages": messages},
                    model=model,
                    agent_id=agent_id,
                    tools=tools,
                ),
                timeout=timeout,
            )
            response_content = result.get("final_response") or (
                result["messages"][-1].content if result.get("messages") else ""
            )
        elapsed = time.monotonic() - t0
        logger.info(
            "[node:%s] ✔ done in %.3fs | response_len=%d chars | preview=%.80r",
            agent_id,
            elapsed,
            len(str(response_content)),
            str(response_content)[:80],
        )
        msg = AgentMessage(sender=agent_id, content=response_content)
        return {
            "messages": [msg.to_langchain_message()],
            "completed_agents": [agent_id],
        }

    return _node_fn


def expand_live_sse_event(event: dict) -> list[dict]:
    """Keep the tool frame, and surface image/video lines in the same beat."""
    if not isinstance(event, dict):
        return []
    if event.get("type") != "tool" or event.get("phase") != "result":
        return [event]
    from utils.a2ui_media import build_a2ui_media_lines

    frames = [event]
    content = str(event.get("content") or "")
    agent_id = event.get("agent_id")
    for line in build_a2ui_media_lines(content):
        frames.append({"type": "token", "content": f"\n{line}\n", "agent_id": agent_id})
    return frames


async def iter_with_live_events(source: AsyncIterator[Any]):
    """Yield ``("live", event)`` as Harness notifies, then ``("update", chunk)``."""
    raw: queue.Queue = queue.Queue()
    token = _LIVE_SINK.set(raw)

    async def _produce() -> None:
        try:
            async for item in source:
                raw.put(("update", item))
        except BaseException as exc:
            raw.put(("failure", exc))
        finally:
            raw.put(("end", None))

    task = asyncio.create_task(_produce())
    try:
        while True:
            try:
                item = await asyncio.to_thread(raw.get, True, 0.2)
            except queue.Empty:
                if task.done() and raw.empty():
                    break
                continue
            if isinstance(item, dict):
                yield "live", item
                continue
            if not isinstance(item, tuple) or not item:
                continue
            kind = item[0]
            if kind == "end":
                break
            if kind == "failure":
                raise item[1]
            if kind == "update":
                yield "update", item[1]
    finally:
        _LIVE_SINK.reset(token)
        if not task.done():
            task.cancel()
            try:
                await task
            except Exception:
                pass


async def stream_dsh_agent_events(
    *,
    system_prompt: str,
    user_text: str,
    agent_id: Optional[str] = None,
    model: Optional[str] = None,
    session_id: Optional[str] = None,
    tools: Optional[Iterable[Any]] = None,
):
    """Async generator of SSE dicts while a DSH agent turn runs."""
    event_q: queue.Queue = queue.Queue()
    prompt = augment_system_prompt(system_prompt, with_skills=True)

    async def _runner():
        try:
            result = await _ainvoke_dsh_agent(
                system_prompt=prompt,
                input_state={"messages": [HumanMessage(content=user_text)]},
                model=model,
                agent_id=agent_id,
                session_id=session_id,
                event_sink=event_q,
                tools=tools,
            )
            event_q.put(
                {
                    "type": "final",
                    "response": result.get("final_response") or "",
                    "completed_agents": [agent_id] if agent_id else [],
                    "agent_id": agent_id,
                }
            )
        except Exception as exc:
            from core.llm_provider import as_llm_access_error, scrub_secrets

            mapped = as_llm_access_error(exc)
            detail = mapped.safe_message if mapped is not None else scrub_secrets(str(exc).strip() or type(exc).__name__)
            event_q.put(
                {
                    "type": "error",
                    "error": detail,
                    "detail": detail,
                    "agent_id": agent_id,
                }
            )
        finally:
            event_q.put(None)

    task = asyncio.create_task(_runner())
    try:
        while True:
            try:
                item = await asyncio.to_thread(event_q.get, True, 0.25)
            except queue.Empty:
                if task.done() and event_q.empty():
                    break
                continue
            if item is None:
                break
            yield item
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except Exception:
                pass
