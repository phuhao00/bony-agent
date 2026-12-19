"""
图片生成工具 — 独立模块
支持供应商: OpenRouter, OpenAI, 智谱, 即梦, Google
"""
import base64
import os
import re
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
import requests
from typing import Dict, Any
from langchain.tools import tool
from openai import OpenAI as OpenAIClient
from utils.logger import setup_logger

from tools.media_common import (
    _resolve_provider, _check_provider_capability, _get_provider_api_key,
    _get_provider_base_url, get_client,
    download_file, save_base64_image, load_media_registry, save_media_registry,
    OPENROUTER_IMAGE_MODEL, OUTPUT_DIR,
    jimeng_call,
    dashscope_submit_async, dashscope_wait_task,
)
from tools.memory_tools import save_generation_to_memory

logger = setup_logger("image_tools")


def _dashscope_image_uses_new_image_generation_api(model_id: str) -> bool:
    """万相新版文生图：image-generation/generation，结果为 choices[].message.content[].image"""
    if not model_id:
        return False
    if model_id.startswith("wan2.6-t2i"):
        return True
    if model_id.startswith("wan2.7-image"):
        return True
    return False


def _dashscope_legacy_text2image_body(prompt: str, model_id: str) -> Dict[str, Any]:
    """旧版 text2image/image-synthesis：wan2.5 及以下、wan2.2、wanx2.1、wanx-v1 等"""
    inp: Dict[str, Any] = {"prompt": prompt}
    params: Dict[str, Any] = {"n": 1}
    if model_id == "wanx-v1":
        params["style"] = "<auto>"
        params["size"] = "1024*1024"
    elif model_id.startswith("wan2.5"):
        params["size"] = "1280*1280"
    elif model_id.startswith("wan2.2") or model_id.startswith("wanx2.1"):
        params["size"] = "1024*1024"
    else:
        params["size"] = "1024*1024"
    return {"model": model_id, "input": inp, "parameters": params}


def _dashscope_new_image_generation_body(prompt: str, model_id: str) -> Dict[str, Any]:
    """新版 image-generation/generation：wan2.6-t2i、wan2.7-image*"""
    params: Dict[str, Any] = {
        "prompt_extend": True,
        "watermark": False,
        "n": 1,
        "negative_prompt": "",
    }
    if model_id.startswith("wan2.7-image"):
        params["size"] = "2K"
        params["thinking_mode"] = True
    else:
        params["size"] = "1280*1280"
    return {
        "model": model_id,
        "input": {
            "messages": [
                {
                    "role": "user",
                    "content": [{"text": prompt}],
                }
            ]
        },
        "parameters": params,
    }


def _dashscope_extract_image_url_from_output(out: Dict[str, Any]) -> str:
    for item in out.get("results") or []:
        if isinstance(item, dict) and item.get("url"):
            return str(item["url"])
    for choice in out.get("choices") or []:
        msg = choice.get("message") or {}
        for part in msg.get("content") or []:
            if isinstance(part, dict) and part.get("image"):
                u = part["image"]
                if isinstance(u, str) and u.startswith("http"):
                    return u
    return ""


# ============== 即梦图片生成 ==============

def _jimeng_generate_image(prompt: str) -> Dict:
    """即梦 AI 图片生成 4.0"""
    logger.info(f"[Jimeng] 图片生成: {prompt[:60]}...")

    model_name = "jimeng_high_aes_general_v21"
    body = {
        "req_key": model_name,
        "prompt": prompt,
        "width": 1024,
        "height": 1024,
        "seed": -1,
        "return_url": True,
        "logo_info": {"add_logo": False}
    }

    try:
        resp = jimeng_call("CVProcess", body)
        if resp.get("code") != 10000:
            return {"success": False, "error": f"即梦图片生成失败: {resp.get('message', resp)}"}

        data = resp.get("data", {})
        image_urls = data.get("image_urls", [])

        if image_urls:
            url = image_urls[0]
            local_path = download_file(url, ".png", "image")
            return {"success": True, "url": url, "local_path": local_path, "model": model_name}

        return {"success": False, "error": "即梦未返回图片数据"}
    except Exception as e:
        logger.error(f"[Jimeng] 图片生成异常: {e}", exc_info=True)
        return {"success": False, "error": str(e)}


