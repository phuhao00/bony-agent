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
import secrets
import os
import queue
import re
import sys
import threading
import time
import uuid
from contextlib import contextmanager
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
            # Runtime diagnostics may contain profile data or provider responses.
            logger.debug("[dsh] runtime diagnostic (%s)", record.levelname)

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
    """Configured ``AI_RUNTIME``. Only ``dsh`` is supported; other values fail readiness."""
    return (os.getenv("AI_RUNTIME") or "dsh").strip().lower() or "dsh"


def use_dsh() -> bool:
    """Every model call goes through the Harness. There is no ChatOpenAI path."""
    return True


def agent_turn_runtime() -> str:
    return "deepseek-harness"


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
    """Reject invalid names instead of aliasing two permissions by truncation."""
    return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) and len(MCP_PUBLIC_PREFIX + name) <= 64 else ""


def mcp_public_tool_name(name: str) -> str:
    """Name the model must call. The MCP server still filters on the raw name."""
    raw = sanitize_mcp_tool_name(name)
    if not raw or raw in _MCP_META_TOOLS:
        return ""
    public = f"{MCP_PUBLIC_PREFIX}{raw}"
    return public if len(public) <= 64 else ""


# Escape hatches that can call the whole catalog. Agents never receive them.
_MCP_META_TOOLS = frozenset({"bony_call_tool", "bony_list_tools", "publish_content", "agent_reach_install"})
_ALLOW_KEY = secrets.token_bytes(32)


def publish_tool_allowlist(names: Iterable[str], scope: Optional[dict] = None) -> str:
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
    if scope and "search_knowledge_base" in cleaned:
        payload += "\n" + json.dumps(scope, sort_keys=True)
    digest = hashlib.blake2b(payload.encode(), key=_ALLOW_KEY, digest_size=8).hexdigest()
    directory = dsh_home() / "tool-allow"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{digest}.txt"
    if not path.is_file():
        path.write_text(payload + ("\n" if payload else ""), encoding="utf-8")
        path.chmod(0o600)
    return digest


def default_workspace_cwd() -> str:
    try:
        from utils.workspace_root import get_workspace_git_root

        return str(get_workspace_git_root().resolve())
    except Exception:
        return str(_REPO_ROOT.resolve())


def _ensure_deepseek_env_from_provider() -> dict[str, str]:
    """Keep gateway credentials out of the official adapter and auxiliary services."""
    from core.llm_provider import credential_env_names, deepseek_on_official_api, get_api_key, get_provider_config, get_provider_id

    env = {name: "" for name in credential_env_names()}
    pid = get_provider_id()
    slot = get_provider_config().api_key_env
    if pid == "deepseek" and not deepseek_on_official_api():
        slot = "BONY_GATEWAY_KEY"
    elif pid == "deepseek":
        # llm-deepseek reads baseURL from this variable when its config is null;
        # an empty string is an invalid URL and the adapter fails to load.
        env["DEEPSEEK_BASE_URL"] = _OFFICIAL_DEEPSEEK_ROOT
    env[slot] = get_api_key(pid) or ""
    return env


_OFFICIAL_DEEPSEEK_ROOT = "https://api.deepseek.com"
# Official DeepSeek adapters shipped in the profiles. On a custom gateway they
# are disabled so they neither load nor read a credential.
_OFFICIAL_DEEPSEEK_ADAPTERS = {
    "sdk": ("llm-deepseek", "llm-deepseek-account"),
    "sdk-minimal": ("llm-deepseek",),
}


def resolve_dsh_provider_model() -> tuple[str, str, Optional[str], Optional[int]]:
    """Return (provider_route, model_id, api_key_override, max_tokens)."""
    from core.llm_provider import get_api_key, get_current_model, get_provider_id

    pid = get_provider_id()
    model = get_current_model()
    max_tokens_raw = (os.getenv("DSH_MAX_TOKENS") or "").strip()
    max_tokens = int(max_tokens_raw) if max_tokens_raw.isdigit() else None

    from core.llm_provider import deepseek_on_official_api

    route = "deepseek-official" if pid == "deepseek" and deepseek_on_official_api() else f"bony-{pid}"
    return route, model, get_api_key(pid), max_tokens


