"""DeepSeek Harness runtime bridge for bony-agent.

Owns DSH_HOME, profile selection (sdk-minimal for one-shot completions,
sdk + MCP for agent turns), provider/model mapping from llm_provider, and
process-scoped harness pools.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import queue
import re
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional

from utils.logger import setup_logger

logger = setup_logger("dsh_runtime")


def _forward_harness_stderr() -> None:
    """The runtime prints skipped patches on stderr. The app logger otherwise drops them."""
    harness_logger = logging.getLogger("deepseek_harness.runtime")
    if getattr(harness_logger, "_bony_forwarded", False):
        return

    class _Bridge(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            logger.info("%s", record.getMessage())

    harness_logger.addHandler(_Bridge())
    harness_logger.setLevel(logging.INFO)
    harness_logger.propagate = False
    harness_logger._bony_forwarded = True  # type: ignore[attr-defined]


_forward_harness_stderr()

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_REPO_ROOT = _BACKEND_ROOT.parent
_VENDOR_SDK = _REPO_ROOT / "vendor" / "deepseek-harness-sdk"
_PATCHES_DIR = Path(__file__).resolve().parent / "dsh_patches"
_NO_SHELL_PATCH = _PATCHES_DIR / "sdk-minimal-no-shell.patch.yml"
_SDK_NO_REPO_TOOLS_PATCH = _PATCHES_DIR / "sdk-no-repo-tools.patch.yml"
# Model-facing name from @deepseek-ai/dsh-mcp-client 0.2.2-rc.2: mcp__<serverName>__<rawName>.
MCP_SERVER_NAME = "bony"
MCP_PUBLIC_PREFIX = f"mcp__{MCP_SERVER_NAME}__"
# Plugin id differs by profile; both point at @deepseek-ai/dsh-session-persistence-jsonl.
_SESSION_JSONL_PATCH = {
    "sdk": _PATCHES_DIR / "sdk-session-jsonl.patch.yml",
    "sdk-minimal": _PATCHES_DIR / "sdk-minimal-session-jsonl.patch.yml",
}

if _VENDOR_SDK.is_dir() and str(_VENDOR_SDK) not in sys.path:
    sys.path.insert(0, str(_VENDOR_SDK))


def ai_runtime() -> str:
    """Return ``dsh`` (default) or ``legacy`` emergency ChatOpenAI path."""
    return (os.getenv("AI_RUNTIME") or "dsh").strip().lower() or "dsh"


def use_dsh() -> bool:
    return ai_runtime() != "legacy"


def agent_turn_runtime() -> str:
    """Runtime label for a registered-agent turn."""
    return "deepseek-harness" if use_dsh() else "legacy"


def describe_dsh_binary() -> dict[str, Any]:
    """Locate DSH_BIN or the vendored runtime executable. Does not download anything."""
    dsh_bin = (os.getenv("DSH_BIN") or "").strip()
    if dsh_bin:
        path = Path(dsh_bin).expanduser()
        return {"source": "DSH_BIN", "path": str(path), "exists": path.is_file()}
    try:
        from deepseek_harness_runtime import bundled_runtime_path

        path = bundled_runtime_path()
        return {"source": "bundled", "path": str(path), "exists": path.is_file()}
    except Exception as exc:
        message = str(exc).strip().splitlines()[0][:240]
        return {"source": "missing", "exists": False, "error": message}


def dsh_home() -> Path:
    raw = (os.getenv("DSH_HOME") or "").strip()
    if raw:
        path = Path(raw).expanduser().resolve()
    else:
        path = (_REPO_ROOT / "storage" / "dsh-home").resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def bony_tools_mcp_port() -> int:
    try:
        return int(os.getenv("BONY_TOOLS_MCP_PORT") or os.getenv("MEDIA_MCP_PORT") or "36850")
    except ValueError:
        return 36850


def bony_tools_mcp_url(allow_id: Optional[str] = None) -> str:
    host = (os.getenv("BONY_TOOLS_MCP_HOST") or "127.0.0.1").strip() or "127.0.0.1"
    url = f"http://{host}:{bony_tools_mcp_port()}/mcp"
    if allow_id:
        return f"{url}?allow={allow_id}"
    return url


_ALLOW_ID_RE = re.compile(r"^[a-f0-9]{16}$")


def sanitize_mcp_tool_name(name: str) -> str:
    """Match bony_tools_mcp_server registration (ASCII, max 64)."""
    return "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in str(name))[:64]


def mcp_public_tool_name(name: str) -> str:
    """Name the model must call. The MCP server still filters on the raw name."""
    raw = sanitize_mcp_tool_name(name)
    if not raw or raw in _MCP_META_TOOLS:
        return ""
    public = f"{MCP_PUBLIC_PREFIX}{raw}"
    return public if len(public) <= 64 else ""


# Escape hatches that can call the whole catalog. Agents never receive them.
_MCP_META_TOOLS = frozenset({"bony_call_tool", "bony_list_tools"})


def publish_tool_allowlist(names: Iterable[str]) -> str:
    """Persist one agent's tool names and return the id the MCP URL carries.

    The sdk profile connects this MCP server once, when the process starts.
    A stable id lets the same agent reuse one dsh process, while a different
    agent gets a different process instead of the full catalog.
    """
    cleaned = sorted(
        {
            sanitized
            for raw in names
            if (sanitized := sanitize_mcp_tool_name(str(raw).strip()))
            and sanitized not in _MCP_META_TOOLS
        }
    )
    payload = "\n".join(cleaned)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    directory = dsh_home() / "tool-allow"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{digest}.txt"
    if not path.is_file():
        path.write_text(payload + ("\n" if payload else ""), encoding="utf-8")
    return digest


def default_workspace_cwd() -> str:
    try:
        from utils.workspace_root import get_workspace_git_root

        return str(get_workspace_git_root().resolve())
    except Exception:
        return str(_REPO_ROOT.resolve())


def _ensure_deepseek_env_from_provider() -> dict[str, str]:
    """Map bony LLM_* credentials into child env for DSH adapters."""
    from core.llm_provider import (
        PROVIDERS,
        get_alibaba_base_url,
        get_api_key,
        get_current_model,
        get_provider_config,
        get_provider_id,
    )

    env: dict[str, str] = {}
    pid = get_provider_id()
    key = get_api_key(pid) or ""
    config = get_provider_config()
    model = get_current_model()

    # Always surface DeepSeek credentials when present (official adapter).
    ds_key = get_api_key("deepseek") or os.getenv("DEEPSEEK_API_KEY") or ""
    if ds_key:
        env["DEEPSEEK_API_KEY"] = ds_key
    ds_base = (os.getenv("DEEPSEEK_BASE_URL") or "").strip()
    if ds_base:
        env["DEEPSEEK_BASE_URL"] = ds_base

    # Mirror current provider key into its native env var for pi-ai routes.
    if key:
        env[config.api_key_env] = key
        if pid == "alibaba":
            env.setdefault("DASHSCOPE_API_KEY", key)
            env.setdefault("ALIBABA_API_KEY", key)
        if pid == "deepseek":
            env["DEEPSEEK_API_KEY"] = key

    # When current provider is deepseek, prefer official messages API base.
    if pid == "deepseek" and not env.get("DEEPSEEK_BASE_URL"):
        base = (config.base_url or "").rstrip("/")
        if base.endswith("/v1"):
            base = base[: -len("/v1")]
        if base:
            env["DEEPSEEK_BASE_URL"] = base

    env["BONY_LLM_PROVIDER"] = pid
    env["BONY_LLM_MODEL"] = model
    env["BONY_TOOLS_MCP_URL"] = bony_tools_mcp_url()

    # Ensure OpenAI-compat keys exist for pi-ai hand-declared routes.
    for alt_pid, alt_cfg in PROVIDERS.items():
        alt_key = get_api_key(alt_pid)
        if alt_key:
            env.setdefault(alt_cfg.api_key_env, alt_key)
            if alt_pid == "alibaba":
                env.setdefault("DASHSCOPE_API_KEY", alt_key)

    if pid == "alibaba":
        env["BONY_LLM_BASE_URL"] = get_alibaba_base_url().rstrip("/")
    else:
        env["BONY_LLM_BASE_URL"] = (config.base_url or "").rstrip("/")

    return env


def resolve_dsh_provider_model() -> tuple[str, str, Optional[str], Optional[int]]:
    """Return (provider_route, model_id, api_key_override, max_tokens)."""
    from core.llm_provider import get_api_key, get_current_model, get_provider_id

    pid = get_provider_id()
    model = get_current_model()
    max_tokens_raw = (os.getenv("DSH_MAX_TOKENS") or "").strip()
    max_tokens = int(max_tokens_raw) if max_tokens_raw.isdigit() else None

    # Every configured provider, including DeepSeek, uses the shipped llm-pi-ai
    # plugin (OpenAI-compatible base URL + apiKeyEnv). A second plugin id is
    # skipped by the runtime and surfaces as "no adapter registered".
    route = f"bony-{pid}"
    return route, model, get_api_key(pid), max_tokens


# Shipped plugin id in deepseek-harness-runtime 0.3.0-rc.2. A different id is an unknown
# patch target and is skipped, so no adapter is registered.
_PI_AI_PLUGIN_ID = "llm-pi-ai"
_PI_AI_PLUGIN_NAME = "@deepseek-ai/dsh-llm-pi-ai"
# sdk-minimal ships only llm-deepseek. llm-pi-ai is already in the sdk profile.
_PROFILES_NEED_PI_AI_INSERT = frozenset({"sdk-minimal"})


def _yaml_quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _pi_ai_providers_yaml(route: str, display_name: str, api_key_env: str, base_url: str, models: list[str]) -> str:
    lines = [
        f"{route}:",
        f"  displayName: {_yaml_quote(display_name)}",
        f"  apiKeyEnv: {api_key_env}",
        "  api: openai-completions",
        f"  baseURL: {_yaml_quote(base_url)}",
        "  models:",
    ]
    for model_id in models:
        quoted = _yaml_quote(model_id)
        lines.append(f"    - id: {quoted}")
        lines.append(f"      name: {quoted}")
        lines.append("      contextWindow: 128000")
    return "\n".join(lines)


def _indent_block(text: str, spaces: int) -> str:
    pad = " " * spaces
    return "\n".join(pad + line if line else line for line in text.splitlines())


def extra_profile_patches(profile: str) -> list[Path]:
    """Overlays applied on top of the shipped profile.

    Both profiles share ``$DSH_HOME/sessions`` and write uncompressed
    ``session.v4.jsonl``. The sdk bundle leaves compression unset; pin both
    profiles to ``none`` so the root is not opened as zstd or gzip.

    sdk-minimal is also a text completion. Its shipped shell tools make models
    emit bash calls, and the turn then ends with an empty final_response.
    The sdk profile's bash/read/glob tools do the same on an agent turn when
    the MCP name is missing, so those coding tools are disabled there too.
    """
    patches: list[Path] = []
    session_patch = _SESSION_JSONL_PATCH.get(profile)
    if session_patch is not None and session_patch.is_file():
        patches.append(session_patch)
    if profile == "sdk-minimal" and _NO_SHELL_PATCH.is_file():
        patches.append(_NO_SHELL_PATCH)
    if profile == "sdk" and _SDK_NO_REPO_TOOLS_PATCH.is_file():
        patches.append(_SDK_NO_REPO_TOOLS_PATCH)
    return patches


def write_provider_patch(profile: str = "sdk-minimal") -> Path:
    """Register the current provider on the runtime's llm-pi-ai plugin.

    sdk-minimal does not ship that plugin, so the patch inserts it. Profiles that
    already include id ``llm-pi-ai`` (sdk) get a config overlay. Reusing a custom
    plugin id is skipped by the runtime and leaves the provider with no adapter.
    """
    from core.llm_provider import (
        PROVIDERS,
        deepseek_selectable_models,
        get_alibaba_base_url,
        get_current_model,
        get_deepseek_base_url,
        get_freellm_base_url,
        get_provider_id,
    )

    pid = get_provider_id()
    out = dsh_home() / "patches"
    out.mkdir(parents=True, exist_ok=True)
    safe_profile = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in (profile or "sdk-minimal"))
    path = out / f"provider-{safe_profile}.patch.yml"

    cfg = PROVIDERS.get(pid) or PROVIDERS["alibaba"]
    if pid == "alibaba":
        base_url = get_alibaba_base_url().rstrip("/")
    elif pid == "freellm":
        base_url = get_freellm_base_url().rstrip("/")
    elif pid == "deepseek":
        base_url = get_deepseek_base_url().rstrip("/")
    else:
        base_url = (cfg.base_url or "").rstrip("/")
    model = get_current_model()
    if pid == "deepseek":
        models = deepseek_selectable_models()
    else:
        models = list(cfg.available_models or [])
    if model and model not in models:
        models.insert(0, model)
    if not models and model:
        models = [model]
    providers = _pi_ai_providers_yaml(
        f"bony-{pid}",
        f"Bony {cfg.name}",
        cfg.api_key_env,
        base_url,
        models,
    )
    header = "# Auto-generated by bony-agent core.dsh_runtime — do not edit by hand.\n"
    if profile in _PROFILES_NEED_PI_AI_INSERT:
        content = (
            f"{header}"
            "- insert:\n"
            f"    - id: {_PI_AI_PLUGIN_ID}\n"
            f"      name: '{_PI_AI_PLUGIN_NAME}'\n"
            "      config:\n"
            "        providers:\n"
            f"{_indent_block(providers, 10)}\n"
        )
    else:
        content = (
            f"{header}"
            f"- id: {_PI_AI_PLUGIN_ID}\n"
            f"  name: '{_PI_AI_PLUGIN_NAME}'\n"
            "  config:\n"
            "    providers:\n"
            f"{_indent_block(providers, 6)}\n"
        )
    path.write_text(content, encoding="utf-8")
    return path


def write_mcp_patch(allow_id: str = "") -> Path:
    """Materialize MCP client patch. allow_id limits tools/list for this process."""
    template = (_PATCHES_DIR / "bony-mcp.patch.yml").read_text(encoding="utf-8")
    url = bony_tools_mcp_url(allow_id or None)
    rendered = template.replace("http://127.0.0.1:36850/mcp", url)
    out = dsh_home() / "patches"
    out.mkdir(parents=True, exist_ok=True)
    name = f"bony-mcp-{allow_id}.patch.yml" if allow_id else "bony-mcp.patch.yml"
    path = out / name
    path.write_text(rendered, encoding="utf-8")
    return path


def _import_harness():
    try:
        from deepseek_harness import DeepSeekHarness, DeepSeekHarnessConfig

        return DeepSeekHarness, DeepSeekHarnessConfig
    except ImportError as exc:
        raise RuntimeError(
            "deepseek_harness SDK not importable. Ensure vendor/deepseek-harness-sdk "
            "is on PYTHONPATH, or pip install deepseek-harness-sdk. "
            "Set AI_RUNTIME=legacy to use ChatOpenAI emergency fallback."
        ) from exc


class DshHarnessPool:
    """Process-scoped harness instances keyed by profile."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._harnesses: dict[str, Any] = {}
        self._fingerprint = ""

    def _current_fingerprint(self) -> str:
        from core.llm_provider import (
            get_api_key,
            get_current_model,
            get_provider_config,
            get_provider_id,
        )

        pid = get_provider_id()
        key = get_api_key(pid) or ""
        digest = hashlib.sha256(key.encode()).hexdigest()[:12]
        cfg = get_provider_config()
        base = cfg.base_url or ""
        return f"{pid}|{get_current_model()}|{digest}|{base}"

    def get(
        self,
        *,
        profile: str,
        cwd: Optional[str] = None,
        with_mcp: bool = False,
        tool_names: Optional[Iterable[str]] = None,
    ) -> Any:
        """Reuse one dsh process for the same provider, model, profile, and tool set.

        DeepSeekHarness keeps its subprocess across run() calls. A provider or
        model change drops the pool. A different agent tool set uses another
        process because the sdk profile reads tools/list once at startup.
        """
        allow_id = ""
        if with_mcp:
            # None is an empty allow list, not the full MCP catalog.
            allow_id = publish_tool_allowlist(tool_names or [])
        fingerprint = self._current_fingerprint()
        mcp_key = "off"
        if with_mcp:
            mcp_key = allow_id or "all"
        key = f"{profile}|{cwd or ''}|mcp={mcp_key}|{fingerprint}"
        stale: list[Any] = []
        with self._lock:
            if self._fingerprint != fingerprint:
                stale = list(self._harnesses.values())
                self._harnesses.clear()
                self._fingerprint = fingerprint
            existing = self._harnesses.get(key)
            if existing is not None:
                harness = existing
                logger.debug("[dsh] reuse harness profile=%s mcp=%s", profile, mcp_key)
            else:
                harness = self._create(
                    profile=profile,
                    cwd=cwd,
                    with_mcp=with_mcp,
                    allow_id=allow_id,
                )
                self._harnesses[key] = harness
        for old in stale:
            if old is harness:
                continue
            try:
                old.close()
            except Exception as exc:
                logger.warning("[dsh] close stale harness failed: %s", exc)
        return harness

    def _create(self, *, profile: str, cwd: Optional[str], with_mcp: bool, allow_id: str = "") -> Any:
        from core.llm_provider import prepare_chat_provider

        # Refuse empty keys; FreeLLM cooldown switches to another ready model first.
        notice = prepare_chat_provider()
        if notice:
            logger.info("[dsh] prepare_chat_provider: %s", notice)
        DeepSeekHarness, DeepSeekHarnessConfig = _import_harness()
        home = str(dsh_home())
        workspace = cwd or default_workspace_cwd()
        provider, model, _api_key, max_tokens = resolve_dsh_provider_model()
        env = _ensure_deepseek_env_from_provider()
        env["BONY_TOOLS_MCP_URL"] = bony_tools_mcp_url(allow_id or None)
        # SDK copies config.api_key into DEEPSEEK_API_KEY. llm-pi-ai reads apiKeyEnv.
        harness_api_key = None
        harness_base = None
        patches: list[str] = []

        provider_patch = write_provider_patch(profile)
        if provider_patch.stat().st_size > 40:
            patches.append(str(provider_patch))

        for extra in extra_profile_patches(profile):
            patches.append(str(extra))

        if with_mcp and profile == "sdk":
            patches.append(str(write_mcp_patch(allow_id)))

        dsh_bin = (os.getenv("DSH_BIN") or "").strip() or None
        cfg = DeepSeekHarnessConfig(
            provider=provider,
            model=model,
            max_tokens=max_tokens,
            cwd=workspace,
            dsh_home=home,
            profile=profile,
            patches=tuple(patches),
            env=env,
            api_key=harness_api_key,
            base_url=harness_base,
            dsh_bin=dsh_bin,
            initialize_timeout_seconds=float(os.getenv("DSH_INIT_TIMEOUT", "45") or "45"),
            approval_requests=False,
        )
        logger.info(
            "[dsh] create harness profile=%s provider=%s model=%s cwd=%s patches=%d allow=%s",
            profile,
            provider,
            model,
            workspace,
            len(patches),
            allow_id or "-",
        )
        harness = DeepSeekHarness(cfg)
        return harness

    def close_all(self) -> None:
        with self._lock:
            items = list(self._harnesses.items())
            self._harnesses.clear()
        for key, harness in items:
            try:
                harness.close()
                logger.info("[dsh] closed harness %s", key)
            except Exception as exc:
                logger.warning("[dsh] close harness %s failed: %s", key, exc)


