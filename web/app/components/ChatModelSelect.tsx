"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";

const LOCKED_PROVIDER = "deepseek";

type ProviderRow = {
  id: string;
  models?: string[];
};

type ProviderConfigResponse = {
  current?: { id?: string; model?: string };
  available?: ProviderRow[];
  _fallback?: boolean;
  detail?: unknown;
  success?: boolean;
};

function selectableModels(data: ProviderConfigResponse): string[] {
  const deepseek = data.available?.find((row) => row.id === LOCKED_PROVIDER);
  const models = Array.isArray(deepseek?.models) ? deepseek.models : [];
  return models.filter((id): id is string => typeof id === "string" && id.trim().length > 0);
}

export default function ChatModelSelect() {
  const selectId = useId();
  const [models, setModels] = useState<string[]>([]);
  const [current, setCurrent] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const postedRef = useRef("");

  const applyModel = useCallback(async (modelId: string) => {
    postedRef.current = modelId;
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
        const detail = typeof data.detail === "string" ? data.detail : "没能保存模型";
        setError(detail);
        return false;
      }
      setCurrent(data.current?.model || modelId);
      window.dispatchEvent(
        new CustomEvent("llm-provider-changed", { detail: LOCKED_PROVIDER }),
      );
      return true;
    } catch {
      setError("没能保存模型");
      return false;
    } finally {
      setBusy(false);
    }
  }, []);

  const load = useCallback(async () => {
    const res = await fetch("/api/config/provider");
    const data = (await res.json()) as ProviderConfigResponse;
    const list = selectableModels(data);
    setModels(list);
    const serverModel =
      data.current?.id === LOCKED_PROVIDER ? (data.current.model || "") : "";
    const selected = list.includes(serverModel) ? serverModel : (list[0] || "");
    setCurrent(selected);
    const needsWrite =
      Boolean(selected) &&
      (data.current?.id !== LOCKED_PROVIDER || serverModel !== selected);
    if (needsWrite && postedRef.current !== selected) {
      postedRef.current = selected;
      await applyModel(selected);
    }
  }, [applyModel]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        if (!cancelled) await load();
      } catch {
        if (!cancelled) setError("没能读取模型");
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
  }, [load]);

  const shown = current || models[0] || "DeepSeek-Flash-1214";

  return (
    <div className="flex min-w-0 max-w-[16rem] flex-col">
      <label htmlFor={selectId} className="sr-only">
        对话模型
      </label>
      <select
        id={selectId}
        aria-label="对话模型"
        value={models.includes(shown) ? shown : shown}
        disabled={busy || models.length === 0}
        onChange={(event) => {
          const next = event.target.value;
          setCurrent(next);
          void applyModel(next);
        }}
        className="h-9 max-w-full truncate rounded-full border border-[color:var(--separator-subtle)] bg-[var(--chrome-rail-bg)] px-3 text-xs font-medium text-[color:var(--foreground)] outline-none focus-visible:ring-2 focus-visible:ring-[color:rgba(255,149,0,0.35)] disabled:opacity-70"
      >
        {(models.length ? models : [shown]).map((id) => (
          <option key={id} value={id}>
            {id}
          </option>
        ))}
      </select>
      {error ? (
        <span className="mt-1 truncate text-[10px] text-rose-700 dark:text-rose-200">
          {error}
        </span>
      ) : null}
    </div>
  );
}