# Shipped plugin id in deepseek-harness-runtime 0.3.0-rc.2. A different id is an unknown
# patch target and is skipped, so no adapter is registered.
_PI_AI_PLUGIN_ID = "llm-pi-ai"
_PI_AI_PLUGIN_NAME = "@deepseek-ai/dsh-llm-pi-ai"
# sdk-minimal ships only llm-deepseek. llm-pi-ai is already in the sdk profile.
_PROFILES_NEED_PI_AI_INSERT = frozenset({"sdk-minimal"})


def _yaml_quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _pi_ai_providers_yaml(
    route: str,
    display_name: str,
    api_key_env: str,
    base_url: str,
    models: list[str],
    image_models: Iterable[str] = (),
) -> str:
    lines = [
        f"{route}:",
        f"  displayName: {_yaml_quote(display_name)}",
        f"  apiKeyEnv: {api_key_env}",
        "  api: openai-completions",
        f"  baseURL: {_yaml_quote(base_url)}",
        "  models:",
    ]
    image_set = set(image_models)
    for model_id in models:
        quoted = _yaml_quote(model_id)
        lines.append(f"    - id: {quoted}")
        if model_id in image_set:
            lines.append("      input: [text, image]")
        # Context, output and other defaults belong to llm-pi-ai.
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
    from core.llm_provider import get_current_model, get_provider_config, get_provider_id

    pid = get_provider_id()
    out = dsh_home() / "patches"
    out.mkdir(parents=True, exist_ok=True)
    safe_profile = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in (profile or "sdk-minimal"))
    path = out / f"provider-{safe_profile}.patch.yml"

    cfg = get_provider_config()
    base_url = cfg.base_url.rstrip("/")
    model = get_current_model()
    models = [] if pid == "deepseek" else list(cfg.available_models or [])
    if model and model not in models:
        models.insert(0, model)
    image_models: list[str] = []
    if pid == "deepseek":
        from core.llm_provider import deepseek_vision_model

        vision = deepseek_vision_model()
        if vision:
            image_models.append(vision)
            if vision not in models:
                models.append(vision)
    providers = _pi_ai_providers_yaml(
        f"bony-{pid}",
        f"Bony {cfg.name}",
        "BONY_GATEWAY_KEY" if pid == "deepseek" else cfg.api_key_env,
        base_url,
        models,
        image_models,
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
    if pid == "deepseek":
        for adapter in _OFFICIAL_DEEPSEEK_ADAPTERS.get(profile, ()):
            content += f"- id: {adapter}\n  disabled: true\n"
    path.write_text(content, encoding="utf-8")
    return path


def write_persona_patch(system_prompt: str) -> Path:
    """Put agent instructions in the sdk profile's system-prompt plugin.

    ``personaPrefix`` becomes the model's system message on every request of
    this process. It is not written into the session history, so a resumed
    session picks up the instructions of the process that resumes it.
    """
    text = (system_prompt or "").strip()
    digest = hashlib.sha256(text.encode()).hexdigest()[:16]
    out = dsh_home() / "patches"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"persona-{digest}.patch.yml"
    if not path.is_file():
        path.write_text(
            "# Auto-generated by bony-agent core.dsh_runtime — do not edit by hand.\n"
            "- id: system-prompt\n"
            "  config:\n"
            "    includeHarnessIdentity: false\n"
            f"    personaPrefix: {_yaml_quote(text)}\n",
            encoding="utf-8",
        )
    return path


def write_mcp_patch(allow_id: str = "") -> Path:
    """Materialize MCP client patch. allow_id limits tools/list for this process."""
    from core.augmented_llm import MCP_TOOL_CALL_TIMEOUT_S

    template = (_PATCHES_DIR / "bony-mcp.patch.yml").read_text(encoding="utf-8")
    url = bony_tools_mcp_url(allow_id or None)
    rendered = template.replace("http://127.0.0.1:36850/mcp", url)
    rendered = re.sub(
        r"toolCallTimeoutMs:\s*\d+",
        f"toolCallTimeoutMs: {int(MCP_TOOL_CALL_TIMEOUT_S * 1000)}",
        rendered,
    )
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
            "is on PYTHONPATH, or install the official deepseek-harness-sdk wheel."
        ) from exc


