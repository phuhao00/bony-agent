"use client";

import { useCallback, useEffect, useState } from "react";

export interface DouyinCliState {
  installed: boolean;
  logged_in: boolean;
  version?: string | null;
  latest_version?: string | null;
  publish_supported: boolean;
  phase: string;
  action: "install" | "login" | "videos" | "none" | string;
  message: string;
  install_command?: string;
  install_doc?: string;
  install_note?: string;
  commands?: string[];
  binary_hint?: string;
  login_steps?: string[];
  can_upload?: boolean;
}

async function readJson(response: Response): Promise<Record<string, unknown>> {
  try {
    return (await response.json()) as Record<string, unknown>;
  } catch {
    return {};
  }
}

export function useDouyinCliStatus() {
  const [state, setState] = useState<DouyinCliState | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const response = await fetch("/api/backend/connectors/douyin/cli", { cache: "no-store" });
      const data = await readJson(response);
      if (!response.ok || typeof data.message !== "string") {
        setState(null);
        setError("暂时无法检查本机的抖音 CLI。");
        return;
      }
      setState(data as unknown as DouyinCliState);
    } catch {
      setState(null);
      setError("暂时无法检查本机的抖音 CLI。");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const versionText = (() => {
    const raw = state?.version || "";
    const match = raw.match(/\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?/);
    return match ? match[0] : raw.trim();
  })();
  const installedLabel = versionText ? `已安装 ${versionText}` : "已安装";
  const badge = loading
    ? "正在检查 CLI"
    : error || !state
      ? "状态未知"
      : !state.installed || state.phase === "not_installed"
        ? "未安装"
        : state.phase === "logged_in"
          ? `${installedLabel} · 已登录`
          : state.phase === "auth_expired"
            ? `${installedLabel} · 登录已过期`
            : `${installedLabel} · 未登录`;

  const phaseLabel = !state?.installed
    ? "未安装"
    : state.phase === "logged_in"
      ? "已登录"
      : state.phase === "auth_expired"
        ? "登录已过期"
        : "未登录";

  return { state, loading, error, refresh, badge, versionText, phaseLabel };
}