_POOL = DshHarnessPool()


def get_pool() -> DshHarnessPool:
    return _POOL


def shutdown_dsh_runtime() -> None:
    _POOL.close_all()


def run_completion(
    prompt: str,
    *,
    session_id: Optional[str] = None,
    cwd: Optional[str] = None,
    system_prompt: Optional[str] = None,
    on_notification: Optional[Callable[[Any], None]] = None,
) -> Any:
    """One-shot completion via sdk-minimal (no MCP tools).

    Returns the RunResult. Callers that only need text can read final_response.
    on_notification fires as the runtime emits events, before the turn goes idle.
    """
    text = prompt
    if system_prompt:
        text = f"[System]\n{system_prompt.strip()}\n\n[User]\n{prompt}"
    harness = _POOL.get(profile="sdk-minimal", cwd=cwd, with_mcp=False)
    sid = session_id or f"completion-{uuid.uuid4().hex[:12]}"
    return harness.run(text, session_id=sid, on_notification=on_notification)


async def arun_completion(
    prompt: str,
    *,
    session_id: Optional[str] = None,
    cwd: Optional[str] = None,
    system_prompt: Optional[str] = None,
    on_notification: Optional[Callable[[Any], None]] = None,
) -> Any:
    return await asyncio.to_thread(
        run_completion,
        prompt,
        session_id=session_id,
        cwd=cwd,
        system_prompt=system_prompt,
        on_notification=on_notification,
    )