class DshHarnessPool:
    """Shared harness processes for turns that keep no conversation.

    Keyed by profile, tool set and instructions. Idle processes beyond
    ``DSH_MAX_SHARED_HOSTS`` are closed, least recently used first.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._harnesses: dict[str, Any] = {}
        self._active: dict[str, int] = {}
        self._used: dict[str, float] = {}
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
        identity = (pid, get_current_model(), digest, base, os.getenv("DSH_BIN"), str(dsh_home()),
                    bony_tools_mcp_url(), os.getenv("DSH_MAX_TOKENS"), os.getenv("LLM_VISION_MODEL"))
        return hashlib.sha256(repr(identity).encode()).hexdigest()

    def host_key(
        self,
        *,
        profile: str,
        cwd: Optional[str] = None,
        with_mcp: bool = False,
        tool_names: Optional[Iterable[str]] = None,
        knowledge_scope: Optional[dict] = None,
        model: Optional[str] = None,
        system_prompt: Optional[str] = None,
    ) -> tuple[str, str]:
        """Return ``(key, allow_id)`` for one process configuration.

        The sdk profile reads MCP tools/list and its system prompt once, when
        the process starts, so each tool set and instruction text is its own
        process. ``model`` selects another model on the same route (the vision
        model). A provider, model or key change changes the fingerprint.
        """
        allow_id = ""
        if with_mcp:
            # None is an empty allow list, not the full MCP catalog.
            allow_id = publish_tool_allowlist(tool_names or [], knowledge_scope)
        persona = hashlib.sha256(system_prompt.strip().encode()).hexdigest()[:16] if system_prompt else "-"
        mcp_key = (allow_id or "all") if with_mcp else "off"
        key = f"{profile}|{cwd or ''}|mcp={mcp_key}|model={model or ''}|persona={persona}|{self._current_fingerprint()}"
        return key, allow_id

    def _sweep(self, fingerprint: str) -> list[Any]:
        """Drop idle processes from an older provider/model, then idle ones over the cap."""
        stale: list[Any] = []
        if self._fingerprint != fingerprint:
            stale = [h for k, h in self._harnesses.items() if not self._active.get(k)]
            self._harnesses = {k: h for k, h in self._harnesses.items() if self._active.get(k)}
            self._fingerprint = fingerprint
        cap = max(1, int(os.getenv("DSH_MAX_SHARED_HOSTS", "4") or "4"))
        idle = sorted((k for k in self._harnesses if not self._active.get(k)), key=lambda k: self._used.get(k, 0.0))
        while len(self._harnesses) > cap and idle:
            stale.append(self._harnesses.pop(idle.pop(0)))
        return stale

    @staticmethod
    def _close_quietly(harnesses: Iterable[Any]) -> None:
        for old in harnesses:
            try:
                old.close()
            except Exception as exc:
                logger.warning("[dsh] close harness failed: %s", exc)

    @contextmanager
    def lease(self, *, profile: str, **options: Any) -> Iterator[Any]:
        """Yield a shared harness that is not evicted while the caller uses it."""
        key, allow_id = self.host_key(profile=profile, **options)
        fingerprint = self._current_fingerprint()
        with self._lock:
            stale = self._sweep(fingerprint)
            harness = self._harnesses.get(key)
            if harness is None:
                harness = self._create(
                    profile=profile,
                    cwd=options.get("cwd"),
                    with_mcp=bool(options.get("with_mcp")),
                    allow_id=allow_id,
                    model=options.get("model"),
                    system_prompt=options.get("system_prompt"),
                )
                self._harnesses[key] = harness
            self._active[key] = self._active.get(key, 0) + 1
            self._used[key] = time.monotonic()
        self._close_quietly(stale)
        try:
            yield harness
        finally:
            with self._lock:
                count = self._active.pop(key, 1) - 1
                if count > 0:
                    self._active[key] = count
                self._used[key] = time.monotonic()
                stale = self._sweep(self._fingerprint)
            self._close_quietly(stale)

    def get(self, *, profile: str, **options: Any) -> Any:
        """Cached harness for one configuration. Callers that run turns use ``lease``."""
        with self.lease(profile=profile, **options) as harness:
            return harness

    def _create(
        self,
        *,
        profile: str,
        cwd: Optional[str],
        with_mcp: bool,
        allow_id: str = "",
        model: Optional[str] = None,
        system_prompt: Optional[str] = None,
    ) -> Any:
        from core.llm_provider import prepare_chat_provider

        # Refuse empty keys; FreeLLM cooldown switches to another ready model first.
        notice = prepare_chat_provider()
        if notice:
            logger.info("[dsh] prepare_chat_provider: %s", notice)
        DeepSeekHarness, DeepSeekHarnessConfig = _import_harness()
        home = str(dsh_home())
        workspace = cwd or default_workspace_cwd()
        provider, default_model, _api_key, max_tokens = resolve_dsh_provider_model()
        model = model or default_model
        env = _ensure_deepseek_env_from_provider()
        patches: list[str] = []
        if provider != "deepseek-official":
            patches.append(str(write_provider_patch(profile)))

        for extra in extra_profile_patches(profile):
            patches.append(str(extra))

        if with_mcp and profile == "sdk":
            patches.append(str(write_mcp_patch(allow_id)))
        if system_prompt and profile == "sdk":
            patches.append(str(write_persona_patch(system_prompt)))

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
            dsh_bin=dsh_bin,
            initialize_timeout_seconds=float(os.getenv("DSH_INIT_TIMEOUT", "45") or "45"),
            approval_requests=False,
        )
        logger.info(
            "[dsh] create harness profile=%s provider=%s model=%s patches=%d",
            profile,
            provider,
            model,
            len(patches),
        )
        harness = DeepSeekHarness(cfg)
        return harness

    def close_all(self) -> None:
        with self._lock:
            items = list(self._harnesses.items())
            self._harnesses.clear()
            self._active.clear()
            self._used.clear()
        for key, harness in items:
            try:
                harness.close()
                logger.info("[dsh] closed harness %s", key)
            except Exception as exc:
                logger.warning("[dsh] close harness %s failed: %s", key, exc)


_POOL = DshHarnessPool()


def get_pool() -> DshHarnessPool:
    return _POOL


def conversation_session_id(conversation_id: str) -> str:
    """Harness session id for an app conversation id (web thread, chat-platform thread).

    Derived, so arbitrary client ids never become runtime paths.
    """
    digest = hashlib.sha256(str(conversation_id).encode()).hexdigest()[:32]
    return f"conv-{digest}"


class _ConversationHost:
    __slots__ = ("key", "harness", "attached", "used")

    def __init__(self, key: str, harness: Any) -> None:
        self.key = key
        self.harness = harness
        self.attached = False
        self.used = time.monotonic()


class DshConversationHosts:
    """One runtime process per live conversation, holding its native session.

    The runtime lets exactly one process write a session (``session.lock``),
    and an sdk process fixes its MCP tool list and system prompt at start.
    So a conversation keeps its process while tools and instructions stay the
    same. When they change (another capability, companion tone, model), the
    old process is closed, which releases the session, and a new process
    resumes it from ``DSH_HOME/sessions`` with the full history. Each turn
    sends only that turn's content blocks.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._hosts: dict[str, _ConversationHost] = {}
        self._turn_locks: dict[str, threading.Lock] = {}

    def _turn_lock(self, sid: str) -> threading.Lock:
        with self._lock:
            return self._turn_locks.setdefault(sid, threading.Lock())

    def _evict_idle(self, keep: str) -> list[Any]:
        cap = max(1, int(os.getenv("DSH_MAX_CONVERSATION_HOSTS", "3") or "3"))
        stale: list[Any] = []
        for sid in sorted(self._hosts, key=lambda s: self._hosts[s].used):
            if len(self._hosts) <= cap:
                break
            lock = self._turn_locks.get(sid)
            if sid == keep or (lock is not None and lock.locked()):
                continue
            stale.append(self._hosts.pop(sid).harness)
        return stale

    def run(
        self,
        conversation_id: str,
        content: Any,
        *,
        system_prompt: Optional[str],
        tool_names: Optional[Iterable[str]],
        knowledge_scope: Optional[dict] = None,
        cwd: Optional[str] = None,
        on_notification: Optional[Callable[[Any], None]] = None,
    ) -> Any:
        sid = conversation_session_id(conversation_id)
        workspace = cwd or default_workspace_cwd()
        names = list(tool_names) if tool_names is not None else []
        key, allow_id = _POOL.host_key(
            profile="sdk", cwd=workspace, with_mcp=True, tool_names=names,
            knowledge_scope=knowledge_scope, system_prompt=system_prompt,
        )
        with self._turn_lock(sid):
            stale: list[Any] = []
            with self._lock:
                host = self._hosts.get(sid)
                if host is not None and host.key != key:
                    logger.info("[dsh] conversation %s: tools/instructions changed, moving session", sid)
                    stale.append(self._hosts.pop(sid).harness)
                    host = None
            # Closing first releases session.lock for the new process.
            _POOL._close_quietly(stale)
            if host is None:
                harness = _POOL._create(profile="sdk", cwd=workspace, with_mcp=True,
                                        allow_id=allow_id, system_prompt=system_prompt)
                host = _ConversationHost(key, harness)
                with self._lock:
                    self._hosts[sid] = host
                    evicted = self._evict_idle(keep=sid)
                _POOL._close_quietly(evicted)
            if not host.attached:
                self._attach(host, sid)
            host.used = time.monotonic()
            logger.info("[dsh] conversation turn session=%s tools=%d", sid, len(names))
            try:
                return host.harness.run(content, session_id=sid, on_notification=on_notification)
            except Exception:
                # The persisted session survives; the next turn resumes it in a fresh process.
                with self._lock:
                    if self._hosts.get(sid) is host:
                        self._hosts.pop(sid)
                _POOL._close_quietly([host.harness])
                raise

    @staticmethod
    def _attach(host: _ConversationHost, sid: str) -> None:
        """Resume a persisted session, or let the first query create it."""
        try:
            host.harness.resume_session(sid)
            logger.info("[dsh] resumed session %s", sid)
        except Exception as exc:
            if "not found" not in str(exc).lower():
                raise
        host.attached = True

    def close(self, conversation_id: str) -> None:
        sid = conversation_session_id(conversation_id)
        with self._lock:
            host = self._hosts.pop(sid, None)
        if host is not None:
            _POOL._close_quietly([host.harness])

    def close_all(self) -> None:
        with self._lock:
            hosts = list(self._hosts.values())
            self._hosts.clear()
        _POOL._close_quietly(h.harness for h in hosts)