def _save_verified_image_bytes(img_bytes: bytes, source_url: str = "(generated)") -> str:
    """校验真实图片魔数并落盘到 storage/outputs/，绝不把错误文本当作图片保存。"""
    if not img_bytes or len(img_bytes) < 2048:
        return ""
    ext = ""
    if img_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        ext = ".png"
    elif img_bytes[:3] == b"\xff\xd8\xff":
        ext = ".jpg"
    elif len(img_bytes) > 12 and img_bytes[:4] == b"RIFF" and img_bytes[8:12] == b"WEBP":
        ext = ".webp"
    if not ext:
        return ""

    filename = f"{uuid.uuid4()}{ext}"
    filepath = os.path.join(OUTPUT_DIR, filename)
    with open(filepath, "wb") as fh:
        fh.write(img_bytes)

    registry = load_media_registry()
    registry["images"].append({
        "filename": filename,
        "type": "image",
        "url": source_url,
        "local_path": filepath,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
    })
    save_media_registry(registry)
    return filepath


def _env_seconds(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, "") or default)
    except ValueError:
        return default
    return value if value > 0 else default


# The whole generate_image call must finish well inside the MCP tool-call timeout
# (core.augmented_llm.MCP_TOOL_CALL_TIMEOUT_S = 600s) and the turn's tool limit (630s),
# while leaving headroom for Harness's built-in gateway TCP connect retries.
DEEPSEEK_IMAGE_BUDGET_S = _env_seconds("DEEPSEEK_IMAGE_BUDGET_S", 180.0)

_deepseek_image_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="deepseek-native-image")

_DEEPSEEK_SVG_SYSTEM_PROMPT = (
    "You are an illustrator generating ONE standalone vector illustration as raw SVG.\n"
    "RULES:\n"
    "1. Output ONLY valid <svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 1024 1024\" "
    "width=\"1024\" height=\"1024\">...</svg> — NO markdown fences, NO commentary.\n"
    "2. Keep internal thinking ULTRA-BRIEF (under 30 words: pick 4 colors + 5 silhouette layers, "
    "do NOT calculate coordinates in prose; start <svg immediately). Use 25-40 clean SVG elements "
    "(total SVG under 4000 characters). Interpret any photo/camera terms as warm stylized illustration.\n"
    "3. Use <defs> with 2-4 smooth <linearGradient>/<radialGradient> palettes: fill the full "
    "1024x1024 canvas with an atmospheric background, soft ground contact shadow, layered "
    "subject shapes using organic Bézier <path> curves, warm highlights/shading, and glossy "
    "white eye catchlights when drawing animals or characters.\n"
    "4. STRICTLY FORBIDDEN: NEVER include <text>, letters, numbers, captions, signatures, "
    "watermarks, <script>, <foreignObject>, or external <image> URLs."
)

_DEEPSEEK_EDIT_SVG_SYSTEM_PROMPT = (
    "You are an illustrator editing the provided reference image according to the user's instruction.\n"
    "Observe the subject, pose, composition, colors, and scene in the input image, apply the "
    "requested modification faithfully, and output ONLY one standalone raw SVG "
    "(<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 1024 1024\" width=\"1024\" height=\"1024\">...</svg>) "
    "with NO markdown fences, NO prose, NO <text>, NO watermarks, and NO external <image> URLs. "
    "Keep internal thinking under 30 words (start <svg immediately) and use 25-40 layered SVG elements."
)

_DATA_IMAGE_RE = re.compile(
    r"data:image/(?:png|jpeg|jpg|webp);base64,([A-Za-z0-9+/=\s]{128,})",
    re.IGNORECASE,
)
_SVG_BLOCK_RE = re.compile(r"<svg\b[\s\S]*?</svg>", re.IGNORECASE)


def _decode_inline_image_bytes(text: str) -> bytes:
    """提取模型响应中的 data:image/...;base64,... 原生图像字节（若存在）。"""
    match = _DATA_IMAGE_RE.search(text or "")
    if not match:
        return b""
    b64 = re.sub(r"\s+", "", match.group(1))
    try:
        return base64.b64decode(b64, validate=False)
    except Exception:
        return b""


