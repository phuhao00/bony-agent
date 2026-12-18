"""Main-chat tool routing.

Every main-chat turn is one DeepSeek Harness session (graph_id=chat).
A selected capability, or a keyword hit, only chooses which tool bundle
that session carries. This module does not start an orchestrator, a
supervisor, or a classification model.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from agents.chat_request import ChatRequest
from agents.router import IntentRouter
from core.assistant_intent_resolver import resolve_assistant_intent

GraphId = Literal["chat"]


@dataclass
class GraphRouteResult:
    graph_id: GraphId
    reason: str
    confidence: float = 0.9
    agent_id: str | None = None
    use_publish_pipeline: bool = False


def _keyword_tool_bundle(user_text: str) -> GraphRouteResult | None:
    """Pick a tool bundle from keywords. Never calls the classification model."""
    specialist = resolve_assistant_intent(user_text)
    if specialist is not None:
        return GraphRouteResult(
            graph_id="chat",
            reason=specialist.reason,
            confidence=specialist.confidence,
            agent_id=specialist.agent_id,
        )
    keyword = IntentRouter()._keyword_route(user_text)
    if keyword is None:
        return None
    return GraphRouteResult(
        graph_id="chat",
        reason=keyword.reason,
        confidence=keyword.confidence,
        agent_id=keyword.agent_id,
    )


def select_graph(req: ChatRequest) -> GraphRouteResult:
    """Route the main chat onto one Harness turn and a tool bundle.

    ``agent_id`` is an internal tool-bundle id. Callers must not show it
    as a collaborating agent. ``graph_hint`` values such as orchestrator
    or planning are ignored: this path does not leave the Harness turn.
    """
    if req.agent_id:
        return GraphRouteResult(
            graph_id="chat",
            reason="forced_agent_id",
            agent_id=req.agent_id,
        )

    user_text = req.resolved_input()
    if user_text:
        keyword_route = _keyword_tool_bundle(user_text)
        if keyword_route is not None:
            return keyword_route

    return GraphRouteResult(
        graph_id="chat",
        reason="direct_deepseek_session",
        agent_id=None,
    )
