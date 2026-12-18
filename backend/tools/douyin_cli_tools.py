"""只读的官方 douyin-open-cli 工具。

给 DeepSeek Harness 工具桥使用。1.0.12 没有上传或发布命令。
这些工具不执行 auth login，不传 --yes，也不调用发布接口。
"""

from __future__ import annotations

import json
from typing import Any

from langchain.tools import tool

from tools.connectors import douyin_open_cli as cli


def _count(value: Any) -> int:
    if value is None or value == "":
        return 5
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 5
    return min(max(parsed, 1), 10)


def _dump(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


@tool("douyin_cli_status")
def douyin_cli_status() -> str:
    """只读检查本机官方 douyin-open-cli 是否安装、版本和 auth status。

    已核对的 1.0.12 能做：auth status、auth login --begin / --complete（由用户执行）、
    video list、video text、video parse、user favorites、self update。
    不能上传或发布视频，帮助里没有对应命令。

    本工具不执行 auth login，不传 --yes，不向抖音提交内容。
    未安装时返回官方安装命令。未登录时返回下一步：
    douyin-open-cli auth login --begin，扫码后再执行
    douyin-open-cli auth login --complete。不要代替用户发起交互式登录。
    """
    status = cli.probe()
    installed = bool(status.get("installed"))
    logged_in = bool(status.get("logged_in"))
    payload: dict[str, Any] = {
        "installed": installed,
        "version": status.get("version"),
        "logged_in": logged_in,
        "phase": status.get("phase"),
        "publish_supported": False,
        "can_upload": False,
        "commands": status.get("commands") or [],
        "login_steps": status.get("login_steps") or [],
        "message": status.get("message") or "",
        "binary_hint": status.get("binary_hint") or "",
    }
    if not installed:
        payload["next"] = "本机还没有官方命令。把 install_command 交给用户在后端这台电脑执行，不要下载来路不明的程序。"
        payload["install_command"] = status.get("install_command") or ""
        payload["install_doc"] = status.get("install_doc") or ""
    elif not logged_in:
        payload["login_steps"] = list(status.get("login_steps") or cli.LOGIN_STEPS)
        payload["next"] = (
            "不要自动执行 auth login。请用户先运行 login_steps 的第一条生成二维码，"
            "扫码后再运行第二条，然后再次调用 douyin_cli_status。"
        )
    else:
        payload["next"] = "已登录。可以调用 douyin_cli_video_list 查询作品标题或过滤原因。这不是上传，也不能发布。"
    return _dump(payload)


@tool("douyin_cli_video_list")
def douyin_cli_video_list(count: str = "5") -> str:
    """只读查询已登录账号最近作品的标题或过滤原因。

    调用的是 douyin-open-cli video list，不是上传，也不是发布进度。
    1.0.12 没有上传命令。未登录时不查询，只返回
    douyin-open-cli auth login --begin 和 douyin-open-cli auth login --complete。
    不执行登录，不传 --yes，不向抖音提交内容。count 为 1 到 10。
    """
    wanted = _count(count)
    result = dict(cli.list_recent_videos(wanted))
    result["can_upload"] = False
    result["publish_supported"] = False
    result["requested_count"] = wanted
    phase = result.get("phase")
    if phase in {"not_logged_in", "auth_expired"}:
        result["login_steps"] = list(cli.LOGIN_STEPS)
        result["next"] = "不要自动执行 auth login。把 login_steps 交给用户，完成后再查询。这次没有上传。"
    elif phase == "not_installed":
        result["next"] = "本机还没有官方命令，没有查询，也没有上传。"
    elif result.get("ok"):
        result["next"] = "以上是作品标题或过滤原因，不是上传进度，也不是发布成功。"
    else:
        result["next"] = "查询没有完成。这不是上传失败，因为没有上传。"
    return _dump(result)


DOUYIN_CLI_TOOLS = [douyin_cli_status, douyin_cli_video_list]
