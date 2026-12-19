"""A chat request carries one turn's input; history lives in the native Harness session."""

from __future__ import annotations

from agents.chat_request import ChatMessage, ChatRequest
from agents.chat_service import conversation_id


def test_turn_input_from_input_field():
    req = ChatRequest(input="帮我做竞品分析")
    assert req.resolved_input() == "帮我做竞品分析"


def test_turn_input_falls_back_to_latest_user_message():
    req = ChatRequest(
        messages=[
            ChatMessage(role="user", content="旧消息"),
            ChatMessage(role="assistant", content="旧回复"),
            ChatMessage(role="user", content="本轮消息"),
        ],
    )
    assert req.resolved_input() == "本轮消息"


def test_conversation_id_is_the_thread():
    assert conversation_id(ChatRequest(input="x", thread_id=" web-1 ")) == "web-1"
    assert conversation_id(ChatRequest(input="x", thread_id="  ")) is None
    assert conversation_id(ChatRequest(input="x")) is None
