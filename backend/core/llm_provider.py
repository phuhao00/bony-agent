"""
多供应商 LLM 配置中心

支持的供应商：
- zhipu (智谱 AI) — GLM-5.3 等当前文本模型，OpenAI 兼容 /api/paas/v4
- google (Google AI) — Gemini 系列
- deepseek — Harness 原生目录或自定义 OpenAI 兼容网关
- bytedance (字节火山方舟 / 豆包) — doubao-seed 当前文本模型
- jimeng (即梦 AI) — 图片/视频；聊天复用火山方舟
- alibaba (阿里通义千问 / DashScope) — Qwen 当前文本模型，OpenAI 兼容接口
- openai — GPT 系列
- openrouter — 聚合当前热门对话模型
- kuaishou (快手万擎) — KAT 文本模型，OpenAI 兼容网关（不是可灵视频）
- minimax — MiniMax-M3 系列，OpenAI 兼容 /v1
- freellm — 本机 FreeLLMAPI（OpenAI 兼容 /v1，统一密钥）

主对话只开放 DeepSeek（LLM_PROVIDER 默认 deepseek）。其他供应商的实现保留，
但 guard_chat_provider_update 不允许切过去。

DeepSeek 的模型目录不在这里维护：官方地址读已安装 Harness 的 sdk profile，
自建网关用 LLM_MODEL 和网关自己的 /models（见 core.dsh_catalog）。

所有聊天调用都走 DeepSeek Harness（见 core.dsh_chat_model / core.dsh_runtime），
没有 ChatOpenAI 回退。PROVIDERS 表仍用于 DSH provider patch、embedding、视觉 HTTP。
"""

import os
import re
import threading
from pathlib import Path
from typing import Any, Optional, List, Dict, Iterable
import time
import requests
from dataclasses import dataclass
from utils.logger import setup_logger

logger = setup_logger("llm_provider")


@dataclass
class ProviderConfig:
    """供应商配置"""
    name: str                # 供应商名称
    api_key_env: str         # 环境变量名
    base_url: str            # API 基础 URL
    default_model: str       # 默认模型
    available_models: list   # 可选模型列表
    embedding_model: str     # Embedding 模型 (空字符串表示无自有 embedding)
    embedding_provider: str  # Embedding 来源 ("self" 或 "zhipu" 等)
    extra_keys: list = None  # 额外的环境变量 (如 Jimeng 的 SK)


