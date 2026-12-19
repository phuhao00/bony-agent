"""Assistant catalog for Labs deep links. It does not route main-chat turns."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal


RiskLevel = Literal["low", "medium", "high"]


@dataclass(frozen=True)
class AssistantCatalogEntry:
    tool_key: str
    agent_id: str
    display_name: str
    api_base: str
    labs_href: str
    description: str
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
        recipe_categories=("instruction", "inpaint", "remove", "reference", "outpaint", "logo_motion"),
    ),
    AssistantCatalogEntry(
        tool_key="imageSR",
        agent_id="image_sr_agent",
        display_name="4KAgent (图片超分)",
        api_base="/media/image-sr",
        labs_href="/media/image-sr",
        description="智能分析图像画质，并使用最适合的策略进行超分放大到 4K 或指定倍数",
        recipe_categories=("upscale", "enhance"),
    ),
    AssistantCatalogEntry(
        tool_key="imageHD",
        agent_id="image_hd_agent",
        display_name="图片高清增强",
        api_base="/media/image-hd",
        labs_href="/media/image-hd",
        description="SeaDance 高清增强：提升细节、锐度与分辨率（1K/2K/4K）",
        recipe_categories=("enhance", "hd"),
    ),
    AssistantCatalogEntry(
        tool_key="shortDrama",
        agent_id="short_drama_agent",
        display_name="AI 短剧",
        api_base="/short-drama",
        labs_href="/media/short-drama",
        description="短剧导演：剧本、分镜、场景生成与成片",
        recipe_categories=("pre", "produce"),
    ),
    AssistantCatalogEntry(
        tool_key="podcast",
        agent_id="podcast_agent",
        display_name="AI 播客",
        api_base="/podcast",
        labs_href="/create/podcast",
        description="播客制作：策划、脚本、封面、配音与发布",
        recipe_categories=("plan", "write", "design", "audio", "publish"),
    ),
    AssistantCatalogEntry(
        tool_key="music",
        agent_id="music_agent",
        display_name="AI 音乐",
        api_base="/music",
        labs_href="/media/music",
        description="AI 音乐制作：文本/歌词生成音乐、BGM",
        recipe_categories=("compose", "video"),
    ),
)


def list_assistants() -> list[dict]:
    return [entry.to_dict() for entry in ASSISTANT_CATALOG]


def get_by_agent_id(agent_id: str | None) -> AssistantCatalogEntry | None:
    if not agent_id:
        return None
    for entry in ASSISTANT_CATALOG:
        if entry.agent_id == agent_id:
            return entry
    return None

