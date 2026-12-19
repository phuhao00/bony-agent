"""Agent turns on DeepSeek Harness.

The Harness ``sdk`` profile owns the tool loop. This module only picks the
tool names for one turn, maps Harness notifications onto the UI SSE stream,
and surfaces provider errors. Tool schemas reach the model through the bony
MCP bridge. There is no local ReAct loop and no ChatOpenAI fallback.
"""

from __future__ import annotations

import asyncio
import queue
import time
from typing import Any, AsyncIterator, Iterable, List, Optional

from langchain_core.messages import AIMessage

from agents.preferences import preferences_to_augment_flags
from tools.memory_tools import save_memory, search_memory
from tools.rag_tools import search_knowledge_base
from tools.session_search_tools import search_past_sessions
from tools.skill_tools import skill_index_prompt_block, skill_view, skills_list
from utils.logger import setup_logger

logger = setup_logger("augmented_llm")

_LONG_RUNNING_AGENT_IDS = frozenset({
    "media_agent",
    "video_editor_agent",
    "opencut_agent",
    "long_video_agent",
    "image_edit_agent",
})


# Timeout layers, innermost first. Each must be shorter than the next:
#   tool's own budget (generate_image: tools.image_tools.DEEPSEEK_IMAGE_BUDGET_S = 180s)
#   < MCP_TOOL_CALL_TIMEOUT_S (dsh-mcp-client toolCallTimeoutMs, written into the MCP patch)
#   < TURN_TOOL_LIMIT_S (this module stops the turn when one tool call runs longer).
# While no tool is running, the turn stops after _agent_timeout() seconds without any
# Harness notification (model silent), not after a fixed wall-clock total.
MCP_TOOL_CALL_TIMEOUT_S = 600.0
TURN_TOOL_LIMIT_S = MCP_TOOL_CALL_TIMEOUT_S + 30.0
TURN_HARD_LIMIT_S = 1800.0


def _agent_timeout(agent_id: Optional[str], default: float = 75.0) -> float:
    """Seconds the model may stay silent (no notification, no running tool)."""
    return 600.0 if agent_id in _LONG_RUNNING_AGENT_IDS else default


class TurnTimeoutError(TimeoutError):
    """A Harness turn stopped by the watchdog. ``stage`` is ``tool`` or ``model``."""

    def __init__(self, message: str, *, stage: str, tool: str = "", seconds: float = 0.0):
        super().__init__(message)
        self.stage = stage
        self.tool = tool
        self.seconds = seconds


def tool_display_name(tool_name: str) -> str:
    from core.tool_activity import bare_tool_name

    bare = bare_tool_name(tool_name)
    try:
        import json
        from pathlib import Path

        root = Path(__file__).resolve().parents[2] / "web"
        key = json.loads((root / "lib" / "tool-activity.json").read_text(encoding="utf-8")).get(bare, {}).get("call", "")
        node: Any = json.loads((root / "messages" / "zh.json").read_text(encoding="utf-8"))
        for part in key.split("."):
            node = node.get(part) if isinstance(node, dict) else None
        if isinstance(node, str) and node.strip():
            return node.strip().removeprefix("正在").rstrip("…. ")
    except Exception:
        pass
    return bare