def _sanitize_svg(svg_text: str) -> str:
    """清理危险标签、外部引用与任何文字/水印标签，补齐标准 SVG 命名空间。"""
    svg = (svg_text or "").strip()
    svg = re.sub(r"<script\b[\s\S]*?</script>", "", svg, flags=re.IGNORECASE)
    svg = re.sub(r"<foreignObject\b[\s\S]*?</foreignObject>", "", svg, flags=re.IGNORECASE)
    # 严禁引用任何外部图片链接（如第三方图床）
    svg = re.sub(
        r"<image\b[^>]*(?:https?:|//)[^>]*?(?:/>|>[\s\S]*?</image>)",
        "",
        svg,
        flags=re.IGNORECASE,
    )
    svg = re.sub(r"\son[a-z]+\s*=\s*(['\"]).*?\1", "", svg, flags=re.IGNORECASE | re.DOTALL)
    if "xmlns=" not in svg[:240]:
        svg = re.sub(r"^<svg\b", '<svg xmlns="http://www.w3.org/2000/svg"', svg, count=1, flags=re.IGNORECASE)
    if "viewBox=" not in svg[:280]:
        svg = re.sub(r"^<svg\b", '<svg viewBox="0 0 1024 1024"', svg, count=1, flags=re.IGNORECASE)
    return svg


def _render_svg_to_png_bytes(svg_text: str, width: int = 1024, height: int = 1024) -> bytes:
    """使用 resvg 将 SVG 矢量插画栅格化为高清无水印 PNG。"""
    import resvg_py

    clean_svg = _sanitize_svg(svg_text)
    return bytes(resvg_py.svg_to_bytes(clean_svg, width=width, height=height))


def _extract_and_save_model_image(raw_output: str, source_tag: str) -> str:
    """从当前模型输出中提取原生栅格图或 SVG 矢量画并校验落盘，返回本地文件路径。"""
    inline_bytes = _decode_inline_image_bytes(raw_output)
    if inline_bytes:
        saved = _save_verified_image_bytes(inline_bytes, source_tag)
        if saved:
            return saved

    svg_match = _SVG_BLOCK_RE.search(raw_output or "")
    if svg_match:
        png_bytes = _render_svg_to_png_bytes(svg_match.group(0), width=1024, height=1024)
        saved = _save_verified_image_bytes(png_bytes, source_tag)
        if saved:
            return saved
    return ""


def materialize_inline_images_in_text(text: str) -> tuple[str, list[str]]:
    """将对话文本中内联的 base64 图片（或未落盘的 ```svg 代码块）落盘为 /api/media/<fn> 短链接。

    防止数 MB 的 data:image/...;base64,... 进入前端气泡或历史摘要。
    """
    if not text:
        return text, []
    media_lines: list[str] = []

    def _replace_data_uri(match: re.Match) -> str:
        b64 = re.sub(r"\s+", "", match.group(1))
        try:
            raw_bytes = base64.b64decode(b64, validate=False)
        except Exception:
            return match.group(0)
        saved = _save_verified_image_bytes(raw_bytes, "(inline-data-uri)")
        if not saved:
            return match.group(0)
        url = f"/api/media/{os.path.basename(saved)}"
        sentinel = f"A2UI_MEDIA:image:{url}"
        if sentinel not in media_lines:
            media_lines.append(sentinel)
        return url

    cleaned = _DATA_IMAGE_RE.sub(_replace_data_uri, text)

    if "/api/media/" not in cleaned and "```svg" in cleaned.lower():
        fenced = re.search(r"```svg\s*(<svg\b[\s\S]*?</svg>)\s*```", cleaned, flags=re.IGNORECASE)
        if fenced:
            try:
                png_bytes = _render_svg_to_png_bytes(fenced.group(1), width=1024, height=1024)
                saved = _save_verified_image_bytes(png_bytes, "(inline-svg)")
                if saved:
                    url = f"/api/media/{os.path.basename(saved)}"
                    sentinel = f"A2UI_MEDIA:image:{url}"
                    media_lines.append(sentinel)
                    cleaned = cleaned[: fenced.start()] + f"![生成图片]({url})" + cleaned[fenced.end() :]
            except Exception as exc:
                logger.warning("[ImageGen] inline svg materialization skipped: %s", exc)

    return cleaned, media_lines


