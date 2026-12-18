"""本机官方 douyin-open-cli 的状态探测。

命令以开放平台发行包 1.0.12 自带的 Skill，以及本机 `--help` 为准。
这里不下载二进制，也不调用帮助里没有的上传命令。
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from utils.logger import setup_logger

logger = setup_logger("douyin_open_cli")

BINARY_NAME = "douyin-open-cli"
INSTALL_DOC = (
    "https://lf-aihub.douyinpic.com/obj/developer/douyin-open-cli/"
    "douyin-open-cli-installation-guide.md"
)
VERSION_URL = "https://open.douyin.com/api/douyin/v1/cli/version/"
# 官方 install.sh 查询版本时附带的预发头。当前这个环境不存在，请求会失败。
PPE_HEADERS = {
    "x-tt-env": "ppe_20261123212427",
    "x-use-ppe": "1",
}

INSTALL_COMMAND_UNIX = """tmp_dir="$(mktemp -d)"
curl --fail --location --proto '=https' --proto-redir '=https' \\
  'https://lf-aihub.douyinpic.com/obj/developer/douyin-open-cli/install.sh' \\
  --output "$tmp_dir/install.sh" &&
sh "$tmp_dir/install.sh\""""

INSTALL_COMMAND_WINDOWS = (
    "Invoke-WebRequest -UseBasicParsing "
    "'https://lf-aihub.douyinpic.com/obj/developer/douyin-open-cli/install.ps1' "
    "-OutFile $env:TEMP\\douyin-open-cli-install.ps1"
)

# 来自官方 1.0.12 发行包内 skills/douyin-open-cli/SKILL.md，不是本机 --help。
DOCUMENTED_COMMANDS = [
    "auth login",
    "auth status",
    "auth logout",
    "video list",
    "video text",
    "video parse",
    "user favorites",
    "self update",
]
LOGIN_BEGIN_COMMAND = "douyin-open-cli auth login --begin"
LOGIN_COMPLETE_COMMAND = "douyin-open-cli auth login --complete"
LOGIN_STEPS = [LOGIN_BEGIN_COMMAND, LOGIN_COMPLETE_COMMAND]

_SECRET_KEYS = {
    "access_token",
    "refresh_token",
    "token",
    "secret",
    "client_secret",
    "cookie",
    "cookies",
    "sessionid",
    "private_key",
    "authorization",
}
_SECRET_TEXT = re.compile(r"(token|secret|cookie|sessionid|bearer|private[_ -]?key)", re.I)
_VERSION_TEXT = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$"
)
_COMMAND_LINE = re.compile(r"^[ \t]{2,}([a-z][a-z0-9-]*)(?:[ \t]{2,}|[ \t]+|$)")
_PUBLISH_NAMES = {"publish", "upload", "create-video", "video-publish"}
_SKIP_COMMANDS = {"help", "completion"}
_GROUP_HINTS = {"auth", "video", "user", "self"}

_qr_lock = threading.Lock()
_qr_path: str | None = None
_facts_lock = threading.Lock()
_facts_cache: dict[str, Any] | None = None
_facts_at = 0.0


def install_command_for_host() -> str:
    if platform.system() == "Windows":
        return INSTALL_COMMAND_WINDOWS
    return INSTALL_COMMAND_UNIX


def locate_binary() -> tuple[str | None, str]:
    found = shutil.which(BINARY_NAME)
    if found and os.path.isfile(found) and not os.path.islink(found) and os.access(found, os.X_OK):
        return found, "PATH"
    candidate = Path.home() / ".local" / "bin" / BINARY_NAME
    if candidate.is_file() and not candidate.is_symlink() and os.access(candidate, os.X_OK):
        return str(candidate), "~/.local/bin/douyin-open-cli"
    return None, ""


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if str(key).lower() in _SECRET_KEYS:
                continue
            cleaned[str(key)] = redact(item)
        return cleaned
    if isinstance(value, list):
        return [redact(item) for item in value[:30]]
    if isinstance(value, str) and _SECRET_TEXT.search(value) and len(value) > 24:
        return "[hidden]"
    return value


