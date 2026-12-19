"""Timeout layers for Harness turns: tool budget < MCP tool timeout < turn tool limit."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from core.augmented_llm import (
    MCP_TOOL_CALL_TIMEOUT_S,
    TURN_TOOL_LIMIT_S,
    _LONG_RUNNING_AGENT_IDS,
    _agent_timeout,
    _watchdog_verdict,
    tool_display_name,
)


def test_media_agents_get_long_timeout():
    for agent_id in _LONG_RUNNING_AGENT_IDS:
        assert _agent_timeout(agent_id) == 600.0, agent_id


def test_unknown_agent_uses_default_timeout():
    assert _agent_timeout("creative_agent") == 75.0
    assert _agent_timeout(None) == 75.0
    assert _agent_timeout("") == 75.0


def test_custom_default_timeout():
    assert _agent_timeout("creative_agent", default=30.0) == 30.0
    assert _agent_timeout("media_agent", default=30.0) == 600.0


def test_budgets_nest_from_tool_to_turn():
    from tools.image_tools import DEEPSEEK_IMAGE_BUDGET_S

    assert DEEPSEEK_IMAGE_BUDGET_S < MCP_TOOL_CALL_TIMEOUT_S < TURN_TOOL_LIMIT_S


def test_mcp_patch_carries_the_tool_timeout(monkeypatch):
    from pathlib import Path

    import core.dsh_runtime as dsh_runtime

    home = Path(__file__).resolve().parents[1] / "storage" / "temp" / "test-dsh-home-mcp-timeout"
    monkeypatch.setattr(dsh_runtime, "dsh_home", lambda: home)
    try:
        text = dsh_runtime.write_mcp_patch("abc").read_text(encoding="utf-8")
        assert f"toolCallTimeoutMs: {int(MCP_TOOL_CALL_TIMEOUT_S * 1000)}" in text
    finally:
        import shutil

        shutil.rmtree(home, ignore_errors=True)


def test_running_tool_is_not_cut_by_the_idle_limit():
    # The 2026-12-19 failure: generate_image ran 72s and the turn died at a flat 75s.
    verdict = _watchdog_verdict(
        now=1075.0,
        started=1000.0,
        last_activity=1002.0,
        pending={"c1": ("mcp__bony__generate_image", 1002.0)},
        idle_limit=75.0,
    )
    assert verdict is None


def test_tool_over_its_limit_names_the_tool():
    verdict = _watchdog_verdict(
        now=1000.0 + TURN_TOOL_LIMIT_S + 5,
        started=1000.0,
        last_activity=1001.0,
        pending={"c1": ("mcp__bony__generate_image", 1001.0)},
        idle_limit=75.0,
    )
    assert verdict is not None and verdict.stage == "tool"
    assert "生成图片" in str(verdict)
    assert "TimeoutError" not in str(verdict)
    assert isinstance(verdict, TimeoutError)


def test_silent_model_is_reported_as_model_stage():
    verdict = _watchdog_verdict(
        now=1100.0, started=1000.0, last_activity=1010.0, pending={}, idle_limit=75.0
    )
    assert verdict is not None and verdict.stage == "model"
    assert "75 秒没有任何输出" in str(verdict)


def _tool_note(kind, call_id="c1"):
    data = {"name": "mcp__bony__generate_image", "callId": call_id, "arguments": "{}"}
    if kind == "tool/result":
        data = {"callId": call_id, "message": {"toolCallId": call_id, "content": [{"type": "text", "text": "ok"}]}}
    return {"method": "session.event", "payload": {"event": {"type": kind, "data": data}}}


def _run_turn(monkeypatch, fake_turn, idle):
    import asyncio

    import core.augmented_llm as augmented_llm
    import core.dsh_runtime as dsh_runtime

    monkeypatch.setattr(dsh_runtime, "arun_agent_turn", fake_turn)
    monkeypatch.setattr(augmented_llm, "_agent_timeout", lambda _agent_id: idle)
    return asyncio.run(
        augmented_llm._ainvoke_dsh_agent(
            system_prompt="s", user_text="画一只小狗", model=None, agent_id="creative_agent"
        )
    )


def test_turn_survives_a_tool_longer_than_the_idle_limit(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    async def fake_turn(_prompt, *, on_notification, **_kw):
        on_notification(_tool_note("tool/call"))
        await asyncio.sleep(2.2)
        on_notification(_tool_note("tool/result"))
        return SimpleNamespace(final_response="画好了", finish_reason="completed", events=[])

    out = _run_turn(monkeypatch, fake_turn, idle=0.5)
    assert out["final_response"] == "画好了"


def test_silent_turn_raises_model_stage_timeout(monkeypatch):
    import asyncio

    import pytest

    from core.augmented_llm import TurnTimeoutError

    async def fake_turn(_prompt, **_kw):
        await asyncio.sleep(5)

    with pytest.raises(TurnTimeoutError) as info:
        _run_turn(monkeypatch, fake_turn, idle=0.5)
    assert info.value.stage == "model"


def test_tool_display_name_uses_chat_activity_label():
    assert tool_display_name("mcp__bony__generate_image") == "生成图片"
    assert tool_display_name("not_a_known_tool") == "not_a_known_tool"