def _deepseek_generate_image(
    prompt: str,
    model_id: str = "",
    *,
    budget_s: float | None = None,
) -> Dict[str, Any]:
    """100% 使用当前配置的 DeepSeek 模型通过 DeepSeek Harness 原生生图并落盘为无水印 PNG。"""
    from core.dsh_runtime import complete_text
    from core.llm_provider import LLMAccessError, get_current_model

    active_model = (model_id or get_current_model() or "").strip()
    if not active_model:
        return {"success": False, "error": "当前未配置可用的 DeepSeek 模型"}

    total = budget_s if budget_s is not None else DEEPSEEK_IMAGE_BUDGET_S
    user_brief = f"请按以下描述绘制一张完整画面：{(prompt or '').strip()}"
    t0 = time.monotonic()

    future = _deepseek_image_pool.submit(
        complete_text,
        user_brief,
        system_prompt=_DEEPSEEK_SVG_SYSTEM_PROMPT,
    )
    try:
        raw = future.result(timeout=max(1.0, total))
    except FutureTimeoutError:
        future.cancel()
        logger.warning("[DeepSeekImage] model=%s timed out after %.1fs", active_model, time.monotonic() - t0)
        return {
            "success": False,
            "error": f"{active_model} 生图超过 {int(total)} 秒未完成，请稍后重试",
        }
    except LLMAccessError as exc:
        return {"success": False, "error": exc.safe_message}
    except Exception as exc:
        logger.warning("[DeepSeekImage] model=%s failed: %s", active_model, exc)
        return {"success": False, "error": f"{active_model} 生图请求失败：{exc}"}

    try:
        local_path = _extract_and_save_model_image(raw, f"(deepseek:{active_model})")
    except Exception as exc:
        logger.warning("[DeepSeekImage] rasterize failed: %s", exc)
        return {"success": False, "error": f"图像渲染失败：{exc}"}

    if not local_path:
        logger.warning("[DeepSeekImage] model=%s returned no valid image/svg (len=%d)", active_model, len(raw or ""))
        return {"success": False, "error": f"{active_model} 未返回有效图像数据"}

    logger.info(
        "[DeepSeekImage] model=%s generated %s in %.1fs",
        active_model,
        os.path.basename(local_path),
        time.monotonic() - t0,
    )
    return {
        "success": True,
        "local_path": local_path,
        "url": f"/api/media/{os.path.basename(local_path)}",
        "model": active_model,
    }