def safe_excerpt(text: str, limit: int = 180) -> str:
    compact = " ".join((text or "").split())
    if not compact:
        return ""
    if _SECRET_TEXT.search(compact):
        return "输出里可能含有凭据，已隐藏。"
    return compact[:limit]


def iter_help_commands(help_text: str) -> list[str]:
    found: list[str] = []
    for line in (help_text or "").splitlines():
        match = _COMMAND_LINE.match(line.rstrip())
        if not match:
            continue
        name = match.group(1)
        if name == BINARY_NAME or name.startswith(f"{BINARY_NAME}-"):
            continue
        if name not in found:
            found.append(name)
    return found


def publish_commands(chunks: list[tuple[str, str]]) -> list[str]:
    found: list[str] = []
    for parent, text in chunks:
        for name in iter_help_commands(text):
            if name in _PUBLISH_NAMES or "publish" in name or name == "upload":
                full = f"{parent} {name}".strip()
                if full not in found:
                    found.append(full)
    return found


def _run(binary: str, args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.setdefault("METRICS_LOG_LEVEL", "none")
    return subprocess.run(
        [binary, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env=env,
    )


def _json_from_output(stdout: str) -> dict[str, Any] | None:
    text = (stdout or "").strip()
    if not text:
        return None
    candidates = [text]
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _status_dict(payload: dict[str, Any]) -> dict[str, Any]:
    data = payload.get("data")
    if isinstance(data, dict):
        inner = data.get("data")
        if isinstance(inner, dict) and (
            "logged_in" in inner or "credential_status" in inner or "status" in inner
        ):
            return inner
        return data
    return payload


def _fetch_json(url: str, headers: dict[str, str] | None = None, timeout: float = 3) -> tuple[int, dict[str, Any] | None]:
    request = urllib.request.Request(url, headers={"User-Agent": "bony-agent", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(4096)
            status = getattr(response, "status", 200)
            try:
                payload = json.loads(body.decode("utf-8", "replace"))
            except json.JSONDecodeError:
                payload = None
            return status, payload if isinstance(payload, dict) else None
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except Exception:
        return 0, None


def release_facts() -> dict[str, Any]:
    """查询开放平台公开的最新版。失败时不编造版本号。"""
    global _facts_cache, _facts_at
    now = time.time()
    with _facts_lock:
        if _facts_cache is not None and now - _facts_at < 600:
            return dict(_facts_cache)

    status, payload = _fetch_json(VERSION_URL)
    latest = None
    if status == 200 and isinstance(payload, dict):
        candidate = (payload.get("data") or {}).get("latest_version")
        if isinstance(candidate, str) and _VERSION_TEXT.fullmatch(candidate.strip()):
            latest = candidate.strip()
    ppe_status, _ = _fetch_json(VERSION_URL, PPE_HEADERS)
    if latest and ppe_status != 200:
        note = (
            f"开放平台版本接口当前最新版是 {latest}。"
            "官方 install.sh 查询版本时会带预发环境头，这个请求目前失败，"
            "脚本可能停在「cannot query latest version」。页面不会代为下载程序。"
        )
    elif latest:
        note = f"开放平台版本接口当前最新版是 {latest}。安装包请只用官方安装脚本，页面不会代为下载。"
    else:
        note = "暂时读不到开放平台版本接口。安装步骤以官方安装指南为准，页面不会代为下载程序。"
    facts = {"latest_version": latest, "install_note": note}
    with _facts_lock:
        _facts_cache = facts
        _facts_at = now
    return facts


def _not_installed_status() -> dict[str, Any]:
    facts = release_facts()
    latest = facts.get("latest_version")
    newer = f"版本接口报告最新版是 {latest}。装上之后以本机 --help 为准。" if latest and latest != "1.0.12" else ""
    return {
        "installed": False,
        "logged_in": False,
        "version": None,
        "latest_version": latest,
        "publish_supported": False,
        "phase": "not_installed",
        "action": "install",
        "message": (
            "本机没有找到官方命令 douyin-open-cli（已检查 PATH 和 ~/.local/bin）。"
            "已核对的官方 1.0.12 发行说明里的命令是登录、查询自己的作品、作品文本、收藏和自更新，"
            f"没有上传或发布视频。{newer}装好后再回到这里看登录状态。"
        ),
        "install_command": install_command_for_host(),
        "install_doc": INSTALL_DOC,
        "install_note": facts.get("install_note") or "",
        "commands": list(DOCUMENTED_COMMANDS),
        "commands_source": "official-skill-1.0.12",
        "binary_hint": "",
        "publish_commands": [],
        "login_steps": [],
        "can_upload": False,
    }


def _help_chunks(binary: str) -> list[tuple[str, str]]:
    root = _run(binary, ["--help"], 8)
    root_text = root.stdout or ""
    chunks = [("", root_text)]
    for name in iter_help_commands(root_text):
        if name in _SKIP_COMMANDS or name not in _GROUP_HINTS:
            continue
        nested = _run(binary, ["help", name], 8)
        chunks.append((name, nested.stdout or ""))
    return chunks


def _command_labels(chunks: list[tuple[str, str]]) -> list[str]:
    labels: list[str] = []
    for parent, text in chunks:
        for name in iter_help_commands(text):
            if name in _SKIP_COMMANDS:
                continue
            label = f"{parent} {name}".strip() if parent else name
            if parent and name in _GROUP_HINTS:
                continue
            if not parent and name in _GROUP_HINTS:
                continue
            if label not in labels:
                labels.append(label)
    return labels


def probe() -> dict[str, Any]:
    binary, hint = locate_binary()
    if not binary:
        logger.info("[douyin-cli] not installed")
        return _not_installed_status()

    try:
        version_run = _run(binary, ["--version"], 8)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.info("[douyin-cli] version failed: %s", type(exc).__name__)
        status = _not_installed_status()
        status["phase"] = "error"
        status["action"] = "install"
        status["message"] = "找到了 douyin-open-cli，但执行 --version 失败。请按官方指南重装，页面不会代为下载。"
        return status

    version_line = safe_excerpt(version_run.stdout or version_run.stderr, 80)
    try:
        chunks = _help_chunks(binary)
    except (OSError, subprocess.TimeoutExpired):
        chunks = []
    commands = _command_labels(chunks)
    publish_names = publish_commands(chunks)

    logged_in = False
    phase = "not_logged_in"
    action = "login"
    auth_message = "已安装，尚未登录。登录后才能查询自己的作品。当前帮助里没有上传视频命令。"
    try:
        auth_run = _run(binary, ["auth", "status"], 15)
        payload = _json_from_output(auth_run.stdout)
    except (OSError, subprocess.TimeoutExpired):
        payload = None
        auth_run = None

    if payload is None:
        phase = "error"
        action = "none"
        detail = safe_excerpt(auth_run.stderr if auth_run else "", 160)
        auth_message = "已安装，但 auth status 没有返回可解析的登录状态。"
        if detail:
            auth_message = f"{auth_message} {detail}"
    else:
        status_body = _status_dict(payload)
        credential = str(status_body.get("credential_status") or "")
        token_expired = bool(status_body.get("token_expired")) or credential == "token_expired"
        missing = credential in {"credentials_missing", "token_missing", "missing"} or bool(
            status_body.get("credentials_missing")
        )
        logged_in = bool(status_body.get("logged_in")) and not missing
        if logged_in and token_expired:
            phase = "auth_expired"
            action = "videos"
            auth_message = (
                "本地登录票据已过期。查询作品时 CLI 会先尝试续期；续期失败再扫码。"
                f"续期失败时执行 {LOGIN_BEGIN_COMMAND}，扫码后再执行 {LOGIN_COMPLETE_COMMAND}。"
                "这次没有上传任何内容。"
            )
        elif logged_in:
            phase = "logged_in"
            action = "videos"
            auth_message = "已登录。本机帮助里没有上传或发布视频命令，可以查询作品标题，不会显示上传中或审核中。"
        else:
            phase = "not_logged_in"
            action = "login"
            shown_version = f"（{version_line}）" if version_line else ""
            auth_message = (
                f"已安装{shown_version}，尚未登录。这一版可以查看授权状态和自己的作品，不能上传或发布视频。"
                f"请在运行后端的这台电脑执行 {LOGIN_BEGIN_COMMAND}，用抖音扫码后再执行 {LOGIN_COMPLETE_COMMAND}。"
                "页面和 Agent 都不会自动发起登录，未登录也不会向抖音提交内容。"
            )

    if publish_names:
        auth_message = (
            "帮助里出现了发布相关命令，但当前没有与之对应、可以安全执行的参数。"
            "在确认具体命令之前不会调用它，也不会编造上传进度。"
        )
        if logged_in:
            action = "none"

    if not publish_names and commands and phase in {"logged_in", "auth_expired"}:
        shown = "、".join(commands[:8])
        auth_message = (
            f"{auth_message} 本机帮助中的命令包括：{shown}。"
        )

    logger.info(
        "[douyin-cli] installed phase=%s logged_in=%s publish=%s",
        phase,
        logged_in,
        bool(publish_names),
    )
    return {
        "installed": True,
        "logged_in": logged_in,
        "version": version_line or None,
        "latest_version": None,
        "publish_supported": False,
        "phase": phase,
        "action": action,
        "message": auth_message,
        "install_command": "",
        "install_doc": INSTALL_DOC,
        "install_note": "",
        "commands": commands,
        "commands_source": "local-help",
        "binary_hint": hint,
        "publish_commands": publish_names,
        "login_steps": list(LOGIN_STEPS) if phase in {"not_logged_in", "auth_expired"} else [],
        "can_upload": False,
    }


def _is_confirmed(options: dict[str, Any] | None) -> bool:
    if not isinstance(options, dict):
        return False
    value = options.get("confirmed")
    return value is True or value == "true"


def explain_publish(options: dict[str, Any] | None) -> dict[str, Any]:
    """给发布接口用的结论。未确认，或 CLI 不能上传时，submitted 保持 false。"""
    confirmed = _is_confirmed(options)
    status = probe()
    result = {
        "confirmed": confirmed,
        "submitted": False,
        "installed": status["installed"],
        "logged_in": status["logged_in"],
        "version": status["version"],
        "publish_supported": False,
        "phase": status["phase"],
        "message": status["message"],
        "action": status["action"],
    }
    if not confirmed:
        result["phase"] = "needs_confirmation"
        result["message"] = "还没有确认，没有向抖音提交内容。"
        if not status["installed"]:
            result["message"] += "本机也还没有 douyin-open-cli。"
        elif not status["logged_in"]:
            result["message"] += "CLI 也尚未登录。"
        return result
    if not status["installed"]:
        result["phase"] = "not_installed"
        result["message"] = status["message"]
        return result
    if not status["logged_in"]:
        result["phase"] = "not_logged_in"
        result["message"] = "已确认，但 douyin-open-cli 尚未登录，没有提交。"
        return result
    shown = "、".join(status.get("commands") or []) or "没有解析出上传命令"
    extra = ""
    if status.get("publish_commands"):
        extra = "帮助里虽有发布相关字样，但没有可执行参数，所以没有调用。"
    result["phase"] = "unsupported"
    result["message"] = (
        f"已确认。douyin-open-cli 不能上传视频。本机命令：{shown}。{extra}"
        "没有上传中、审核中或发布成功这些返回，本次未提交。"
    )
    return result


def _remember_qr(path_value: Any) -> bool:
    global _qr_path
    if not isinstance(path_value, str) or not path_value:
        return False
    candidate = Path(path_value)
    if not candidate.is_absolute():
        return False
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return False
    if resolved.suffix.lower() != ".png" or not resolved.is_file() or resolved.is_symlink():
        return False
    if resolved.stat().st_size <= 0 or resolved.stat().st_size > 2_000_000:
        return False
    with _qr_lock:
        _qr_path = str(resolved)
    return True


def read_qr_png() -> bytes | None:
    with _qr_lock:
        path = _qr_path
    if not path:
        return None
    file_path = Path(path)
    if not file_path.is_file() or file_path.suffix.lower() != ".png":
        return None
    data = file_path.read_bytes()
    if not data.startswith(b"\x89PNG") or len(data) > 2_000_000:
        return None
    return data


def login_begin() -> dict[str, Any]:
    status = probe()
    if not status["installed"]:
        return {
            "ok": False,
            "phase": "not_installed",
            "message": status["message"],
            "qr_ready": False,
            "logged_in": False,
        }
    binary, _hint = locate_binary()
    if not binary:
        return {"ok": False, "phase": "not_installed", "message": status["message"], "qr_ready": False, "logged_in": False}
    try:
        completed = _run(binary, ["auth", "login", "--begin"], 45)
    except subprocess.TimeoutExpired:
        return {"ok": False, "phase": "error", "message": "登录发码超时，没有提交内容。", "qr_ready": False, "logged_in": False}
    except OSError:
        return {"ok": False, "phase": "error", "message": "无法执行 auth login --begin。", "qr_ready": False, "logged_in": False}
    payload = _json_from_output(completed.stdout)
    if payload is None:
        return {
            "ok": False,
            "phase": "error",
            "message": "登录命令没有返回可解析的结果。" + ((" " + safe_excerpt(completed.stderr)) if completed.stderr else ""),
            "qr_ready": False,
            "logged_in": False,
        }
    body = _status_dict(payload)
    login_status = str(body.get("status") or "")
    if login_status == "success" or body.get("logged_in") is True:
        return {
            "ok": True,
            "phase": "logged_in",
            "message": "CLI 已有有效登录，不需要重新扫码。",
            "qr_ready": False,
            "logged_in": True,
        }
    qr_ready = login_status == "pending" and _remember_qr(body.get("qr_image_path"))
    if login_status == "pending" and not qr_ready:
        return {
            "ok": False,
            "phase": "pending",
            "message": "CLI 返回了待扫码，但没有可用的二维码图片。请在运行后端的这台电脑上重试登录。",
            "qr_ready": False,
            "logged_in": False,
        }
    if qr_ready:
        return {
            "ok": True,
            "phase": "pending",
            "message": "请用抖音扫一扫。扫完后点「我已扫码」，再核对登录结果。",
            "qr_ready": True,
            "logged_in": False,
        }
    return {
        "ok": False,
        "phase": "error",
        "message": "登录没有完成，也没有拿到二维码。没有向抖音提交内容。",
        "qr_ready": False,
        "logged_in": False,
    }


def login_complete() -> dict[str, Any]:
    binary, _hint = locate_binary()
    if not binary:
        current = _not_installed_status()
        return {"ok": False, "phase": "not_installed", "message": current["message"], "logged_in": False}
    try:
        completed = _run(binary, ["auth", "login", "--complete"], 25)
    except subprocess.TimeoutExpired:
        return {"ok": False, "phase": "error", "message": "核对扫码超时。如果还是待确认，请再点一次，不要重复发码。", "logged_in": False}
    except OSError:
        return {"ok": False, "phase": "error", "message": "无法执行 auth login --complete。", "logged_in": False}
    payload = _json_from_output(completed.stdout)
    if payload is None:
        return {
            "ok": False,
            "phase": "error",
            "message": "核对登录没有返回可解析的结果。",
            "logged_in": False,
        }
    body = _status_dict(payload)
    login_status = str(body.get("status") or "")
    if login_status == "pending":
        return {"ok": False, "phase": "pending", "message": "还在等待扫码确认。", "logged_in": False}
    if login_status == "success" or body.get("logged_in") is True:
        fresh = probe()
        logged_in = bool(fresh.get("logged_in"))
        return {
            "ok": logged_in,
            "phase": "logged_in" if logged_in else "pending",
            "message": "登录已核对。" if logged_in else "扫码命令返回了成功，但 auth status 仍未显示已登录。",
            "logged_in": logged_in,
        }
    return {
        "ok": False,
        "phase": "error",
        "message": "扫码尚未完成。没有向抖音提交内容。",
        "logged_in": False,
    }


def _collect_texts(value: Any, bucket: list[str], limit: int = 5) -> None:
    if len(bucket) >= limit:
        return
    if isinstance(value, dict):
        for key in ("title", "desc", "share_title", "text", "high_quality_text"):
            item = value.get(key)
            if isinstance(item, str) and item.strip():
                title = item.strip().replace("\n", " ")[:80]
                if title not in bucket:
                    bucket.append(title)
                    if len(bucket) >= limit:
                        return
        for item in value.values():
            _collect_texts(item, bucket, limit)
            if len(bucket) >= limit:
                return
    elif isinstance(value, list):
        for item in value[:20]:
            _collect_texts(item, bucket, limit)
            if len(bucket) >= limit:
                return


def _collect_reasons(value: Any, bucket: list[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in {"filterreason", "filter_reason"}:
                if isinstance(item, str) and item and item not in bucket:
                    bucket.append(item[:80])
                elif isinstance(item, list):
                    for reason in item:
                        if isinstance(reason, str) and reason and reason not in bucket:
                            bucket.append(reason[:80])
                        elif isinstance(reason, dict):
                            text = reason.get("reason") or reason.get("Reason") or reason.get("filter_reason")
                            if isinstance(text, str) and text and text not in bucket:
                                bucket.append(text[:80])
            else:
                _collect_reasons(item, bucket)
    elif isinstance(value, list):
        for item in value[:30]:
            _collect_reasons(item, bucket)


def list_recent_videos(count: int = 5) -> dict[str, Any]:
    count = min(max(int(count or 5), 1), 10)
    status = probe()
    if not status["installed"]:
        return {"ok": False, "phase": "not_installed", "message": status["message"], "items": [], "filter_reasons": []}
    if not status["logged_in"] and status["phase"] != "auth_expired":
        return {
            "ok": False,
            "phase": "not_logged_in",
            "message": "尚未登录，不能查询作品。",
            "items": [],
            "filter_reasons": [],
        }
    binary, _hint = locate_binary()
    if not binary:
        return {"ok": False, "phase": "not_installed", "message": status["message"], "items": [], "filter_reasons": []}
    try:
        completed = _run(binary, ["video", "list", "--count", str(count)], 40)
    except subprocess.TimeoutExpired:
        return {"ok": False, "phase": "error", "message": "video list 超时。这不是上传进度。", "items": [], "filter_reasons": []}
    except OSError:
        return {"ok": False, "phase": "error", "message": "无法执行 video list。", "items": [], "filter_reasons": []}
    raw = f"{completed.stdout}\n{completed.stderr}"
    if "AUTH_REQUIRED" in raw:
        return {
            "ok": False,
            "phase": "not_logged_in",
            "message": "CLI 返回需要重新登录（AUTH_REQUIRED）。没有查询到作品，也没有上传。",
            "items": [],
            "filter_reasons": [],
        }
    payload = _json_from_output(completed.stdout)
    if payload is None:
        return {
            "ok": False,
            "phase": "error",
            "message": "作品查询没有返回可解析的结果。",
            "items": [],
            "filter_reasons": [],
        }
    safe_payload = redact(payload)
    titles: list[str] = []
    reasons: list[str] = []
    _collect_texts(safe_payload, titles, 5)
    _collect_reasons(safe_payload, reasons)
    if not titles and not reasons:
        message = "命令已执行，这次没有可展示的作品标题。空列表不代表上传失败，因为并没有上传。"
    elif reasons and not titles:
        message = "命令已执行。服务端返回了过滤原因，没有可展示的作品详情。"
    else:
        message = f"已取回 {len(titles)} 条作品标题。这是查询结果，不是上传进度。"
    return {
        "ok": completed.returncode == 0,
        "phase": "listed",
        "message": message,
        "items": [{"title": title} for title in titles],
        "filter_reasons": reasons[:8],
    }
