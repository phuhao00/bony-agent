import json
import subprocess
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1] / "backend"))

from tools.connectors import douyin_open_cli as cli


def test_missing_binary_reports_install_not_publish(monkeypatch):
    monkeypatch.setattr(cli, "locate_binary", lambda: (None, ""))
    monkeypatch.setattr(
        cli,
        "release_facts",
        lambda: {"latest_version": "1.0.12", "install_note": "note"},
    )
    status = cli.probe()
    assert status["installed"] is False
    assert status["publish_supported"] is False
    assert status["action"] == "install"
    assert "install.sh" in status["install_command"]
    assert "auth login" in status["commands"]
    assert "video publish" not in status["commands"]


def test_unconfirmed_publish_does_not_submit(monkeypatch):
    monkeypatch.setattr(cli, "locate_binary", lambda: (None, ""))
    monkeypatch.setattr(
        cli,
        "release_facts",
        lambda: {"latest_version": "1.0.12", "install_note": "note"},
    )
    result = cli.explain_publish(None)
    assert result["confirmed"] is False
    assert result["submitted"] is False
    assert result["phase"] == "needs_confirmation"


def test_help_parser_ignores_read_commands_and_sees_publish():
    read_help = """
Available Commands:
  auth        登录
  video       作品
  user        用户
  self        自身
"""
    video_help = """
Available Commands:
  list        列表
  text        文本
  parse       解析
"""
    assert cli.publish_commands([("", read_help), ("video", video_help)]) == []
    publish_help = """
Available Commands:
  publish     发布视频
"""
    found = cli.publish_commands([("", publish_help)])
    assert found == ["publish"]


def test_redact_drops_tokens():
    cleaned = cli.redact(
        {"access_token": "secret-value", "data": {"logged_in": True, "refresh_token": "x"}}
    )
    assert "access_token" not in cleaned
    assert cleaned["data"]["logged_in"] is True
    assert "refresh_token" not in cleaned["data"]


def _completed(args, stdout, code=0):
    return subprocess.CompletedProcess(args, code, stdout, "")


def test_installed_help_without_publish_stays_unsubmitted(monkeypatch):
    def fake_run(binary, args, timeout):
        del binary, timeout
        if args == ["--version"]:
            return _completed(args, "1.0.12\n")
        if args == ["--help"]:
            return _completed(args, "Available Commands:\n  auth        登录\n  video       作品\n  user        用户\n  self        自身\n")
        if args == ["help", "video"]:
            return _completed(args, "Available Commands:\n  list        列表\n  text        文本\n  parse       解析\n")
        if args == ["help", "auth"]:
            return _completed(args, "Available Commands:\n  login       登录\n  status      状态\n  logout      退出\n")
        if args == ["help", "user"]:
            return _completed(args, "Available Commands:\n  favorites   收藏\n")
        if args == ["help", "self"]:
            return _completed(args, "Available Commands:\n  update      更新\n")
        if args == ["auth", "status"]:
            return _completed(args, json.dumps({"data": {"logged_in": True, "credential_status": "ok"}}))
        raise AssertionError(args)

    monkeypatch.setattr(cli, "locate_binary", lambda: ("/opt/douyin-open-cli", "PATH"))
    monkeypatch.setattr(cli, "_run", fake_run)
    status = cli.probe()
    assert status["installed"] is True
    assert status["logged_in"] is True
    assert status["publish_supported"] is False
    assert "video list" in status["commands"]
    result = cli.explain_publish({"confirmed": True})
    assert result["submitted"] is False
    assert result["phase"] == "unsupported"
    assert "没有上传" in result["message"] or "不能上传" in result["message"]


def _installed_help_run(auth_stdout: str):
    def fake_run(binary, args, timeout):
        del binary, timeout
        if args == ["--version"]:
            return _completed(args, "douyin-open-cli version 1.0.12\n")
        if args == ["--help"]:
            return _completed(args, "Available Commands:\n  auth        登录\n  video       作品\n  user        用户\n  self        自身\n")
        if args == ["help", "video"]:
            return _completed(args, "Available Commands:\n  list        列表\n  text        文本\n  parse       解析\n")
        if args == ["help", "auth"]:
            return _completed(args, "Available Commands:\n  login       登录\n  status      状态\n  logout      退出\n")
        if args == ["help", "user"]:
            return _completed(args, "Available Commands:\n  favorites   收藏\n")
        if args == ["help", "self"]:
            return _completed(args, "Available Commands:\n  update      更新\n")
        if args == ["auth", "status"]:
            return _completed(args, auth_stdout)
        if any(part in {"login", "publish", "upload"} or part == "--yes" for part in args):
            raise AssertionError(args)
        raise AssertionError(args)

    return fake_run