def run_agent_turn(
    prompt: str,
    *,
    session_id: Optional[str] = None,
    cwd: Optional[str] = None,
    system_prompt: Optional[str] = None,
    on_notification: Optional[Callable[[Any], None]] = None,
    time_zone: Optional[str] = None,
    tool_names: Optional[Iterable[str]] = None,
) -> Any:
    """Full agent turn via sdk profile + this agent's MCP tools only."""
    text = prompt
    if system_prompt:
        text = f"[System Instructions]\n{system_prompt.strip()}\n\n[User Task]\n{prompt}"
    names = list(tool_names) if tool_names is not None else None
    harness = _POOL.get(profile="sdk", cwd=cwd, with_mcp=True, tool_names=names)
    sid = session_id or f"agent-{uuid.uuid4().hex[:12]}"
    logger.info("[dsh] agent turn profile=sdk tools=%s", "-" if names is None else len(names))
    # session/query sends only a non-empty sessionId and contentBlocks.
    del time_zone
    return harness.run(
        text,
        session_id=sid,
        on_notification=on_notification,
    )


async def arun_agent_turn(
    prompt: str,
    *,
    session_id: Optional[str] = None,
    cwd: Optional[str] = None,
    system_prompt: Optional[str] = None,
    on_notification: Optional[Callable[[Any], None]] = None,
    time_zone: Optional[str] = None,
    tool_names: Optional[Iterable[str]] = None,
) -> Any:
    return await asyncio.to_thread(
        run_agent_turn,
        prompt,
        session_id=session_id,
        cwd=cwd,
        system_prompt=system_prompt,
        on_notification=on_notification,
        time_zone=time_zone,
        tool_names=tool_names,
    )


