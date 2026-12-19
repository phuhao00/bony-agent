"""Image understanding runs as a Harness turn with native image blocks."""

import re
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from core import dsh_runtime as runtime
from core.llm_provider import LLMAccessError, deepseek_vision_model

PNG = "data:image/png;base64,iVBORw0KGgo="
CATALOG = ("deepseek-flash", [
    {"id": "deepseek-flash", "inputModalities": ["text", "image"]},
    {"id": "deepseek-v4-pro"},
])


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("DSH_HOME", str(tmp_path))
    monkeypatch.setenv("AI_RUNTIME", "dsh")
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_MODEL", "Gateway-Text")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "loopback-only")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.delenv("LLM_VISION_MODEL", raising=False)
    monkeypatch.setattr("core.dsh_catalog.official_catalog", lambda: CATALOG)
    yield
    runtime.shutdown_dsh_runtime()


@pytest.fixture
def fake_lease(monkeypatch):
    """Record what a vision turn would send to the runtime, without starting it."""
    seen = {}

    class _Harness:
        def run(self, content, session_id=None, on_notification=None):
            seen.update(content=content, session_id=session_id)
            return SimpleNamespace(final_response="  described  ", finish_reason="completed", events=[])

    @contextmanager
    def lease(*, profile, **options):
        seen.update(profile=profile, **options)
        yield _Harness()

    monkeypatch.setattr(runtime._POOL, "lease", lease)
    return seen


def test_gateway_vision_model_comes_only_from_configuration(isolated, monkeypatch):
    assert deepseek_vision_model() == ""
    monkeypatch.setenv("LLM_VISION_MODEL", "Gateway-Vision")
    assert deepseek_vision_model() == "Gateway-Vision"


def test_official_vision_model_comes_from_harness_catalog(isolated, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("LLM_MODEL", "deepseek-v4-pro")
    assert deepseek_vision_model() == "deepseek-flash"
    monkeypatch.setenv("LLM_VISION_MODEL", "deepseek-v4-pro")
    assert deepseek_vision_model() == ""


def test_gateway_patch_declares_image_input_only_for_vision_model(isolated, monkeypatch):
    text_only = runtime.write_provider_patch("sdk-minimal").read_text(encoding="utf-8")
    assert "input:" not in text_only

    monkeypatch.setenv("LLM_VISION_MODEL", "Gateway-Vision")
    patch = runtime.write_provider_patch("sdk-minimal").read_text(encoding="utf-8")
    assert re.findall(r'- id: "([^"]+)"', patch) == ["Gateway-Text", "Gateway-Vision"]
    assert re.search(r'- id: "Gateway-Vision"\n\s+input: \[text, image\]', patch)
    assert not re.search(r'- id: "Gateway-Text"\n\s+input:', patch)


def test_image_block_uses_harness_shape():
    assert runtime.image_block(PNG) == {"type": "image", "data": "iVBORw0KGgo=", "mimeType": "image/png"}
    with pytest.raises(ValueError):
        runtime.image_block("https://example.com/a.png")


def test_vision_turn_without_model_fails_once_without_runtime(isolated, fake_lease):
    with pytest.raises(LLMAccessError) as exc:
        runtime.run_vision_completion("看图", [PNG])
    assert exc.value.safe_message == runtime.VISION_UNAVAILABLE
    assert fake_lease == {}


def test_vision_turn_sends_text_and_image_blocks(isolated, monkeypatch, fake_lease):
    monkeypatch.setenv("LLM_VISION_MODEL", "Gateway-Vision")
    assert runtime.run_vision_completion("看图", [PNG], system_prompt="只输出 JSON") == "described"
    assert fake_lease["profile"] == "sdk-minimal" and fake_lease["model"] == "Gateway-Vision"
    assert fake_lease["with_mcp"] is False
    text, image = fake_lease["content"]
    assert text["type"] == "text" and "只输出 JSON" in text["text"] and "看图" in text["text"]
    assert image == runtime.image_block(PNG)


def test_chat_model_forwards_image_parts_to_vision_turn(isolated, monkeypatch, fake_lease):
    from core.dsh_chat_model import DshChatModel

    monkeypatch.setenv("LLM_VISION_MODEL", "Gateway-Vision")
    message = HumanMessage(content=[
        {"type": "text", "text": "这是什么"},
        {"type": "image_url", "image_url": {"url": PNG}},
    ])
    assert DshChatModel().invoke([message]).content == "described"
    assert fake_lease["model"] == "Gateway-Vision"
    assert fake_lease["content"][1]["type"] == "image"


def test_remix_image_analysis_runs_on_harness(isolated, monkeypatch, fake_lease, tmp_path):
    from tools.remix_tools import analyze_image_content

    monkeypatch.setenv("LLM_VISION_MODEL", "Gateway-Vision")
    image = tmp_path / "frame.png"
    image.write_bytes(b"\x89PNG\r\n")
    assert analyze_image_content(str(image)) == "described"
    assert fake_lease["content"][1]["mimeType"] == "image/png"


MIGRATED = (
    "backend/tools/multimodal_tools.py",
    "backend/tools/image_edit_tools.py",
    "backend/tools/image_layer_split_tools.py",
    "backend/tools/remix_tools.py",
    "backend/tools/subtitle_tools.py",
    "backend/tools/audio_tools.py",
    "backend/services/tapd_bug_analyze.py",
    "backend/services/native_use_planner.py",
    "backend/services/agent_s/vision_planner.py",
    "backend/services/agent_s/desktop_vision_planner.py",
    "backend/services/agent_s/qwen_grounding.py",
    "backend/routers/meal_receipt_router.py",
    "backend/core/dsh_chat_model.py",
)


def test_text_and_vision_calls_have_no_direct_model_client():
    direct = re.compile(r"chat\.completions\.create|langchain_openai|ChatOpenAI\(|\"glm-4v?-plus\"")
    for rel in MIGRATED:
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert not direct.search(text), rel
