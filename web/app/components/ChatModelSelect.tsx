"use client";

import { useTranslation } from "@/hooks/useTranslation";
import { Check, ChevronDown, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState } from "react";

const LOCKED_PROVIDER = "deepseek";

/** `source` is where `models` came from: the installed Harness profile, the gateway's /models, or LLM_MODEL only. */
type CatalogSource = "harness" | "gateway" | "configured";

type ProviderRow = {
  id: string;
  models?: string[];
  source?: CatalogSource;
  unavailable_models?: Array<{ id?: string }>;
  error?: string;
};

type ProviderConfigResponse = {
  current?: { id?: string; model?: string };
  available?: ProviderRow[];
  _fallback?: boolean;
  detail?: unknown;
  success?: boolean;
};

const SOURCE_LABEL_KEY: Record<CatalogSource, string> = {
  harness: "chat.modelSourceHarness",
  gateway: "chat.modelSourceGateway",
  configured: "chat.modelSourceConfigured",
};

function ids(values: unknown): string[] {
  if (!Array.isArray(values)) return [];
  return values.filter((id): id is string => typeof id === "string" && id.trim().length > 0);
}

export default function ChatModelSelect() {
  const { t } = useTranslation();
  const listId = useId();
  const containerRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [models, setModels] = useState<string[]>([]);
  const [source, setSource] = useState<CatalogSource>("configured");
  const [unavailable, setUnavailable] = useState<string[]>([]);
  const [current, setCurrent] = useState("");
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [catalogError, setCatalogError] = useState("");

  const applyModel = useCallback(async (modelId: string) => {
    setBusy(true);
    setError("");
    try {
      const res = await fetch("/api/config/provider", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: LOCKED_PROVIDER, model: modelId }),
      });
      const data = (await res.json()) as ProviderConfigResponse & {
        current?: { model?: string };
      };
      if (!res.ok || data.success === false) {
        const detail = typeof data.detail === "string" ? data.detail : t("chat.modelSaveError");
        setError(detail);
        return false;
      }
      setCurrent(data.current?.model || modelId);
      window.dispatchEvent(
        new CustomEvent("llm-provider-changed", { detail: LOCKED_PROVIDER }),
      );
      return true;
    } catch {
      setError(t("chat.modelSaveError"));
      return false;
    } finally {
      setBusy(false);
    }
  }, [t]);

  const load = useCallback(async (refresh = false) => {
    if (refresh) setRefreshing(true);
    try {
      const res = await fetch(refresh ? "/api/config/provider?refresh=true" : "/api/config/provider");
      const data = (await res.json()) as ProviderConfigResponse;
      const deepseek = data.available?.find((row) => row.id === LOCKED_PROVIDER);
      setModels(ids(deepseek?.models));
      setSource(deepseek?.source && deepseek.source in SOURCE_LABEL_KEY ? deepseek.source : "configured");
      setUnavailable(ids((deepseek?.unavailable_models || []).map((row) => row?.id)));
      const serverModel =
        data.current?.id === LOCKED_PROVIDER ? (data.current.model || "") : "";
      setCurrent(serverModel);
      setCatalogError(typeof deepseek?.error === "string" ? deepseek.error : "");
    } finally {
      if (refresh) setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        if (!cancelled) await load();
      } catch {
        if (!cancelled) setError(t("chat.modelLoadError"));
      }
    })();
    const onRemote = () => {
      void load().catch(() => {});
    };
    window.addEventListener("llm-provider-changed", onRemote);
    return () => {
      cancelled = true;
      window.removeEventListener("llm-provider-changed", onRemote);
    };
  }, [load, t]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!containerRef.current?.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const shown = current;
  const options = shown && !models.includes(shown) ? [shown, ...models] : models;

  return (
    <div ref={containerRef} className="relative ml-auto flex min-w-0 max-w-[18rem] flex-col items-end select-none">
      <div className="flex min-w-0 items-center gap-1">
        <button
          type="button"
          aria-label={t("chat.dialogueModel")}
          title={shown || t("chat.dialogueModel")}
          aria-haspopup="listbox"
          aria-expanded={open}
          aria-controls={open ? listId : undefined}
          disabled={busy || (options.length === 0 && unavailable.length === 0)}
          onClick={() => setOpen((prev) => !prev)}
          className="inline-flex h-8 max-w-[14rem] items-center gap-1.5 rounded-xl px-2.5 text-xs font-medium text-[color:var(--foreground)] transition-colors hover:bg-[var(--nav-active-fill)] disabled:cursor-default disabled:opacity-70 sm:text-[13px]"
        >
          <span className="truncate">{shown || t("chat.modelPlaceholder")}</span>
          <ChevronDown
            className={`size-3.5 shrink-0 text-[color:var(--chat-muted)] transition-transform ${open ? "rotate-180" : ""}`}
            aria-hidden
          />
        </button>
        <button
          type="button"
          aria-label={t("chat.modelRefresh")}
          title={t("chat.modelRefresh")}
          disabled={busy || refreshing}
          onClick={() => {
            void load(true).catch(() => setError(t("chat.modelLoadError")));
          }}
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-[color:var(--chat-muted)] transition-colors hover:bg-[var(--nav-active-fill)] hover:text-[color:var(--foreground)] disabled:opacity-50"
        >
          <RefreshCw className={`size-3.5 ${refreshing ? "animate-spin" : ""}`} aria-hidden />
        </button>
      </div>

      {open ? (
        <div
          id={listId}
          role="listbox"
          aria-label={t("chat.dialogueModel")}
          className="popover-surface absolute right-0 bottom-full z-40 mb-2 w-64 max-w-[min(18rem,calc(100vw-2rem))] overflow-hidden rounded-2xl p-1.5 shadow-lg"
        >
          <div className="flex items-center justify-between gap-2 px-2.5 py-1.5">
            <span className="truncate text-[11px] font-medium text-[color:var(--chat-muted)]">
              {t(SOURCE_LABEL_KEY[source])}
            </span>
            <button
              type="button"
              disabled={busy || refreshing}
              onClick={() => {
                void load(true).catch(() => setError(t("chat.modelLoadError")));
              }}
              className="shrink-0 text-[11px] font-medium text-[color:var(--accent)] hover:underline disabled:opacity-50"
            >
              {t("chat.modelRefresh")}
            </button>
          </div>
          <div className="max-h-56 overflow-y-auto">
            {options.map((id) => {
              const active = id === shown;
              return (
                <button
                  key={id}
                  type="button"
                  role="option"
                  aria-selected={active}
                  onClick={() => {
                    setOpen(false);
                    if (id !== shown) {
                      setCurrent(id);
                      void applyModel(id);
                    }
                  }}
                  className={`flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-1.5 text-left text-xs font-medium transition-colors sm:text-[13px] ${
                    active
                      ? "bg-[color:var(--chat-tint)] text-[color:var(--foreground)]"
                      : "text-[color:var(--foreground)] hover:bg-[var(--nav-active-fill)]"
                  }`}
                >
                  <span className="truncate">{id}</span>
                  {active ? <Check className="size-3.5 shrink-0 text-[color:var(--accent)]" aria-hidden /> : null}
                </button>
              );
            })}
            {unavailable.length > 0 ? (
              <div className="mt-1 border-t border-[color:var(--separator-subtle)] pt-1.5">
                <div className="px-2.5 py-1 text-[11px] text-[color:var(--chat-muted)]">
                  {t("chat.modelOfficialUnavailable")}
                </div>
                {unavailable.map((id) => (
                  <div
                    key={`official-${id}`}
                    aria-disabled="true"
                    className="truncate px-2.5 py-1 text-xs text-[color:var(--chat-muted)] opacity-60"
                  >
                    {id}
                  </div>
                ))}
              </div>
            ) : null}
          </div>
        </div>
      ) : null}

      {error || catalogError ? (
        <span role="alert" className="text-xs text-[color:var(--status-danger-text)]">
          {error || catalogError}
        </span>
      ) : null}
    </div>
  );
}
