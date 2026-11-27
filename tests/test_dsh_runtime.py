"""Unit tests for DeepSeek Harness AI runtime bridge."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))
VENDOR = Path(__file__).resolve().parents[1] / "vendor" / "deepseek-harness-sdk"
if VENDOR.is_dir():
    sys.path.insert(0, str(VENDOR))


@pytest.fixture(autouse=True)
def _force_dsh_env(monkeypatch):
    monkeypatch.setenv("AI_RUNTIME", "dsh")
    yield


def test_messages_to_prompt_splits_system():
    from core.dsh_chat_model import messages_to_prompt

    system, user = messages_to_prompt(
        [SystemMessage(content="Be brief."), HumanMessage(content="Hello")]
    )
    assert system == "Be brief."
    assert user == "Hello"


def test_dsh_chat_model_generate(monkeypatch):
    from core.dsh_chat_model import DshChatModel

    monkeypatch.setattr(
        "core.dsh_runtime.run_completion",
        lambda prompt, session_id=None, cwd=None, system_prompt=None: f"echo:{prompt}",
    )
    model = DshChatModel(model_name="deepseek-chat")
    result = model.invoke([HumanMessage(content="ping")])
    assert "echo:ping" in result.content


def test_get_chat_llm_returns_dsh_by_default(monkeypatch):
    monkeypatch.setenv("AI_RUNTIME", "dsh")
    from core.llm_provider import get_chat_llm

    with patch("core.dsh_chat_model.build_dsh_chat_model") as mock_build:
        mock_build.return_value = MagicMock(name="DshChatModel")
        llm = get_chat_llm(temperature=0.1)
        mock_build.assert_called_once()
        assert llm is mock_build.return_value


def test_get_chat_llm_does_not_silently_fall_back(monkeypatch):
    monkeypatch.setenv("AI_RUNTIME", "dsh")
    from core.llm_provider import get_chat_llm

    with patch("core.dsh_chat_model.build_dsh_chat_model", side_effect=RuntimeError("dsh unavailable")):
        with pytest.raises(RuntimeError, match="dsh unavailable"):
            get_chat_llm(temperature=0.1)


def test_augmented_executor_enters_dsh(monkeypatch):
    monkeypatch.setenv("AI_RUNTIME", "dsh")
    import asyncio

    from langchain_core.messages import HumanMessage

    class _Tool:
        name = "generate_image"
        description = "Generate an image"

    tool = _Tool()
    seen: dict = {}

    class _Result:
        final_response = "pong"
        finish_reason = "stop"

    async def _fake_turn(*args, **kwargs):
        seen["system_prompt"] = kwargs.get("system_prompt")
        seen["called"] = True
        return _Result()

    def _boom(*args, **kwargs):
        raise AssertionError("create_react_agent must not run when AI_RUNTIME=dsh")

    monkeypatch.setattr("core.dsh_runtime.arun_agent_turn", _fake_turn)
    monkeypatch.setattr("core.augmented_llm.safe_tool", lambda item: item)
    monkeypatch.setattr("langgraph.prebuilt.create_react_agent", _boom)

    from core.augmented_llm import build_augmented_executor

    executor = build_augmented_executor(
        system_prompt="You are the media agent. Keep this role.",
        extra_tools=[tool],
        with_memory=False,
        with_rag=False,
        with_history=False,
        with_skills=False,
        agent_id="media_agent",
    )
    result = asyncio.run(executor.ainvoke({"messages": [HumanMessage(content="ping")]}))
    assert seen.get("called") is True
    assert "You are the media agent. Keep this role." in seen["system_prompt"]
    assert "generate_image" in seen["system_prompt"]
    assert result["final_response"] == "pong"


def test_planning_executor_enters_dsh(monkeypatch):
    monkeypatch.setenv("AI_RUNTIME", "dsh")
    import asyncio

    seen: dict = {}

    async def _fake_turn(**kwargs):
        seen["agent_id"] = kwargs.get("agent_id")
        seen["tools"] = list(kwargs.get("tools") or [])
        return {"final_response": "step-ok", "messages": []}

    def _boom(*args, **kwargs):
        raise AssertionError("planning executor must not use create_react_agent")

    monkeypatch.setattr("core.augmented_llm._ainvoke_dsh_agent", _fake_turn)
    monkeypatch.setattr("langgraph.prebuilt.create_react_agent", _boom)

    from agents.planning_bot import get_step_executor_node

    step = get_step_executor_node("test-key")
    result = asyncio.run(step({"input": "x", "plan": ["draw one image"], "past_steps": [], "response": ""}))
    assert seen["agent_id"] == "planning_executor"
    assert any(getattr(tool, "name", "") == "generate_image" for tool in seen["tools"])
    assert result["past_steps"][0][1] == "step-ok"
    assert result["plan"] == []


def test_get_chat_llm_legacy(monkeypatch):
    monkeypatch.setenv("AI_RUNTIME", "legacy")
    monkeypatch.setenv("LLM_PROVIDER", "alibaba")
    monkeypatch.setenv("ALIBABA_API_KEY", "sk-legacy-test-key")
    from core.llm_provider import get_chat_llm

    with patch("langchain_openai.ChatOpenAI") as mock_chat:
        mock_chat.return_value = MagicMock(name="ChatOpenAI")
        llm = get_chat_llm(temperature=0.2)
        mock_chat.assert_called_once()
        assert llm is mock_chat.return_value


def test_provider_patch_uses_shipped_llm_pi_ai(monkeypatch, tmp_path):
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    monkeypatch.setenv("LLM_PROVIDER", "zhipu")
    monkeypatch.setenv("LLM_MODEL", "glm-4-flash")
    from core.dsh_runtime import write_provider_patch

    minimal = write_provider_patch("sdk-minimal").read_text(encoding="utf-8")
    assert "bony-llm-pi-ai" not in minimal
    assert "- insert:" in minimal
    assert "id: llm-pi-ai" in minimal
    assert "name: '@deepseek-ai/dsh-llm-pi-ai'" in minimal
    assert "bony-zhipu:" in minimal
    assert "apiKeyEnv: ZHIPUAI_API_KEY" in minimal
    assert "glm-4-flash" in minimal

    sdk = write_provider_patch("sdk").read_text(encoding="utf-8")
    assert "- insert:" not in sdk
    assert sdk.startswith("# ") or "- id: llm-pi-ai" in sdk
    assert "- id: llm-pi-ai\n" in sdk
    assert "bony-zhipu:" in sdk
    assert "bony-llm-pi-ai" not in sdk


def test_provider_patch_freellm_reuses_llm_pi_ai(monkeypatch, tmp_path):
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    monkeypatch.setenv("LLM_PROVIDER", "freellm")
    monkeypatch.setenv("LLM_MODEL", "qwen3.8-27b")
    monkeypatch.delenv("FREELLM_BASE_URL", raising=False)
    from core.dsh_runtime import write_provider_patch
    from core.llm_provider import PROVIDERS

    freellm_models = PROVIDERS["freellm"].available_models
    assert PROVIDERS["freellm"].default_model == "qwen3.8-27b"
    assert "qwen3.8-27b" in freellm_models
    assert "auto" in freellm_models
    assert "gpt-oss-120b" not in freellm_models
    assert "auto:fast" not in freellm_models

    minimal = write_provider_patch("sdk-minimal").read_text(encoding="utf-8")
    assert minimal.count("id: llm-pi-ai") == 1
    assert "- insert:" in minimal
    assert "bony-freellm:" in minimal
    assert "apiKeyEnv: FREELLM_API_KEY" in minimal
    assert "http://127.0.0.1:3001/v1" in minimal
    assert "qwen3.8-27b" in minimal
    assert "nemotron-3-ultra-550b" in minimal
    assert "bony-llm-pi-ai" not in minimal

    sdk = write_provider_patch("sdk").read_text(encoding="utf-8")
    assert "- insert:" not in sdk
    assert sdk.count("id: llm-pi-ai") == 1
    assert "bony-freellm:" in sdk


# Live chat catalogs. Retired ids stay out. OpenRouter keeps the single id "openrouter".
_CHAT_PROVIDERS = {
    "alibaba": {
        "env": "ALIBABA_API_KEY",
        "base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default": "qwen3.7-plus",
        "count": 18,
        "absent": ("qwen-turbo", "qwen2.5-72b-instruct"),
    },
    "zhipu": {
        "env": "ZHIPUAI_API_KEY",
        "base": "https://open.bigmodel.cn/api/paas/v4",
        "default": "glm-5.3",
        "count": 10,
        "absent": ("glm-4-plus", "glm-3-turbo", "glm-4"),
    },
    "deepseek": {
        "env": "DEEPSEEK_API_KEY",
        "base": "https://api.deepseek.com/v1",
        "default": "deepseek-flash",
        "count": 2,
        "absent": ("deepseek-chat", "deepseek-reasoner", "deepseek-v3.2"),
    },
    "bytedance": {
        "env": "ARK_API_KEY",
        "base": "https://ark.cn-beijing.volces.com/api/v3",
        "default": "doubao-seed-2-1-pro-260915",
        "count": 7,
        "absent": ("doubao-1.5-pro-32k", "doubao-pro-32k"),
    },
    "kuaishou": {
        "env": "KUAISHOU_API_KEY",
        "base": "https://wanqing.streamlakeapi.com/api/gateway/v1/endpoints",
        "default": "KAT-Coder-Pro-V2.5",
        "count": 3,
        "absent": ("kling-v1", "kling-v2"),
    },
    "openrouter": {
        "env": "OPENROUTER_API_KEY",
        "base": "https://openrouter.ai/api/v1",
        "default": "deepseek/deepseek-v4.1-flash-1017",
        "count": 15,
        "absent": (
            "google/gemini-3-pro-preview",
            "google/imagen-3.0-generate-001",
            "anthropic/claude-3.5-sonnet",
            "openrouter/auto",
        ),
    },
    "minimax": {
        "env": "MINIMAX_API_KEY",
        "base": "https://api.minimaxi.com/v1",
        "default": "MiniMax-M3.1-Flash",
        "count": 2,
        "absent": ("abab6.5", "MiniMax-M2.7"),
    },
}


def test_seven_chat_providers_register_once_on_llm_pi_ai(monkeypatch, tmp_path):
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    monkeypatch.delenv("LLM_MODEL", raising=False)
    from core.dsh_runtime import resolve_dsh_provider_model, write_provider_patch
    from core.llm_provider import PROVIDERS

    assert "open-router" not in PROVIDERS
    assert "openrouter_ai" not in PROVIDERS
    assert list(PROVIDERS).count("openrouter") == 1

    for pid, expect in _CHAT_PROVIDERS.items():
        cfg = PROVIDERS[pid]
        assert cfg.api_key_env == expect["env"], pid
        assert cfg.base_url.rstrip("/") == expect["base"], pid
        assert cfg.default_model == expect["default"], pid
        assert cfg.default_model in cfg.available_models, pid
        assert len(cfg.available_models) == expect["count"], pid
        assert len(set(cfg.available_models)) == expect["count"], pid
        for retired in expect["absent"]:
            assert retired not in cfg.available_models, pid

        monkeypatch.setenv("LLM_PROVIDER", pid)
        route, model, _key, _max = resolve_dsh_provider_model()
        assert route == f"bony-{pid}", pid
        assert model == expect["default"], pid

        minimal = write_provider_patch("sdk-minimal").read_text(encoding="utf-8")
        assert minimal.count("id: llm-pi-ai") == 1, pid
        assert "- insert:" in minimal
        assert "bony-llm-pi-ai" not in minimal
        assert f"bony-{pid}:" in minimal
        assert f"apiKeyEnv: {expect['env']}" in minimal
        assert expect["base"] in minimal
        assert expect["default"] in minimal

        sdk = write_provider_patch("sdk").read_text(encoding="utf-8")
        assert "- insert:" not in sdk, pid
        assert sdk.count("id: llm-pi-ai") == 1, pid
        assert f"bony-{pid}:" in sdk
        assert "bony-llm-pi-ai" not in sdk


def test_missing_openrouter_key_names_env_and_skips_harness(monkeypatch, tmp_path):
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)

    def _boom():
        raise AssertionError("empty OPENROUTER_API_KEY must not start a harness")

    monkeypatch.setattr("core.dsh_runtime._import_harness", _boom)
    from core.dsh_runtime import DshHarnessPool
    from core.llm_provider import LLMAccessError

    with pytest.raises(LLMAccessError, match="OPENROUTER_API_KEY") as exc_info:
        DshHarnessPool()._create(profile="sdk-minimal", cwd=None, with_mcp=False)
    message = str(exc_info.value)
    assert "OpenRouter" in message
    assert "openrouter" in message
    assert "sk-" not in message


def test_legacy_missing_openrouter_key_does_not_construct_chatopenai(monkeypatch):
    monkeypatch.setenv("AI_RUNTIME", "legacy")
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    from core.llm_provider import LLMAccessError, get_chat_llm

    with patch("langchain_openai.ChatOpenAI") as mock_chat:
        with pytest.raises(LLMAccessError, match="OPENROUTER_API_KEY"):
            get_chat_llm(temperature=0.2)
        mock_chat.assert_not_called()


def test_aliases_collapse_to_one_provider_and_one_route(monkeypatch, tmp_path):
    """别名只存在于归一化表。qwen / 豆包 / minimaxi 不会再开第二张卡或第二段路由。"""
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    monkeypatch.delenv("LLM_MODEL", raising=False)
    from core.dsh_runtime import write_provider_patch
    from core.llm_provider import PROVIDERS, _PROVIDER_ALIASES, get_provider_id

    assert _PROVIDER_ALIASES["qwen"] == "alibaba"
    assert _PROVIDER_ALIASES["dashscope"] == "alibaba"
    assert _PROVIDER_ALIASES["tongyi"] == "alibaba"
    assert _PROVIDER_ALIASES["通义"] == "alibaba"
    assert _PROVIDER_ALIASES["doubao"] == "bytedance"
    assert _PROVIDER_ALIASES["ark"] == "bytedance"
    assert _PROVIDER_ALIASES["火山方舟"] == "bytedance"
    assert _PROVIDER_ALIASES["minimaxi"] == "minimax"
    assert _PROVIDER_ALIASES["wanqing"] == "kuaishou"
    for alias in _PROVIDER_ALIASES:
        if alias == "":
            continue
        assert alias not in PROVIDERS

    cases = (
        ("qwen", "alibaba"),
        ("dashscope", "alibaba"),
        ("通义", "alibaba"),
        ("doubao", "bytedance"),
        ("火山方舟", "bytedance"),
        ("minimaxi", "minimax"),
        ("wanqing", "kuaishou"),
        ("openrouter", "openrouter"),
    )
    for raw, canonical in cases:
        monkeypatch.setenv("LLM_PROVIDER", raw)
        assert get_provider_id() == canonical
        minimal = write_provider_patch("sdk-minimal").read_text(encoding="utf-8")
        sdk = write_provider_patch("sdk").read_text(encoding="utf-8")
        assert minimal.count("id: llm-pi-ai") == 1
        assert sdk.count("id: llm-pi-ai") == 1
        assert "- insert:" in minimal
        assert "- insert:" not in sdk
        assert f"bony-{canonical}:" in minimal
        assert f"bony-{canonical}:" in sdk
        if raw != canonical:
            assert f"bony-{raw}:" not in minimal
            assert f"bony-{raw}:" not in sdk


def _persistence_config_block(dump: str, plugin_id: str) -> str:
    lines = dump.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith(f"- id: {plugin_id}")), None)
    assert start is not None, plugin_id
    chunk: list[str] = []
    for line in lines[start + 1 :]:
        if line.startswith("- id: "):
            break
        chunk.append(line)
    return "\n".join(chunk)


def test_sdk_minimal_disables_shell_tools():
    from core.dsh_runtime import extra_profile_patches

    minimal = extra_profile_patches("sdk-minimal")
    text = "\n".join(path.read_text(encoding="utf-8") for path in minimal)
    assert "id: persistent-bash" in text
    assert "disabled: true" in text
    assert "Do not call tools" in text
    assert any(path.name == "sdk-minimal-no-shell.patch.yml" for path in minimal)


def test_harness_profiles_pin_jsonl_session_compression(tmp_path):
    """Agent and completion must not boot a zstd store over an existing .jsonl root."""
    from core.dsh_runtime import describe_dsh_binary, extra_profile_patches

    info = describe_dsh_binary()
    if not info.get("exists"):
        pytest.skip(f"dsh binary unavailable: {info.get('error', info.get('source'))}")

    home = tmp_path / "dsh-home"
    home.mkdir()
    expected = {
        "sdk": "session-persistence-jsonl",
        "sdk-minimal": "sessions",
    }
    for profile, plugin_id in expected.items():
        patches = extra_profile_patches(profile)
        assert patches, profile
        joined = "\n".join(path.read_text(encoding="utf-8") for path in patches)
        config_lines = [
            line for line in joined.splitlines() if line.strip() and not line.lstrip().startswith("#")
        ]
        assert "compression: none" in "\n".join(config_lines)
        assert not any(line.strip() == "compression: zstd" or "compression: zstd" in line for line in config_lines)
        command = [info["path"], "--profile", profile]
        for patch in patches:
            command.extend(["--patch", str(patch)])
        command.append("--dump-config")
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=30,
            env={**os.environ, "DSH_HOME": str(home)},
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        block = _persistence_config_block(proc.stdout, plugin_id)
        assert "dshHomePath('sessions')" in block
        assert "compression: none" in block
        assert "zstd" not in block


def test_write_mcp_patch_uses_port(monkeypatch, tmp_path):
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    monkeypatch.setenv("BONY_TOOLS_MCP_PORT", "36999")
    from core.dsh_runtime import bony_tools_mcp_url, write_mcp_patch

    assert "36999" in bony_tools_mcp_url()
    path = write_mcp_patch()
    text = path.read_text(encoding="utf-8")
    assert "36999" in text
    assert "serverName: bony" in text


def test_discover_langchain_tools_finds_web_search():
    from services.bony_tools_mcp_server import discover_langchain_tools

    tools = discover_langchain_tools(extra_modules=["tools.web_search_tools", "tools.rag_tools"])
    assert "search_web" in tools or any("search" in n for n in tools)
    assert len(tools) >= 1


def test_harness_pool_reuses_client_until_provider_or_tools_change(monkeypatch, tmp_path):
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    from core.dsh_runtime import DshHarnessPool

    pool = DshHarnessPool()
    state = {"fp": "zhipu|glm-4-flash|abc|http://base"}
    created = []

    class _Harness:
        def __init__(self, label: str):
            self.label = label
            self.closed = False

        def close(self):
            self.closed = True

    def _create(self, *, profile, cwd, with_mcp, allow_id=""):
        harness = _Harness(f"{profile}:{allow_id}")
        created.append(harness)
        return harness

    pool._current_fingerprint = lambda: state["fp"]
    pool._create = _create.__get__(pool, DshHarnessPool)

    first = pool.get(profile="sdk", with_mcp=True, tool_names=["generate_image", "edit_image"])
    second = pool.get(profile="sdk", with_mcp=True, tool_names=["edit_image", "generate_image"])
    assert first is second
    assert len(created) == 1
    assert not first.closed

    other = pool.get(profile="sdk", with_mcp=True, tool_names=["search_web"])
    assert other is not first
    assert not first.closed
    assert len(created) == 2

    minimal = pool.get(profile="sdk-minimal", with_mcp=False)
    again = pool.get(profile="sdk-minimal", with_mcp=False)
    assert minimal is again
    assert minimal is not first

    state["fp"] = "zhipu|glm-4-plus|abc|http://base"
    rebuilt = pool.get(profile="sdk", with_mcp=True, tool_names=["generate_image", "edit_image"])
    assert rebuilt is not first
    assert first.closed and other.closed and minimal.closed
    assert not rebuilt.closed


def test_mcp_allowlist_hides_other_agent_tools(monkeypatch, tmp_path):
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    from core.dsh_runtime import publish_tool_allowlist, write_mcp_patch
    from services.bony_tools_mcp_server import (
        allow_names_from_request,
        allow_names_from_token,
        tool_call_allowed,
        visible_tool_names,
    )

    token = publish_tool_allowlist(["generate_image", "edit_image"])
    allowed = allow_names_from_token(token)
    catalog = ["generate_image", "edit_image", "search_web", "publish_content", "bony_call_tool"]
    assert visible_tool_names(catalog, allowed) == ["generate_image", "edit_image"]
    assert tool_call_allowed("generate_image", allowed)
    assert not tool_call_allowed("search_web", allowed)
    assert not tool_call_allowed("bony_call_tool", allowed)
    assert tool_call_allowed("search_web", None)

    class _Request:
        query_params = {"allow": token}
        headers = {}

    assert allow_names_from_request(_Request()) == allowed
    assert allow_names_from_request(None) is None
    patch = write_mcp_patch(token).read_text(encoding="utf-8")
    assert f"allow={token}" in patch


def test_settled_stream_stays_split_and_is_not_replayed():
    from types import SimpleNamespace

    from core.dsh_runtime import StreamTextTracker

    tracker = StreamTextTracker()
    settled = SimpleNamespace(
        method="session.event",
        payload={
            "event": {
                "type": "assistant/message",
                "data": {
                    "stream": [{"type": "text-chunks", "texts": ["po", "ng"]}],
                    "message": {"content": [{"type": "text", "text": "pong"}]},
                },
            }
        },
    )
    assert tracker.feed(settled) == ["po", "ng"]
    assert tracker.feed(settled) == []


def test_completion_stream_yields_before_turn_finishes(monkeypatch):
    import threading
    from types import SimpleNamespace

    from langchain_core.messages import HumanMessage

    from core.dsh_chat_model import DshChatModel

    release = threading.Event()
    phase = {"at": "start"}

    def _delta(text: str):
        return SimpleNamespace(
            method="agent/assistant-stream",
            payload={"frame": {"type": "chunk", "chunk": {"type": "text-delta", "text": text}}},
        )

    def fake_run(prompt, on_notification=None, **kwargs):
        assert on_notification is not None
        phase["at"] = "waiting"
        on_notification(_delta("po"))
        assert release.wait(2), "stream buffered the whole turn"
        on_notification(_delta("ng"))
        phase["at"] = "done"
        return SimpleNamespace(final_response="pong", finish_reason="stop")

    monkeypatch.setattr("core.dsh_runtime.run_completion", fake_run)
    model = DshChatModel(model_name="glm-4-flash", streaming=True)
    generated = model._stream([HumanMessage(content="reply with the single word pong")])
    first = next(generated)
    assert first.message.content == "po"
    assert phase["at"] == "waiting"
    release.set()
    assert [chunk.message.content for chunk in generated] == ["ng"]
    assert phase["at"] == "done"


def test_independent_tool_handlers_overlap():
    import asyncio
    import threading

    from services.bony_tools_mcp_server import make_async_tool_handler

    hold = threading.Event()
    entered = threading.Event()
    state = {"n": 0}
    lock = threading.Lock()

    class _Tool:
        def invoke(self, args):
            with lock:
                state["n"] += 1
                if state["n"] >= 2:
                    entered.set()
            assert hold.wait(2)
            return "ok"

    handler = make_async_tool_handler(_Tool())

    async def _run():
        pending = asyncio.gather(handler(), handler())
        overlapped = await asyncio.to_thread(entered.wait, 2)
        hold.set()
        await pending
        return overlapped

    assert asyncio.run(_run()) is True


def test_session_query_params_are_session_id_and_content_blocks_only():
    """Runtime 0.2.2 rejects every session/query field except these two."""
    from deepseek_harness.client import HarnessClient

    captured: dict = {}

    def _request_raw(method, params, **kwargs):
        captured["method"] = method
        captured["params"] = params
        return {"kind": "prompt", "messageId": "m1"}

    client = HarnessClient.__new__(HarnessClient)
    client._request_raw = _request_raw

    assert client._query("agent-1", "ping", "Asia/Shanghai") == "m1"
    assert captured["params"] == {
        "sessionId": "agent-1",
        "contentBlocks": [{"type": "text", "text": "ping"}],
    }

    blocks = [{"type": "text", "text": "pong"}]
    client._query("sess", blocks, "UTC")
    assert captured["params"] == {"sessionId": "sess", "contentBlocks": blocks}

    def _boom(*args, **kwargs):
        raise AssertionError("invalid session/query must not be sent")

    client._request_raw = _boom
    with pytest.raises(ValueError, match="non-empty sessionId"):
        client._query("", "ping", "Asia/Shanghai")
    with pytest.raises(ValueError, match="non-empty contentBlocks"):
        client._query("agent-1", [], None)


def test_agent_turn_does_not_forward_timezone(monkeypatch):
    seen: dict = {}

    class _Harness:
        def run(self, text, **kwargs):
            seen["kwargs"] = kwargs
            return "ok"

    monkeypatch.setattr("core.dsh_runtime._POOL.get", lambda **kwargs: _Harness())
    from core.dsh_runtime import run_agent_turn

    assert run_agent_turn("hi", time_zone="Asia/Shanghai") == "ok"
    assert seen["kwargs"]["session_id"]
    assert "time_zone" not in seen["kwargs"]


def test_routing_judgment_uses_dsh_sdk_minimal_not_chatopenai(monkeypatch):
    """Agent/supervisor routing completions go through DshChatModel, even if AI_RUNTIME=legacy."""
    import asyncio
    import inspect

    import langchain_openai

    monkeypatch.setenv("AI_RUNTIME", "legacy")

    def _boom(*args, **kwargs):
        raise AssertionError("routing must not construct ChatOpenAI")

    monkeypatch.setattr(langchain_openai, "ChatOpenAI", _boom)

    opened: list[dict] = []

    class _Harness:
        def run(self, text, **kwargs):
            opened.append({"text": text, "run_kwargs": kwargs})
            if "只输出 JSON" in text:
                return type("R", (), {
                    "final_response": (
                        '{"next_agent":"reviewer_agent","reason":"review",'
                        '"done":false,"guidance":"check"}'
                    ),
                })()
            return type("R", (), {"final_response": "copywriter_agent"})()

    def fake_get(*, profile, cwd=None, with_mcp=False, tool_names=None):
        owners = [
            type(frame.frame.f_locals["self"]).__name__
            for frame in inspect.stack()
            if frame.frame.f_locals.get("self") is not None
        ]
        opened.append({"profile": profile, "with_mcp": with_mcp, "owners": owners})
        return _Harness()

    monkeypatch.setattr("core.dsh_runtime._POOL.get", fake_get)

    class _Registry:
        def list_all(self):
            return [
                {
                    "agent_id": "copywriter_agent",
                    "description": "文案",
                    "capabilities": ["copywriting"],
                },
                {
                    "agent_id": "creative_agent",
                    "description": "全能",
                    "capabilities": ["chat"],
                },
            ]

    monkeypatch.setattr("agents.registry.AgentRegistry", lambda: _Registry())

    from agents.orchestrator import _llm_supervisor_decision
    from agents.router import IntentRouter

    router = IntentRouter(available_agent_ids=["copywriter_agent", "creative_agent"])
    route = asyncio.run(router._llm_route("xyzzy plugh routing probe"))
    assert route.agent_id == "copywriter_agent"
    assert route.reason == "llm_classification"

    decision = asyncio.run(
        _llm_supervisor_decision(
            available_agents=["reviewer_agent", "copywriter_agent"],
            user_text="写一段文案",
            completed=["copywriter_agent"],
            last_agent="copywriter_agent",
            last_content="草稿",
        )
    )
    assert decision is not None
    assert decision["next_agent"] == "reviewer_agent"

    profiles = [item for item in opened if "profile" in item]
    assert len(profiles) == 2
    assert all(item["profile"] == "sdk-minimal" and item["with_mcp"] is False for item in profiles)
    assert all("DshChatModel" in item["owners"] for item in profiles)

    texts = [item["text"] for item in opened if "text" in item]
    assert any("只需回复 Agent ID" in text for text in texts)
    assert any("只输出 JSON" in text for text in texts)
    assert all("time_zone" not in item["run_kwargs"] for item in opened if "run_kwargs" in item)