def _watchdog_verdict(
    *,
    now: float,
    started: float,
    last_activity: float,
    pending: dict,
    idle_limit: float,
    tool_limit: float = TURN_TOOL_LIMIT_S,
    hard_limit: float = TURN_HARD_LIMIT_S,
) -> Optional[TurnTimeoutError]:
    """Return the timeout to raise now, or None while the turn may keep running."""
    if pending:
        name, tool_started = min(pending.values(), key=lambda item: item[1])
        if now - tool_started > tool_limit:
            label = tool_display_name(name)
            return TurnTimeoutError(
                f"工具「{label}」运行超过 {int(tool_limit)} 秒仍未返回，本轮已停止。请稍后重试。",
                stage="tool",
                tool=name,
                seconds=now - tool_started,
            )
    elif now - last_activity > idle_limit:
        from core.llm_provider import get_current_model, get_provider_id, provider_label

        who = " / ".join(p for p in (provider_label(get_provider_id()), get_current_model()) if p)
        return TurnTimeoutError(
            f"对话模型 {who} 超过 {int(idle_limit)} 秒没有任何输出，本轮已停止。请检查网关是否可用后重试。",
            stage="model",
            seconds=now - last_activity,
        )
    if now - started > hard_limit:
        return TurnTimeoutError(
            f"本轮运行超过 {int(hard_limit)} 秒，已停止。",
            stage="turn",
            seconds=now - started,
        )
    return None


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
    """Apply preferences even to tools already included in a business bundle."""
    controlled = {t.name for t in (search_memory, save_memory, search_past_sessions, search_knowledge_base)}
    controlled.add("search_web")
    tools = [t for t in (extra_tools or []) if _tool_name(t) not in controlled]

    if with_skills:
        tools.extend([skills_list, skill_view])

    if with_memory:
        tools.extend([search_memory, save_memory, search_past_sessions])
    if with_rag:
        scope = knowledge_scope or {}
        if scope:
            # The MCP bridge pins the scope server-side; the model cannot widen it.
            tools.append(search_knowledge_base.model_copy(update={"metadata": {"knowledge_scope": scope}}))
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

    return _dedupe_tools(tools)


def resolve_tools_from_preferences(
    extra_tools: Optional[Iterable[Any]] = None,
    preferences: Optional[dict] = None,
) -> List[Any]:
    from agents.chat_request import ChatPreferences

    prefs = ChatPreferences.from_camel(preferences)
    flags = preferences_to_augment_flags(prefs)
    return resolve_augmented_tools(
        extra_tools,
        with_memory=flags["with_memory"] and prefs.chat_memory_enabled,
        with_rag=flags["with_rag"],
        with_web=flags["with_web"],
        knowledge_scope=flags.get("knowledge_scope"),
    )


def _append_tool_allowlist(system_prompt: str, tools: Optional[Iterable[Any]]) -> tuple[str, int]:
    """Harness supplies the qualified names and full schemas via tools/list."""
    count = len(list(tools or []))
    if count:
        system_prompt += (
            "\n只调用本轮已发现的工具，使用实际注册名。没有真实工具结果不得声称产物已生成或已发布。"
            "遇到 unknown tool、401、503、缺少凭据或媒体能力不可用时直接报告原错误，不重试。"
            "发布必须在独立审批流程中确认。"
        )
    return system_prompt, count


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


