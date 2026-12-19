import { buildA2uiLinesFromToolText, stripA2uiMediaLines } from "@/lib/a2uiMedia";
import type { LiveToolChip, TraceEntry } from "@/lib/chat-message";
import { mediaResultDelivered, userVisibleToolFailure } from "@/lib/tool-activity";

export type MainChatStreamState = {
  text: string;
  hadToolCall: boolean;
  postToolText: string;
  mediaLines: string[];
  tools: LiveToolChip[];
  status: string;
  modelName: string;
  provider: string;
  traceId: string;
  finalResponse: string;
  lockedFailure: string;
  error: string;
  trace: TraceEntry[];
};

export type ProviderErrorLabels = {
  empty: string;
  withWho: (who: string) => string;
  prefix: (who: string, detail: string) => string;
};

export function emptyMainChatStream(status: string): MainChatStreamState {
  return {
    text: "",
    hadToolCall: false,
    postToolText: "",
    mediaLines: [],
    tools: [],
    status,
    modelName: "",
    provider: "",
    traceId: "",
    finalResponse: "",
    lockedFailure: "",
    error: "",
    trace: [],
  };
}

function appendUnique(text: string, extra: string): string {
  const piece = extra.trim();
  if (!piece || text.includes(piece)) return text;
  return text ? `${text}\n${piece}` : piece;
}

function composePostToolText(prose: string, mediaLines: string[]): string {
  let out = prose.trim();
  for (const line of mediaLines) {
    out = appendUnique(out, line);
  }
  return out;
}

function toolNameOf(event: Record<string, unknown>): string {
  return String(event.tool || event.tool_name || "").trim();
}

/** Auth, missing-key, and unknown-tool results replace any later prose. */
export function terminalToolFailure(content: string): string {
  const text = content.trim();
  if (!text) return "";
  const line = text
    .split("\n")
    .map((part) => part.trim())
    .find(Boolean) || text;
  const cleaned = line.replace(/^❌\s*/, "").replace(/^ERROR:\s*/i, "").slice(0, 400);
  const lower = text.toLowerCase();
  if (lower.includes("unknown tool")) return cleaned;
  if (
    lower.includes("http 401") ||
    text.includes("身份验证失败") ||
    text.includes("密钥被供应商拒绝") ||
    text.includes("密钥被拒")
  ) {
    return cleaned;
  }
  if (
    text.includes("未配置") &&
    (text.includes("API_KEY") || text.includes("密钥") || lower.includes("api key"))
  ) {
    return cleaned;
  }
  if (text.includes("未安装 FFmpeg")) return cleaned;
  if (text.includes("没有图像或视频模型")) return cleaned;
  return "";
}

export function formatProviderError(
  raw: string,
  provider?: string,
  model?: string,
  labels?: ProviderErrorLabels,
): string {
  const detail = raw.replace(/^⚠️\s*/, "").trim();
  const who = [provider, model]
    .map((part) => (part || "").trim())
    .filter(Boolean)
    .join(" / ");
  const empty = labels?.empty || "对话失败，没有返回具体原因。";
  const withWho = labels?.withWho || ((name: string) => `${name}：${empty}`);
  const prefix = labels?.prefix || ((name: string, text: string) => `${name}：${text}`);
  if (
    !detail ||
    detail === "Agent chat stream failed" ||
    detail === "Unknown error" ||
    detail === "Error"
  ) {
    return who ? withWho(who) : empty;
  }
  const lower = detail.toLowerCase();
  const mentioned =
    Boolean(provider && lower.includes(provider.toLowerCase())) ||
    Boolean(model && detail.includes(model));
  if (who && !mentioned) return prefix(who, detail);
  return detail;
}

/** Backend watchdog errors already name the stage (tool or model) that timed out. */
export function isStagedTurnError(event: Record<string, unknown>): boolean {
  return typeof event.stage === "string" && event.stage.length > 0;
}

export class StreamTurnError extends Error {
  readonly preformatted: boolean;

  constructor(message: string, preformatted: boolean) {
    super(message);
    this.name = "StreamTurnError";
    this.preformatted = preformatted;
  }
}