def test_installed_missing_credentials_are_not_logged_in(monkeypatch):
    monkeypatch.setattr(cli, "locate_binary", lambda: ("/opt/douyin-open-cli", "PATH"))
    monkeypatch.setattr(
        cli,
        "_run",
        _installed_help_run(json.dumps({"data": {"logged_in": False, "credential_status": "missing"}})),
    )
    status = cli.probe()
    assert status["installed"] is True
    assert status["logged_in"] is False
    assert status["phase"] == "not_logged_in"
    assert status["publish_supported"] is False
    assert status["can_upload"] is False
    assert status["login_steps"] == [
        "douyin-open-cli auth login --begin",
        "douyin-open-cli auth login --complete",
    ]
    assert "auth login --begin" in status["message"]
    result = cli.explain_publish({"confirmed": True})
    assert result["submitted"] is False
    assert result["phase"] == "not_logged_in"


def test_logged_in_flag_with_missing_credential_stays_logged_out(monkeypatch):
    monkeypatch.setattr(cli, "locate_binary", lambda: ("/opt/douyin-open-cli", "PATH"))
    monkeypatch.setattr(
        cli,
        "_run",
        _installed_help_run(json.dumps({"data": {"logged_in": True, "credential_status": "missing"}})),
    )
    status = cli.probe()
    assert status["logged_in"] is False
    assert status["phase"] == "not_logged_in"


def test_cli_tools_do_not_login_or_publish(monkeypatch):
    def forbid(*args, **kwargs):
        raise AssertionError((args, kwargs))

    monkeypatch.setattr(cli, "login_begin", forbid)
    monkeypatch.setattr(cli, "login_complete", forbid)
    monkeypatch.setattr(cli, "_run", forbid)
    monkeypatch.setattr(
        cli,
        "probe",
        lambda: {
            "installed": True,
            "logged_in": False,
            "version": "douyin-open-cli version 1.0.12",
            "phase": "not_logged_in",
            "publish_supported": False,
            "message": "尚未登录",
            "commands": ["auth status", "video list"],
            "login_steps": list(cli.LOGIN_STEPS),
            "binary_hint": "PATH",
        },
    )
    monkeypatch.setattr(
        cli,
        "list_recent_videos",
        lambda count=5: {
            "ok": False,
            "phase": "not_logged_in",
            "message": "尚未登录，不能查询作品。",
            "items": [],
            "filter_reasons": [],
        },
    )

    from tools.douyin_cli_tools import douyin_cli_status, douyin_cli_video_list

    status = json.loads(douyin_cli_status.invoke({}))
    assert status["can_upload"] is False
    assert status["publish_supported"] is False
    assert status["login_steps"][0].endswith("auth login --begin")
    assert status["login_steps"][1].endswith("auth login --complete")
    assert "不要自动" in status["next"]
    assert "不能上传" in (douyin_cli_status.description or "")

    listed = json.loads(douyin_cli_video_list.invoke({"count": "5"}))
    assert listed["phase"] == "not_logged_in"
    assert listed["items"] == []
    assert listed["can_upload"] is False
    assert "auth login --begin" in listed["login_steps"][0]
    assert "没有上传" in listed["next"]
    source = (Path(__file__).resolve().parents[1] / "backend" / "tools" / "douyin_cli_tools.py").read_text(encoding="utf-8")
    assert "login_begin(" not in source
    assert "publish_content" not in source
    assert '"--yes"' not in source


def test_publish_agents_expose_readonly_douyin_cli_tools():
    from agents.bot import get_media_base_agent
    from agents.general_agent import get_creative_base_agent
    from agents.planning_bot import planning_step_tools

    def names(tools):
        return {getattr(tool, "name", "") for tool in tools}

    media = names(get_media_base_agent("").tools)
    creative = names(get_creative_base_agent("").tools)
    planning = names(planning_step_tools())
    required = {"douyin_cli_status", "douyin_cli_video_list"}
    assert required <= media
    assert required <= creative
    assert required <= planning
    assert "publish_content" in media
    assert "publish_content" in planning