async def _ainvoke_dsh_agent(
    *,
    system_prompt: str,
    user_text: str,
    model: Optional[str],
    agent_id: Optional[str],
    session_id: Optional[str] = None,
    event_sink: Optional[queue.Queue] = None,
    tools: Optional[Iterable[Any]] = None,
    conversation_id: Optional[str] = None,
) -> dict:
    """Run one Harness agent turn on ``user_text``, which is this turn's input only.

    With ``conversation_id`` the turn continues that native session; the
    runtime supplies the history. Without it the turn runs on a fresh session.
    """
    from core.dsh_runtime import StreamTextTracker, ToolEventTracker, arun_agent_turn, mcp_public_tool_name

    tools = [t for t in _dedupe_tools(tools or []) if mcp_public_tool_name(_tool_name(t))]
    system_prompt, tool_count = _append_tool_allowlist(system_prompt, tools)
    scope = next(((getattr(t, "metadata", None) or {}).get("knowledge_scope")
                  for t in tools if _tool_name(t) == "search_knowledge_base"), None)
    user_text = (user_text or "").strip()

    names = [_tool_name(tool) for tool in tools or []]
    tracker = StreamTextTracker()
    tool_tracker = ToolEventTracker()
    terminal = {"text": ""}

    sink = event_sink
    activity = {"last": time.monotonic()}
    pending_tools: dict[str, tuple[str, float]] = {}

    def _on_notification(notification: Any) -> None:
        activity["last"] = time.monotonic()
        try:
            from tools.media_auth import user_visible_terminal_failure

            for ev in tool_tracker.feed(notification):
                key = str(ev.get("call_id") or ev.get("tool") or "")
                if ev.get("phase") == "call":
                    pending_tools[key] = (str(ev.get("tool") or ""), time.monotonic())
                else:
                    pending_tools.pop(key, None)
                if sink is not None:
                    sink.put_nowait({**ev, "agent_id": agent_id})
                if ev.get("phase") == "result" and not terminal["text"]:
                    locked = user_visible_terminal_failure(str(ev.get("content") or ""))
                    if locked:
                        terminal["text"] = locked
            if terminal["text"] or sink is None:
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

    idle_limit = _agent_timeout(agent_id)
    logger.info(
        "[dsh_agent] ▶ path=deepseek-harness profile=sdk agent_id=%s model=%s prompt_len=%d tools=%d "
        "idle_timeout=%.0fs tool_timeout=%.0fs",
        agent_id,
        model,
        len(user_text),
        tool_count,
        idle_limit,
        TURN_TOOL_LIMIT_S,
    )
    t0 = time.monotonic()
    activity["last"] = t0

    async def _run_once():
        from core.llm_provider import access_failure_from_result

        task = asyncio.ensure_future(
            arun_agent_turn(
                user_text,
                session_id=session_id,
                system_prompt=system_prompt,
                on_notification=_on_notification,
                tool_names=names,
                conversation_id=conversation_id,
                **({"knowledge_scope": scope} if scope else {}),
            )
        )
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=1.0)
                if done:
                    result = task.result()
                    break
                verdict = _watchdog_verdict(
                    now=time.monotonic(),
                    started=t0,
                    last_activity=activity["last"],
                    pending=dict(pending_tools),
                    idle_limit=idle_limit,
                )
                if verdict is not None:
                    logger.warning(
                        "[dsh_agent] ✖ agent_id=%s stage=%s tool=%s after %.1fs (turn %.1fs)",
                        agent_id, verdict.stage, verdict.tool or "-", verdict.seconds, time.monotonic() - t0,
                    )
                    raise verdict
        finally:
            if not task.done():
                task.cancel()
                try:
                    await task
                except BaseException:
                    pass
        failure = access_failure_from_result(result)
        if failure is not None:
            raise failure
        return result

    try:
        result = await _run_once()
    except TurnTimeoutError:
        raise
    except Exception as exc:
        from core.llm_provider import as_llm_access_error

        mapped = as_llm_access_error(exc)
        if mapped is not None and mapped is not exc:
            raise mapped from exc
        raise
    text = terminal["text"] or (getattr(result, "final_response", None) or "").strip()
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


async def stream_dsh_agent_events(
    *,
    system_prompt: str,
    user_text: str,
    agent_id: Optional[str] = None,
    model: Optional[str] = None,
    session_id: Optional[str] = None,
    tools: Optional[Iterable[Any]] = None,
    conversation_id: Optional[str] = None,
):
    """Async generator of SSE dicts while a DSH agent turn runs."""
    event_q: queue.Queue = queue.Queue()
    prompt = system_prompt

    async def _runner():
        try:
            result = await _ainvoke_dsh_agent(
                system_prompt=prompt,
                user_text=user_text,
                model=model,
                agent_id=agent_id,
                session_id=session_id,
                event_sink=event_q,
                tools=tools,
                conversation_id=conversation_id,
            )
            event_q.put(
                {
                    "type": "final",
                    "response": result.get("final_response") or "",
                }
            )
        except Exception as exc:
            from core.llm_provider import as_llm_access_error, scrub_secrets

            mapped = None if isinstance(exc, TurnTimeoutError) else as_llm_access_error(exc)
            detail = mapped.safe_message if mapped is not None else scrub_secrets(str(exc).strip() or type(exc).__name__)
            event_q.put(
                {
                    "type": "error",
                    "error": detail,
                    "detail": detail,
                    "agent_id": agent_id,
                    **(
                        {"stage": exc.stage, "tool": exc.tool}
                        if isinstance(exc, TurnTimeoutError)
                        else {}
                    ),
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