export function applyMainChatEvent(
  state: MainChatStreamState,
  event: Record<string, unknown>,
): MainChatStreamState {
  const type = String(event.type || "");
  const next: MainChatStreamState = {
    ...state,
    mediaLines: state.mediaLines.slice(),
    tools: state.tools.slice(),
    trace: state.trace.slice(),
  };

  if (type === "metadata") {
    next.modelName = String(event.model || next.modelName || "");
    next.provider = String(event.provider || next.provider || "");
    next.traceId = String(event.trace_id || next.traceId || "");
    return next;
  }

  if (type === "token" && typeof event.content === "string" && event.content) {
    if (next.lockedFailure) return next;
    for (const mLine of buildA2uiLinesFromToolText(event.content)) {
      if (!next.mediaLines.includes(mLine)) next.mediaLines.push(mLine);
    }
    const lines = event.content
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
    const onlyMediaSentinels =
      lines.length > 0 && lines.every((line) => line.startsWith("A2UI_MEDIA:"));

    if (onlyMediaSentinels) {
      for (const line of lines) {
        next.text = appendUnique(next.text, line);
      }
      return next;
    }

    if (next.hadToolCall) {
      next.postToolText += stripA2uiMediaLines(event.content);
      if (next.postToolText.trim()) {
        next.text = composePostToolText(next.postToolText, next.mediaLines);
      }
      return next;
    }

    next.text += event.content;
    return next;
  }

  if (type === "tool" || type === "tool_start" || type === "tool_end") {
    const name = toolNameOf(event);
    const phase = type === "tool_end" || event.phase === "result" ? "result" : "call";
    if (phase === "call") {
      next.hadToolCall = true;
    }
    const raw = phase === "result" ? String(event.content || "") : "";
    const ok =
      phase === "result"
        ? event.ok === false
          ? false
          : raw
            ? mediaResultDelivered(name, raw)
            : true
        : undefined;
    if (name) {
      const id = String(event.call_id || name);
      const chip: LiveToolChip = {
        id,
        name,
        phase,
        ...(ok !== undefined ? { ok } : {}),
        ...(raw ? { preview: raw } : {}),
      };
      const existing = next.tools.findIndex((tool) => tool.id === id || tool.name === name);
      if (existing >= 0) next.tools[existing] = chip;
      else next.tools.push(chip);
    }
    if (phase === "result") {
      const locked = terminalToolFailure(raw);
      if (locked) {
        next.lockedFailure = locked;
        next.text = locked;
        next.finalResponse = locked;
        return next;
      }
      for (const line of buildA2uiLinesFromToolText(raw)) {
        if (!next.mediaLines.includes(line)) next.mediaLines.push(line);
        next.text = appendUnique(next.text, line);
      }
      if (ok === false) {
        // Drop pre-tool transition phrase ("现在直接为您生成") when the tool actually failed.
        if (!next.postToolText.trim() && next.mediaLines.length === 0) {
          next.text = "";
        }
        const failure = userVisibleToolFailure(raw);
        if (failure) next.text = appendUnique(next.text, failure);
      }
    }
    return next;
  }

  if (type === "final") {
    if (next.lockedFailure) {
      next.text = next.lockedFailure;
      next.finalResponse = next.lockedFailure;
      return next;
    }
    const response = String(event.response || "");
    if (response) {
      const finalLocked = terminalToolFailure(response);
      if (finalLocked) {
        next.lockedFailure = finalLocked;
        next.text = finalLocked;
        next.finalResponse = finalLocked;
        return next;
      }
      next.finalResponse = response;
      for (const line of buildA2uiLinesFromToolText(response)) {
        if (!next.mediaLines.includes(line)) next.mediaLines.push(line);
        next.text = appendUnique(next.text, line);
      }
      const cleanFinal = stripA2uiMediaLines(response);
      if (next.hadToolCall && cleanFinal && !next.postToolText.trim()) {
        next.postToolText = cleanFinal;
        next.text = composePostToolText(cleanFinal, next.mediaLines);
      } else if (!next.text.trim()) {
        next.text = composePostToolText(cleanFinal, next.mediaLines) || response;
      }
    }
    return next;
  }

  if (type === "error") {
    const detail = String(event.detail || event.message || event.error || "");
    next.error = isStagedTurnError(event)
      ? detail
      : formatProviderError(detail, next.provider, next.modelName);
    next.tools = next.tools.map(
      (tool): LiveToolChip =>
        tool.phase === "call"
          ? { ...tool, phase: "result", ok: false, preview: tool.preview || detail }
          : tool,
    );
    if (next.hadToolCall && !next.postToolText.trim() && next.mediaLines.length === 0) {
      next.text = "";
    }
    return next;
  }

  return next;
}

export function visibleStreamText(state: MainChatStreamState, _fallback = ""): string {
  void _fallback;
  const body = state.text.trim() ? state.text : state.finalResponse.trim();
  if (state.error) {
    return body ? `${body}\n\n${state.error}` : state.error;
  }
  if (body) return state.text.trim() ? state.text : state.finalResponse;
  return "";
}