# 供应商注册表
PROVIDERS = {
    "zhipu": ProviderConfig(
        name="智谱 AI",
        api_key_env="ZHIPUAI_API_KEY",
        base_url="https://open.bigmodel.cn/api/paas/v4/",
        # 2026-11 开放平台模型概览里已开放 API 的文本模型。GLM-5.4 仍在安全评估，未列入。
        # glm-4-plus / glm-4 / glm-3-turbo 已不在现行语言模型清单。
        default_model="glm-5.3",
        available_models=[
            "glm-5.3",
            "glm-5.3-flash",
            "glm-5.3-flashx",
            "glm-5.2",
            "glm-5.1",
            "glm-5",
            "glm-4.7",
            "glm-4.7-flash",
            "glm-4.6",
            "glm-4.5-flash",
        ],
        embedding_model="embedding-2",
        embedding_provider="self",
    ),
    "alibaba": ProviderConfig(
        name="阿里通义千问（DashScope）",
        api_key_env="ALIBABA_API_KEY",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1/",
        # 2026-11 百炼北京地域仍在售的对话模型。qwen3.7-plus 为文档推荐起点，qwen4-max 为质量档。
        default_model="qwen3.7-plus",
        available_models=[
            "qwen3.7-plus",
            "qwen4-max",
            "qwen3.8-max",
            "qwen3.8-flash",
            "qwen3.7-max",
            "qwen3.7-flash",
            "qwen3.6-plus",
            "qwen3.6-flash",
            "qwen3.5-plus",
            "qwen3.5-flash",
            "qwen-plus",
            "qwen-plus-latest",
            "qwen-max",
            "qwen-max-latest",
            "qwen-flash",
            "qwen3-vl-plus",
            "qwen-vl-max-latest",
            "qwen-vl-plus-latest",
        ],
        embedding_model="text-embedding-v3",
        embedding_provider="self",
        extra_keys=["DASHSCOPE_API_KEY"],
    ),
    "google": ProviderConfig(
        name="Google AI",
        api_key_env="GOOGLE_API_KEY",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        default_model="gemini-2.0-flash",
        available_models=["gemini-2.0-flash", "gemini-1.5-pro", "gemini-1.5-flash", "gemini-2.0-flash-lite"],
        embedding_model="text-embedding-004",
        embedding_provider="self",
    ),
    "deepseek": ProviderConfig(
        name="DeepSeek",
        api_key_env="DEEPSEEK_API_KEY",
        base_url="https://api.deepseek.com/v1/",
        default_model="",  # resolved lazily from the installed Harness
        available_models=[],
        embedding_model="",
        embedding_provider="alibaba",  # DeepSeek 无 embedding，复用通义
    ),
    "bytedance": ProviderConfig(
        name="字节火山方舟 (豆包)",
        api_key_env="ARK_API_KEY",
        base_url="https://ark.cn-beijing.volces.com/api/v3/",
        # 2026-11-19 方舟模型列表「推荐」文本模型，不含即将下线的 doubao-seed-2-0-*-260215。
        default_model="doubao-seed-2-1-pro-260915",
        available_models=[
            "doubao-seed-2-1-pro-260915",
            "doubao-seed-2-1-lite-260915",
            "doubao-seed-2-1-turbo-260628",
            "doubao-seed-evolving",
            "doubao-seed-2-1-pro-260628",
            "doubao-seed-2-0-lite-260428",
            "doubao-seed-2-0-mini-260428",
        ],
        embedding_model="doubao-embedding",
        embedding_provider="self",
        extra_keys=["BYTEDANCE_API_KEY"],
    ),
    "jimeng": ProviderConfig(
        name="即梦 AI (火山引擎)",
        api_key_env="JIMENG_ACCESS_KEY",
        base_url="https://ark.cn-beijing.volces.com/api/v3/",  # 聊天走火山引擎 Ark
        default_model="doubao-seed-2-1-pro-260915",
        available_models=[
            "doubao-seed-2-1-pro-260915",
            "doubao-seed-2-1-lite-260915",
            "doubao-seed-2-1-turbo-260628",
            "doubao-seed-evolving",
        ],
        embedding_model="",
        embedding_provider="alibaba",
        extra_keys=["JIMENG_SECRET_KEY"],
    ),
    "openai": ProviderConfig(
        name="OpenAI",
        api_key_env="OPENAI_API_KEY",
        base_url="https://api.openai.com/v1/",
        default_model="gpt-4o",
        available_models=["gpt-4o", "gpt-4o-mini", "gpt-4-turbo", "gpt-5.2"],
        embedding_model="text-embedding-3-small",
        embedding_provider="self",
    ),
    "ollama": ProviderConfig(
        name="Ollama (Local)",
        api_key_env="OLLAMA_API_KEY",
        base_url=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1/").rstrip("/") + "/",
        default_model=os.getenv("OLLAMA_MODEL", "llama3.2:3b"),
        available_models=[
            "llama3.2:3b",
            "llama3.2:1b",
            "qwen2.5:3b",
            "qwen2.5:7b",
            "gemma2:2b",
        ],
        embedding_model="",
        embedding_provider="alibaba",
    ),
    "openrouter": ProviderConfig(
        name="OpenRouter",
        api_key_env="OPENROUTER_API_KEY",
        base_url="https://openrouter.ai/api/v1/",
        # 2026-11-25 OpenRouter 热门对话模型（/api/v1/models）。不含图像/视频生成。
        default_model="deepseek/deepseek-v4.1-flash-1017",
        available_models=[
            "deepseek/deepseek-v4.1-flash-1017",
            "deepseek/deepseek-v4-pro",
            "anthropic/claude-opus-5.5",
            "anthropic/claude-sonnet-5.5",
            "anthropic/claude-fable-5.2",
            "google/gemini-4-neon",
            "google/gemini-4-carbon",
            "openai/gpt-6-luna",
            "z-ai/glm-5.3",
            "z-ai/glm-5.3-flash",
            "minimax/minimax-m3.1-flash",
            "moonshotai/kimi-k3.1-pro",
            "qwen/qwen4-max",
            "qwen/qwen3.7-plus",
            "qwen/qwen3.8-flash",
        ],
        embedding_model="",  # OpenRouter 暂不作为 Embedding 主力
        embedding_provider="alibaba",  # 复用通义 Embedding
    ),
    "kuaishou": ProviderConfig(
        name="快手万擎",
        api_key_env="KUAISHOU_API_KEY",
        # 预置 KAT 文本模型的 OpenAI 兼容网关。可灵是视频模型，不放进对话列表。
        base_url="https://wanqing.streamlakeapi.com/api/gateway/v1/endpoints/",
        default_model="KAT-Coder-Pro-V2.5",
        available_models=[
            "KAT-Coder-Pro-V2.5",
            "KAT-Coder-Air-V2.5",
            "KAT-Coder-Pro-V2",
        ],
        embedding_model="",
        embedding_provider="alibaba",
    ),
    "minimax": ProviderConfig(
        name="MiniMax",
        api_key_env="MINIMAX_API_KEY",
        # 国内 OpenAI 兼容根路径。国际站同模型可用 https://api.minimax.io/v1。
        # M2.5 / M2.7 已于 2026-11-18 下线，只保留 M3 系列。
        base_url="https://api.minimaxi.com/v1/",
        default_model="MiniMax-M3.1-Flash",
        available_models=[
            "MiniMax-M3.1-Flash",
            "MiniMax-M3",
        ],
        embedding_model="",
        embedding_provider="alibaba",
    ),
    "freellm": ProviderConfig(
        name="FreeLLMAPI",
        api_key_env="FREELLM_API_KEY",
        # 文档中的自托管 OpenAI 兼容地址。公共站点不提供托管推理端点。
        base_url=os.getenv("FREELLM_BASE_URL", "http://127.0.0.1:3001/v1/").rstrip("/") + "/",
        # Catalog 2026.11.25 via GET /v1/models: execution_status=ready, plus live
        # router aliases. Cooled/exhausted ids stay out (gpt-oss-120b, gpt-oss-20b,
        # llama-3.3-70b, mistral-small-3.2-24b). auto:fast / auto:cheap are gone.
        default_model="qwen3.8-27b",
        available_models=[
            "qwen3.8-27b",
            "auto",
            "fusion",
            "claude-haiku-4-5",
            "claude-sonnet-4-5",
            "claude-opus-4-5",
            "nemotron-3.5-super-vl",
            "nemotron-3-ultra-550b",
            "qwen3.6-27b",
            "qwen3.5-397b",
            "gemma-4-31b-heretic",
            "kilo-auto",
            "qwen3.5-9b",
            "free-router",
            "nemotron-3.5-lightning",
            "nemotron-3-nano-omni-reasoning",
            "qwen2.5-vl-72b",
            "gemma-4-e4b-uncensored-aggressive",
            "gemma-4-e4b-uncensored-hauhaucs-aggressive-q4-k-m",
            "llama-3.2-3b",
            "llama-3-2-3b-instruct",
            "llama-3-2-3b-instruct-q4-k-m",
            "qwen3-4b-nymphaea-rp-i1-q4-k-s",
            "qwen3.5-0.8b",
            "qwen3guard-gen-8b",
            "llama-3.2-1b-unsloth",
            "llama-3-2-1b-instruct",
            "qwen3-0.6b-iq4",
            "qwen3guard-gen-0.6b",
            "impish-llama-4b",
            "llama-3-stheno-8b-v3.2",
            "llama-3-super-nova-rp-8b",
            "ctx65536-magidonia-24b-heretic",
            "behemoth-x-123b-v2-1",
            "thedrummer-behemoth-128b-v3-q4-k-m",
            "cydonia-24b-v4.3",
            "skyfall-31b-v4.2",
            "angelic-eclipse-12b",
            "forgotten-safeword-22b",
            "impish-bloodmoon-12b",
            "l3-8b-stheno-v3-2-q5-k-m",
            "mini-magnum-12b-v1.1",
            "mn-violet-lotus-12b-q8-0",
            "qwen2.5-coder-3b-instruct",
            "thea-rp-3b-25r",
            "cerebras-gpt-111m-instruct",
            "pythia-70m-deduped",
        ],
        embedding_model="",
        embedding_provider="alibaba",
    ),
}

