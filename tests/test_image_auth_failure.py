"""Image 401 is said once, and a second call does not hit the provider again."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from tools.media_auth import (
    auth_rejection_message,
    clear_media_auth_cache,
    user_visible_terminal_failure,
)


_IMAGE_MODEL = {
    "id": "zhipu/cogview-3-plus",
    "name": "CogView-3-Plus",
    "provider": "zhipu",
    "model_id": "cogview-3-plus",
    "api_type": "zhipu_native",
    "available": True,
}

_VIDEO_MODEL = {
    "id": "alibaba/wan2.7-t2v",
    "name": "通义万影 2.7 文生视频",
    "provider": "alibaba",
    "model_id": "wan2.7-t2v",
    "api_type": "dashscope_wan_video",
    "available": False,
}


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


def test_image_does_not_call_old_providers(monkeypatch):
    def _boom(*_args, **_kwargs):
        raise AssertionError("image generation must not call a provider")

    monkeypatch.setattr("tools.image_tools.get_client", _boom)
    monkeypatch.setattr("tools.image_tools.requests.post", _boom)

    from tools.image_tools import generate_image

    text = generate_image.invoke({"prompt": "一只猫"})
    assert text == (
        "出图失败：当前 DeepSeek 网关只有文本模型 DeepSeek-Flash-1214，没有图像或视频模型。"
    )
    assert "CogView" not in text
    assert "万相" not in text
    assert "SeaDance" not in text


def test_video_does_not_call_old_providers(monkeypatch):
    def _boom(*_args, **_kwargs):
        raise AssertionError("video request must not leave the process")

    monkeypatch.setattr("tools.video_tools.requests.post", _boom)

    from tools.video_tools import generate_video

    text = generate_video.invoke({"prompt": "海浪"})
    assert text == (
        "出视频失败：当前 DeepSeek 网关只有文本模型 DeepSeek-Flash-1214，没有图像或视频模型。"
    )
    assert "万影" not in text
    assert "CogVideo" not in text
    assert "SeaDance" not in text


def test_long_video_missing_key_returns_once_without_a_task(monkeypatch):
    monkeypatch.setattr("tools.media_common._get_provider_api_key", lambda _provider: "")

    def _boom(*_args, **_kwargs):
        raise AssertionError("long video must not create a task")

    monkeypatch.setattr("tools.long_video_tools.create_long_video_task", _boom)

    from tools.long_video_tools import produce_long_video

    text = produce_long_video.invoke({"prompt": "一只猫在走路"})
    assert text == (
        "长视频失败：当前 DeepSeek 网关只有文本模型 DeepSeek-Flash-1214，没有图像或视频模型。"
    )
    assert "万相" not in text
    assert "占位" not in text


def test_image_edit_missing_key_is_one_sentence(monkeypatch):
    monkeypatch.setattr("tools.image_edit_tools._get_provider_api_key", lambda _provider: "")

    from tools.image_edit_tools import edit_image

    text = edit_image.invoke(
        {"source_image_url": "https://example.com/a.png", "prompt": "把背景换成蓝天", "mode": "instruction"}
    )
    assert text == (
        "修图失败：当前 DeepSeek 网关只有文本模型 DeepSeek-Flash-1214，没有图像或视频模型。"
    )
    assert "万相" not in text
    assert "SeaDance" not in text


def test_terminal_failure_replaces_a_painted_description():
    message = auth_rejection_message("image", "CogView-3-Plus")
    locked = user_visible_terminal_failure(message)
    assert locked == message
    assert user_visible_terminal_failure(
        "ERROR: unknown tool 'generate_image'. Stop and tell the user this tool is unavailable."
    ).startswith("unknown tool")
    assert user_visible_terminal_failure("一张橘猫趴在窗台上。") == ""
    locked_media = user_visible_terminal_failure(
        "出图失败：当前 DeepSeek 网关只有文本模型 DeepSeek-Flash-1214，没有图像或视频模型。"
    )
    assert "没有图像或视频模型" in locked_media
    assert "橘猫" not in locked_media