def _note_payload(notification: Any) -> tuple[str, dict]:
    if isinstance(notification, dict):
        method = str(notification.get("method") or "")
        payload = notification.get("payload") or notification.get("params") or {}
    else:
        method = str(getattr(notification, "method", "") or "")
        payload = getattr(notification, "payload", None) or {}
    return method, payload if isinstance(payload, dict) else {}


def _session_event(method: str, payload: dict) -> Optional[dict]:
    if method != "session.event":
        return None
    event = payload.get("event")
    return event if isinstance(event, dict) else None


def _compact_stream_texts(stream: Any) -> list[str]:
    """Expand Harness compact assistant records into original text-delta pieces."""
    if not isinstance(stream, list):
        return []
    pieces: list[str] = []
    for record in stream:
        if not isinstance(record, dict):
            continue
        kind = record.get("type")
        if kind == "text-chunks" and isinstance(record.get("texts"), list):
            pieces.extend(text for text in record["texts"] if isinstance(text, str) and text)
            continue
        chunk = record.get("chunk") if kind == "chunk" else None
        if isinstance(chunk, dict) and chunk.get("type") == "text-delta":
            text = chunk.get("text")
            if isinstance(text, str) and text:
                pieces.append(text)
    return pieces


def _assistant_message_text(data: dict) -> str:
    message = data.get("message") if isinstance(data.get("message"), dict) else data
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
        return "".join(parts)
    text = data.get("text")
    return text if isinstance(text, str) else ""