# 各供应商默认视觉模型（图片理解 / OCR 降级；勿与 LLM_MODEL 文本模型混用）
VISION_MODELS: Dict[str, str] = {
    "alibaba": "qwen-vl-max-latest",
    "zhipu": "glm-5.3-flash",
    "google": "gemini-2.0-flash",
    "openai": "gpt-4o",
    "bytedance": "doubao-seed-2-1-pro-260915",
    "jimeng": "doubao-seed-2-1-pro-260915",
    "openrouter": "google/gemini-4-neon",
    "minimax": "MiniMax-M3.1-Flash",
}

# 一家多名只放在这里。键不会进入 PROVIDERS，因此设置页、/config/provider
# 和 Harness 路由都不会为别名再开一张卡。
_PROVIDER_ALIASES = {
    "": "alibaba",
    "dashscope": "alibaba",
    "qwen": "alibaba",
    "qwan": "alibaba",
    "tongyi": "alibaba",
    "通义": "alibaba",
    "doubao": "bytedance",
    "ark": "bytedance",
    "volcengine": "bytedance",
    "火山方舟": "bytedance",
    "豆包": "bytedance",
    "wanqing": "kuaishou",
    "streamlake": "kuaishou",
    "minimaxi": "minimax",
}


def _normalize_provider_id(provider_id: str) -> str:
    pid = (provider_id or "alibaba").strip().lower()
    return _PROVIDER_ALIASES.get(pid, pid) or "alibaba"


def is_vision_capable_model(model: str) -> bool:
    """判断模型是否可能支持 image_url 多模态输入。"""
    m = (model or "").strip().lower()
    if not m:
        return False
    vision_hints = (
        "vl", "vision", "4v", "gpt-4o", "gemini", "nemotron-nano-2-vl",
        "doubao-1.5-vision", "glm-4v", "glm-5.3-flash",
        "doubao-seed-2", "doubao-seed-evolving",
        "minimax-m3",
        "qwen-vl", "qwen2-vl", "qwen2.5-vl", "qwen3-vl",
    )
    if any(h in m for h in vision_hints):
        return True
    text_only_hints = (
        "qwen-max", "qwen-plus", "qwen-turbo", "qwen-long", "qwen3-max",
        "qwen2.5-72b-instruct", "qwen2.5-32b-instruct", "qwen2.5-14b-instruct",
        "glm-4-plus", "glm-4-flash", "glm-4.7", "glm-3-turbo",
        "doubao-1.5-pro", "doubao-seed",
    )
    if any(h in m for h in text_only_hints):
        return False
    return False


def deepseek_vision_model() -> str:
    """Image-input model for Harness vision turns, never guessed.

    On the official endpoint it must carry ``image`` in the Harness catalog's
    ``inputModalities``. On a custom gateway only ``LLM_VISION_MODEL`` counts.
    """
    configured = (os.getenv("LLM_VISION_MODEL") or "").strip()
    if not deepseek_on_official_api():
        return configured
    from core.dsh_catalog import official_catalog

    _default, rows = official_catalog()
    image_ids = [row["id"] for row in rows if "image" in (row.get("inputModalities") or [])]
    if configured:
        return configured if configured in image_ids else ""
    current = get_current_model()
    if current in image_ids:
        return current
    return image_ids[0] if image_ids else ""


def default_vision_model_for_provider(provider_id: Optional[str] = None) -> str:
    pid = _normalize_provider_id(provider_id or get_provider_id())
    if pid == "deepseek":
        return deepseek_vision_model()
    return VISION_MODELS.get(pid) or "qwen-vl-max"


def get_vision_model(provider_id: Optional[str] = None) -> str:
    """
    获取图片视觉理解专用模型。
    优先 LLM_VISION_MODEL；否则按供应商映射。
    绝不返回纯文本对话模型（如 qwen-max / LLM_MODEL）。
    """
    pid = _normalize_provider_id(provider_id or get_provider_id())
    if pid == "deepseek":
        return default_vision_model_for_provider(pid)
    override = (os.getenv("LLM_VISION_MODEL") or "").strip()
    chosen: Optional[str] = None

    if override:
        if is_vision_capable_model(override):
            chosen = override
        else:
            logger.warning(
                "LLM_VISION_MODEL=%s is text-only or unknown; using provider vision model",
                override,
            )

    if not chosen:
        chosen = default_vision_model_for_provider(pid)

    if not is_vision_capable_model(chosen):
        fallback = default_vision_model_for_provider(pid)
        logger.error(
            "Refusing text-only vision model %s (provider=%s); using %s",
            chosen,
            pid,
            fallback,
        )
        chosen = fallback

    return chosen


def _is_qwen_vision_model(model: str) -> bool:
    m = (model or "").strip().lower()
    if not m:
        return False
    if any(h in m for h in ("qwen-vl", "qwen2-vl", "qwen2.5-vl", "qwen3-vl")):
        return True
    return m.startswith("qwen") and "vl" in m


def resolve_vision_credentials() -> tuple[str, str, Optional[str], ProviderConfig]:
    """
    解析视觉 API 的 provider、model、api_key、config。

    - 支持 LLM_VISION_PROVIDER 单独指定视觉供应商（如 alibaba / qwen）
    - Qwen VL 模型自动走 DashScope（ALIBABA_API_KEY / DASHSCOPE_API_KEY）
    - 当前对话 provider 无 Key 时，若配置了通义 Key 则降级使用 alibaba 视觉模型
    """
    if get_provider_id() == "deepseek":
        return "deepseek", deepseek_vision_model(), get_api_key("deepseek"), get_provider_config()
    override_pid = (os.getenv("LLM_VISION_PROVIDER") or "").strip()
    pid = _normalize_provider_id(override_pid) if override_pid else get_provider_id()
    model = get_vision_model(pid)

    if _is_qwen_vision_model(model) and pid != "alibaba":
        ali_key = get_api_key("alibaba")
        if ali_key:
            pid = "alibaba"
            if not override_pid:
                model = get_vision_model("alibaba")

    key = get_api_key(pid)
    if not key:
        ali_key = get_api_key("alibaba")
        if ali_key:
            pid = "alibaba"
            model = get_vision_model("alibaba")
            key = ali_key

    config = PROVIDERS.get(pid) or PROVIDERS["alibaba"]
    return pid, model, key, config