export default function DouyinCliStatus() {
  const { state, loading, error, refresh, badge } = useDouyinCliStatus();
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState("");
  const [qrReady, setQrReady] = useState(false);
  const [qrToken, setQrToken] = useState(0);
  const [videos, setVideos] = useState<string[]>([]);
  const [reasons, setReasons] = useState<string[]>([]);

  const loginSteps =
    state?.login_steps && state.login_steps.length > 0
      ? state.login_steps
      : ["douyin-open-cli auth login --begin", "douyin-open-cli auth login --complete"];

  const copyLoginSteps = async () => {
    try {
      await navigator.clipboard.writeText(loginSteps.join("\n"));
      setNotice("登录步骤已复制。先执行第一条生成二维码，扫码后再执行第二条。页面不会自动登录。");
    } catch {
      setNotice("复制失败。请手动选中下面的两条命令。");
    }
  };

  const copyInstall = async () => {
    const command = state?.install_command || "";
    if (!command) return;
    try {
      await navigator.clipboard.writeText(command);
      setNotice("安装命令已复制。请在运行后端的这台电脑上执行，页面不会下载程序。");
    } catch {
      setNotice("复制失败。请手动选中下面的官方安装命令。");
    }
  };

  const beginLogin = async () => {
    setBusy("login");
    setNotice("");
    setQrReady(false);
    try {
      const response = await fetch("/api/backend/connectors/douyin/cli/login/begin", { method: "POST" });
      const data = await readJson(response);
      setNotice(typeof data.message === "string" ? data.message : "登录没有开始。");
      if (data.qr_ready === true) {
        setQrReady(true);
        setQrToken(Date.now());
      }
      if (data.logged_in === true) {
        await refresh();
      }
    } catch {
      setNotice("无法发起登录。");
    } finally {
      setBusy("");
    }
  };

  const completeLogin = async () => {
    setBusy("complete");
    try {
      const response = await fetch("/api/backend/connectors/douyin/cli/login/complete", { method: "POST" });
      const data = await readJson(response);
      setNotice(typeof data.message === "string" ? data.message : "还没有核对到登录结果。");
      if (data.logged_in === true) {
        setQrReady(false);
        await refresh();
      }
    } catch {
      setNotice("无法核对扫码结果。");
    } finally {
      setBusy("");
    }
  };

  const loadVideos = async () => {
    setBusy("videos");
    setVideos([]);
    setReasons([]);
    try {
      const response = await fetch("/api/backend/connectors/douyin/cli/videos?count=5", { cache: "no-store" });
      const data = await readJson(response);
      setNotice(typeof data.message === "string" ? data.message : "没有查询到作品。");
      const items = Array.isArray(data.items) ? data.items : [];
      setVideos(
        items
          .map((item) => (item && typeof item === "object" ? String((item as { title?: string }).title || "") : ""))
          .filter(Boolean),
      );
      setReasons(Array.isArray(data.filter_reasons) ? data.filter_reasons.map((item) => String(item)) : []);
      if (data.phase === "not_logged_in") {
        await refresh();
      }
    } catch {
      setNotice("无法查询作品。这不是上传进度。");
    } finally {
      setBusy("");
    }
  };

  return (
    <div className="rounded-2xl border border-slate-200 bg-slate-50 p-4 text-left">
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm font-semibold text-slate-900">抖音官方 CLI</p>
        <span className="rounded-full bg-white px-2.5 py-1 text-xs font-medium text-slate-700 border border-slate-200">
          {badge}
        </span>
      </div>
      <p className="mt-2 text-sm leading-6 text-slate-600">
        {loading ? "正在检查本机是否安装、是否登录 douyin-open-cli。" : error || state?.message}
      </p>
      {state?.installed && state.version && (
        <p className="mt-2 text-sm font-medium text-slate-800">本机版本：{state.version}</p>
      )}
      {state?.binary_hint && (
        <p className="mt-1 text-xs text-slate-500">位置：{state.binary_hint}</p>
      )}
      {state?.installed && (
        <p className="mt-2 text-xs leading-5 text-slate-600">
          能做：查看版本、查询登录状态{state.logged_in ? "、查询最近作品标题或过滤原因" : ""}。
          不能做：上传或发布视频。这里没有上传进度，也不会出现发布成功。
        </p>
      )}

      {state?.installed && !state.logged_in && (
        <div className="mt-3 space-y-2">
          <p className="text-xs leading-5 text-slate-500">
            {state.phase === "auth_expired"
              ? "登录票据已过期。查询作品时 CLI 会先尝试续期。续期失败再用下面两条命令，页面不会自动登录。"
              : "尚未登录。复制下面两条命令，在运行后端的这台电脑上执行。扫码由你自己完成。"}
          </p>
          <pre className="overflow-x-auto rounded-xl bg-slate-900 p-3 text-[11px] leading-5 text-slate-100">
            {loginSteps.join("\n")}
          </pre>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => void copyLoginSteps()}
              className="rounded-lg bg-slate-900 px-3 py-2 text-xs font-medium text-white"
            >
              复制登录步骤
            </button>
            <button
              type="button"
              onClick={() => void refresh()}
              className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700"
            >
              查询登录状态
            </button>
          </div>
        </div>
      )}

      {state?.action === "install" && state.install_command && (
        <div className="mt-3 space-y-2">
          <p className="text-xs text-slate-500">
            官方安装命令（macOS / Linux 用 install.sh，Windows 用 install.ps1）。只在后端所在电脑执行。
          </p>
          <pre className="overflow-x-auto rounded-xl bg-slate-900 p-3 text-[11px] leading-5 text-slate-100">
            {state.install_command}
          </pre>
          {state.install_note && <p className="text-xs leading-5 text-amber-800">{state.install_note}</p>}
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => void copyInstall()}
              className="rounded-lg bg-slate-900 px-3 py-2 text-xs font-medium text-white"
            >
              复制安装命令
            </button>
            {state.install_doc && (
              <a
                href={state.install_doc}
                target="_blank"
                rel="noreferrer"
                className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700"
              >
                打开官方安装指南
              </a>
            )}
          </div>
        </div>
      )}

      {state?.action === "login" && !qrReady && (
        <button
          type="button"
          onClick={() => void beginLogin()}
          disabled={busy === "login"}
          className="mt-3 rounded-lg bg-slate-900 px-3 py-2 text-xs font-medium text-white disabled:opacity-50"
        >
          {busy === "login" ? "正在生成二维码…" : "在这台电脑上生成二维码"}
        </button>
      )}

      {qrReady && (
        <div className="mt-3 space-y-2">
          <img
            alt="抖音登录二维码"
            src={`/api/backend/connectors/douyin/cli/qr?t=${qrToken}`}
            className="h-40 w-40 rounded-xl border border-slate-200 bg-white object-contain"
          />
          <button
            type="button"
            onClick={() => void completeLogin()}
            disabled={busy === "complete"}
            className="rounded-lg bg-slate-900 px-3 py-2 text-xs font-medium text-white disabled:opacity-50"
          >
            {busy === "complete" ? "正在核对扫码…" : "我已扫码"}
          </button>
        </div>
      )}

      {state?.action === "videos" && (
        <button
          type="button"
          onClick={() => void loadVideos()}
          disabled={busy === "videos"}
          className="mt-3 rounded-lg bg-slate-900 px-3 py-2 text-xs font-medium text-white disabled:opacity-50"
        >
          {busy === "videos" ? "正在查询作品…" : "查看最近作品"}
        </button>
      )}

      {videos.length > 0 && (
        <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-slate-700">
          {videos.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      )}
      {reasons.length > 0 && (
        <p className="mt-2 text-xs text-slate-500">过滤原因：{reasons.join("、")}</p>
      )}

      {state?.installed && !state.publish_supported && (
        <p className="mt-3 text-xs leading-5 text-slate-500">
          这一版没有上传命令，所以没有发布按钮，也不会加入一键分发。
        </p>
      )}

      {notice && <p className="mt-3 text-sm leading-6 text-slate-800">{notice}</p>}
      {!loading && !error && (
        <button type="button" onClick={() => void refresh()} className="mt-3 text-xs text-slate-500 underline">
          {state?.installed ? "查询登录状态" : "重新检查"}
        </button>
      )}
    </div>
  );
}