def iter_text_pieces(notification: Any) -> tuple[str, list[str]]:
    """Split one Harness notification into live deltas or a settled snapshot.

    Live frames are ``agent/assistant-stream`` chunk/text-delta (emitted as the
    model writes). Settled ``assistant/message`` carries the compact stream
    (``text-chunks``) or the assembled message. ``snapshot`` is the whole text
    so far; ``delta`` is only the new fragment.
    """
    method, payload = _note_payload(notification)
    if method in {"agent/assistant-stream", "agent.assistant-stream"}:
        frame = payload.get("frame") if isinstance(payload.get("frame"), dict) else payload
        return _frame_delta(frame)
    event = _session_event(method, payload)
    if event is None:
        return "", []
    if event.get("type") in {"agent/assistant-stream"}:
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        frame = data.get("frame") if isinstance(data.get("frame"), dict) else data
        return _frame_delta(frame)
    if event.get("type") not in {"assistant/message", "assistant/attempt"}:
        return "", []
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    pieces = _compact_stream_texts(data.get("stream"))
    if pieces:
        return "snapshot", pieces
    if event.get("type") == "assistant/message":
        text = _assistant_message_text(data)
        return ("snapshot", [text]) if text else ("", [])
    return "", []


def _frame_delta(frame: Any) -> tuple[str, list[str]]:
    if not isinstance(frame, dict) or frame.get("type") != "chunk":
        return "", []
    chunk = frame.get("chunk")
    if not isinstance(chunk, dict) or chunk.get("type") != "text-delta":
        return "", []
    text = chunk.get("text")
    if not isinstance(text, str) or not text:
        return "", []
    return "delta", [text]