_CONVERSATIONS = DshConversationHosts()


def get_conversations() -> DshConversationHosts:
    return _CONVERSATIONS


def shutdown_dsh_runtime() -> None:
    _CONVERSATIONS.close_all()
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
    sid = session_id or f"completion-{uuid.uuid4().hex[:12]}"
    with _POOL.lease(profile="sdk-minimal", cwd=cwd, with_mcp=False) as harness:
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


def complete_text(prompt: str, *, system_prompt: Optional[str] = None, cwd: Optional[str] = None) -> str:
    """One sdk-minimal turn returning final text. Access failures raise ``LLMAccessError``."""
    from core.llm_provider import access_failure_from_result

    result = run_completion(prompt, system_prompt=system_prompt, cwd=cwd)
    failure = access_failure_from_result(result)
    if failure is not None:
        raise failure
    return str(getattr(result, "final_response", "") or "").strip()


VISION_UNAVAILABLE = "当前 DeepSeek 接入没有能读图的模型。自建网关请在 LLM_VISION_MODEL 配置视觉模型。"


def image_block(data_uri: str) -> dict:
    """Convert ``data:<mime>;base64,<data>`` to a Harness image content block."""
    header, sep, data = (data_uri or "").partition(",")
    if not sep or not header.startswith("data:") or ";base64" not in header:
        raise ValueError("image must be a base64 data URI")
    mime = header[5:].split(";", 1)[0] or "image/png"
    return {"type": "image", "data": data, "mimeType": mime}


