"""图片/视频模型不跟对话供应商过滤。"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))


def test_image_and_video_stay_on_deepseek_text_gateway(monkeypatch):
    from core import media_models

    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setattr(
        media_models,
        "_load_config",
        lambda: {"image": "zhipu/cogview-3-plus", "video": "alibaba/wan2.7-t2v"},
    )

    image = media_models.get_current_media_model("image")
    video = media_models.get_current_media_model("video")
    edit = media_models.get_current_media_model("image_edit")
    summary = media_models.get_media_models_summary()

    assert image["id"] == "deepseek/text-only"
    assert video["id"] == "deepseek/text-only"
    assert edit["id"] == "deepseek/text-only"
    assert image["model_id"] == "DeepSeek-Flash-1214"
    assert "CogView" not in image["name"]
    assert "万影" not in video["name"]
    for modality in ("image", "video", "image_edit"):
        assert summary[modality]["current"] == "deepseek/text-only"
        names = " ".join(m["name"] for m in summary[modality]["models"])
        assert "CogView" not in names
        assert "万相" not in names
        assert "万影" not in names
        assert "SeaDance" not in names
    assert media_models.set_current_media_model("image", "zhipu/cogview-3-plus") is False
