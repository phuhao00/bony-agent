"""
意图路由器 (Intent Router)

两级路由策略:
1. 关键词快速匹配 (零延迟)
2. LLM 兜底分类 (需要 API 调用)

返回 RouteResult 告知 Orchestrator 应该将请求分派给哪个 Agent。
"""

import asyncio
import re
import time
from dataclasses import dataclass
from typing import List, Optional
from core.assistant_catalog import iter_keyword_rules
from core.assistant_intent_resolver import resolve_assistant_intent
from utils.logger import setup_logger

logger = setup_logger("intent_router")


@dataclass
class RouteResult:
    """路由结果"""
    agent_id: str       # 目标 Agent ID
    confidence: float   # 置信度 0-1
    reason: str         # 路由原因 (调试用)


# ------------------------------------------------------------------
# 关键词 -> Agent ID 映射表
# ------------------------------------------------------------------
_KEYWORD_RULES = [
    *iter_keyword_rules(),
    # (关键词列表, agent_id, 优先级)
    # 内容审核
    (["审核", "合规", "敏感词", "检查内容", "review", "moderate", "审查", "违规"], "reviewer_agent", 0.95),

    # 视频剪辑（简单混剪）
    (["视频剪辑", "混剪", "拼接", "remix", "编辑视频", "视频编辑", "剪视频", "剪辑"], "video_editor_agent", 0.95),

    # OpenCut 专业剪辑
    ([
        "opencut", "专业剪辑", "多轨道", "关键帧", "画中画", "精准裁剪", "高级转场",
        "视频变速", "视频滤镜", "音轨替换", "提取音频", "文字叠加", "拆分视频",
    ], "opencut_agent", 0.96),

    # 长视频工坊（必须在泛化「视频」规则之前，否则会误进 media_agent）
    (
        [
            "长视频工坊",
            "长视频",
            "分段长视频",
            "long-form video",
            "long video",
            "分钟长视频",
        ],
        "long_video_agent",
        0.97,
    ),

    # 媒体生成 - 明确的图片/海报/封面生成意图（优先命中）
    ([
        "封面图", "头图", "banner", "海报", "宣传图", "配图", "插图", "主图",
        "生成图片", "生成一张图", "生成图", "文生图", "画一张", "画个",
        "做一张图", "做张图",
        # 「生成一只猫」不含图/画/海报。更长的文案/脚本关键词仍优先。
        "生成一只", "画一只", "来一张",
    ], "media_agent", 0.95),

    # 媒体生成 (图片/视频)
    (["图片", "画", "照片", "海报", "image", "picture", "photo", "生成图", "作图", "画图", "AI绘画"], "media_agent", 0.90),
    (["视频", "video", "动画", "animation", "生成视频", "AI视频", "做视频"], "media_agent", 0.90),

    # 发布/投稿
    (["发布", "上传", "投稿", "哔哩哔哩", "b站", "bilibili", "小红书", "抖音", "快手", "youtube", "twitter"], "media_agent", 0.80),

    # 脚本创作 (细分类)
    (["脚本", "分镜", "storyboard", "拍摄脚本", "视频脚本", "脚本创作"], "script_writer_agent", 0.92),

    # 文案创作 (细分类)
    (["文案", "软文", "种草文", "标题", "copywriting", "推文", "笔记", "种草"], "copywriter_agent", 0.92),

    # 热点分析
    (["热点", "趋势", "trend", "热搜", "热门", "榜单", "游戏资讯", "游戏推荐", "喜加一", "史低"], "trend_analyst_agent", 0.92),

    # 联网 / 实时信息（必须在 creative_agent 兜底之前）
    (
        [
            "天气", "weather", "气温", "forecast", "空气质量", "aqi",
            "实时", "最新", "查一下", "搜索", "news", "股价", "汇率",
            "exchange rate",
        ],
        "creative_agent",
        0.96,
    ),

    # 创意创作 (兜底)
    (["创作", "内容", "创意", "write", "create"], "creative_agent", 0.85),
]