def run_vision_completion(
    prompt: str,
    images: Iterable[str],
    *,
    system_prompt: Optional[str] = None,
    cwd: Optional[str] = None,
) -> str:
    """One sdk-minimal turn with native image blocks on the configured vision model.

    ``images`` are base64 data URIs. Returns the final text; access failures raise
    ``LLMAccessError`` without switching provider or model.
    """
    from core.llm_provider import LLMAccessError, access_failure_from_result, deepseek_vision_model, get_provider_id

    model = deepseek_vision_model() if get_provider_id() == "deepseek" else ""
    if not model:
        raise LLMAccessError(400, VISION_UNAVAILABLE)
    text = prompt
    if system_prompt:
        text = f"[System]\n{system_prompt.strip()}\n\n[User]\n{prompt}"
    blocks = [{"type": "text", "text": text}, *(image_block(uri) for uri in images)]
    with _POOL.lease(profile="sdk-minimal", cwd=cwd, with_mcp=False, model=model) as harness:
        result = harness.run(blocks, session_id=f"vision-{uuid.uuid4().hex[:12]}")
    failure = access_failure_from_result(result)
    if failure is not None:
        raise failure
    return str(getattr(result, "final_response", "") or "").strip()


def run_agent_turn(
    prompt: str,
    *,
    session_id: Optional[str] = None,
    cwd: Optional[str] = None,
    system_prompt: Optional[str] = None,
    on_notification: Optional[Callable[[Any], None]] = None,
    time_zone: Optional[str] = None,
    tool_names: Optional[Iterable[str]] = None,
    knowledge_scope: Optional[dict] = None,
    conversation_id: Optional[str] = None,
) -> Any:
    """Agent turn on the sdk profile with this agent's MCP tools only.

    ``system_prompt`` goes into the process's system-prompt plugin, not the
    user content. With ``conversation_id`` the turn continues that native
    session and ``prompt`` is only this turn's input; otherwise it runs on a
    fresh session in a shared process.
    """
    names = list(tool_names) if tool_names is not None else []
    # session/query sends only a non-empty sessionId and contentBlocks.
    del time_zone
    if conversation_id:
        return _CONVERSATIONS.run(
            conversation_id, prompt, system_prompt=system_prompt, tool_names=names,
            knowledge_scope=knowledge_scope, cwd=cwd, on_notification=on_notification,
        )
    sid = session_id or f"agent-{uuid.uuid4().hex[:12]}"
    logger.info("[dsh] agent turn profile=sdk tools=%d", len(names))
    workspace = cwd or default_workspace_cwd()
    with _POOL.lease(profile="sdk", cwd=workspace, with_mcp=True, tool_names=names,
                     knowledge_scope=knowledge_scope, system_prompt=system_prompt) as harness:
        return harness.run(prompt, session_id=sid, on_notification=on_notification)


