"use client";

import { useTranslation } from "@/hooks/useTranslation";
import type { ChatMessage } from "@/lib/chat-message";
import { toolActivityKey } from "@/lib/tool-activity";
import { ChevronRight } from "lucide-react";
import { useEffect, useRef, useState } from "react";

type TraceEvent = {
  type: string;
  timestamp?: string;
  t_ms?: number;
  tool?: string;
  ok?: boolean;
  status?: string;
  input?: string;
  preview?: string;
  detail?: string;
  chars?: number;
  duration_ms?: number;
  hit_count?: number;
  toolset?: string;
};

type TraceDetail = {
  status: string;
  metadata?: { model?: string; provider?: string; duration_ms?: number };
  input?: string;
  final_response?: string;
  events?: TraceEvent[];
};

function seconds(ms?: number) {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return "";
  return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)}s`;
}

/** Turn one Harness trace event into a plain-language step. */
function describeEvent(
  event: TraceEvent,
  t: (key: string, params?: Record<string, string | number>) => string,
): { title: string; detail: string } | null {
  switch (event.type) {
    case "turn_start":
      return { title: t("chat.trace.turnStart"), detail: "" };
    case "text":
      return {
        title: t("chat.trace.text"),
        detail: String(event.preview || "").slice(0, 240),
      };
    case "tool_call":
      return {
        title: t("chat.trace.toolCall", {
          tool: t(toolActivityKey(String(event.tool || ""), "call")),
        }),
        detail: "",
      };
    case "tool_result":
      return {
        title: t("chat.trace.toolResult", {
          tool: t(toolActivityKey(String(event.tool || ""), "result", String(event.preview || ""))),
        }),
        detail: event.ok === false ? String(event.preview || "").slice(0, 240) : "",
      };
    case "memory_prefetch":
      return {
        title: t("chat.trace.memory", { count: event.hit_count ?? 0 }),
        detail: "",
      };
    case "turn_end":
      return {
        title: event.status === "failed" ? t("chat.trace.failed") : t("chat.trace.done"),
        detail: seconds(event.duration_ms),
      };
    case "error":
      return { title: t("chat.trace.error"), detail: String(event.detail || "").slice(0, 240) };
    default:
      return null;
  }
}

function TraceTimeline({ id, active = false }: { id: string; active?: boolean }) {
  const { t } = useTranslation();
  const [trace, setTrace] = useState<TraceDetail | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function load() {
      try {
        const response = await fetch(`/api/agent/traces/${encodeURIComponent(id)}`, {
          signal: controller.signal,
          cache: "no-store",
        });
        const data = (await response.json()) as TraceDetail & { detail?: string; error?: string };
        if (controller.signal.aborted) return;
        if (!response.ok || !data?.status) {
          setError(String(data?.detail || data?.error || t("chat.traceUnavailable")));
          return;
        }
        setError("");
        setTrace(data);
        if (data.status === "running" || active) {
          timer = setTimeout(() => {
            void load();
          }, 1000);
        }
      } catch {
        if (!controller.signal.aborted) setError(t("chat.traceUnavailable"));
      }
    }

    void load();
    return () => {
      controller.abort();
      if (timer) clearTimeout(timer);
    };
  }, [id, active, t]);

  if (error) return <p role="alert" className="text-[color:var(--status-danger-text)]">{error}</p>;
  if (!trace) return <p role="status">{t("chat.traceLoading")}</p>;
  const steps = (trace.events || [])
    .map((event) => ({ event, text: describeEvent(event, t) }))
    .filter((row): row is { event: TraceEvent; text: { title: string; detail: string } } => row.text !== null);
  const effectiveStatus =
    trace.status === "running" && trace.events?.some((ev) => ev.type === "turn_end")
      ? trace.events.find((ev) => ev.type === "turn_end")?.status || "completed"
      : trace.status;
  const statusLabel = t(`chat.trace.status.${effectiveStatus}`) || effectiveStatus;
  return (
    <>
      <p>
        {[statusLabel, trace.metadata?.model || trace.metadata?.provider, seconds(trace.metadata?.duration_ms)]
          .filter(Boolean)
          .join(" · ")}
      </p>
      {trace.input && <p><strong>{t("chat.traceInput")}</strong> {trace.input}</p>}
      {trace.final_response && <p><strong>{t("chat.traceOutput")}</strong> {trace.final_response.slice(0, 800)}</p>}
      {steps.length ? (
        <ol className="space-y-1.5">
          {steps.map(({ event, text }, index) => (
            <li key={index}>
              <strong>{text.title}</strong>{" "}
              {typeof event.t_ms === "number" && <span className="tabular-nums">+{seconds(event.t_ms)}</span>}
              {text.detail && <p>{text.detail}</p>}
            </li>
          ))}
        </ol>
      ) : null}
    </>
  );
}

export function ChatTrace({ message, active = false }: { message: ChatMessage; active?: boolean }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDetailsElement>(null);
  const { traceId, trace, participation } = message;
  useEffect(() => {
    if (open) ref.current?.scrollIntoView({ block: "nearest" });
  }, [open]);

  if (!traceId && !trace?.length && !participation?.length) return null;
  return (
    <details
      ref={ref}
      onToggle={(event) => setOpen(event.currentTarget.open)}
      className="group mt-1 text-[13px] leading-6 text-[color:var(--chat-muted)] [overflow-wrap:anywhere]"
    >
      <summary className="-ml-1.5 flex w-fit cursor-pointer list-none items-center gap-1 rounded-lg px-1.5 py-1 select-none hover:bg-[var(--nav-active-fill)] hover:text-[color:var(--foreground)] [&::-webkit-details-marker]:hidden">
        <ChevronRight aria-hidden className="size-3.5 group-open:rotate-90" />
        {t("chat.traceDetails")}
      </summary>
      {open && (
        <div className="ml-1.5 space-y-2 border-l-2 border-[color:var(--separator)] pl-3 [&_strong]:text-[color:var(--foreground)]">
          {trace?.map((event, index) => <p key={index}><strong>{event.title}</strong> {event.detail}</p>)}
          {participation?.map((row, index) => <p key={index}><strong>{row.title}</strong> {row.detail}</p>)}
          {traceId && (
            <>
              <p className="font-mono text-xs">ID: {traceId}</p>
              <TraceTimeline key={traceId} id={traceId} active={active} />
            </>
          )}
        </div>
      )}
    </details>
  );
}
