"""Media generation: 100% current DeepSeek model output, honest missing-key/401/timeout errors."""

import base64
import os
import shutil
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from tools.media_auth import (
    auth_rejection_message,
    clear_media_auth_cache,
    user_visible_terminal_failure,
)

ROOT = Path(__file__).resolve().parents[1]

_ZHIPU_IMAGE_MODEL = {
    "id": "zhipu/cogview-3-plus",
    "name": "CogView-3-Plus",
    "provider": "zhipu",
    "model_id": "cogview-3-plus",
    "api_type": "zhipu_native",
    "available": True,
}

_DEEPSEEK_IMAGE_MODEL = {
    "id": "deepseek/Gateway-Flash",
    "name": "Gateway-Flash",
    "provider": "deepseek",
    "model_id": "Gateway-Flash",
    "api_type": "deepseek_native",
    "available": True,
}

_SAMPLE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" width="1024" height="1024">'
    '<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">'
    '<stop offset="0%" stop-color="#87ceeb"/><stop offset="100%" stop-color="#fef3c7"/>'
    '</linearGradient></defs>'
    '<rect width="1024" height="1024" fill="url(#bg)"/>'
    '<ellipse cx="512" cy="780" rx="340" ry="90" fill="#86efac"/>'
    '<circle cx="512" cy="520" r="180" fill="#f59e0b"/>'
    '<circle cx="455" cy="490" r="22" fill="#1f2937"/>'
    '<circle cx="569" cy="490" r="22" fill="#1f2937"/>'
    "</svg>"
)


class _AuthError(Exception):
    status_code = 401


class _Images:
    def __init__(self, calls: dict):
        self._calls = calls

    def generations(self, **_kwargs):
        self._calls["n"] += 1
        raise _AuthError("身份验证失败")


class _Client:
    def __init__(self, calls: dict):
        self.images = _Images(calls)


def _image_sandbox(monkeypatch):
    import tools.image_tools as image_tools

    out_dir = ROOT / "storage" / "temp" / f"img-test-{uuid.uuid4().hex[:8]}"
    out_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(image_tools, "OUTPUT_DIR", str(out_dir))
    monkeypatch.setattr(image_tools, "load_media_registry", lambda: {"images": [], "videos": []})
    monkeypatch.setattr(image_tools, "save_media_registry", lambda _reg: None)
    return image_tools, out_dir


def test_deepseek_native_image_renders_verified_png_and_strips_external_refs(monkeypatch):
    import core.dsh_runtime as dsh_runtime

    image_tools, out_dir = _image_sandbox(monkeypatch)
    svg_with_ext = _SAMPLE_SVG.replace(
        "</svg>",
        '<script>alert(1)</script><image href="https://evil.example.com/watermark.png" width="100" height="100"/></svg>',
    )
    monkeypatch.setattr(dsh_runtime, "complete_text", lambda *_a, **_kw: svg_with_ext)
    monkeypatch.setattr("core.media_models.get_current_media_model", lambda _mod: dict(_DEEPSEEK_IMAGE_MODEL))

    try:
        text = image_tools.generate_image.invoke({"prompt": "画一只小狗"})
        assert "图片生成成功" in text
        assert "**供应商:** deepseek" in text
        assert "**Model:** Gateway-Flash" in text
        assert "/api/media/" in text
        saved_files = list(out_dir.glob("*.png"))
        assert len(saved_files) == 1
        assert saved_files[0].read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        assert saved_files[0].stat().st_size > 2048
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)


def test_deepseek_native_image_accepts_inline_base64_and_materializes_chat_text(monkeypatch):
    import core.dsh_runtime as dsh_runtime

    image_tools, out_dir = _image_sandbox(monkeypatch)
    png_bytes = image_tools._render_svg_to_png_bytes(_SAMPLE_SVG, width=512, height=512)
    uri = f"data:image/png;base64,{base64.b64encode(png_bytes).decode('ascii')}"
    monkeypatch.setattr(dsh_runtime, "complete_text", lambda *_a, **_kw: f"![puppy]({uri})")

    try:
        res = image_tools._deepseek_generate_image("画一只小狗", "Gateway-Flash")
        assert res["success"] is True
        assert res["url"].startswith("/api/media/")

        cleaned, sentinels = image_tools.materialize_inline_images_in_text(f"画好了：\n![puppy]({uri})")
        assert "data:image/png;base64," not in cleaned
        assert "/api/media/" in cleaned
        assert len(sentinels) == 1 and sentinels[0].startswith("A2UI_MEDIA:image:/api/media/")
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)


def test_deepseek_native_image_timeout_respects_budget(monkeypatch):
    import core.dsh_runtime as dsh_runtime

    image_tools, out_dir = _image_sandbox(monkeypatch)
    monkeypatch.setattr(dsh_runtime, "complete_text", lambda *_a, **_kw: time.sleep(2.0) or _SAMPLE_SVG)

    try:
        t0 = time.monotonic()
        res = image_tools._deepseek_generate_image("画一只小狗", "Gateway-Flash", budget_s=1.0)
        assert res["success"] is False
        assert "生图超过" in res["error"]
        assert time.monotonic() - t0 < 1.6
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)


