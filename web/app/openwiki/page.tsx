"use client";

import { useTranslation } from "@/hooks/useTranslation";
import { useCallback, useEffect, useState } from "react";

type Health = {
  ok?: boolean;
  cli?: { present?: boolean; version?: string | null };
  visualize?: { ok?: boolean; url?: string };
  llm?: {
    model?: string;
    base_url?: string;
    cooled?: boolean;
    suggested_model?: string | null;
    credential_configured?: boolean;
  };
};

type Job = {
  id?: string;
  status?: string;
  command?: string;
  model?: string;
  target?: string;
  returncode?: number | null;
  rate_limited?: boolean;
  pages?: string[];
  log_tail?: string;
  error?: string;
};

async function readJson(url: string, init?: RequestInit): Promise<{ status: number; body: unknown }> {
  const response = await fetch(url, { cache: "no-store", ...init });
  const body = await response.json().catch(() => ({}));
  return { status: response.status, body };
}

export default function OpenWikiPage() {
  const { t } = useTranslation();
  const [health, setHealth] = useState<Health | null>(null);
  const [healthError, setHealthError] = useState("");
  const [path, setPath] = useState("storage/temp/openwiki-sample");
  const [command, setCommand] = useState<"update" | "init">("update");
  const [model, setModel] = useState("");
  const [job, setJob] = useState<Job | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");

  const loadHealth = useCallback(async () => {
    try {
      const { status, body } = await readJson("/api/backend/openwiki/health");
      if (status >= 400) {
        setHealthError(t("openwikiPage.loadError"));
        return;
      }
      const next = body as Health;
      setHealth(next);
      setHealthError("");
      setModel((current) => {
        if (current) return current;
        if (next.llm?.cooled && next.llm.suggested_model) return next.llm.suggested_model;
        return next.llm?.model || "";
      });
    } catch {
      setHealthError(t("openwikiPage.loadError"));
    }
  }, [t]);

  const loadLatestJob = useCallback(async () => {
    try {
      const { body } = await readJson("/api/backend/openwiki/jobs");
      const jobs = (body as { jobs?: Job[] }).jobs || [];
      if (jobs[0]) setJob(jobs[0]);
    } catch {
      /* 列表失败时保留当前任务 */
    }
  }, []);

  useEffect(() => {
    void loadHealth();
    void loadLatestJob();
  }, [loadHealth, loadLatestJob]);

  useEffect(() => {
    if (!job?.id || (job.status !== "queued" && job.status !== "running")) return;
    const timer = window.setInterval(async () => {
      const { body } = await readJson(`/api/backend/openwiki/jobs/${job.id}`);
      const next = body as Job;
      if (next?.id) setJob(next);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [job?.id, job?.status]);

  async function onGenerate() {
    setBusy(true);
    setActionError("");
    try {
      const { status, body } = await readJson("/api/backend/openwiki/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          path,
          command,
          model: model || undefined,
        }),
      });
      const payload = body as { job?: Job; detail?: string };
      if (status >= 400 || !payload.job) {
        setActionError(typeof payload.detail === "string" ? payload.detail : t("openwikiPage.loadError"));
        return;
      }
      setJob(payload.job);
    } catch {
      setActionError(t("openwikiPage.loadError"));
    } finally {
      setBusy(false);
    }
  }

  const running = job?.status === "queued" || job?.status === "running";
  const llm = health?.llm;

  return (
    <div className="page-canvas px-6 py-8 sm:px-8">
      <div className="mx-auto max-w-3xl">
        <h1 className="mb-1 text-2xl font-semibold tracking-tight text-[color:var(--foreground)]">
          {t("openwikiPage.title")}
        </h1>
        <p className="mb-6 text-[13px] leading-relaxed text-[color:var(--label-secondary)]">
          {t("openwikiPage.subtitle")}
        </p>

        <section className="card-surface mb-6 rounded-2xl p-4">
          <div className="mb-3 flex items-center justify-between gap-3">
            <h2 className="text-[13px] font-semibold text-[color:var(--foreground)]">
              {t("openwikiPage.refresh")}
            </h2>
            <button
              type="button"
              onClick={() => void loadHealth()}
              className="rounded-full border border-[color:var(--separator-subtle)] px-3 py-1 text-[12px] text-[color:var(--foreground)]"
            >
              {t("openwikiPage.refresh")}
            </button>
          </div>
          {healthError ? (
            <p className="text-[13px] text-[color:var(--label-secondary)]">{healthError}</p>
          ) : !health ? (
            <p className="text-[13px] text-[color:var(--label-secondary)]">{t("openwikiPage.loading")}</p>
          ) : (
            <dl className="grid gap-2 text-[13px] text-[color:var(--foreground)]">
              <div className="flex justify-between gap-4">
                <dt className="text-[color:var(--label-secondary)]">{t("openwikiPage.cli")}</dt>
                <dd>{health.cli?.present ? health.cli.version || "ok" : "missing"}</dd>
              </div>
              <div className="flex justify-between gap-4">
                <dt className="text-[color:var(--label-secondary)]">{t("openwikiPage.visualize")}</dt>
                <dd>{health.visualize?.ok ? health.visualize.url : "down"}</dd>
              </div>
              <div className="flex justify-between gap-4">
                <dt className="text-[color:var(--label-secondary)]">{t("openwikiPage.model")}</dt>
                <dd>
                  {llm?.model} · {llm?.base_url}
                  {llm?.cooled ? ` · ${t("openwikiPage.cooled")}` : ` · ${t("openwikiPage.ready")}`}
                </dd>
              </div>
              {llm?.credential_configured === false ? (
                <p className="text-[color:var(--label-secondary)]">{t("openwikiPage.credentialMissing")}</p>
              ) : null}
              {health.visualize?.ok && health.visualize.url ? (
                <a
                  href={health.visualize.url}
                  target="_blank"
                  rel="noreferrer"
                  className="text-[12px] font-medium text-[color:var(--accent)] hover:underline"
                >
                  {t("openwikiPage.openVisualizer")}
                </a>
              ) : null}
            </dl>
          )}
        </section>

        <section className="card-surface mb-6 rounded-2xl p-4">
          <label className="mb-1 block text-[12px] text-[color:var(--label-secondary)]" htmlFor="openwiki-path">
            {t("openwikiPage.path")}
          </label>
          <input
            id="openwiki-path"
            value={path}
            onChange={(event) => setPath(event.target.value)}
            className="mb-2 w-full rounded-xl border border-[color:var(--separator-subtle)] bg-transparent px-3 py-2 text-[13px] text-[color:var(--foreground)]"
          />
          <p className="mb-3 text-[12px] leading-relaxed text-[color:var(--label-secondary)]">
            {t("openwikiPage.pathHint")}
          </p>
          <div className="mb-3 flex flex-wrap gap-3">
            <label className="text-[12px] text-[color:var(--label-secondary)]">
              {t("openwikiPage.command")}
              <select
                value={command}
                onChange={(event) => setCommand(event.target.value as "update" | "init")}
                className="ml-2 rounded-lg border border-[color:var(--separator-subtle)] bg-transparent px-2 py-1 text-[color:var(--foreground)]"
              >
                <option value="update">update</option>
                <option value="init">init</option>
              </select>
            </label>
            <label className="text-[12px] text-[color:var(--label-secondary)]">
              {t("openwikiPage.model")}
              <input
                value={model}
                onChange={(event) => setModel(event.target.value)}
                className="ml-2 rounded-lg border border-[color:var(--separator-subtle)] bg-transparent px-2 py-1 text-[color:var(--foreground)]"
              />
            </label>
          </div>
          <button
            type="button"
            disabled={busy || running || !path.trim()}
            onClick={() => void onGenerate()}
            className="rounded-full bg-[color:var(--foreground)] px-4 py-1.5 text-[12.5px] font-medium text-[color:var(--shell-bg)] disabled:opacity-50"
          >
            {running ? t("openwikiPage.generating") : t("openwikiPage.generate")}
          </button>
          {actionError ? (
            <p className="mt-3 text-[13px] text-[color:var(--label-secondary)]">{actionError}</p>
          ) : null}
        </section>

        {job ? (
          <section className="card-surface rounded-2xl p-4">
            <h2 className="mb-2 text-[13px] font-semibold text-[color:var(--foreground)]">
              {t("openwikiPage.job")}
            </h2>
            <p className="mb-2 text-[13px] text-[color:var(--foreground)]">
              {job.status} · {job.model} · {job.command}
              {job.rate_limited ? ` · ${t("openwikiPage.rateLimited")}` : ""}
            </p>
            <p className="mb-2 break-all text-[12px] text-[color:var(--label-secondary)]">{job.target}</p>
            <p className="mb-1 text-[12px] text-[color:var(--label-secondary)]">{t("openwikiPage.pages")}</p>
            {job.pages && job.pages.length > 0 ? (
              <ul className="mb-3 list-disc pl-5 text-[12.5px] text-[color:var(--foreground)]">
                {job.pages.map((page) => (
                  <li key={page}>{page}</li>
                ))}
              </ul>
            ) : (
              <p className="mb-3 text-[12px] text-[color:var(--label-secondary)]">{t("openwikiPage.noPages")}</p>
            )}
            {job.log_tail ? (
              <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-xl bg-[var(--nav-active-fill)] p-3 text-[11.5px] text-[color:var(--foreground)]">
                {job.log_tail}
              </pre>
            ) : null}
          </section>
        ) : null}
      </div>
    </div>
  );
}
