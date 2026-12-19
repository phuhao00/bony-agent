"""对话供应商暂时只开放 DeepSeek，且自建网关不写入官方不可用 id。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))


def test_guard_rejects_other_providers_and_keeps_them_implemented(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "http://203.0.113.10:18888/v1")
    from core.llm_provider import LLMAccessError, PROVIDERS, guard_chat_provider_update

    for pid in (
        "alibaba",
        "zhipu",
        "freellm",
        "bytedance",
        "kuaishou",
        "openrouter",
        "minimax",
        "google",
        "openai",
        "ollama",
    ):
        assert pid in PROVIDERS
        with pytest.raises(LLMAccessError) as exc:
            guard_chat_provider_update(pid, None)
        assert "目前只开放 DeepSeek" in exc.value.safe_message
    assert __import__("os").environ["LLM_PROVIDER"] == "deepseek"


def test_custom_gateway_rejects_official_ids_not_in_group(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "http://203.0.113.10:18888/v1")
    from core.llm_provider import LLMAccessError, guard_chat_provider_update

    monkeypatch.setenv("LLM_MODEL", "DeepSeek-Flash-1214")
    assert guard_chat_provider_update("deepseek", "DeepSeek-Flash-1214") == "deepseek"
    for blocked in ("deepseek-flash", "deepseek-v4-pro", "DeepSeek-V4.1-Flash-1017"):
        with pytest.raises(LLMAccessError) as exc:
            guard_chat_provider_update(None, blocked)
        assert "当前 DeepSeek 目录" in exc.value.safe_message


def test_official_api_still_accepts_catalog_ids(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
    from core.llm_provider import guard_chat_provider_update

    assert guard_chat_provider_update(None, "deepseek-flash") is None
    assert guard_chat_provider_update("deepseek", "deepseek-v4-pro") == "deepseek"
