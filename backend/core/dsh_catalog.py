"""Read the installed Harness catalog. The Python SDK has no listModels RPC."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import requests
import yaml

from core.dsh_runtime import describe_dsh_binary, dsh_home


def official_endpoint(url: str) -> bool:
    return url.rstrip("/").lower() in {"https://api.deepseek.com", "https://api.deepseek.com/v1"}


def validate_endpoint(url: str) -> None:
    parsed = urlsplit(url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None
            or parsed.query or parsed.fragment or any(c.isspace() for c in url)):
        raise ValueError("Invalid DeepSeek endpoint")


@lru_cache(maxsize=4)
def _read_profile(binary: str, home: str, version: tuple[int, ...]) -> tuple[str, list[dict]]:
    # No credentials, no plugin mounting. Never log subprocess output or YAML errors.
    def dump(option: str) -> str:
        result = subprocess.run(
            [binary, "--profile", "sdk", option], capture_output=True, text=True,
            cwd=home, env={"PATH": os.defpath, "HOME": home, "DSH_HOME": home,
                           "TMPDIR": str(Path(__file__).resolve().parents[2] / "storage/temp")},
            timeout=25,
        )
        # rc.2 exits 1 for projection warnings even with a complete JSON Schema.
        if result.returncode and not (
            option == "--dump-config-schema" and result.returncode == 1
            and all(line.startswith("dsh: warning:") for line in result.stderr.splitlines())
        ):
            raise ValueError("Harness profile unavailable")
        return result.stdout

    try:
        profile = yaml.load(dump("--dump-config"), Loader=yaml.BaseLoader)
        configs = {row["id"]: row.get("config") or {} for row in profile if row.get("disabled") != "true"}
        models = configs["llm-deepseek"].get("models")
        if models is None:
            schema = json.loads(dump("--dump-config-schema"))
            entry = next(e for e in schema["x-cordis"]["entries"] if e["id"] == "llm-deepseek")
            definition = schema["$defs"][entry["configRef"].split("/")[-1]]
            props = next(s["properties"] for s in definition.get("anyOf", [definition]) if "properties" in s)
            models = props["models"]["default"]
        # Project only public model fields. !!js expressions are data, never evaluated.
        rows = [{k: row[k] for k in ("id", "name", "inputModalities", "contextWindow") if k in row}
                for row in models if isinstance(row, dict) and valid_id(row.get("id"))]
        default = configs.get("agent-default-model", {}).get("model")
        if default not in {row["id"] for row in rows}:
            default = rows[0]["id"] if rows else ""
        return default, rows
    except Exception:
        return "", []


def valid_id(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[\w./:@+-]{1,200}", value, re.ASCII))


def official_catalog() -> tuple[str, list[dict]]:
    info = describe_dsh_binary()
    if not info.get("exists"):
        return "", []
    binary, home = Path(info["path"]).resolve(), dsh_home()
    files = (binary, home / "cordis.patch.yml", home / "profiles/sdk/cordis.patch.yml")
    with _lock:
        return _read_profile(str(binary), str(home), tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in files))


_lock = threading.Lock()
_snapshots: dict[bytes, list[str]] = {}


def catalog(*, refresh: bool = False) -> dict:
    from core.llm_provider import classify_api_key, get_api_key, get_deepseek_base_url

    base = get_deepseek_base_url().rstrip("/")
    key = get_api_key("deepseek") or ""
    configured = os.getenv("LLM_MODEL", "").strip()
    if not valid_id(configured):
        configured = ""
    if refresh:
        _read_profile.cache_clear()
    default, official = official_catalog()
    error = ""
    if official_endpoint(base):
        source = "harness"
        ids = [row["id"] for row in official]
        if not ids:
            error = "无法读取 Harness 模型目录，请检查 runtime 和 sdk profile。"
    else:
        # pi-ai requires declared ids for arbitrary OpenAI-compatible endpoints.
        # Only explicit refresh performs I/O. Never try an alternate host or follow redirects.
        default = configured
        scope = hashlib.sha256(f"{base}\0{key}".encode()).digest()
        if refresh and not classify_api_key("deepseek", key):
            try:
                validate_endpoint(base)
                with requests.Session() as client:
                    client.trust_env = False
                    response = client.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"},
                                          timeout=5, allow_redirects=False)
                    if response.status_code != 200:
                        error = f"网关模型目录请求失败：HTTP {response.status_code}"
                    else:
                        data = response.json()["data"]
                        if not isinstance(data, list):
                            raise ValueError
                        listed = list(dict.fromkeys(
                            r["id"] for r in data if isinstance(r, dict) and valid_id(r.get("id"))
                            and re.match(r"^(?:deepseek/)?deepseek(?:[-_.:/]|$)", r["id"], re.I)
                        ))
                        with _lock:
                            _snapshots.clear()
                            _snapshots[scope] = listed
            except (requests.RequestException, ValueError, KeyError, TypeError):
                error = "无法读取网关模型目录，请检查网关的 /models 接口。"
        with _lock:
            cached = _snapshots.get(scope)
        source = "gateway" if cached is not None else "configured"
        ids = list(cached or [])
        if not ids and not error and (cached is not None or not configured):
            error = "网关未列出 DeepSeek 模型，请检查 LLM_MODEL 或刷新目录。"
    if classify_api_key("deepseek", key):
        error = "请先配置有效的 DEEPSEEK_API_KEY。"
    # A saved selection can still be used; it is not evidence of discovery or success.
    selectable = list(dict.fromkeys(([configured] if configured else []) + ids))
    return {"source": source, "models": selectable, "listed": ids, "default_model": default,
            "official_models": official, "error": error}