def _content_blocks_text(content: Any) -> str:
    """Join model-visible text blocks. Reasoning stays out of the user stream."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
            continue
        if not isinstance(block, dict) or block.get("type") == "reasoning":
            continue
        if block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str) and text:
                parts.append(text)
            continue
        for key in ("url", "text", "path"):
            value = block.get(key)
            if isinstance(value, str) and value:
                parts.append(value)
                break
    return "\n".join(parts)


class ToolEventTracker:
    """Map Harness ``tool/call`` and ``tool/result`` onto one agent's stream.

    ``tool/call`` carries ``name``, ``callId``, and raw ``arguments``.
    ``tool/result`` carries the model-facing ``message.content`` blocks and
    pairs back to the call by ``callId``. The result text is what media tools
    use to surface image and video URLs before the turn goes idle.
    """

    def __init__(self) -> None:
        self._names: dict[str, str] = {}

    def feed(self, notification: Any) -> list[dict]:
        event = _session_event(*_note_payload(notification))
        if event is None:
            return []
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        etype = event.get("type")
        if etype == "tool/call":
            return [self._call(data)]
        if etype == "tool/result":
            return [self._result(data)]
        return []

    def _call(self, data: dict) -> dict:
        name = str(data.get("name") or data.get("toolName") or "")
        call_id = str(data.get("callId") or "")
        if call_id and name:
            self._names[call_id] = name
        arguments = data.get("arguments")
        if not isinstance(arguments, str):
            arguments = str(data.get("input") or "")
        return {
            "type": "tool",
            "phase": "call",
            "tool": name,
            "content": arguments[:4000],
            "call_id": call_id,
        }

    def _result(self, data: dict) -> dict:
        message = data.get("message") if isinstance(data.get("message"), dict) else {}
        source = message.get("source") if isinstance(message.get("source"), dict) else {}
        call_id = str(message.get("toolCallId") or source.get("callId") or data.get("callId") or "")
        name = self._names.get(call_id) or str(data.get("name") or data.get("toolName") or "")
        text = _content_blocks_text(message.get("content"))
        if not text:
            legacy = data.get("result")
            text = legacy if isinstance(legacy, str) else ""
        if not text:
            error = data.get("error") if isinstance(data.get("error"), dict) else {}
            reason = error.get("reason")
            text = reason if isinstance(reason, str) else ""
        return {
            "type": "tool",
            "phase": "result",
            "tool": name,
            "content": text[:4000],
            "call_id": call_id,
        }


class StreamTextTracker:
    """Turn live deltas into SSE pieces and ignore the settled replay of the same text."""

    def __init__(self) -> None:
        self.emitted = ""

    def feed(self, notification: Any) -> list[str]:
        mode, pieces = iter_text_pieces(notification)
        if mode == "delta":
            out = [piece for piece in pieces if piece]
            self.emitted += "".join(out)
            return out
        if mode == "snapshot":
            return self._accept_snapshot(pieces)
        return []

    def _accept_snapshot(self, pieces: list[str]) -> list[str]:
        parts = [piece for piece in pieces if piece]
        blob = "".join(parts)
        if not blob:
            return []
        if not self.emitted:
            self.emitted = blob
            return parts
        if blob.startswith(self.emitted):
            suffix = blob[len(self.emitted):]
            self.emitted = blob
            return [suffix] if suffix else []
        return []


_STREAM_DONE = object()


def iter_completion_chunks(
    prompt: str,
    *,
    session_id: Optional[str] = None,
    cwd: Optional[str] = None,
    system_prompt: Optional[str] = None,
) -> Iterator[str]:
    """Yield sdk-minimal text as Harness notifications arrive.

    The producer thread blocks inside ``harness.run``. Pieces are queued from
    ``on_notification`` before that call returns, so the caller is not handed
    one buffered string at the end.
    """
    chunks: queue.Queue = queue.Queue()
    tracker = StreamTextTracker()
    errors: list[BaseException] = []

    def on_notification(notification: Any) -> None:
        for piece in tracker.feed(notification):
            chunks.put(piece)

    def worker() -> None:
        try:
            result = run_completion(
                prompt,
                session_id=session_id,
                cwd=cwd,
                system_prompt=system_prompt,
                on_notification=on_notification,
            )
            from core.llm_provider import access_failure_from_result

            failure = access_failure_from_result(result)
            if failure is not None:
                raise failure
            if not tracker.emitted:
                text = result if isinstance(result, str) else getattr(result, "final_response", None)
                text = str(text or "").strip()
                if text:
                    chunks.put(text)
        except BaseException as exc:
            errors.append(exc)
        finally:
            chunks.put(_STREAM_DONE)

    thread = threading.Thread(target=worker, name="dsh-completion-stream", daemon=True)
    thread.start()
    try:
        while True:
            item = chunks.get()
            if item is _STREAM_DONE:
                break
            yield str(item)
    finally:
        thread.join(timeout=0.5)
    if errors:
        raise errors[0]


def _tcp_open(host: str, port: int, timeout: float = 0.3) -> bool:
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            return sock.connect_ex((host, port)) == 0
    except OSError:
        return False


def ensure_bony_tools_mcp_server() -> dict[str, Any]:
    """Start the tools bridge once. If the port is already open, leave it."""
    host = (os.getenv("BONY_TOOLS_MCP_HOST") or "127.0.0.1").strip() or "127.0.0.1"
    port = bony_tools_mcp_port()
    if _tcp_open(host, port):
        return {"ok": True, "already_running": True, "host": host, "port": port}

    import subprocess

    log_path = _REPO_ROOT / "logs" / "bony_mcp.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    # Match start_local.sh: backend/.venv → .venv → venv → current interpreter.
    python = next(
        (
            candidate
            for candidate in (
                _BACKEND_ROOT / ".venv" / "bin" / "python3",
                _BACKEND_ROOT / ".venv" / "bin" / "python",
                _REPO_ROOT / ".venv" / "bin" / "python3",
                _REPO_ROOT / ".venv" / "bin" / "python",
                _REPO_ROOT / "venv" / "bin" / "python3",
                _REPO_ROOT / "venv" / "bin" / "python",
            )
            if candidate.is_file()
        ),
        Path(sys.executable),
    )
    env = os.environ.copy()
    env["BONY_TOOLS_MCP_HOST"] = host
    env["BONY_TOOLS_MCP_PORT"] = str(port)
    env["MEDIA_MCP_HOST"] = host
    env["MEDIA_MCP_PORT"] = str(port)
    log_file = open(log_path, "ab", buffering=0)
    try:
        proc = subprocess.Popen(
            [str(python), "-m", "services.bony_tools_mcp_server"],
            cwd=str(_BACKEND_ROOT),
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )
    except Exception as exc:
        log_file.close()
        return {"ok": False, "error": str(exc), "log": str(log_path)}
    log_file.close()

    deadline = time.monotonic() + 45.0
    while time.monotonic() < deadline:
        if _tcp_open(host, port):
            return {
                "ok": True,
                "already_running": False,
                "pid": proc.pid,
                "host": host,
                "port": port,
                "log": str(log_path),
            }
        if proc.poll() is not None:
            return {
                "ok": False,
                "error": f"bony tools MCP exited ({proc.returncode})",
                "pid": proc.pid,
                "log": str(log_path),
            }
        time.sleep(0.25)
    return {
        "ok": False,
        "error": "bony tools MCP did not listen within 45s",
        "pid": proc.pid,
        "log": str(log_path),
    }


def ensure_dsh_ready() -> dict[str, Any]:
    """Best-effort readiness probe used at app startup."""
    info: dict[str, Any] = {
        "ai_runtime": ai_runtime(),
        "dsh_home": str(dsh_home()),
        "mcp_url": bony_tools_mcp_url(),
        "ok": False,
    }
    if not use_dsh():
        info["ok"] = True
        info["mode"] = "legacy"
        return info
    try:
        _import_harness()
        write_provider_patch()
        write_mcp_patch()
        info["provider"], info["model"], _, _ = resolve_dsh_provider_model()
        info["binary"] = describe_dsh_binary()
        info["mode"] = "dsh"
        info["ok"] = bool(info["binary"].get("exists"))
        if not info["ok"]:
            info["error"] = info["binary"].get("error") or "DeepSeek Harness runtime binary is missing"
    except Exception as exc:
        info["error"] = str(exc)
        logger.warning("[dsh] ensure_dsh_ready failed: %s", exc)
    return info
