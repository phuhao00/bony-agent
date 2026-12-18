"""Shared assistant catalog for main-chat routing and Labs deep links."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Iterable, Literal


RiskLevel = Literal["low", "medium", "high"]


@dataclass(frozen=True)
class AssistantCatalogEntry:
    tool_key: str
    agent_id: str
    display_name: str
    api_base: str
    labs_href: str
    description: str
    intent_keywords: tuple[str, ...]
    recipe_categories: tuple[str, ...] = ()
    risk_level: RiskLevel = "low"
    requires_approval: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


ASSISTANT_CATALOG: tuple[AssistantCatalogEntry, ...] = (
    AssistantCatalogEntry(
        tool_key="imageEdit",
        agent_id="image_edit_agent",
        display_name="图片编辑 Agent",
        api_base="/media/image-edit",
        labs_href="/media/image-edit",
        description="自然语言修图、局部重绘、去水印、扩图、参考图编辑",
        intent_keywords=(
            "图片编辑", "图片修改", "修图", "改图", "编辑图片", "照片编辑", "照片修改",
            "去水印", "去掉水印", "移除背景", "抠图", "局部重绘", "涂抹区域",
            "扩图", "参考图", "换衣服", "换背景", "加一只",
            "Logo 动画", "Logo动效", "标志动画", "标志动效", "让 Logo 动起来", "图标动画",
            "remove object", "image edit", "edit image", "inpaint", "outpaint",
            "watermark", "logo motion", "logo animation",
        ),
        recipe_categories=("instruction", "inpaint", "remove", "reference", "outpaint", "logo_motion"),
    ),
    AssistantCatalogEntry(
        tool_key="imageSR",
        agent_id="image_sr_agent",
        display_name="4KAgent (图片超分)",
        api_base="/media/image-sr",
        labs_href="/media/image-sr",
        description="智能分析图像画质，并使用最适合的策略进行超分放大到 4K 或指定倍数",
        intent_keywords=(
            "图片超分", "图片放大", "放大图片", "提高画质", "画质增强", "提升清晰度",
            "超分辨率", "无损放大", "照片变清晰", "老照片修复", "upscale", "super resolution",
            "enhance quality", "4k", "4kagent",
        ),
        recipe_categories=("upscale", "enhance"),
    ),
    AssistantCatalogEntry(
        tool_key="imageHD",
        agent_id="image_hd_agent",
        display_name="图片高清增强",
        api_base="/media/image-hd",
        labs_href="/media/image-hd",
        description="SeaDance 高清增强：提升细节、锐度与分辨率（1K/2K/4K）",
        intent_keywords=(
            "高清增强", "图片高清", "seedance增强", "seedance 增强", "细节增强",
            "纹理增强", "锐化图片", "锐化照片", "hd enhance", "seedance enhance",
            "image hd", "高清处理",
        ),
        recipe_categories=("enhance", "hd"),
    ),
    AssistantCatalogEntry(
        tool_key="shortDrama",
        agent_id="short_drama_agent",
        display_name="AI 短剧",
        api_base="/short-drama",
        labs_href="/media/short-drama",
        description="短剧导演：剧本、分镜、场景生成与成片",
        intent_keywords=(
            "短剧", "微电影", "ai短剧", "短剧导演", "微短剧", "短剧剧本", "短剧分镜",
            "short drama", "micro drama", "short film", "short drama script",
            "甜宠短剧", "悬疑短剧", "古风短剧", "搞笑短剧",
        ),
        recipe_categories=("pre", "produce"),
    ),
    AssistantCatalogEntry(
        tool_key="podcast",
        agent_id="podcast_agent",
        display_name="AI 播客",
        api_base="/podcast",
        labs_href="/create/podcast",
        description="播客制作：策划、脚本、封面、配音与发布",
        intent_keywords=(
            "播客", "podcast", "电台", "音频节目", "播客脚本", "播客策划",
            "shownotes", "播客封面", "主播对话", "访谈脚本", "播客制作",
            "podcast script", "podcast cover", "podcast plan",
        ),
        recipe_categories=("plan", "write", "design", "audio", "publish"),
    ),
    AssistantCatalogEntry(
        tool_key="music",
        agent_id="music_agent",
        display_name="AI 音乐",
        api_base="/music",
        labs_href="/media/music",
        description="AI 音乐制作：文本/歌词生成音乐、BGM",
        intent_keywords=(
            "ai音乐", "生成音乐", "音乐制作", "bgm", "背景音乐", "配乐",
            "歌词生成音乐", "文本生成音乐", "suno", "minimax music",
            "music generation", "ai music", "generate music", "soundtrack",
        ),
        recipe_categories=("compose", "video"),
    ),
)


def list_assistants() -> list[dict]:
    return [entry.to_dict() for entry in ASSISTANT_CATALOG]


def iter_keyword_rules() -> Iterable[tuple[list[str], str, float]]:
    for entry in ASSISTANT_CATALOG:
        confidence = 0.94 if entry.requires_approval else 0.93
        yield list(entry.intent_keywords), entry.agent_id, confidence


def get_by_agent_id(agent_id: str | None) -> AssistantCatalogEntry | None:
    if not agent_id:
        return None
    for entry in ASSISTANT_CATALOG:
        if entry.agent_id == agent_id:
            return entry
    return None