async def arun_agent_turn(
    prompt: str,
    *,
    session_id: Optional[str] = None,
    cwd: Optional[str] = None,
    system_prompt: Optional[str] = None,
    on_notification: Optional[Callable[[Any], None]] = None,
    time_zone: Optional[str] = None,
    tool_names: Optional[Iterable[str]] = None,
    knowledge_scope: Optional[dict] = None,
    conversation_id: Optional[str] = None,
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
        knowledge_scope=knowledge_scope,
        conversation_id=conversation_id,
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
    if ai_runtime() != "dsh":
        info["error"] = "AI_RUNTIME 只支持 dsh；legacy/ChatOpenAI 回退已移除。"
        return info
    try:
        _import_harness()
        info["provider"], info["model"], _, _ = resolve_dsh_provider_model()
        info["binary"] = describe_dsh_binary()
        info["mode"] = "dsh"
        info["ok"] = bool(info["binary"].get("exists"))
        if info["ok"]:
            from core.llm_provider import prepare_chat_provider
            prepare_chat_provider()
        if not info["ok"]:
            info["error"] = info["binary"].get("error") or "DeepSeek Harness runtime binary is missing"
    except Exception as exc:
        info["ok"] = False
        info["error"] = str(exc)
        logger.warning("[dsh] ensure_dsh_ready failed: %s", exc)
    return info