class IntentRouter:
    """意图路由器"""

    def __init__(self, available_agent_ids: Optional[List[str]] = None):
        self._available = set(available_agent_ids) if available_agent_ids else None

    def _is_available(self, agent_id: str) -> bool:
        if self._available is None:
            return True
        return agent_id in self._available

    # ------------------------------------------------------------------
    # 快速路径: 关键词匹配
    # ------------------------------------------------------------------
    def _best_keyword(self, text: str) -> tuple[Optional[RouteResult], int]:
        """Pick the longest hit, then the higher confidence. Short words like 视频 must not beat 视频脚本."""
        best_len = -1
        best_conf = -1.0
        best: Optional[RouteResult] = None
        for keywords, agent_id, confidence in _KEYWORD_RULES:
            if not self._is_available(agent_id):
                continue
            for kw in keywords:
                if not kw or kw not in text:
                    continue
                length = len(kw)
                if length > best_len or (length == best_len and confidence > best_conf):
                    best_len = length
                    best_conf = confidence
                    best = RouteResult(
                        agent_id=agent_id,
                        confidence=confidence,
                        reason=f"keyword_match: '{kw}'",
                    )
        if best is None:
            return None, 0
        return best, best_len

    def _keyword_route(self, user_input: str) -> Optional[RouteResult]:
        text = user_input.lower()
        keyword_result, keyword_len = self._best_keyword(text)
        smart_candidate = resolve_assistant_intent(
            user_input,
            available_agent_ids=self._available,
        )
        if smart_candidate:
            same_agent = keyword_result is not None and smart_candidate.agent_id == keyword_result.agent_id
            smart_len = 0
            for signal in smart_candidate.signals:
                if signal.startswith("keyword:"):
                    smart_len = max(smart_len, len(signal.split(":", 1)[1]))
            if keyword_result is None or same_agent or smart_len > keyword_len:
                logger.info(
                    "🧠 [router] smart intent hit: %s score=%.2f conf=%.2f reason=%s",
                    smart_candidate.agent_id,
                    smart_candidate.score,
                    smart_candidate.confidence,
                    smart_candidate.reason,
                )
                return RouteResult(
                    agent_id=smart_candidate.agent_id,
                    confidence=smart_candidate.confidence,
                    reason=smart_candidate.reason,
                )
        if keyword_result is not None:
            logger.info(
                "🎯 [router] keyword hit: %s → %s (conf=%.2f)",
                keyword_result.reason,
                keyword_result.agent_id,
                keyword_result.confidence,
            )
            return keyword_result
        logger.debug("[router] no keyword match for input=%.60r", user_input[:60])
        return None

    # ------------------------------------------------------------------
    # 慢速路径: LLM 兜底
    # ------------------------------------------------------------------
    async def _llm_route(self, user_input: str) -> RouteResult:
        """使用 LLM 判断应分派给哪个 Agent (async, non-blocking)"""
        logger.info("[router] falling back to LLM route | input=%.80r", user_input[:80])
        t0 = time.monotonic()
        try:
            from core.dsh_chat_model import build_dsh_chat_model
            from agents.registry import AgentRegistry

            registry = AgentRegistry()
            agents_info = registry.list_all()

            # 构建可选 Agent 描述
            options = "\n".join(
                f"- {a['agent_id']}: {a['description']} (能力: {', '.join(a['capabilities'])})"
                for a in agents_info
                if self._is_available(a["agent_id"])
            )

            prompt = (
                "你是一个意图推断专家。根据用户请求，从以下 Agent 中选择最合适的一个。\n"
                "用户的输入可能很简短或模糊——你必须大胆推断意图，不能说需要更多信息。\n"
                "只需回复 Agent ID，不要任何解释。\n\n"
                "推断规则（按优先级）：\n"
                "- 涉及图片/海报/宣传图/画 → media_agent\n"
                "- 涉及较长成片、多分镜连续叙事、明确要求长视频/长视频工坊 → long_video_agent\n"
                "- 涉及短视频/单段视频生成、图生视频（非长片分镜）→ media_agent\n"
                "- 涉及视频剪辑/混剪/拼接 → video_editor_agent\n"
                "- 涉及专业剪辑/OpenCut/多轨道/画中画/精准裁剪/高级转场/视频变速/滤镜 → opencut_agent\n"
                "- 涉及脚本/分镜/拍摄计划 → script_writer_agent\n"
                "- 涉及文案/种草/标题/推文/笔记 → copywriter_agent\n"
                "- 涉及热点/趋势/榜单 → trend_analyst_agent\n"
                "- 涉及审核/合规/敏感词 → reviewer_agent\n"
                "- 涉及天气/新闻/股价/汇率/实时信息/需要联网查询 → creative_agent\n"
                "- 其他创作需求 → creative_agent\n\n"
                f"可选 Agent:\n{options}\n\n"
                f"用户请求: {user_input}\n\n"
                "回复格式: agent_id（仅此一行）"
            )

            # 只做路由判定：DshChatModel 一次性补全（sdk-minimal），不走 ChatOpenAI，不带工具。
            llm = build_dsh_chat_model(temperature=0.0)
            result = await asyncio.wait_for(llm.ainvoke(prompt), timeout=15.0)
            elapsed = time.monotonic() - t0
            chosen = result.content.strip().lower().replace('"', "").replace("'", "")
            logger.info(
                "[router] LLM responded in %.3fs | raw=%r chosen=%r",
                elapsed, result.content.strip()[:80], chosen,
            )

            # 验证返回的 agent_id 存在
            valid_ids = {a["agent_id"] for a in agents_info}
            if chosen in valid_ids and self._is_available(chosen):
                logger.info("[router] 🤖 LLM route → %s (conf=0.75)", chosen)
                return RouteResult(agent_id=chosen, confidence=0.75, reason=f"llm_classification")
            logger.warning("[router] LLM returned unknown agent_id=%r | valid=%s", chosen, sorted(valid_ids))

        except Exception as e:
            logger.warning("[router] LLM routing failed after %.3fs: %s", time.monotonic() - t0, e, exc_info=True)

        # 兜底: 使用 creative_agent（最通用）
        fallback = "creative_agent"
        if not self._is_available(fallback):
            fallback = "media_agent"
        logger.warning("[router] ⚠️ fallback route → %s", fallback)
        return RouteResult(agent_id=fallback, confidence=0.5, reason="fallback")

    # ------------------------------------------------------------------
    # 主入口
    # ------------------------------------------------------------------
    async def route(self, user_input: str) -> RouteResult:
        """
        对用户输入进行意图路由 (async, non-blocking)。

        Returns:
            RouteResult(agent_id, confidence, reason)
        """
        logger.info("[router] route() input_len=%d preview=%.80r", len(user_input), user_input[:80])
        # 1. 关键词快速路径
        result = self._keyword_route(user_input)
        if result:
            logger.info(
                "[router] resolved via keyword: %s conf=%.2f",
                result.agent_id, result.confidence,
            )
            return result

        # 2. LLM 兜底
        result = await self._llm_route(user_input)
        logger.info(
            "[router] resolved via LLM: %s conf=%.2f reason=%s",
            result.agent_id, result.confidence, result.reason,
        )
        return result