def get_provider_id() -> str:
    """获取当前供应商 ID"""
    return _normalize_provider_id(os.getenv("LLM_PROVIDER") or "deepseek")


def get_current_model() -> str:
    """获取当前使用的模型（支持 LLM_MODEL 覆盖）。

    自建网关不猜测默认型号。
    """
    custom_model = os.getenv("LLM_MODEL", "").strip()
    if custom_model:
        return custom_model
    if get_provider_id() == "deepseek":
        return deepseek_default_model()
    config = get_provider_config()
    return config.default_model


def get_rag_llm_model() -> str:
    """
    知识库智能检索（LlamaIndex query engine）使用的文本模型。
    优先 RAG_LLM_MODEL，否则与对话一致（LLM_MODEL / 供应商 default_model）。
    """
    override = (os.getenv("RAG_LLM_MODEL") or "").strip()
    if override:
        return override
    return get_current_model()


def get_alibaba_base_url() -> str:
    """通义 / Model Studio OpenAI 兼容地址，支持 DASHSCOPE_BASE_URL / ALIBABA_BASE_URL 覆盖。"""
    raw = (
        os.getenv("DASHSCOPE_BASE_URL")
        or os.getenv("ALIBABA_BASE_URL")
        or PROVIDERS["alibaba"].base_url
    ).strip()
    if not raw.endswith("/"):
        raw += "/"
    return raw


def get_provider_config() -> ProviderConfig:
    """获取当前供应商配置"""
    from dataclasses import replace

    provider_id = get_provider_id()
    config = PROVIDERS.get(provider_id)
    if not config:
        logger.warning(f"Unknown provider '{provider_id}', falling back to 'alibaba'")
        config = PROVIDERS["alibaba"]
    if provider_id == "alibaba" or config is PROVIDERS["alibaba"]:
        config = replace(config, base_url=get_alibaba_base_url())
    elif provider_id == "freellm":
        config = replace(config, base_url=get_freellm_base_url())
    elif provider_id == "deepseek":
        config = replace(config, base_url=get_deepseek_base_url())
    return config


class LLMAccessError(Exception):
    """可直接展示给用户的供应商接入错误。消息里不含密钥。"""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = int(status_code)
        self.safe_message = message


_PLACEHOLDER_KEYS = {
    "sk-placeholder",
    "your_api_key",
    "your-api-key",
    "your_key",
    "changeme",
    "xxx",
    "todo",
    "none",
    "null",
    "undefined",
    "placeholder",
    "test",
}

_BASE_URL_ENV_VARS = {"DASHSCOPE_BASE_URL", "ALIBABA_BASE_URL", "DEEPSEEK_BASE_URL"}


def project_backend_env_path() -> Path:
    return Path(__file__).resolve().parents[1] / ".env"


def clean_secret(value: Optional[str]) -> Optional[str]:
    """去掉首尾空白和成对引号。不改动密钥内部字符。"""
    if value is None:
        return None
    text = str(value).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        text = text[1:-1].strip()
    return text or None


def credential_env_names() -> set:
    names = {
        "LLM_PROVIDER",
        "LLM_MODEL",
        "AI_RUNTIME",
        "ARK_API_KEY",
        "DASHSCOPE_API_KEY",
        *_BASE_URL_ENV_VARS,
    }
    for cfg in PROVIDERS.values():
        names.add(cfg.api_key_env)
        for extra in cfg.extra_keys or []:
            names.add(extra)
    return names


def apply_project_dotenv_overrides(env_path: Optional[os.PathLike] = None) -> List[str]:
    """让 backend/.env 里的非空 LLM 配置盖过进程环境。

    python-dotenv 默认不覆盖已存在的变量。start_local.sh 若事先 export 了
    密钥，会一直挡住 .env。这里只覆盖白名单，且跳过空值，避免把别的槽位清空。
    """
    path = Path(env_path) if env_path else project_backend_env_path()
    if not path.is_file():
        return []
    try:
        from dotenv import dotenv_values

        parsed = dotenv_values(path)
    except Exception as exc:
        logger.warning("Failed to read %s for LLM overrides: %s", path, exc)
        return []

    applied: List[str] = []
    for name in sorted(credential_env_names()):
        if name not in parsed:
            continue
        cleaned = clean_secret(None if parsed.get(name) is None else str(parsed.get(name)))
        if not cleaned:
            continue
        if os.environ.get(name) == cleaned:
            continue
        os.environ[name] = cleaned
        applied.append(name)
    if applied:
        logger.info("backend/.env overrode process env for: %s", ", ".join(applied))
    return applied


def provider_label(provider_id: Optional[str] = None) -> str:
    pid = _normalize_provider_id(provider_id or get_provider_id())
    cfg = PROVIDERS.get(pid)
    name = cfg.name if cfg else pid
    return f"{name}（{pid}）"


def credential_hint(provider_id: Optional[str] = None) -> str:
    pid = _normalize_provider_id(provider_id or get_provider_id())
    if pid == "alibaba":
        return "ALIBABA_API_KEY 或 DASHSCOPE_API_KEY"
    if pid == "bytedance":
        return "ARK_API_KEY 或 BYTEDANCE_API_KEY"
    cfg = PROVIDERS.get(pid)
    if not cfg:
        return "对应供应商的 API 密钥环境变量"
    return cfg.api_key_env


def provider_id_for_env(env_var: str) -> Optional[str]:
    if env_var in {"ALIBABA_API_KEY", "DASHSCOPE_API_KEY", "DASHSCOPE_BASE_URL", "ALIBABA_BASE_URL"}:
        return "alibaba"
    if env_var == "DEEPSEEK_BASE_URL":
        return "deepseek"
    if env_var in {"ARK_API_KEY", "BYTEDANCE_API_KEY"}:
        return "bytedance"
    for pid, cfg in PROVIDERS.items():
        if env_var == cfg.api_key_env or env_var in (cfg.extra_keys or []):
            return pid
    return None


