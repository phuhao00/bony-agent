"""LangChain OpenWiki 入口：健康检查，以及对独立 Git 目录发起一次生成。

上游是 vendor/openwiki-langchain（https://github.com/langchain-ai/openwiki）。
模型走本机 FreeLLM 的 OpenAI 兼容接口，不另配一套密钥。
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.error import URLError
from urllib.request import urlopen

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from core.security_deps import require_auth_when_enabled
from utils.logger import setup_logger

logger = setup_logger("openwiki_router")

router = APIRouter(prefix="/openwiki", tags=["OpenWiki"])

_BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = _BACKEND_DIR.parent
VENDOR_DIR = PROJECT_ROOT / "vendor" / "openwiki-langchain"
CLI_PATH = VENDOR_DIR / "dist" / "cli" / "cli.js"
PACKAGE_PATH = VENDOR_DIR / "package.json"
CONFIG_DIR = PROJECT_ROOT / "storage" / "openwiki-langchain"
JOBS_DIR = PROJECT_ROOT / "storage" / "temp" / "openwiki-jobs"
FREELLM_DB = PROJECT_ROOT / "storage" / "temp" / "freellmapi" / "data" / "freeapi.db"
VISUALIZE_PORT = int(os.getenv("OPENWIKI_PORT", "4321"))
FREELLM_BASE_URL = "http://127.0.0.1:3001/v1"
FALLBACK_MODELS = (
    "qwen3.8-27b",
    "qwen3.6-27b",
    "qwen3.5-9b",
    "nemotron-3.5-lightning",
    "llama-3.2-3b",
)

_jobs_lock = threading.Lock()
_running_job_id: Optional[str] = None


class GenerateRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=1024)
    command: Literal["update", "init"] = "update"
    model: Optional[str] = Field(default=None, max_length=120)


def _read_dotenv_value(name: str) -> str:
    env_path = _BACKEND_DIR / ".env"
    if not env_path.is_file():
        return ""
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == name:
            return value.strip().strip('"').strip("'")
    return ""


def _freellm_key() -> str:
    return os.getenv("FREELLM_API_KEY", "").strip() or _read_dotenv_value("FREELLM_API_KEY")


def _default_model() -> str:
    return os.getenv("LLM_MODEL", "").strip() or _read_dotenv_value("LLM_MODEL") or "qwen3.8-27b"


def _scrub(text: str) -> str:
    redacted = text
    for secret in (_freellm_key(), os.getenv("OPENAI_COMPATIBLE_API_KEY", "")):
        if secret:
            redacted = redacted.replace(secret, "[redacted]")
    return redacted


def _package_version() -> Optional[str]:
    try:
        data = json.loads(PACKAGE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    version = data.get("version")
    return version if isinstance(version, str) else None


def _cooldown_rows() -> list[tuple[str, str, int]]:
    if not FREELLM_DB.is_file():
        return []
    now_ms = int(time.time() * 1000)
    try:
        conn = sqlite3.connect(f"file:{FREELLM_DB}?mode=ro", uri=True)
    except sqlite3.Error:
        return []
    try:
        return list(
            conn.execute(
                """
                SELECT platform, model_id, expires_at_ms
                FROM rate_limit_cooldowns
                WHERE expires_at_ms > ?
                """,
                (now_ms,),
            )
        )
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def _model_is_cooled(model_id: str) -> bool:
    needle = model_id.lower()
    for _platform, cooled_id, _expires in _cooldown_rows():
        cooled = cooled_id.lower()
        if cooled == needle or cooled.endswith("/" + needle):
            return True
    return False


def _model_supports_tools(model_id: str) -> bool:
    if not FREELLM_DB.is_file():
        return False
    try:
        conn = sqlite3.connect(f"file:{FREELLM_DB}?mode=ro", uri=True)
    except sqlite3.Error:
        return False
    try:
        row = conn.execute(
            """
            SELECT 1 FROM models
            WHERE lower(model_id) = ? AND enabled = 1 AND supports_tools = 1
            LIMIT 1
            """,
            (model_id.lower(),),
        ).fetchone()
    except sqlite3.Error:
        return False
    finally:
        conn.close()
    return row is not None


def _suggested_model(exclude: str) -> Optional[str]:
    for candidate in FALLBACK_MODELS:
        if candidate.lower() == exclude.lower():
            continue
        if _model_is_cooled(candidate):
            continue
        if _model_supports_tools(candidate):
            return candidate
    return None


def _llm_status(model_id: str) -> dict[str, Any]:
    cooled = _model_is_cooled(model_id)
    suggested = _suggested_model(model_id) if cooled else None
    return {
        "provider": "openai-compatible",
        "base_url": FREELLM_BASE_URL,
        "model": model_id,
        "credential_configured": bool(_freellm_key()),
        "cooled": cooled,
        "suggested_model": suggested,
    }


def _visualize_status() -> dict[str, Any]:
    url = f"http://127.0.0.1:{VISUALIZE_PORT}/"
    try:
        with urlopen(url, timeout=1.5) as response:
            ok = 200 <= getattr(response, "status", 0) < 300
    except (URLError, TimeoutError, OSError):
        ok = False
    return {"ok": ok, "url": url}


def _validate_model_id(model_id: str) -> str:
    cleaned = model_id.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        raise HTTPException(status_code=400, detail="模型 ID 无效")
    allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.:/@+-")
    if any(ch not in allowed for ch in cleaned):
        raise HTTPException(status_code=400, detail="模型 ID 含有不支持的字符")
    return cleaned


def _resolve_git_target(raw_path: str) -> Path:
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = PROJECT_ROOT / candidate
    try:
        target = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail="目录不存在") from exc
    if not target.is_dir():
        raise HTTPException(status_code=400, detail="路径不是目录")

    project_root = PROJECT_ROOT.resolve()
    if target == project_root:
        raise HTTPException(
            status_code=400,
            detail="不能对本仓库根目录生成，以免覆盖已有的 openwiki 说明页",
        )
    if (target / "openwiki").resolve() == (project_root / "openwiki").resolve():
        raise HTTPException(status_code=400, detail="该路径会写进现有 openwiki 说明页目录")

    home = Path.home().resolve()
    if target == home or target == Path(target.anchor):
        raise HTTPException(status_code=400, detail="不能把家目录或文件系统根当作仓库")

    probe = subprocess.run(
        ["git", "-C", str(target), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if probe.returncode != 0:
        raise HTTPException(
            status_code=400,
            detail="OpenWiki 代码模式需要该目录本身是一个 Git 仓库",
        )
    toplevel = Path(probe.stdout.strip()).resolve()
    if toplevel != target:
        raise HTTPException(
            status_code=400,
            detail="该目录会向上解析到别的 Git 仓库，已拒绝",
        )
    if toplevel == project_root:
        raise HTTPException(status_code=400, detail="拒绝在本仓库上生成 OpenWiki")
    return target


def _job_path(job_id: str) -> Path:
    return JOBS_DIR / f"{job_id}.json"


def _write_job(job: dict[str, Any]) -> None:
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    _job_path(job["id"]).write_text(
        json.dumps(job, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _read_job(job_id: str) -> Optional[dict[str, Any]]:
    path = _job_path(job_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _public_job(job: dict[str, Any]) -> dict[str, Any]:
    log_path = Path(str(job.get("log_path") or ""))
    tail = ""
    if log_path.is_file():
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
        except OSError:
            tail = ""
    wiki_dir = Path(str(job.get("target") or "")) / "openwiki"
    pages: list[str] = []
    if wiki_dir.is_dir():
        pages = sorted(
            str(path.relative_to(wiki_dir))
            for path in wiki_dir.rglob("*.md")
            if path.is_file() and ".claims" not in path.parts
        )[:40]
    rate_limited = "rate_limit" in tail.lower() or "429" in tail
    return {
        "id": job.get("id"),
        "status": job.get("status"),
        "command": job.get("command"),
        "model": job.get("model"),
        "target": job.get("target"),
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
        "returncode": job.get("returncode"),
        "rate_limited": rate_limited,
        "pages": pages,
        "log_tail": _scrub(tail),
    }


def _run_job(job: dict[str, Any]) -> None:
    global _running_job_id
    log_path = Path(job["log_path"])
    log_path.parent.mkdir(parents=True, exist_ok=True)
    key = _freellm_key()
    env = os.environ.copy()
    env["OPENWIKI_PROVIDER"] = "openai-compatible"
    env["OPENAI_COMPATIBLE_API_KEY"] = key
    env["OPENAI_COMPATIBLE_BASE_URL"] = FREELLM_BASE_URL
    env["OPENWIKI_MODEL_ID"] = job["model"]
    env["OPENWIKI_PAGE_CONCURRENCY"] = "1"
    env["OPENWIKI_PROVIDER_RETRY_ATTEMPTS"] = "1"
    env["OPENWIKI_MAX_OUTPUT_TOKENS"] = "4096"
    env["OPENWIKI_TELEMETRY_DISABLED"] = "1"
    env["OPENWIKI_CONFIG_DIR"] = str(CONFIG_DIR)
    env.pop("OPENWIKI_OPENAI_COMPATIBLE_USE_RESPONSES_API", None)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    command = [
        shutil.which("node") or "node",
        str(CLI_PATH),
        "code",
        "--" + job["command"],
        "--print",
        "This repository is tiny. Write one short concept page at openwiki/readme.md grounded in README.md, then stop. Do not create extra concept pages.",
    ]
    returncode = 1
    try:
        with log_path.open("w", encoding="utf-8") as log_file:
            proc = subprocess.Popen(
                command,
                cwd=job["target"],
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                text=True,
                start_new_session=True,
            )
            job["pid"] = proc.pid
            job["status"] = "running"
            _write_job(job)
            logger.info("OpenWiki job %s started pid=%s", job["id"], proc.pid)
            returncode = proc.wait(timeout=12 * 60)
    except subprocess.TimeoutExpired:
        job["status"] = "failed"
        job["error"] = "生成超过 12 分钟，已停止"
        returncode = 124
        if job.get("pid"):
            try:
                os.killpg(int(job["pid"]), signal.SIGTERM)
            except OSError:
                pass
    except OSError as exc:
        job["status"] = "failed"
        job["error"] = _scrub(str(exc))
    else:
        job["status"] = "succeeded" if returncode == 0 else "failed"
    finally:
        job["returncode"] = returncode
        job["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        if job.get("status") == "running":
            job["status"] = "failed"
        _write_job(job)
        with _jobs_lock:
            if _running_job_id == job["id"]:
                _running_job_id = None
        logger.info("OpenWiki job %s finished status=%s code=%s", job["id"], job["status"], returncode)


@router.get("/health")
async def openwiki_health(_user: Optional[dict] = Depends(require_auth_when_enabled)) -> dict[str, Any]:
    version = _package_version()
    cli_ok = CLI_PATH.is_file() and bool(shutil.which("node"))
    model = _default_model()
    visualize = _visualize_status()
    return {
        "ok": cli_ok,
        "upstream": "https://github.com/langchain-ai/openwiki",
        "cli": {
            "present": CLI_PATH.is_file(),
            "version": version,
            "path": "vendor/openwiki-langchain/dist/cli/cli.js",
        },
        "visualize": visualize,
        "llm": _llm_status(model),
    }


@router.get("/jobs")
async def list_jobs(_user: Optional[dict] = Depends(require_auth_when_enabled)) -> dict[str, Any]:
    if not JOBS_DIR.is_dir():
        return {"jobs": []}
    jobs = []
    for path in sorted(JOBS_DIR.glob("*.json"), reverse=True)[:10]:
        job = _read_job(path.stem)
        if job:
            jobs.append(_public_job(job))
    return {"jobs": jobs}


@router.get("/jobs/{job_id}")
async def get_job(
    job_id: str,
    _user: Optional[dict] = Depends(require_auth_when_enabled),
) -> dict[str, Any]:
    if not job_id.replace("-", "").isalnum():
        raise HTTPException(status_code=400, detail="任务 ID 无效")
    job = _read_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    return _public_job(job)


@router.post("/generate")
async def generate_wiki(
    body: GenerateRequest,
    _user: Optional[dict] = Depends(require_auth_when_enabled),
) -> dict[str, Any]:
    global _running_job_id
    if not CLI_PATH.is_file():
        raise HTTPException(status_code=503, detail="OpenWiki CLI 还没构建")
    if not shutil.which("node"):
        raise HTTPException(status_code=503, detail="找不到 node")
    if not _freellm_key():
        raise HTTPException(status_code=503, detail="未配置 FREELLM_API_KEY")

    model = _validate_model_id(body.model or _default_model())
    if _model_is_cooled(model):
        suggested = _suggested_model(model)
        hint = f" 可改用 {suggested}" if suggested else ""
        raise HTTPException(status_code=429, detail=f"模型 {model} 正在冷却，已停止调用。{hint}".strip())

    target = _resolve_git_target(body.path)
    with _jobs_lock:
        if _running_job_id:
            raise HTTPException(status_code=409, detail="已有 OpenWiki 生成在跑")
        job_id = uuid.uuid4().hex[:12]
        _running_job_id = job_id

    job = {
        "id": job_id,
        "status": "queued",
        "command": body.command,
        "model": model,
        "target": str(target),
        "pid": None,
        "returncode": None,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "finished_at": None,
        "log_path": str(JOBS_DIR / f"{job_id}.log"),
    }
    _write_job(job)
    threading.Thread(target=_run_job, args=(job,), daemon=True, name=f"openwiki-{job_id}").start()
    return {"job": _public_job(job)}
