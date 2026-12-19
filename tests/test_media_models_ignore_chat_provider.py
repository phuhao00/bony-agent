"""在 DeepSeek Harness 下，生图固定绑定当前 DeepSeek 模型，绝不切换到第三方生图模型。"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))


def test_deepseek_image_uses_current_deepseek_model_never_switches(monkeypatch):
    from core import media_models

    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "http://127.0.0.1:18888/v1")
    monkeypatch.setenv("LLM_MODEL", "Gateway-Flash-Model")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-deepseek-key")
    # 即使同时存在其他供应商密钥，生图也绝不切到智谱或其他模型
    monkeypatch.setenv("ZHIPUAI_API_KEY", "zhipu-test-key")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(media_models, "_load_config", lambda: {"image": "zhipu/cogview-3-plus"})

    image = media_models.get_current_media_model("image")
    summary = media_models.get_media_models_summary()

    assert image["id"] == "deepseek/Gateway-Flash-Model"
    assert image["provider"] == "deepseek"
    assert image["api_type"] == "deepseek_native"
    assert image["model_id"] == "Gateway-Flash-Model"
    assert image["available"] is True
    assert summary["image"]["current"] == "deepseek/Gateway-Flash-Model"
    assert [m["id"] for m in summary["image"]["models"]] == ["deepseek/Gateway-Flash-Model"]


def test_deepseek_vision_model_enables_native_image_edit(monkeypatch):
    from core import media_models

    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "http://127.0.0.1:18888/v1")
    monkeypatch.setenv("LLM_MODEL", "Gateway-Flash-Model")
    monkeypatch.setenv("LLM_VISION_MODEL", "Gateway-Flash-Model")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-deepseek-key")
    monkeypatch.setenv("ALIBABA_API_KEY", "ali-test-key")
    monkeypatch.setattr(media_models, "_load_config", lambda: {"video": "alibaba/wan2.7-t2v"})

    edit_model = media_models.get_current_media_model("image_edit")
    video = media_models.get_current_media_model("video")

    assert edit_model["id"] == "deepseek/Gateway-Flash-Model"
    assert edit_model["api_type"] == "deepseek_native_edit"
    assert edit_model["available"] is True
    assert video["id"] == "alibaba/wan2.7-t2v"
    assert video["available"] is True


def test_legacy_config_entries_ignored_and_locked_to_current_deepseek(monkeypatch, tmp_path):
    from core import media_models

    cfg = tmp_path / "media_model_config.json"
    cfg.write_text('{"image": "deepseek/text-only"}', encoding="utf-8")
    monkeypatch.setattr(media_models, "_CONFIG_FILE", str(cfg))
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "http://127.0.0.1:18888/v1")
    monkeypatch.setenv("LLM_MODEL", "Gateway-Flash-Model")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-deepseek-key")

    image = media_models.get_current_media_model("image")
    assert image["id"] == "deepseek/Gateway-Flash-Model"
    assert image["available"] is True