def classify_api_key(provider_id: str, key: Optional[str]) -> Optional[str]:
    """明显不能用的密钥。返回 missing / whitespace / placeholder / too_short，可用则 None。"""
    pid = _normalize_provider_id(provider_id)
    if pid == "ollama":
        return None
    if not key:
        return "missing"
    if any(ch.isspace() for ch in key):
        return "whitespace"
    lowered = key.lower()
    if (
        lowered in _PLACEHOLDER_KEYS
        or lowered.startswith("your_")
        or lowered.startswith("sk-xxx")
        or "请填写" in key
        or "请替换" in key
    ):
        return "placeholder"
    if len(key) < 8:
        return "too_short"
    return None


def _key_problem_message(provider_id: str, problem: str) -> str:
    label = provider_label(provider_id)
    hint = credential_hint(provider_id)
    model_id = (get_current_model() or "").strip() or "当前模型"
    if problem == "missing":
        return (
            f"未配置 {label} 的 API 密钥。当前模型是 {model_id}。"
            f"请设置 {hint}，写入 backend/.env 或在设置页保存后再对话。"
        )
    reason = {
        "whitespace": "含空格或换行",
        "placeholder": "仍是占位符",
        "too_short": "长度过短",
    }.get(problem, "格式不正确")
    return (
        f"{label} 的 API 密钥格式无效（{reason}）。"
        f"请检查 {hint}，去掉引号、空格和占位符后再保存。"
    )


def ensure_chat_credentials(provider_id: Optional[str] = None) -> str:
    """对话前检查当前供应商密钥。本地 Ollama 不要求云端密钥。"""
    pid = _normalize_provider_id(provider_id or get_provider_id())
    if pid == "ollama":
        return get_api_key(pid) or "ollama"
    key = get_api_key(pid)
    problem = classify_api_key(pid, key)
    if problem:
        raise LLMAccessError(400, _key_problem_message(pid, problem))
    if pid == "freellm" and freellm_model_is_cooling(get_current_model()):
        raise LLMAccessError(429, freellm_cooling_message())
    return key or ""


def clean_provider_api_keys(api_keys: Dict[str, str]) -> Dict[str, str]:
    """清洗即将写入环境的密钥。格式明显非法时拒绝，且不返回原值。"""
    cleaned: Dict[str, str] = {}
    for env_var, value in api_keys.items():
        if env_var in _BASE_URL_ENV_VARS:
            text = (value or "").strip()
            if text:
                cleaned[env_var] = text
            continue
        secret = clean_secret(value)
        if not secret:
            continue
        pid = provider_id_for_env(env_var) or get_provider_id()
        problem = classify_api_key(pid, secret)
        if problem and problem != "missing":
            raise LLMAccessError(400, _key_problem_message(pid, problem))
        cleaned[env_var] = secret
    return cleaned


def freellm_cooldown_db_path() -> Path:
    return Path(__file__).resolve().parents[2] / "storage" / "temp" / "freellmapi" / "data" / "freeapi.db"


def freellm_model_is_cooling(model: str, *, now_ms: Optional[int] = None) -> bool:
    """True when FreeLLMAPI has an unexpired cooldown row for this model id."""
    path = freellm_cooldown_db_path()
    if not model or not path.is_file():
        return False
    import sqlite3

    moment = int(time.time() * 1000) if now_ms is None else int(now_ms)
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return False
    try:
        rows = conn.execute(
            "SELECT model_id FROM rate_limit_cooldowns WHERE expires_at_ms > ?",
            (moment,),
        ).fetchall()
    except sqlite3.Error:
        return False
    finally:
        conn.close()
    needle = model.strip().lower()
    for (cooled_id,) in rows:
        cooled = str(cooled_id or "").strip().lower()
        if cooled == needle or cooled.endswith("/" + needle):
            return True
    return False


def freellm_cooling_message(model: Optional[str] = None) -> str:
    model_id = (model or get_current_model() or "").strip() or "当前模型"
    return f"{provider_label('freellm')} 的模型 {model_id} 正在冷却，已停止调用。"


def rate_limit_message(provider_id: Optional[str] = None, model: Optional[str] = None) -> str:
    pid = _normalize_provider_id(provider_id or get_provider_id())
    model_id = (model or get_current_model() or "").strip() or "当前模型"
    if pid == "freellm":
        return (
            f"{provider_label(pid)} 的模型 {model_id} 正在冷却（上游返回 429），已停止调用。"
        )
    return (
        f"{provider_label(pid)} 调用失败：HTTP 429，模型 {model_id} 正在限流。请稍后再试。"
    )


# Router aliases, not concrete chat models. Auto-switch must not land on these.
_FREELLM_ROUTER_ALIASES = frozenset(
    {
        "auto",
        "fusion",
        "kilo-auto",
        "free-router",
    }
)
# Prefer open/free chat ids first; paid-style aliases only if nothing else is ready.
_FREELLM_DEFERRED_PREFIXES = ("claude-",)
_FREELLM_FAMILY_TOKENS = (
    "qwen",
    "llama",
    "gemma",
    "nemotron",
    "mistral",
    "deepseek",
    "gpt-oss",
)


def _freellm_family_key(model_id: str) -> str:
    text = (model_id or "").strip().lower()
    for family in _FREELLM_FAMILY_TOKENS:
        if text.startswith(family):
            return family
    if not text:
        return ""
    return text.split("-", 1)[0]


def freellm_first_ready_model(
    *,
    exclude: Optional[str] = None,
    now_ms: Optional[int] = None,
) -> Optional[str]:
    """First FreeLLM catalog model that is not in an active cooldown row.

    Prefer another model in the same family as ``exclude`` (e.g. qwen → qwen),
    then other concrete open models, then deferred aliases such as claude-*.
    """
    exclude_norm = (exclude or "").strip().lower()
    preferred_family = _freellm_family_key(exclude_norm) if exclude_norm else ""
    same_family: List[str] = []
    other: List[str] = []
    deferred: List[str] = []
    for model in PROVIDERS["freellm"].available_models:
        text = str(model or "").strip()
        if not text or text.lower() == exclude_norm:
            continue
        lowered = text.lower()
        if lowered in _FREELLM_ROUTER_ALIASES:
            continue
        if freellm_model_is_cooling(text, now_ms=now_ms):
            continue
        if any(lowered.startswith(prefix) for prefix in _FREELLM_DEFERRED_PREFIXES):
            deferred.append(text)
            continue
        if preferred_family and _freellm_family_key(lowered) == preferred_family:
            same_family.append(text)
        else:
            other.append(text)
    for pool in (same_family, other, deferred):
        if pool:
            return pool[0]
    return None