def _source_image_to_data_uri(source_image_url: str) -> str:
    """将 /api/media/、本地输出/上传文件或 data URI 转为 Harness 视觉输入所需的 base64 data URI。"""
    src = (source_image_url or "").strip()
    if not src:
        raise ValueError("缺少原图路径")
    if src.startswith("data:image/") and ";base64," in src:
        return src

    clean_src = src.split("?", 1)[0]
    local_candidate = ""
    if clean_src.startswith("/api/media/"):
        fn = os.path.basename(clean_src[len("/api/media/"):])
        storage_root = os.path.dirname(os.path.abspath(OUTPUT_DIR))
        for base_dir in (OUTPUT_DIR, os.path.join(storage_root, "uploads")):
            cand = os.path.join(base_dir, fn)
            if os.path.isfile(cand):
                local_candidate = cand
                break
    elif os.path.isfile(clean_src):
        local_candidate = clean_src

    if local_candidate:
        with open(local_candidate, "rb") as fh:
            data = fh.read()
    elif src.startswith(("http://", "https://")):
        from utils.url_safety import is_safe_fetch_url

        if not is_safe_fetch_url(src):
            raise ValueError("原图地址未通过安全校验")
        resp = requests.get(src, timeout=20)
        resp.raise_for_status()
        data = resp.content
    else:
        raise ValueError(f"无法读取原图：{src}")

    try:
        import io
        from PIL import Image

        with Image.open(io.BytesIO(data)) as im:
            if max(im.size) > 512:
                im = im.convert("RGB")
                im.thumbnail((512, 512))
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=86)
                data = buf.getvalue()
    except Exception:
        pass

    mime = "image/png"
    if data[:3] == b"\xff\xd8\xff":
        mime = "image/jpeg"
    elif len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        mime = "image/webp"
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _deepseek_edit_image(
    *,
    source_image_url: str,
    prompt: str,
    mode: str = "instruction",
    model_id: str = "",
    budget_s: float | None = None,
) -> Dict[str, Any]:
    """使用当前配置的 DeepSeek 视觉模型读取原图并按指令重新绘制，不切换第三方模型。"""
    from core.dsh_runtime import run_vision_completion
    from core.llm_provider import LLMAccessError, deepseek_vision_model

    active_model = (model_id or deepseek_vision_model() or "").strip()
    if not active_model:
        return {"success": False, "error": "当前未配置视觉模型（LLM_VISION_MODEL），无法读取原图改图"}

    try:
        data_uri = _source_image_to_data_uri(source_image_url)
    except Exception as exc:
        return {"success": False, "error": str(exc)}

    total = budget_s if budget_s is not None else DEEPSEEK_IMAGE_BUDGET_S
    instruction = f"编辑模式：{mode}\n修改要求：{(prompt or '').strip() or '保持主体，优化画面细节'}"
    t0 = time.monotonic()

    future = _deepseek_image_pool.submit(
        run_vision_completion,
        instruction,
        [data_uri],
        system_prompt=_DEEPSEEK_EDIT_SVG_SYSTEM_PROMPT,
    )
    try:
        raw = future.result(timeout=max(1.0, total))
    except FutureTimeoutError:
        future.cancel()
        return {"success": False, "error": f"{active_model} 改图超过 {int(total)} 秒未完成，请稍后重试"}
    except LLMAccessError as exc:
        return {"success": False, "error": exc.safe_message}
    except Exception as exc:
        return {"success": False, "error": f"{active_model} 改图请求失败：{exc}"}

    try:
        local_path = _extract_and_save_model_image(raw, f"(deepseek-edit:{active_model})")
    except Exception as exc:
        return {"success": False, "error": f"改图渲染失败：{exc}"}

    if not local_path:
        return {"success": False, "error": f"{active_model} 未返回有效改图结果"}

    logger.info(
        "[DeepSeekEdit] model=%s edited %s in %.1fs",
        active_model,
        os.path.basename(local_path),
        time.monotonic() - t0,
    )
    return {
        "success": True,
        "local_paths": [local_path],
        "local_path": local_path,
        "url": f"/api/media/{os.path.basename(local_path)}",
        "model": active_model,
    }


# ============== 统一图片生成入口 ==============