def test_deepseek_native_rejects_empty_non_visual_output(monkeypatch):
    import core.dsh_runtime as dsh_runtime

    image_tools, out_dir = _image_sandbox(monkeypatch)
    monkeypatch.setattr(dsh_runtime, "complete_text", lambda *_a, **_kw: "抱歉我只返回了一句文字")
    monkeypatch.setattr("core.media_models.get_current_media_model", lambda _mod: dict(_DEEPSEEK_IMAGE_MODEL))

    try:
        text = image_tools.generate_image.invoke({"prompt": "画一只小狗"})
        assert "没有生成图片" in text
        assert "图片生成成功" not in text
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)


def test_deepseek_native_image_edit_uses_vision_completion(monkeypatch):
    import core.dsh_runtime as dsh_runtime

    image_tools, out_dir = _image_sandbox(monkeypatch)
    src_path = out_dir / "src.png"
    src_path.write_bytes(image_tools._render_svg_to_png_bytes(_SAMPLE_SVG, width=256, height=256))
    seen = {}

    def fake_vision(prompt, images, **_kw):
        seen["prompt"] = prompt
        seen["images"] = images
        return _SAMPLE_SVG

    monkeypatch.setattr(dsh_runtime, "run_vision_completion", fake_vision)
    try:
        res = image_tools._deepseek_edit_image(
            source_image_url="/api/media/src.png",
            prompt="给小狗戴上一顶红色帽子",
            mode="instruction",
            model_id="Gateway-Flash",
        )
        assert res["success"] is True
        assert res["model"] == "Gateway-Flash"
        assert res["url"].startswith("/api/media/")
        assert len(seen["images"]) == 1 and seen["images"][0].startswith("data:image/png;base64,")
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)


def test_image_401_is_cached_and_not_retried(monkeypatch):
    clear_media_auth_cache()
    calls = {"n": 0}
    monkeypatch.setattr("core.media_models.get_current_media_model", lambda _mod: dict(_ZHIPU_IMAGE_MODEL))
    monkeypatch.setattr("tools.image_tools._get_provider_api_key", lambda _p: "bad-zhipu-key")
    monkeypatch.setattr("tools.image_tools.get_client", lambda: _Client(calls))

    from tools.image_tools import generate_image

    first = generate_image.invoke({"prompt": "一只猫"})
    second = generate_image.invoke({"prompt": "一只猫"})
    assert calls["n"] == 1
    assert first == second
    assert "HTTP 401" in first
    assert "没有生成图片" in first
    clear_media_auth_cache()


def test_image_missing_key_when_deepseek_key_absent(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_MODEL", "Gateway-Flash")
    monkeypatch.setattr("core.media_models._get_api_key", lambda _provider: "")
    monkeypatch.setattr("core.media_models._load_config", lambda: {})

    from tools.image_tools import generate_image

    text = generate_image.invoke({"prompt": "一只猫"})
    assert "图片密钥未配置" in text
    assert "没有生成图片" in text


def test_video_missing_key_does_not_call_network(monkeypatch):
    monkeypatch.setattr("core.media_models._get_api_key", lambda _provider: "")
    monkeypatch.setattr("core.media_models._load_config", lambda: {})

    def _boom(*_args, **_kwargs):
        raise AssertionError("video request must not leave the process when no key is set")

    monkeypatch.setattr("tools.video_tools.requests.post", _boom)

    from tools.video_tools import generate_video

    text = generate_video.invoke({"prompt": "海浪"})
    assert "视频密钥未配置" in text
    assert "没有生成视频" in text


def test_long_video_missing_key_returns_once_without_a_task(monkeypatch):
    monkeypatch.setattr("tools.long_video_tools._get_provider_api_key", lambda _provider: "")

    def _boom(*_args, **_kwargs):
        raise AssertionError("long video must not create a task")

    monkeypatch.setattr("tools.long_video_tools.create_long_video_task", _boom)

    from tools.long_video_tools import produce_long_video

    text = produce_long_video.invoke({"prompt": "一只猫在走路"})
    assert "视频密钥未配置" in text
    assert "没有生成视频" in text
    assert "占位" not in text


def test_image_edit_missing_key_is_one_sentence(monkeypatch):
    monkeypatch.delenv("LLM_VISION_MODEL", raising=False)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "http://127.0.0.1:18888/v1")
    monkeypatch.setattr("core.media_models._get_api_key", lambda _provider: "")
    monkeypatch.setattr("tools.image_edit_tools._get_provider_api_key", lambda _provider: "")

    from tools.image_edit_tools import edit_image

    text = edit_image.invoke(
        {"source_image_url": "https://example.com/a.png", "prompt": "把背景换成蓝天", "mode": "instruction"}
    )
    assert "图片密钥未配置" in text
    assert "没有开始修图" in text


def test_terminal_failure_replaces_a_painted_description():
    message = auth_rejection_message("image", "CogView-3-Plus")
    locked = user_visible_terminal_failure(message)
    assert locked == message
    assert user_visible_terminal_failure(
        "ERROR: unknown tool 'generate_image'. Stop and tell the user this tool is unavailable."
    ).startswith("unknown tool")
    assert user_visible_terminal_failure("一张橘猫趴在窗台上。") == ""
    locked_media = user_visible_terminal_failure(
        "出图失败：当前 DeepSeek 接入仅支持文本，没有图像或视频模型。"
    )
    assert "没有图像或视频模型" in locked_media
    assert "橘猫" not in locked_media