_FALLBACK_PROVIDER_ORDER = (
    "deepseek",
    "alibaba",
    "zhipu",
    "bytedance",
    "kuaishou",
    "openrouter",
    "minimax",
    "freellm",
)
_SWITCH_LOCK = threading.Lock()
_SWITCH_DONE = False


def reset_provider_switch_state() -> None:
    """Test hook. A process only auto-switches provider once."""
    global _SWITCH_DONE
    with _SWITCH_LOCK:
        _SWITCH_DONE = False


def _shutdown_dsh_after_switch() -> None:
    try:
        from core.dsh_runtime import shutdown_dsh_runtime

        shutdown_dsh_runtime()
    except Exception as exc:
        logger.warning("Harness reset after provider/model switch failed: %s", exc)


def usable_fallback_provider(exclude: Optional[str] = None) -> Optional[str]:
    """One other provider that already has a non-empty usable key. Never an empty slot."""
    current = _normalize_provider_id(exclude or get_provider_id())
    ordered = list(_FALLBACK_PROVIDER_ORDER)
    for pid in PROVIDERS:
        if pid not in ordered:
            ordered.append(pid)
    for pid in ordered:
        if pid == current or pid not in PROVIDERS:
            continue
        key = get_api_key(pid)
        if not key or classify_api_key(pid, key) is not None:
            continue
        if pid == "freellm" and freellm_first_ready_model() is None:
            continue
        return pid
    return None


# 429/502 can move once. 401/403/503 and a missing key stay on the current provider.
_NO_PROVIDER_SWITCH = frozenset({400, 401, 403, 503})


def try_one_freellm_model_switch(reason: "LLMAccessError") -> Optional[str]:
    """Stay on freellm but move LLM_MODEL to another catalog id that is not cooling."""
    if get_provider_id() != "freellm":
        return None
    if reason.status_code not in (429, 502):
        return None
    current = get_current_model()
    target = freellm_first_ready_model(exclude=current)
    if not target:
        return None
    os.environ["LLM_MODEL"] = target
    logger.info(
        "FreeLLM model switched %s → %s after HTTP %s",
        current,
        target,
        reason.status_code,
    )
    _shutdown_dsh_after_switch()
    return target


def try_one_provider_switch(reason: "LLMAccessError") -> Optional[str]:
    """Switch LLM_PROVIDER once to a provider that already has a key. Does not rotate models.

    503 model_not_found, 401, and a missing or rejected key stay put so the user
    sees that provider and the upstream reason. The target must already have a
    non-empty usable key; an empty Zhipu or OpenRouter slot is never selected.
    """
    if reason.status_code in _NO_PROVIDER_SWITCH:
        return None
    # Main chat stays on DeepSeek. Other provider implementations remain, but are not selected.
    return None
    global _SWITCH_DONE
    target: Optional[str] = None
    freellm_model: Optional[str] = None
    with _SWITCH_LOCK:
        if _SWITCH_DONE:
            return None
        target = usable_fallback_provider(get_provider_id())
        if not target:
            return None
        os.environ["LLM_PROVIDER"] = target
        if target == "freellm":
            freellm_model = freellm_first_ready_model() or PROVIDERS["freellm"].default_model
            os.environ["LLM_MODEL"] = freellm_model
        else:
            os.environ.pop("LLM_MODEL", None)
        _SWITCH_DONE = True
    logger.info("Chat provider switched to %s after HTTP %s", target, reason.status_code)
    _shutdown_dsh_after_switch()
    return target


def format_switch_notice(reason: "LLMAccessError", new_provider_id: str) -> str:
    model = get_current_model()
    return f"{reason.safe_message} 已改用 {provider_label(new_provider_id)} 的模型 {model}。"


def format_model_switch_notice(reason: "LLMAccessError", new_model: str) -> str:
    return f"{reason.safe_message} 已改用同供应商模型 {new_model}。"


def recover_from_access_error(reason: "LLMAccessError") -> Optional[str]:
    """Legacy provider policy only. DeepSeek errors must never change the route."""
    if get_provider_id() == "deepseek":
        return None
    model = try_one_freellm_model_switch(reason)
    if model:
        return format_model_switch_notice(reason, model)
    target = try_one_provider_switch(reason)
    if target:
        return format_switch_notice(reason, target)
    return None


def prepare_chat_provider() -> Optional[str]:
    """Check the current provider before a turn.

    FreeLLM cooldown first tries another catalog model on the same provider. Missing
    key or exhausted FreeLLM options raise unless another provider already has a key.
    """
    if get_provider_id() == "deepseek":
        from core.dsh_catalog import valid_id, validate_endpoint

        ensure_chat_credentials("deepseek")
        try:
            validate_endpoint(get_deepseek_base_url())
        except ValueError:
            raise LLMAccessError(400, "请检查 DEEPSEEK_BASE_URL。") from None
        if not valid_id(get_current_model()):
            raise LLMAccessError(400, "请在模型设置中选择 DeepSeek 模型，或配置 LLM_MODEL。")
        return None
    try:
        ensure_chat_credentials()
    except LLMAccessError as exc:
        notice = recover_from_access_error(exc)
        if not notice:
            raise
        return notice
    return None


def _iter_exceptions(exc: BaseException) -> Iterable[BaseException]:
    seen: set = set()
    stack: List[Optional[BaseException]] = [exc]
    while stack:
        current = stack.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        stack.append(getattr(current, "__cause__", None))
        stack.append(getattr(current, "__context__", None))


