"""Tests for main-chat tool routing. The chat path never starts an orchestrator."""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from agents.chat_request import ChatRequest
from agents.graph_router import select_graph
from agents.publish_routing import is_video_generation_publish_request
from agents.router import IntentRouter


def test_select_graph_poster_stays_on_chat_tools():
    req = ChatRequest(input="生成一张海报")
    route = select_graph(req)
    assert route.graph_id == "chat"
    assert route.agent_id == "media_agent"
    assert route.use_publish_pipeline is False


def test_select_graph_greeting_is_a_direct_session():
    req = ChatRequest(input="你好")
    route = select_graph(req)
    assert route.graph_id == "chat"
    assert route.agent_id is None
    assert route.reason == "direct_deepseek_session"


def test_select_graph_ignores_orchestrator_hint():
    req = ChatRequest(input="只回复 pong", graph_hint="orchestrator")
    route = select_graph(req)
    assert route.graph_id == "chat"
    assert route.agent_id is None
    assert route.reason == "direct_deepseek_session"


def test_select_graph_forced_agent():
    req = ChatRequest(input="写文案", agent_id="copywriter_agent")
    route = select_graph(req)
    assert route.graph_id == "chat"
    assert route.agent_id == "copywriter_agent"


def test_select_graph_planning_keywords_stay_on_chat():
    req = ChatRequest(input="请分步规划完整流程：调研、写稿、出图")
    route = select_graph(req)
    assert route.graph_id == "chat"
    assert route.use_publish_pipeline is False


def test_video_publish_does_not_enter_orchestrator():
    text = "生成视频并发布到哔哩哔哩"
    assert is_video_generation_publish_request(text)
    req = ChatRequest(input=text, mode="multi")
    route = select_graph(req)
    assert route.graph_id == "chat"
    assert route.use_publish_pipeline is False
    assert route.agent_id == "media_agent"


def test_selected_image_edit_capability_keeps_its_tools():
    """A selected capability pins the tool bundle, including when the text also asks for a new image."""
    cases = [
        "生成一张小红书风格的封面图",
        "画一张banner",
        "做张产品宣传图",
        "生成图片",
    ]
    for text in cases:
        req = ChatRequest(input=text, agent_id="image_edit_agent")
        route = select_graph(req)
        assert route.graph_id == "chat", text
        assert route.agent_id == "image_edit_agent"
        assert route.reason == "forced_agent_id"


def test_image_edit_forced_and_edit_input_keeps_chat():
    cases = [
        "帮我去掉这张图的水印",
        "把背景换成白色",
        "参考图重绘一下",
    ]
    for text in cases:
        req = ChatRequest(input=text, agent_id="image_edit_agent")
        route = select_graph(req)
        assert route.graph_id == "chat", text
        assert route.agent_id == "image_edit_agent"


def test_plain_and_keyword_routes_do_not_call_the_classification_model(monkeypatch):
    def _boom(*_args, **_kwargs):
        raise AssertionError("main chat must not call the classification model")

    monkeypatch.setattr(IntentRouter, "_llm_route", _boom)
    monkeypatch.setattr(IntentRouter, "route", _boom)

    plain = select_graph(ChatRequest(input="只回复 pong"))
    assert plain.graph_id == "chat"
    assert plain.agent_id is None

    poster = select_graph(ChatRequest(input="帮我画一张海报"))
    assert poster.graph_id == "chat"
    assert poster.agent_id == "media_agent"


def test_intent_router_generation_cover_to_media_agent():
    """Keyword cover requests still match the media tool bundle without a model call."""
    router = IntentRouter()

    async def _boom(_text: str):
        raise AssertionError("keyword cover request must not call the model")

    router._llm_route = _boom  # type: ignore[method-assign]
    result = asyncio.run(router.route("生成一张小红书风格的封面图"))
    assert result.agent_id == "media_agent", f"got {result}"
    assert result.confidence >= 0.9
