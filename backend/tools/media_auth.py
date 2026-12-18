"""Picture and video auth failures: one sentence, no second request, no secrets."""

from __future__ import annotations

import hashlib
import re
from typing import Optional

_rejected: dict[str, str] = {}


def clear_media_auth_cache() -> None:
    _rejected.clear()


def _fingerprint(secret: str) -> str:
    return hashlib.sha256((secret or "").encode()).hexdigest()[:16]


def _cache_id(provider: str, model_id: str, secret: str) -> str:
    return f"{provider}|{model_id}|{_fingerprint(secret)}"


def cached_rejection(provider: str, model_id: str, secret: str) -> Optional[str]:
    return _rejected.get(_cache_id(provider, model_id, secret))


def remember_rejection(provider: str, model_id: str, secret: str, message: str) -> str:
    text = (message or "").strip()
    _rejected[_cache_id(provider, model_id, secret)] = text
    return text


def auth_rejection_message(kind: str, model_name: str) -> str:
    noun = "视频" if kind == "video" else "图片"
    name = (model_name or "").strip() or "当前模型"
    return (
        f"{noun}生成失败：{name}，HTTP 401，{noun}密钥被供应商拒绝。没有生成{noun}。"
        "这与对话供应商无关，对话模型没有改动。"
    )


DEEPSEEK_TEXT_MODEL = "DeepSeek-Flash-1214"


def deepseek_media_unavailable(kind: str) -> str:
    """Gateway and official docs have no image or video model. Say it once."""
    labels = {
        "image": "出图失败",
        "video": "出视频失败",
        "edit": "修图失败",
        "hd": "高清或超分失败",
        "long_video": "长视频失败",
    }
    label = labels.get(kind, "出图或出视频失败")
    return (
        f"{label}：当前 DeepSeek 网关只有文本模型 {DEEPSEEK_TEXT_MODEL}，没有图像或视频模型。"
    )


def missing_key_message(kind: str, model_name: str) -> str:
    noun = "视频" if kind == "video" else "图片"
    name = (model_name or "").strip() or "当前模型"
    return (
        f"{noun}生成失败：{name}，{noun}密钥未配置。没有生成{noun}。"
        "这与对话供应商无关，对话模型没有改动。"
    )


def is_auth_rejection(exc: BaseException) -> bool:
    status = getattr(exc, "status_code", None)
    if not isinstance(status, int):
        status = getattr(exc, "status", None)
    response = getattr(exc, "response", None)
    if response is not None and not isinstance(status, int):
        code = getattr(response, "status_code", None)
        if isinstance(code, int):
            status = code
    if status == 401:
        return True
    blob = str(exc)
    if "身份验证失败" in blob:
        return True
    lower = blob.lower()
    return "invalid api key" in lower or "incorrect api key" in lower or "authenticationerror" in lower


def user_visible_terminal_failure(content: str) -> str:
    """Return the one sentence the user should see, or empty if the model may continue."""
    text = (content or "").strip()
    if not text:
        return ""
    line = next((part.strip() for part in text.splitlines() if part.strip()), text)
    line = re.sub(r"^❌\s*", "", line)
    line = re.sub(r"^ERROR:\s*", "", line, flags=re.I)
    line = line[:400]
    lower = text.lower()
    if "unknown tool" in lower:
        return line
    if (
        "http 401" in lower
        or "身份验证失败" in text
        or "密钥被供应商拒绝" in text
        or "密钥被拒" in text
    ):
        return line
    if "未配置" in text and ("API_KEY" in text or "密钥" in text or "api key" in lower):
        return line
    if "未安装 FFmpeg" in text or "系统未安装 FFmpeg" in text:
        return line
    if "没有图像或视频模型" in text:
        return line
    return ""