@tool
def generate_image(prompt: str) -> str:
    """
    根据文本描述生成图片。
    请直接传入简洁清晰的中文画面描述（如 '一只坐在阳光草地上的可爱小狗'），不要堆砌单反相机或摄影虚化参数。
    返回生成的图片 URL 和本地保存路径。
    """
    from core.media_models import get_current_media_model

    # 从媒体模型注册表获取用户选中的图片模型
    selected = get_current_media_model("image")
    api_type = selected.get("api_type", "none")
    provider_name = selected.get("provider", "unknown")
    model_id = selected.get("model_id", "")
    model_name = selected.get("name", model_id)

    try:
        from services.taste_art_direction import enrich_image_prompt, is_taste_art_direction_enabled

        if is_taste_art_direction_enabled():
            prompt = enrich_image_prompt(prompt)
    except Exception as taste_exc:
        logger.warning("[ImageGen] taste enrich skipped: %s", taste_exc)

    logger.info(f"[ImageGen] model={selected['id']}, api_type={api_type}, prompt={prompt[:80]}")

    if not selected.get("available", False):
        from tools.media_auth import missing_key_message

        return missing_key_message("image", model_name)

    try:
        url = ""
        local_path = ""
        model_used = model_name

        if api_type == "deepseek_native":
            result = _deepseek_generate_image(prompt, model_id)
            if not result.get("success"):
                return f"❌ 图片生成失败 ({model_name}): {result.get('error', 'unknown')}。没有生成图片。"
            local_path = result.get("local_path", "")
            url = result.get("url", "")
            model_used = result.get("model") or model_name
            logger.info("Image generated successfully (DeepSeek native): local=%s, model=%s", local_path, model_used)

        elif api_type == "openrouter":
            # OpenRouter: /chat/completions + modalities (参考 SDK)
            api_key = _get_provider_api_key("openrouter")
            logger.info(f"🎨 Generating Image via OpenRouter with Model: {model_id}")

            resp = requests.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model_id,
                    "messages": [{"role": "user", "content": prompt}],
                    "modalities": ["image", "text"],
                    "max_tokens": 4096,
                },
                timeout=120,
            )
            resp.raise_for_status()
            data = resp.json()

            choices = data.get("choices", [])
            if not choices:
                return f"❌ OpenRouter 图片生成失败: 没有返回结果。\n\n原始响应: {json.dumps(data, ensure_ascii=False)[:500]}"

            message = choices[0].get("message", {})
            images = message.get("images", [])
            content = message.get("content", "")

            if images:
                img_data_url = images[0].get("image_url", {}).get("url", "")
                if img_data_url.startswith("data:image"):
                    local_path = save_base64_image(img_data_url, prompt)
                    url = img_data_url[:80] + "...(base64)"
                else:
                    url = img_data_url
            elif content and "data:image" in content:
                match = re.search(r'data:image/[^;]+;base64,[A-Za-z0-9+/=]+', content)
                if match:
                    img_data_url = match.group(0)
                    local_path = save_base64_image(img_data_url, prompt)
                    url = img_data_url[:80] + "...(base64)"

            if not local_path and content:
                md_match = re.search(r'!\[.*?\]\((https?://[^)]+)\)', content)
                if md_match:
                    url = md_match.group(1)
                else:
                    url_match = re.search(r'(https?://[^\s)\]]+\.(?:png|jpg|jpeg|webp|gif))', content, re.IGNORECASE)
                    if url_match:
                        url = url_match.group(1)

            if not url and not local_path:
                return f"❌ OpenRouter 图片生成失败: 无法从响应中提取图片。\n\n内容预览: {content[:300] if content else '(空)'}"

            logger.info(f"Image generated successfully (OpenRouter): local={local_path}, model={model_used}")

        elif api_type == "openai_native":
            api_key = _get_provider_api_key("openai")
            client = OpenAIClient(
                api_key=api_key,
                base_url=_get_provider_base_url("openai"),
            )
            response = client.images.generate(
                model=model_id or "dall-e-3",
                prompt=prompt,
                size="1024x1024",
                quality="standard",
                n=1,
            )
            url = response.data[0].url
            logger.info(f"Image generated successfully (OpenAI): {url}")

        elif api_type == "zhipu_native":
            from tools.media_auth import (
                auth_rejection_message,
                cached_rejection,
                is_auth_rejection,
                remember_rejection,
            )

            secret = _get_provider_api_key("zhipu") or ""
            mid = model_id or "cogview-3-plus"
            cached = cached_rejection("zhipu", mid, secret)
            if cached:
                logger.info("[ImageGen] skip repeat auth call model=%s", model_name)
                return cached
            client = get_client()
            if not client:
                from tools.media_auth import missing_key_message

                return missing_key_message("image", model_name)
            try:
                response = client.images.generations(
                    model=mid,
                    prompt=prompt,
                )
            except Exception as exc:
                if is_auth_rejection(exc):
                    msg = remember_rejection(
                        "zhipu",
                        mid,
                        secret,
                        auth_rejection_message("image", model_name),
                    )
                    logger.warning("[ImageGen] auth rejected model=%s status=401", model_name)
                    return msg
                raise
            url = response.data[0].url
            logger.info(f"Image generated successfully (Zhipu): {url}")

        elif api_type == "jimeng_native":
            result = _jimeng_generate_image(prompt)
            if not result.get("success"):
                return f"❌ 即梦图片生成失败: {result.get('error', 'unknown')}"
            url = result.get("url", "")
            local_path = result.get("local_path", "")
            logger.info(f"Image generated successfully (Jimeng): local={local_path}")

        elif api_type == "google_native":
            # Google Gemini 原生图片生成 (REST API)
            api_key = _get_provider_api_key("google")
            logger.info(f"🎨 Generating Image via Google Gemini with Model: {model_id}")

            api_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent"
            resp = requests.post(
                api_url,
                headers={
                    "x-goog-api-key": api_key,
                    "Content-Type": "application/json",
                },
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
                },
                timeout=120,
            )
            
            if resp.status_code == 429:
                return f"❌ Google Gemini API 频率限制 (429): 多半是免费额度已用完或请求太快。请稍后再试，或切换到其他供应商 (如智谱 AI)。"
            
            resp.raise_for_status()
            data = resp.json()

            candidates = data.get("candidates", [])
            if not candidates:
                return f"❌ Google Gemini 图片生成失败: 没有返回结果。\n\n原始响应: {json.dumps(data, ensure_ascii=False)[:500]}"

            parts = candidates[0].get("content", {}).get("parts", [])
            for part in parts:
                inline_data = part.get("inlineData")
                if inline_data:
                    mime_type = inline_data.get("mimeType", "image/png")
                    b64_data = inline_data.get("data", "")
                    if b64_data:
                        ext = ".png"
                        if "jpeg" in mime_type or "jpg" in mime_type:
                            ext = ".jpg"
                        elif "webp" in mime_type:
                            ext = ".webp"
                        data_url = f"data:{mime_type};base64,{b64_data}"
                        local_path = save_base64_image(data_url, prompt)
                        url = data_url[:80] + "...(base64)"
                        break

            if not local_path:
                # 尝试从 text parts 里提取 URL
                for part in parts:
                    text_content = part.get("text", "")
                    if text_content:
                        url_match = re.search(r'(https?://[^\s)\]]+\.(?:png|jpg|jpeg|webp|gif))', text_content, re.IGNORECASE)
                        if url_match:
                            url = url_match.group(1)
                            break

            if not url and not local_path:
                return f"❌ Google Gemini 图片生成失败: 无法从响应中提取图片。请检查当前模型 {model_id} 是否支持图片生成。\n\n内容: {json.dumps(parts[:2], ensure_ascii=False)[:300]}"

            logger.info(f"Image generated successfully (Google Gemini): local={local_path}, model={model_used}")

        elif api_type == "dashscope_wanx_image":
            mid = model_id or "wan2.6-t2i"
            if _dashscope_image_uses_new_image_generation_api(mid):
                submit = dashscope_submit_async(
                    "services/aigc/image-generation/generation",
                    _dashscope_new_image_generation_body(prompt, mid),
                )
                poll_interval = 4.0
                poll_max = 900
            else:
                submit = dashscope_submit_async(
                    "services/aigc/text2image/image-synthesis",
                    _dashscope_legacy_text2image_body(prompt, mid),
                )
                poll_interval = 2.0
                poll_max = 600

            if not submit.get("ok"):
                return f"❌ 通义万相图片任务创建失败: {submit.get('error', 'unknown')}"

            task_id = submit["task_id"]
            logger.info(f"[DashScope/Wanx] image task created: {task_id}, model={mid}")

            wait = dashscope_wait_task(
                task_id,
                label="wanx-image",
                interval=poll_interval,
                max_wait=poll_max,
            )
            if not wait.get("ok"):
                return f"❌ 通义万相图片生成失败: {wait.get('error', 'unknown')}"

            out = wait.get("output") or {}
            first_url = _dashscope_extract_image_url_from_output(out)

            if not first_url:
                return f"❌ 通义万相未返回图片 URL: {json.dumps(out, ensure_ascii=False)[:400]}"

            url = first_url
            local_path = download_file(url, ".png", "image")
            model_used = mid
            logger.info(f"Image generated successfully (DashScope Wanx): local={local_path}, model={model_used}")

        elif api_type == "seedance_text2image":
            api_key = _get_provider_api_key("seedance")
            if not api_key:
                return "❌ 未配置 SEEDANCE_API_KEY，无法使用 SeaDance 文生图"

            base_url = (
                _get_provider_base_url("seedance")
                or "https://api-us.97claude.com/seedance/v1"
            ).rstrip("/")

            import time as _time

            payload: Dict[str, Any] = {
                "model": model_id or "gpt-image-2-text-to-image",
                "prompt": prompt,
                "aspect_ratio": "1:1",
                "resolution": "1K",
            }
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }

            try:
                submit_resp = requests.post(
                    f"{base_url}/generate",
                    headers=headers,
                    json=payload,
                    timeout=120,
                )
                submit_resp.raise_for_status()
                submit_data = submit_resp.json()
            except Exception as exc:
                return f"❌ SeaDance 提交失败: {exc}"

            task_id = submit_data.get("taskId")
            if not task_id:
                return f"❌ SeaDance 未返回 taskId: {submit_data}"

            logger.info(f"[SeaDance/T2I] task created: {task_id}, model={model_id}")

            poll_url = f"{base_url}/task/{task_id}"
            deadline = _time.monotonic() + 600
            while _time.monotonic() < deadline:
                try:
                    poll_resp = requests.get(
                        poll_url,
                        headers={"Authorization": f"Bearer {api_key}"},
                        timeout=60,
                    )
                    poll_resp.raise_for_status()
                    poll_data = poll_resp.json()
                except Exception as exc:
                    return f"❌ SeaDance 轮询失败: {exc}"

                state = poll_data.get("state")
                if state == "success":
                    result_urls = (
                        poll_data.get("image_urls")
                        or poll_data.get("video_urls")
                        or poll_data.get("urls")
                        or []
                    )
                    if not result_urls:
                        return f"❌ SeaDance 未返回结果 URL: {poll_data}"
                    url = result_urls[0]
                    local_path = download_file(url, ".png", "image")
                    model_used = model_id
                    logger.info(f"[SeaDance/T2I] image ready: {url}")
                    break
                elif state == "fail":
                    return (
                        f"❌ SeaDance 任务失败 ({poll_data.get('failCode', 'unknown')}): "
                        f"{poll_data.get('failMsg', 'no message')}"
                    )

                _time.sleep(5)
            else:
                return "❌ SeaDance 文生图任务轮询超时"

        else:
            return f"❌ 不支持的图片生成类型: {api_type}"

        # 自动保存到记忆
        try:
            save_generation_to_memory(prompt, url if url else "(local)", "image")
        except Exception as mem_err:
            logger.warning(f"Failed to save to memory (non-critical): {mem_err}")

        # 下载到本地（如果还没保存）
        if not local_path and url and not url.endswith("(base64)"):
            local_path = download_file(url, ".jpg", "image")

        model_info = f"\n**Model:** {model_used}" if model_used else ""

        if local_path:
            filename = os.path.basename(local_path)
            public_url = f"/api/media/{filename}"
            display_path = f"./storage/outputs/{filename}"
            return (
                f"✅ 图片生成成功！\n\n"
                f"**供应商:** {provider_name}{model_info}\n"
                f"**图片链接:** {public_url}\n"
                f"**本地路径:** {display_path}\n\n"
                f"**直接显示:** {local_path}"
            )

        return f"✅ 图片生成成功！\n\n**供应商:** {provider_name}{model_info}\n**URL:** {url}"

    except requests.exceptions.HTTPError as he:
        from tools.media_auth import auth_rejection_message, is_auth_rejection, remember_rejection

        status_code = he.response.status_code if he.response is not None else "Unknown"
        if status_code == 401 or is_auth_rejection(he):
            secret = _get_provider_api_key(provider_name) or ""
            msg = remember_rejection(
                provider_name,
                model_id,
                secret,
                auth_rejection_message("image", model_name),
            )
            logger.warning("[ImageGen] auth rejected model=%s status=401", model_name)
            return msg
        if status_code == 429:
            return f"❌ API 频率限制 (429): 请求太快或额度用完。没有生成图片。图片密钥和对话供应商是分开的。"
        logger.error("[ImageGen] http error model=%s status=%s", model_name, status_code)
        return f"图片生成失败：{model_name}，HTTP {status_code}。没有生成图片。"
    except Exception as e:
        from core.llm_provider import scrub_secrets
        from tools.media_auth import auth_rejection_message, is_auth_rejection, remember_rejection

        if is_auth_rejection(e):
            secret = _get_provider_api_key(provider_name) or ""
            msg = remember_rejection(
                provider_name,
                model_id,
                secret,
                auth_rejection_message("image", model_name),
            )
            logger.warning("[ImageGen] auth rejected model=%s status=401", model_name)
            return msg
        logger.error("[ImageGen] failed model=%s err=%s", model_name, scrub_secrets(type(e).__name__))
        return f"图片生成失败：{model_name}。没有生成图片。"