def _status_of(exc: BaseException) -> Optional[int]:
    for attr in ("status_code", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
    response = getattr(exc, "response", None)
    if response is not None:
        code = getattr(response, "status_code", None)
        if isinstance(code, int):
            return code
    return None


def explain_provider_failure(
    exc: BaseException,
    provider_id: Optional[str] = None,
) -> Optional[LLMAccessError]:
    """把上游 401/403/429/503 收成不含密钥的说明。其他异常返回 None。

    503 model_not_found 保持 503，不记成 429。
    """
    pid = _normalize_provider_id(provider_id or get_provider_id())
    status: Optional[int] = None
    blob_parts: List[str] = []
    for current in _iter_exceptions(exc):
        if isinstance(current, LLMAccessError):
            return current
        code = _status_of(current)
        name = type(current).__name__.lower()
        if code in (401, 403, 429, 503) and status is None:
            status = code
        if status is None and "authentication" in name:
            status = 401
        if status is None and "permission" in name:
            status = 403
        blob_parts.append(name)
        blob_parts.append(str(current).lower())
    blob = " ".join(blob_parts)
    if status is None or (status == 429 and "model_not_found" in blob):
        if re.search(r"(?<!\d)503(?!\d)", blob) or "model_not_found" in blob or "model not found" in blob:
            status = 503
        elif status is None and (
            re.search(r"(?<!\d)429(?!\d)", blob)
            or any(
                token in blob
                for token in (
                    "rate limit",
                    "rate_limit",
                    "too many requests",
                    "限流",
                    "正在冷却",
                )
            )
        ):
            status = 429
        elif status is None and any(
            token in blob
            for token in (
                "身份验证失败",
                "invalid api key",
                "incorrect api key",
                "invalid_api_key",
                "authenticationerror",
                "unauthorized",
            )
        ):
            status = 401
        elif status is None and re.search(r"\b401\b", blob):
            status = 401
        elif status is None and any(token in blob for token in ("permissiondenied", "forbidden", "access denied")):
            status = 403
    if status == 503:
        model_id = (get_current_model() or "").strip() or "当前模型"
        if "model_not_found" not in blob and "model not found" not in blob:
            return LLMAccessError(503, f"{provider_label(pid)} 调用失败：HTTP 503，服务暂时不可用。")
        return LLMAccessError(
            503,
            (
                f"{provider_label(pid)} 调用失败：HTTP 503，模型 {model_id} 不可用（model_not_found）。"
                "请改用该供应商已经开通的模型，不要把它当成限流。"
            ),
        )
    if status == 429:
        return LLMAccessError(429, rate_limit_message(pid))
    if status not in (401, 403):
        return None
    if status == 401:
        reason = "身份验证失败，密钥被供应商拒绝"
    else:
        reason = "供应商拒绝访问（权限不足或模型未开通）"
    model_id = (get_current_model() or "").strip() or "当前模型"
    return LLMAccessError(
        status,
        (
            f"{provider_label(pid)} 调用失败：HTTP {status}，模型 {model_id}，{reason}。"
            f"请核对 {credential_hint(pid)} 是否属于该供应商且仍然有效，"
            "在 backend/.env 或设置页更新后保存，再重新发起对话。"
        ),
    )


def as_llm_access_error(exc: BaseException) -> Optional[LLMAccessError]:
    for current in _iter_exceptions(exc):
        if isinstance(current, LLMAccessError):
            return current
    return explain_provider_failure(exc)


def access_failure_from_result(result: Any) -> Optional[LLMAccessError]:
    """Surface a 429 / auth failure hidden in an empty Harness turn."""
    if isinstance(result, str):
        text = result.strip()
        finish = ""
        events = None
    else:
        text = str(getattr(result, "final_response", "") or "").strip()
        finish = str(getattr(result, "finish_reason", "") or "").strip().lower()
        events = getattr(result, "events", None)
    parts = [text, finish]
    if isinstance(events, list):
        for event in events:
            if isinstance(event, dict) and event.get("error"):
                parts.append(str(event["error"]))
            if isinstance(event, dict) and event.get("message"):
                parts.append(str(event["message"]))
            if isinstance(event, dict) and event.get("type") in {
                "assistant/attempt", "turn/end", "agent/error", "llm/error", "assistant/error"
            }:
                data = event.get("data") or {}
                if isinstance(data, dict):
                    parts.extend(str(data.get(field) or "") for field in ("error", "reason", "failure", "message"))
    err = explain_provider_failure(RuntimeError("\n".join(parts)))
    failed_finish = finish in {"error", "failed", "failure"}
    if err is not None and (not text or failed_finish):
        return err
    if err is None and failed_finish and not text:
        pid = get_provider_id()
        return LLMAccessError(
            502,
            (
                f"{provider_label(pid)} 没有返回内容（结束原因：{finish}）。"
                f"请检查 {credential_hint(pid)}，或确认模型没有在冷却。"
            ),
        )
    return None


def scrub_secrets(text: str) -> str:
    """从将要返回或写入日志的文本里去掉密钥。"""
    if not text:
        return text
    redacted = text
    seen: set = set()
    for pid in list(PROVIDERS.keys()):
        key = get_api_key(pid)
        if key and len(key) >= 8 and key not in seen:
            seen.add(key)
            redacted = redacted.replace(key, "***")
    redacted = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}", r"\1***", redacted)
    redacted = re.sub(r"\b[A-Za-z0-9]{16,}\.[A-Za-z0-9]{8,}\b", "***", redacted)
    return redacted


def get_api_key(provider_id: Optional[str] = None) -> Optional[str]:
    """获取 API Key。通义千问同时认 ALIBABA_API_KEY 与阿里云示例中的 DASHSCOPE_API_KEY。"""
    pid = provider_id if provider_id is not None else get_provider_id()
    if pid == "alibaba":
        a = clean_secret(os.getenv("ALIBABA_API_KEY"))
        if a:
            return a
        return clean_secret(os.getenv("DASHSCOPE_API_KEY"))
    if pid == "bytedance":
        ark = clean_secret(os.getenv("ARK_API_KEY"))
        if ark:
            return ark
        return clean_secret(os.getenv("BYTEDANCE_API_KEY"))
    config = PROVIDERS.get(pid, PROVIDERS["alibaba"])
    return clean_secret(os.getenv(config.api_key_env))


def get_deepseek_base_url() -> str:
    """DeepSeek OpenAI 兼容根路径（含 /v1）。DEEPSEEK_BASE_URL 可指向自建网关。"""
    raw = (os.getenv("DEEPSEEK_BASE_URL") or PROVIDERS["deepseek"].base_url).strip()
    if not raw.endswith("/"):
        raw += "/"
    return raw


def deepseek_on_official_api(base_url: Optional[str] = None) -> bool:
    from core.dsh_catalog import official_endpoint

    return official_endpoint(base_url if base_url is not None else get_deepseek_base_url())


def deepseek_selectable_models() -> List[str]:
    from core.dsh_catalog import catalog

    return catalog()["models"]


def deepseek_default_model() -> str:
    from core.dsh_catalog import official_catalog

    return official_catalog()[0] if deepseek_on_official_api() else ""


def guard_chat_provider_update(
    provider: Optional[str],
    model: Optional[str],
) -> Optional[str]:
    """目前只开放 DeepSeek。拒绝把活跃对话供应商改成其他家。

    自建网关上，不在可选列表里的官方 id 也不能写成 LLM_MODEL。
    不删除其他供应商实现；只拦住这一次配置写入。
    """
    canonical: Optional[str] = None
    if provider is not None and str(provider).strip():
        canonical = _normalize_provider_id(provider)
        if canonical not in PROVIDERS:
            raise LLMAccessError(400, f"Unknown provider: {provider}")
        if canonical != "deepseek":
            raise LLMAccessError(
                400,
                "目前只开放 DeepSeek，不能切换到其他对话供应商。",
            )
    effective = canonical or get_provider_id()
    if model is not None:
        if effective != "deepseek" or model not in deepseek_selectable_models():
            raise LLMAccessError(400, "请选择当前 DeepSeek 目录中的模型，或先刷新目录。")
    return canonical


def get_freellm_base_url() -> str:
    """FreeLLMAPI 自托管 OpenAI 兼容根路径。文档默认 http://localhost:3001/v1。"""
    raw = (os.getenv("FREELLM_BASE_URL") or "http://127.0.0.1:3001/v1").strip()
    if not raw.endswith("/"):
        raw += "/"
    return raw


def get_ollama_base_url() -> str:
    raw = (os.getenv("OLLAMA_BASE_URL") or "http://127.0.0.1:11434/v1/").strip()
    if not raw.endswith("/"):
        raw += "/"
    return raw


def get_ollama_model() -> str:
    return (os.getenv("OLLAMA_MODEL") or "llama3.2:3b").strip()


def is_ollama_available(timeout: float = 1.5) -> bool:
    """Probe local Ollama tags endpoint."""
    base = get_ollama_base_url().rstrip("/v1").rstrip("/")
    try:
        resp = requests.get(f"{base}/api/tags", timeout=timeout)
        return resp.status_code == 200
    except Exception:
        return False


def get_chat_llm(
    temperature: float = 0.7,
    model: Optional[str] = None,
    streaming: bool = False,
    api_key: Optional[str] = None,
    provider_id: Optional[str] = None,
):
    """
    获取聊天 LLM 实例：DshChatModel（DeepSeek Harness sdk-minimal 补全）。

    AI_RUNTIME 不是 dsh 时直接报错，不回退到 ChatOpenAI。

    用法:
        from core.llm_provider import get_chat_llm
        llm = get_chat_llm(temperature=0.5)
    """
    runtime = (os.getenv("AI_RUNTIME") or "dsh").strip().lower()
    if runtime != "dsh":
        raise LLMAccessError(503, "主对话只使用 DeepSeek Harness，不会回退到 ChatOpenAI。")
    from core.dsh_chat_model import build_dsh_chat_model

    return build_dsh_chat_model(
        temperature=temperature,
        model=model,
        streaming=streaming,
        provider_id=provider_id,
    )


def get_embedding_config() -> dict:
    """
    获取 Embedding 模型配置。
    
    返回:
        {
            "provider": "zhipu" | "google" | "openai" | ...,
            "api_key": "...",
            "model": "embedding-2",
            "base_url": "..."
        }
    """
    config = get_provider_config()
    
    if config.embedding_provider == "self" and config.embedding_model:
        return {
            "provider": get_provider_id(),
            "api_key": get_api_key(),
            "model": config.embedding_model,
            "base_url": config.base_url,
        }
    else:
        # 回退到通义千问 embedding（不再依赖智谱）
        fallback = PROVIDERS["alibaba"]
        return {
            "provider": "alibaba",
            "api_key": get_api_key("alibaba"),
            "model": fallback.embedding_model,
            "base_url": fallback.base_url,
        }


def print_provider_info():
    """打印当前供应商信息（启动时调用）"""
    config = get_provider_config()
    provider_id = get_provider_id()
    current_model = get_current_model()
    has_key = "✅" if get_api_key() else "❌"
    logger.info(f"LLM Provider: {config.name} ({provider_id}), Model: {current_model}, API Key: {has_key}")
    return {
        "provider": provider_id,
        "name": config.name,
        "model": current_model,
        "has_key": bool(get_api_key()),
    }


# Cache for OpenRouter models
_OPENROUTER_CACHE = {
    "timestamp": 0,
    "models": []
}

def fetch_openrouter_models() -> list:
    """
    动态获取 OpenRouter 模型列表
    
    Strategy: STRICT CURATION
    Keep only the filtered top models defined in 'available_models' 
    plus maybe strictly ensuring the IDs are valid.
    
    Since the user complained about "too many unrelated", we will 
    mostly trust the static curated list but verify them against the API.
    """
    global _OPENROUTER_CACHE
    now = time.time()
    
    # Check cache (1 hour)
    if _OPENROUTER_CACHE["models"] and (now - _OPENROUTER_CACHE["timestamp"] < 3600):
        return _OPENROUTER_CACHE["models"]
    
    static_curated_models = PROVIDERS["openrouter"].available_models
    validated_models = []
    
    try:
        logger.info("Fetching fresh models from OpenRouter API...")
        resp = requests.get("https://openrouter.ai/api/v1/models", timeout=30)
        
        if resp.status_code == 200:
            data = resp.json()
            all_models_data = data.get("data", [])
            
            api_model_ids = {m["id"] for m in all_models_data}
            
            # Validate static curated models against the API response
            for model_id in static_curated_models:
                if model_id in api_model_ids:
                    validated_models.append(model_id)
            
            logger.info(f"Validated {len(validated_models)} curated models against API.")
        else:
            logger.warning(f"Failed to fetch OpenRouter models: Status {resp.status_code}")
    except Exception as e:
        logger.error(f"Error fetching OpenRouter models: {e}")
    
    # If dynamic fetch failed or found no valid models, fallback to the full static list
    if not validated_models:
        _OPENROUTER_CACHE["models"] = list(static_curated_models)
    else:
        _OPENROUTER_CACHE["models"] = validated_models
    
    # Update cache timestamp
    _OPENROUTER_CACHE["timestamp"] = now
            
    return _OPENROUTER_CACHE["models"]
