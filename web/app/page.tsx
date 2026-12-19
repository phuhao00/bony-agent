"use client";

import { ChatTrace } from "@/app/components/ChatTrace";
import ChatCapabilityBar from "@/app/components/ChatCapabilityBar";
import { ChatEmptyHero } from "@/app/components/ChatEmptyHero";
import { ChatAttachmentMenu } from "@/components/ChatAttachmentMenu";
import { MarkdownSummaryPreview } from "@/components/MarkdownSummaryPreview";
import {
    MoodPermissionDropdown,
    normalizeMoodPermission,
    patchCompanionMoodPermission,
    type MoodPermission,
} from "@/components/MoodPermissionDropdown";
import { useChatSession } from "@/contexts/ChatSessionContext";
import { usePrefs } from "@/contexts/PrefsContext";
import { useTranslation } from "@/hooks/useTranslation";
import {
    parseA2uiMediaFromContent,
    stripA2uiMediaLines,
} from "@/lib/a2uiMedia";
import type { WorkspaceContextPayload } from "@/lib/agent-chat-types";
import {
    stripAgentModelTrace,
    stripIncompleteAgentTraceDisplay,
    type ParticipationItem,
} from "@/lib/agentModelTrace";
import type { ChatMessage, RecipeResultCard } from "@/lib/chat-message";
import { CHAT_CAPABILITIES, filterChatCapabilities, getChatCapability } from "@/lib/chat-capabilities";
import { toolActivityKey, waitingActivity } from "@/lib/tool-activity";
import {
    buildMainChatStreamPayload,
    buildMainChatWorkspaceContext,
} from "@/lib/main-chat-payload";
import {
    applyMainChatEvent,
    emptyMainChatStream,
    formatProviderError,
    isStagedTurnError,
    StreamTurnError,
    visibleStreamText,
    type MainChatStreamState,
} from "@/lib/main-chat-stream";
import {
    ArrowUp,
    Mic,
    MicOff,
    Square,
    X,
} from "lucide-react";
import Link from "next/link";
import {
    useCallback,
    useEffect,
    useMemo,
    useRef,
    useState,
    type ReactNode,
    type RefObject,
} from "react";
import "react-chat-elements/dist/main.css";
import MultimodalInput, {
    AttachedFile,
    type MultimodalInputHandle,
} from "../components/MultimodalInput";
import ChatModelSelect from "./components/ChatModelSelect";
import PublishModal from "./components/PublishModal";

type ChatStreamEvent = {
  type: string;
  content?: string;
  response?: string;
  provider?: string;
  model?: string;
  trace_id?: string;
  detail?: string;
  message?: string;
  permission_id?: string;
  tool_name?: string;
  tool?: string;
  phase?: string;
  call_id?: string;
  tool_input?: Record<string, unknown>;
  title?: string;
  description?: string;
  task_id?: string;
  status?: string;
  recipe_id?: string;
  recipe_name?: string;
  report?: string;
  error?: string;
  stage?: string;
};

const summarizeTraceText = (text?: string, maxLength = 160) => {
  const normalized = String(text || "")
    .replace(/\s+/g, " ")
    .trim();
  if (!normalized) return "";
  return normalized.length > maxLength
    ? `${normalized.slice(0, maxLength)}...`
    : normalized;
};

const parseSseChunk = (
  chunk: string,
  onEvent: (event: ChatStreamEvent) => void,
) => {
  const blocks = chunk.split("\n\n");
  const rest = blocks.pop() || "";

  for (const block of blocks) {
    const dataLines = block
      .split("\n")
      .filter((line) => line.startsWith("data: "))
      .map((line) => line.slice(6));
    if (!dataLines.length) continue;
    let parsed: ChatStreamEvent;
    try {
      parsed = JSON.parse(dataLines.join("\n"));
    } catch {
      continue;
    }
    onEvent(parsed);
  }

  return rest;
};

// 自定义媒体渲染组件 (A2UI 核心)
const MediaRenderer = ({ content }: { content: string }) => {
  const rawContent = typeof content === "string" ? content : String(content ?? "");
  const safe = stripIncompleteAgentTraceDisplay(stripAgentModelTrace(rawContent).content);

  const reStorageImage =
    /storage[/\\]outputs[/\\]([^\s<>"')]+\.(?:jpg|jpeg|png|gif|webp))/gi;
  const reStorageVideo =
    /storage[/\\]outputs[/\\]([^\s<>"')]+\.(?:mp4|webm|mov|avi))/gi;
  const reMarkdownMedia = /!\[[^\]]*\]\(([^)\s]+)\)/gi;
  const reHttpImage =
    /https?:\/\/[^\s<>"']+\.(?:jpg|jpeg|png|gif|webp)(?:\?[^\s<>"']*)?/gi;
  const reHttpVideo =
    /https?:\/\/[^\s<>"']+\.(?:mp4|webm|mov|avi)(?:\?[^\s<>"']*)?/gi;
  const reBackendMedia = /https?:\/\/127\.0\.0\.1:\d+\/media\/([^\s)"']+)/gi;
  const reBackendMediaPath =
    /\/media\/([^\s"'>\n]+\.(?:jpg|jpeg|png|gif|webp|mp4|webm|mov|avi))/gi;

  const normalizeMarkdownImageUrl = (raw: string): string | null => {
    const inner = raw.trim().replace(/^<|>$/g, "");
    if (!inner || inner === "/" || inner === ".") return null;
    if (
      inner.startsWith("/api/media/") &&
      inner.length > "/api/media/".length + 2
    )
      return inner.split("#")[0];
    if (inner.includes("storage/outputs/") || inner.includes("storage\\outputs\\")) {
      const fn =
        inner.split(/storage[/\\]outputs[/\\]/i)[1]?.split(/[\s)"'\]]/)[0] || "";
      if (/\.(jpg|jpeg|png|gif|webp)$/i.test(fn)) return `/api/media/${fn.replace(/\\/g, "/")}`;
    }
    if (
      /^https?:\/\//i.test(inner) &&
      /\.(jpg|jpeg|png|gif|webp)(?=[\s?)"']|$)/i.test(inner)
    )
      return inner;
    if (/^[a-zA-Z0-9_.-]+\.(jpg|jpeg|png|gif|webp)$/i.test(inner))
      return `/api/media/${inner}`;
    return null;
  };

  const isImageAsset = (p: string) =>
    /\.(jpg|jpeg|png|gif|webp)(?:[?#].*)?$/i.test(p.trim());
  const isVideoAsset = (p: string) =>
    /\.(mp4|webm|mov|avi)(?:[?#].*)?$/i.test(p.trim());

  const normalizeMarkdownVideoUrl = (raw: string): string | null => {
    const inner = raw.trim().replace(/^<|>$/g, "");
    if (!inner || inner === "/") return null;
    if (inner.startsWith("/api/media/") && isVideoAsset(inner)) return inner;
    if (inner.includes("storage/outputs/") || inner.includes("storage\\outputs\\")) {
      const fn =
        inner.split(/storage[/\\]outputs[/\\]/i)[1]?.split(/[\s)"'\]]/)[0] || "";
      if (/\.(mp4|webm|mov|avi)$/i.test(fn)) return `/api/media/${fn.replace(/\\/g, "/")}`;
    }
    if (
      /^https?:\/\//i.test(inner) &&
      /\.(mp4|webm|mov|avi)(?=[\s?)"']|$)/i.test(inner)
    )
      return inner;
    return null;
  };

  const collectImages = (html: string): string[] => {
    const list: string[] = [];
    const seen = new Set<string>();
    const add = (url: string | null) => {
      if (!url) return;
      const u = url.trim();
      if (!u || u === "/" || /^\/api\/media\/?$/i.test(u)) return;
      const base = (u.split("/").pop() || u).split("?")[0];
      if (!base || base.length < 5) return;
      if (seen.has(base)) return;
      seen.add(base);
      list.push(u);
    };

    const { imageUrls: a2Images } = parseA2uiMediaFromContent(html);
    for (const u of a2Images) add(u);

    for (const m of html.matchAll(reStorageImage)) add(`/api/media/${m[1].replace(/\\/g, "/")}`);
    for (const m of html.matchAll(reMarkdownMedia))
      add(normalizeMarkdownImageUrl(m[1]));
    for (const m of html.matchAll(reHttpImage)) add(m[0]);
    for (const m of html.matchAll(reBackendMedia)) {
      if (isImageAsset(m[1])) add(`/api/media/${m[1]}`);
    }
    for (const m of html.matchAll(reBackendMediaPath)) {
      if (isImageAsset(m[1])) add(`/api/media/${m[1].replace(/\\/g, "/")}`);
    }

    return list;
  };

  const collectVideos = (html: string): string[] => {
    const list: string[] = [];
    const seen = new Set<string>();
    const add = (url: string | null) => {
      if (!url) return;
      const u = url.trim();
      if (!u || u === "/") return;
      const base = (u.split("/").pop() || u).split("?")[0];
      if (!base) return;
      if (seen.has(base)) return;
      seen.add(base);
      list.push(u);
    };

    const { videoUrls: a2Videos } = parseA2uiMediaFromContent(html);
    for (const u of a2Videos) add(u);

    for (const m of html.matchAll(reStorageVideo)) add(`/api/media/${m[1].replace(/\\/g, "/")}`);
    for (const m of html.matchAll(reMarkdownMedia))
      add(normalizeMarkdownVideoUrl(m[1]));
    for (const m of html.matchAll(reHttpVideo)) add(m[0]);
    for (const m of html.matchAll(reBackendMedia)) {
      if (isVideoAsset(m[1])) add(`/api/media/${m[1]}`);
    }
    for (const m of html.matchAll(reBackendMediaPath)) {
      if (isVideoAsset(m[1])) add(`/api/media/${m[1].replace(/\\/g, "/")}`);
    }

    /** 工具结果常见「CDN mp4 + 本地下载」两条可同时被正则抓到，basename 不同会漏过去重——有 /api/media 时去掉云厂商冗余外链。 */
    const dropRemoteCdnIfLocalMp4 = (urls: readonly string[]): string[] => {
      const hasLocal = urls.some(
        (x) =>
          x.startsWith("/api/media") &&
          /\.(mp4|webm|mov|avi)$/i.test((x.split("?")[0] ?? "").slice(-96)),
      );
      if (!hasLocal) return [...urls];
      const cdnRe =
        /aliyuncs\.com|dashscope|alibabacloud\.com|volces\.com|open\.bigmodel|amazonaws\.com|cloudfront\.net|blob\.core\.windows\.net|googleapis\.com|googleusercontent/i;
      return urls.filter((u) =>
        /^https?:\/\//i.test(u) ? !cdnRe.test(u) : true,
      );
    };

    return dropRemoteCdnIfLocalMp4(list);
  };

  const images = collectImages(safe);
  const videos = collectVideos(safe);

  const hidePublish = safe.includes("[Step 3] 全平台自动发布结果");

  if (images.length > 0 || videos.length > 0) {
    const textOnly = stripA2uiMediaLines(safe)
      .replace(reStorageImage, "")
      .replace(reStorageVideo, "")
      .replace(reMarkdownMedia, "")
      .replace(reHttpImage, "")
      .replace(reHttpVideo, "")
      .replace(reBackendMedia, "")
      .replace(/!\[[^\]]*\]\(\s*\/?\s*\)/g, "")
      .replace(/\n{3,}/g, "\n\n")
      .trim();

    return (
      <div className="mt-2 flex flex-col gap-5">
        {textOnly && <MarkdownSummaryPreview markdown={textOnly} />}
        {images.map((url, i) => (
          <div
            key={`img-${i}`}
            className="overflow-hidden rounded-[22px] border border-[color:var(--separator-subtle)] bg-[var(--card-bg)] shadow-sm"
          >
            <div className="relative overflow-hidden bg-[var(--page-canvas)]">
              <img
                src={url}
                alt="Generated Content"
                className="max-h-[72vh] w-full object-contain"
              />
            </div>
            <div className="flex items-center justify-between gap-3 border-t border-[color:var(--separator-subtle)] px-4 py-3">
              <div className="text-[11px] font-semibold uppercase tracking-[0.14em] text-[color:var(--label-secondary)]">
                Image {i + 1}
              </div>
              <div className="flex items-center gap-2">
                <a
                  href={`/media/image-edit?src=${encodeURIComponent(url)}`}
                  className="rounded-full px-2.5 py-1 text-xs font-medium text-[color:var(--accent)] transition-colors hover:bg-[var(--nav-active-fill)]"
                >
                  编辑
                </a>
                {!hidePublish && (
                  <PublishModal content={safe} mediaUrl={url} mediaType="image" />
                )}
              </div>
            </div>
          </div>
        ))}
        {videos.map((url, i) => (
          <div
            key={`vid-${i}`}
            className="overflow-hidden rounded-[22px] border border-[color:var(--separator-subtle)] bg-[var(--card-bg)] shadow-sm"
          >
            <video src={url} controls className="w-full bg-black" />
            <div className="flex items-center justify-between gap-3 border-t border-[color:var(--separator-subtle)] px-4 py-3">
              <div className="text-[11px] font-semibold uppercase tracking-[0.14em] text-[color:var(--label-secondary)]">
                Video {i + 1}
              </div>
              {!hidePublish && (
                <PublishModal content={safe} mediaUrl={url} mediaType="video" />
              )}
            </div>
          </div>
        ))}
      </div>
    );
  }

  const mdSource = stripA2uiMediaLines(safe).replace(
    /!\[[^\]]*\]\(\s*\/?\s*\)/g,
    "",
  );
  return <MarkdownSummaryPreview markdown={mdSource} />;
};

/** 全部为图片附件且用户意图为生成/编辑/动画时走 agent chat 工具链，而非无工具的 multimodal/chat */
function shouldUseAttachmentToolPath(
  text: string,
  files: AttachedFile[],
  emptyPromptMediaHint: string,
): boolean {
  if (files.length === 0) return false;
  const nonImg = files.filter((f) => f.category !== "image");
  if (nonImg.length > 0) return false;

  const raw = text.trim();
  const ANALYZE_ONLY =
    /^请?(分析|总结|摘要|提炼|看懂|这是什么|读取|抽取|列出|复述|简述|概要|校对|审稿|纠错|翻译成|转成文本|转成markdown|转成MD|转成文字|OCR|ocr)$/i.test(
      raw,
    );
  if (ANALYZE_ONLY) return false;

  const MEDIA_GEN_HINT =
    /生成|画图|制图|绘图|插画|海报|配图|表情包|人像|水印|恶搞|搞笑|GIF|gif|成片|动起来|转成视频|做视频|短视频|視頻|影片|短片|tiktok|img2vid|動畫|animation|[Vv]ideo|[Ii]mage|[Pp]icture|poster|thumbnail|banner|edit|inpaint|img2|img[- ]to[- ]video|[图][转轉換][視视][頻頻]|图生视频/;
  const effective = MEDIA_GEN_HINT.test(raw)
    ? raw
    : raw === ""
      ? emptyPromptMediaHint
      : "";
  if (!effective || !MEDIA_GEN_HINT.test(effective)) return false;
  return true;
}

async function uploadReferenceBlob(file: File): Promise<string> {
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch("/api/chat/upload-reference", {
    method: "POST",
    body: fd,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg =
      (data as { detail?: string }).detail ||
      (data as { error?: string }).error ||
      `${res.status}`;
    throw new Error(msg);
  }
  const url = (data as { public_url?: string }).public_url;
  if (!url) throw new Error("上传成功但未返回 public_url");
  return url as string;
}

type ChatInputToolbarProps = {
  multimodalRef: RefObject<MultimodalInputHandle | null>;
  moodPermission: MoodPermission;
  onMoodPick: (next: MoodPermission) => void;
  chatPermOpen: boolean;
  onChatPermOpenChange: (open: boolean) => void;
  chatPermRef: RefObject<HTMLDivElement | null>;
  capabilities: ReactNode;
  moodPreferMenuAbove?: boolean;
  chatVoiceOn: boolean;
  onVoiceToggle: () => void;
  isLoading: boolean;
  canSubmit: boolean;
  onSubmit: () => void;
  onStop?: () => void;
  submitAriaLabel: string;
  idPrefix: string;
  t: (key: string) => string;
};

function ChatInputToolbar({
  multimodalRef,
  moodPermission,
  onMoodPick,
  chatPermOpen,
  onChatPermOpenChange,
  chatPermRef,
  capabilities,
  moodPreferMenuAbove = false,
  chatVoiceOn,
  onVoiceToggle,
  isLoading,
  canSubmit,
  onSubmit,
  onStop,
  submitAriaLabel,
  idPrefix,
  t,
}: ChatInputToolbarProps) {
  return (
    <div className="chat-toolbar flex items-center gap-1.5 p-2 pt-1 select-none">
      <div className="flex shrink-0 items-center gap-1.5">
        <ChatAttachmentMenu multimodalRef={multimodalRef} />
        <MoodPermissionDropdown
          value={moodPermission}
          open={chatPermOpen}
          onOpenChange={onChatPermOpenChange}
          onPick={onMoodPick}
          containerRef={chatPermRef}
          triggerId={`${idPrefix}-mood-trigger`}
          menuId={`${idPrefix}-mood-menu`}
          menuVariant="onTheme"
          iconOnlyTrigger
          preferMenuAbove={moodPreferMenuAbove}
          triggerClassName="chat-control"
        />
        {capabilities}
      </div>
      <ChatModelSelect />
      <div className="flex shrink-0 items-center gap-1">
        <button
          type="button"
          title={t("chat.voiceInputTitle")}
          aria-label={t("chat.voiceInputAria")}
          aria-pressed={chatVoiceOn}
          onClick={onVoiceToggle}
          className="chat-control"
        >
          {chatVoiceOn ? (
            <MicOff className="h-[1.125rem] w-[1.125rem]" strokeWidth={2} />
          ) : (
            <Mic className="h-[1.125rem] w-[1.125rem]" strokeWidth={2} />
          )}
        </button>
        {isLoading && onStop ? (
          <button
            type="button"
            aria-label={t("chat.stopGenerating")}
            title={t("chat.stopGenerating")}
            onClick={onStop}
            className="chat-send"
          >
            <Square className="h-3.5 w-3.5 fill-current" strokeWidth={0} />
          </button>
        ) : (
          <button
            type="button"
            aria-label={submitAriaLabel}
            title={submitAriaLabel}
            onClick={onSubmit}
            disabled={isLoading || !canSubmit}
            className="chat-send"
          >
            <ArrowUp className="size-5" strokeWidth={2.25} />
          </button>
        )}
      </div>
    </div>
  );
}

function RecipeResultCards({ cards }: { cards?: RecipeResultCard[] }) {
  if (!cards?.length) return null;
  return (
    <div className="mt-3 space-y-2.5">
      {cards.map((card, index) => (
        <div
          key={`${card.taskId || card.recipeId || card.recipeName || "recipe"}-${index}`}
          className="rounded-2xl border border-[color:color-mix(in_srgb,var(--accent)_24%,transparent)] bg-[color:color-mix(in_srgb,var(--accent)_6%,transparent)] p-3"
        >
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <div className="min-w-0">
              <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-[color:var(--label-secondary)]">
                {card.assistantName}
              </div>
              <div className="truncate text-sm font-semibold text-[color:var(--foreground)]">
                {card.recipeName || card.recipeId || "Recipe 工作流"}
              </div>
            </div>
            <span className="rounded-full bg-[var(--card-bg)] px-2.5 py-1 text-[10px] font-semibold uppercase tracking-[0.14em] text-[color:var(--label-secondary)] ring-1 ring-[color:var(--separator-subtle)]">
              {card.status || "completed"}
            </span>
          </div>
          {card.error ? (
            <div className="rounded-xl border border-rose-300/50 bg-rose-500/10 px-3 py-2 text-xs leading-5 text-rose-700 dark:text-rose-200">
              {card.error}
            </div>
          ) : card.report ? (
            <details className="rounded-xl border border-[color:var(--separator-subtle)] bg-[var(--card-bg)] px-3 py-2">
              <summary className="cursor-pointer text-xs font-semibold text-[color:var(--foreground)]">
                查看报告摘要
              </summary>
              <div className="mt-2 max-h-72 overflow-y-auto text-xs leading-5 text-[color:var(--foreground)]">
                <MarkdownSummaryPreview markdown={card.report} />
              </div>
            </details>
          ) : null}
          <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-[color:var(--label-secondary)]">
            {card.taskId ? <span>task: {card.taskId}</span> : null}
            {card.labsHref ? (
              <Link
                href={card.labsHref}
                className="font-semibold text-[color:var(--accent)] hover:underline"
              >
                在专业工作台继续编辑
              </Link>
            ) : null}
          </div>
        </div>
      ))}
    </div>
  );
}

function assistantHasProgress(message: ChatMessage): boolean {
  const content = message.content || "";
  if (/A2UI_MEDIA:/.test(content)) return true;
  if (content.replace(/A2UI_MEDIA:[^\n]*/g, "").trim()) return true;
  return Boolean(message.liveTools && message.liveTools.length > 0);
}

export default function Chat() {
  const { prefs, notify, playSound, verboseLog, saveDraft } = usePrefs();
  const { t } = useTranslation();
  const {
    messages,
    setMessages,
    input,
    setInput,
    isLoading,
    setIsLoading,
    abortRef,
    stopGeneration,
    sessionEpoch,
    ensureThreadId,
  } = useChatSession();
  const [currentModel, setCurrentModel] = useState<string>("");
  const [attachedFiles, setAttachedFiles] = useState<AttachedFile[]>([]);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const multimodalRef = useRef<MultimodalInputHandle>(null);
  const [moodPermission, setMoodPermission] = useState<MoodPermission>("default");
  const [chatPermOpen, setChatPermOpen] = useState(false);
  const chatPermRef = useRef<HTMLDivElement>(null);
  const [chatVoiceOn, setChatVoiceOn] = useState(false);
  const [capabilityId, setCapabilityId] = useState<string | null>(null);
  const [liveActivity, setLiveActivity] = useState<string | null>(null);
  const [companionOn, setCompanionOn] = useState(false);
  const [companionName, setCompanionName] = useState("");
  const chatVoiceOnRef = useRef(false);
  const chatRecRef = useRef<{ stop: () => void } | null>(null);
  const [chatVoiceTip, setChatVoiceTip] = useState<string | null>(null);

  useEffect(() => {
    if (sessionEpoch === 0) return;
    setAttachedFiles([]);
  }, [sessionEpoch]);

  const updateAssistantMessage = (
    assistantId: string,
    updater: (message: ChatMessage) => ChatMessage,
  ) => {
    setMessages((prev) => {
      const updated = [...prev];
      const idx = updated.findIndex((m) => m.id === assistantId);
      if (idx !== -1) {
        updated[idx] = updater(updated[idx]);
      }
      return updated;
    });
  };

  const appendRecipeCard = (assistantId: string, event: ChatStreamEvent) => {
    const recipeName = event.recipe_name || event.recipe_id || "工作流";
    const card: RecipeResultCard = {
      assistantName: recipeName,
      recipeId: event.recipe_id,
      recipeName,
      status: event.status || (event.type === "recipe_failed" ? "failed" : "completed"),
      report: event.report,
      taskId: event.task_id,
      error: event.error,
    };
    updateAssistantMessage(assistantId, (message) => ({
      ...message,
      recipeCards: [...(message.recipeCards || []), card],
      trace: [
        ...(message.trace || []),
        {
          type: event.type,
          title: event.type === "recipe_failed" ? "工作流失败" : "工作流完成",
          detail: summarizeTraceText(card.error || card.report || card.recipeName || ""),
        },
      ],
    }));
  };

  useEffect(() => {
    const refreshModelChip = () => {
      fetch("/api/config/provider")
        .then((r) => r.json())
        .then((data) => {
          const model = data.current?.model || "";
          const providerId = data.current?.id || "";
          setCurrentModel(model || providerId);
        })
        .catch(() => {});
    };
    refreshModelChip();
    window.addEventListener("llm-provider-changed", refreshModelChip);
    return () =>
      window.removeEventListener("llm-provider-changed", refreshModelChip);
  }, []);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  useEffect(() => {
    let cancelled = false;
    void fetch("/api/companion/state")
      .then((r) => r.json())
      .then((data: unknown) => {
        if (cancelled || !data || typeof data !== "object") return;
        const record = data as {
          mood?: { permission?: string };
          persona?: { name?: string };
        };
        setMoodPermission(normalizeMoodPermission(record.mood?.permission));
        const name = record.persona?.name?.trim();
        if (name) setCompanionName(name);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    chatVoiceOnRef.current = chatVoiceOn;
  }, [chatVoiceOn]);

  useEffect(() => {
    if (!chatPermOpen) return;
    const onDown = (e: MouseEvent) => {
      if (chatPermRef.current?.contains(e.target as Node)) return;
      setChatPermOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [chatPermOpen]);

  useEffect(() => {
    if (!chatVoiceTip) return;
    const id = window.setTimeout(() => setChatVoiceTip(null), 6000);
    return () => window.clearTimeout(id);
  }, [chatVoiceTip]);

  useEffect(() => {
    if (typeof window === "undefined") return;

    if (!chatVoiceOn) {
      try {
        chatRecRef.current?.stop();
      } catch {
        /* ignore */
      }
      chatRecRef.current = null;
      return;
    }

    type SpeechRecCtor = new () => {
      lang: string;
      interimResults: boolean;
      continuous: boolean;
      start: () => void;
      stop: () => void;
      onresult: ((ev: {
        resultIndex: number;
        results: Array<{ isFinal: boolean; 0: { transcript: string } }>;
      }) => void) | null;
      onend: (() => void) | null;
      onerror: ((ev: { error: string }) => void) | null;
    };

    const win = window as unknown as {
      SpeechRecognition?: SpeechRecCtor;
      webkitSpeechRecognition?: SpeechRecCtor;
    };
    const SpeechRecognitionAPI =
      win.SpeechRecognition ?? win.webkitSpeechRecognition;
    if (!SpeechRecognitionAPI) {
      setChatVoiceTip(t("chat.voiceNotSupported"));
      setChatVoiceOn(false);
      return;
    }

    let cancelled = false;

    void (async () => {
      try {
        await navigator.mediaDevices.getUserMedia({ audio: true });
      } catch {
        if (!cancelled) {
          setChatVoiceTip(t("chat.voiceMicDenied"));
          setChatVoiceOn(false);
        }
        return;
      }
      if (cancelled) return;

      const recognition = new SpeechRecognitionAPI();
      chatRecRef.current = recognition;
      recognition.lang = "zh-CN";
      recognition.interimResults = true;
      recognition.continuous = false;
      recognition.onresult = (event) => {
        let final = "";
        for (let i = event.resultIndex; i < event.results.length; i++) {
          if (event.results[i].isFinal) {
            final += event.results[i][0].transcript;
          }
        }
        const piece = final.trim();
        if (piece) {
          setInput((prev) => {
            const p = prev.replace(/\s+$/u, "");
            return p ? `${p} ${piece}` : piece;
          });
        }
      };
      recognition.onerror = (ev) => {
        if (ev.error === "not-allowed") {
          setChatVoiceTip(t("chat.voiceMicDenied"));
          setChatVoiceOn(false);
        }
      };
      recognition.onend = () => {
        if (!cancelled && chatVoiceOnRef.current) {
          try {
            recognition.start();
          } catch {
            /* may already be running */
          }
        }
      };
      try {
        recognition.start();
      } catch {
        /* ignore */
      }
    })();

    return () => {
      cancelled = true;
      try {
        chatRecRef.current?.stop();
      } catch {
        /* ignore */
      }
      chatRecRef.current = null;
    };
  }, [chatVoiceOn, setInput, t]);

  /** Run one turn. `turn` is this turn's user message as the model should read it. */
  const processChat = async (
    turn: ChatMessage,
    workspaceContext?: WorkspaceContextPayload,
  ) => {
    setIsLoading(true);
    const threadId = ensureThreadId();
    const waiting = waitingActivity(capabilityId);
    const waitingName = waiting.withName
      ? t(getChatCapability(capabilityId)?.labelKey || "chat.companionFallbackName")
      : "";
    setLiveActivity(waiting.withName ? t(waiting.key, { name: waitingName }) : t(waiting.key));
    verboseLog("processChat start", threadId);
    const assistantId = `assistant-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`;
    const modelTagFor = (name?: string) =>
      t("chat.modelTagBracket", { tag: name || currentModel || "LLM" });
    setMessages((prev) => [
      ...prev,
      { id: assistantId, role: "assistant", content: "", modelTag: modelTagFor(currentModel) },
    ]);

    let streamState: MainChatStreamState = emptyMainChatStream(
      t("chat.waitingUnderstand"),
    );
    const errorLabels = {
      empty: t("chat.accessErrorEmpty"),
      withWho: (who: string) => t("chat.accessErrorWithWho", { who }),
      prefix: (who: string, detail: string) =>
        t("chat.accessErrorPrefix", { who, detail }),
    };
    const paintStream = () => {
      updateAssistantMessage(assistantId, (message) => ({
        ...message,
        content: visibleStreamText(streamState, t("chat.waitingUnderstand")),
        liveTools: streamState.tools,
        trace: streamState.trace,
        traceId: streamState.traceId || message.traceId,
        modelTag: modelTagFor(streamState.modelName),
      }));
    };

    try {
      const chatPreferences = {
        onlineSearchMode: prefs.chatOnlineSearchMode,
        unboundMode: prefs.chatUnboundMode,
        chatMemoryEnabled: prefs.chatMemoryEnabled,
        chatKnowledgeMode: prefs.chatKnowledgeMode,
        chatKnowledgeScope: prefs.chatKnowledgeScope,
        chatMemoryRecall: prefs.chatMemoryRecall,
      };

      const controller = new AbortController();
      abortRef.current = controller;
      const response = await fetch("/api/agent/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(
          buildMainChatStreamPayload({
            text: turn.content,
            threadId,
            preferences: {
              ...chatPreferences,
              companionMode: companionOn,
            },
            workspaceContext,
            capability: getChatCapability(capabilityId)?.id,
          }),
        ),
        signal: controller.signal,
      });
      if (!response.ok || !response.body) {
        const errData = await response
          .json()
          .catch(() => ({ error: "Unknown error" }));
        const rawDetail = errData.detail || errData.error || "";
        const detail =
          typeof rawDetail === "string" ? rawDetail.trim() : "";
        throw new Error(
          formatProviderError(
            detail || `HTTP ${response.status}`,
            undefined,
            undefined,
            errorLabels,
          ),
        );
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let done = false;
      let buffer = "";
      let pendingStreamError: Error | undefined;

      while (!done) {
        const { value, done: doneReading } = await reader.read();
        done = doneReading;
        buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
        buffer = parseSseChunk(buffer, (event) => {
          streamState = applyMainChatEvent(
            streamState,
            event as unknown as Record<string, unknown>,
          );

          if (event.type === "recipe_started" && !streamState.text.trim()) {
            streamState = {
              ...streamState,
              status: "正在执行工作流…",
              trace: [
                ...streamState.trace,
                { type: "recipe_started", title: "工作流启动", detail: event.tool_name },
              ],
            };
          }

          if (event.type === "recipe_completed" || event.type === "recipe_failed") {
            appendRecipeCard(assistantId, event);
          }

          if (event.type === "error") {
            const staged = isStagedTurnError(event as unknown as Record<string, unknown>);
            const formatted = staged
              ? streamState.error
              : formatProviderError(
                  streamState.error || String(event.detail || event.message || event.error || ""),
                  streamState.provider,
                  streamState.modelName,
                  errorLabels,
                );
            streamState = { ...streamState, error: formatted };
            pendingStreamError = new StreamTurnError(formatted, staged);
          }

          paintStream();
        });
        if (pendingStreamError) throw pendingStreamError;
      }

      const modelName = streamState.modelName;
      const traceId = streamState.traceId;
      const displayContent =
        visibleStreamText(streamState, t("chat.noResponse")) || t("chat.noResponse");

      updateAssistantMessage(assistantId, (message) => ({
        ...message,
        content: displayContent,
        liveTools: streamState.tools,
        trace: streamState.trace,
        modelTag: modelTagFor(modelName),
        traceId,
        participation: undefined,
      }));
      // ── task completed successfully ───────────────────────────────────────────────
      playSound("complete");
      notify(t("chat.notifyDone"), t("chat.notifyDoneBody"));
      verboseLog("processChat succeeded");
      // auto-save draft ───────────────────────────────────────────────────────
      saveDraft(turn.role, turn.content);
    } catch (error: unknown) {
      // User-initiated stop — keep whatever was already streamed, no error UI.
      if (error instanceof DOMException && error.name === "AbortError") {
        verboseLog("processChat aborted by user");
        setMessages((prev) => {
          const updated = [...prev];
          const index = updated.findIndex((m) => m.id === assistantId);
          if (index !== -1 && !updated[index].content.trim()) {
            updated[index] = {
              ...updated[index],
              content: t("chat.generationStopped"),
            };
          }
          return updated;
        });
      } else {
        playSound("error");
        verboseLog("processChat error", error);
        setMessages((prev) => {
          const updated = [...prev];
          const index = updated.findIndex((m) => m.id === assistantId);
          if (index !== -1) {
            const raw =
              error instanceof Error ? error.message : t("chat.connectionLost");
            const formatted =
              error instanceof StreamTurnError && error.preformatted
                ? raw
                : formatProviderError(
                    raw,
                    streamState.provider,
                    streamState.modelName,
                    errorLabels,
                  );
            const shown = t("chat.genericError", { msg: formatted });
            const previous = updated[index].content || "";
            const keepMedia = /A2UI_MEDIA:|\/api\/media\/|https?:\/\//.test(previous);
            updated[index] = {
              ...updated[index],
              liveTools: streamState.tools,
              content:
                keepMedia && !previous.includes(formatted)
                  ? `${previous}\n\n${shown}`
                  : shown,
            };
          }
          return updated;
        });
      }
    } finally {
      abortRef.current = null;
      setLiveActivity(null);
      setIsLoading(false);
    }
  };

  const handleSubmit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if ((!input.trim() && attachedFiles.length === 0) || isLoading) return;
    playSound("send");

    // ── 图片附件 + 生成类意图 → 上传参考图，URL 随本轮输入进入同一 Harness 会话
    // ─────────────────────────────────────────────────────────────────────────
    if (
      attachedFiles.length > 0 &&
      shouldUseAttachmentToolPath(input, attachedFiles, t("chat.hintImageToVideo"))
    ) {
      const filesSnap = [...attachedFiles];
      const userSnippet = input.trim();
      try {
        const urls: string[] = [];
        for (const af of filesSnap.filter((x) => x.category === "image")) {
          urls.push(await uploadReferenceBlob(af.file));
        }

        let body =
          userSnippet || t("chat.defaultImageTask");

        body += `\n\n${t("chat.backendRefUrls")}\n${urls.map((u, i) => `${i + 1}. ${u}`).join("\n")}`;

        const uid = `user-${Date.now()}`;
        const userVisible: ChatMessage = {
          id: uid,
          role: "user",
          content:
            `${userSnippet || t("chat.refImageUploadLabel")}（${t("chat.refImageCount", { count: urls.length })}）`,
        };
        const userForModel: ChatMessage = {
          id: uid,
          role: "user",
          content: body,
        };

        const newHistoryUi = [...messages, userVisible];
        setAttachedFiles([]);
        setInput("");
        if (inputRef.current) inputRef.current.style.height = "auto";
        setMessages(newHistoryUi);

        await processChat(
          userForModel,
          buildMainChatWorkspaceContext({
            sourceMessageId: uid,
            mediaAttachments: urls.map((url, index) => ({
              name: filesSnap[index]?.file.name || `reference-${index + 1}`,
              type: filesSnap[index]?.file.type,
              size: filesSnap[index]?.file.size,
              url,
            })),
          }),
        );
      } catch (err) {
        playSound("error");
        notify(
          t("chat.uploadRefFailTitle"),
          err instanceof Error ? err.message : t("chat.retry"),
        );
      }
      return;
    }

    // ── multimodal path (files attached) ──────────────────────────────────────
    if (attachedFiles.length > 0) {
      const userContent =
        input.trim() ||
        t("chat.uploadedFilesAnalyze", {
          count: attachedFiles.length,
        });
      const userMsg: ChatMessage = {
        id: `user-${Date.now()}`,
        role: "user",
        content: `📎 ${userContent}`,
      };
      const newHistory = [...messages, userMsg];
      setMessages(newHistory);
      setInput("");
      setAttachedFiles([]);
      if (inputRef.current) inputRef.current.style.height = "auto";

      setIsLoading(true);
      const assistantId = `assistant-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`;
      setMessages((prev) => [
        ...prev,
        { id: assistantId, role: "assistant", content: t("chat.processingFiles") },
      ]);
      try {
        const formData = new FormData();
        formData.append("message", userContent);
        for (const af of attachedFiles) formData.append("files", af.file);
        const controller = new AbortController();
        abortRef.current = controller;
        const res = await fetch("/api/multimodal/chat", {
          method: "POST",
          body: formData,
          signal: controller.signal,
        });
        if (!res.ok || !res.body)
          throw new Error(`${res.status} ${res.statusText}`);

        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let done = false;
        let buffer = "";
        let finalContent = "";

        while (!done) {
          const { value, done: d } = await reader.read();
          done = d;
          buffer += decoder.decode(value || new Uint8Array(), {
            stream: !done,
          });
          const normalized = buffer.replace(/\r\n/g, "\n");
          const lines = normalized.split("\n\n");
          buffer = lines.pop() || "";
          for (const block of lines) {
            const dataLine = block
              .split("\n")
              .find((l) => l.startsWith("data: "));
            if (!dataLine) continue;
            const raw = dataLine.slice(6).trimStart();
            if (raw === "[DONE]") break;
            try {
              const ev = JSON.parse(raw) as {
                content?: unknown;
                error?: string;
              };
              if (ev.error)
                throw new Error(ev.error);
              if (ev.content != null && ev.content !== "") {
                let chunk = "";
                if (typeof ev.content === "string") chunk = ev.content;
                else if (Array.isArray(ev.content)) {
                  chunk = ev.content
                    .map((part: unknown) => {
                      if (typeof part === "string") return part;
                      if (
                        part &&
                        typeof part === "object" &&
                        "text" in part &&
                        typeof (part as { text: unknown }).text === "string"
                      )
                        return (part as { text: string }).text;
                      return "";
                    })
                    .join("");
                } else chunk = String(ev.content);
                if (chunk) {
                  finalContent += chunk;
                  setMessages((prev) => {
                    const updated = [...prev];
                    const idx = updated.findIndex((m) => m.id === assistantId);
                    if (idx !== -1)
                      updated[idx] = {
                        ...updated[idx],
                        content: finalContent,
                      };
                    return updated;
                  });
                }
              }
            } catch (parseErr) {
              if (parseErr instanceof SyntaxError) continue;
              throw parseErr;
            }
          }
        }
        let participationMm: ParticipationItem[] | undefined;
        try {
          const pr = await fetch("/api/config/provider");
          const pdata = await pr.json();
          if (!pdata._fallback && pdata.current) {
            const modelLabel = pdata.current.model || pdata.current.id || "—";
            const provEntry = pdata.available?.find(
              (x: { id: string }) => x.id === pdata.current?.id,
            );
            const nameLabel =
              pdata.current.name ||
              provEntry?.name ||
              pdata.current.id ||
              "—";
            participationMm = [
              {
                kind: "dialogue",
                title: t("chat.dialogueModel"),
                detail: `${modelLabel}（${nameLabel}）`,
              },
              {
                kind: "multimodal",
                title: t("chat.attachmentHandling"),
                detail: t("chat.attachmentProcessDetail"),
              },
            ];
          }
        } catch {
          participationMm = undefined;
        }

        setMessages((prev) => {
          const updated = [...prev];
          const idx = updated.findIndex((m) => m.id === assistantId);
          if (idx !== -1)
            updated[idx] = {
              ...updated[idx],
              content: finalContent || t("chat.noAssistantContent"),
              participation: participationMm,
            };
          return updated;
        });
        playSound("complete");
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          setMessages((prev) => {
            const updated = [...prev];
            const idx = updated.findIndex((m) => m.id === assistantId);
            if (idx !== -1 && !updated[idx].content.trim())
              updated[idx] = {
                ...updated[idx],
                content: t("chat.generationStopped"),
              };
            return updated;
          });
        } else {
          playSound("error");
          setMessages((prev) => {
            const updated = [...prev];
            const idx = updated.findIndex((m) => m.id === assistantId);
            if (idx !== -1) {
              const raw = err instanceof Error ? err.message : t("chat.fileProcessFail");
              updated[idx] = {
                ...updated[idx],
                content: t("chat.genericError", {
                  msg: formatProviderError(raw, undefined, undefined, {
                    empty: t("chat.accessErrorEmpty"),
                    withWho: (who) => t("chat.accessErrorWithWho", { who }),
                    prefix: (who, detail) => t("chat.accessErrorPrefix", { who, detail }),
                  }),
                }),
              };
            }
            return updated;
          });
        }
      } finally {
        abortRef.current = null;
        setIsLoading(false);
      }
      return;
    }

    // ── text-only path ────────────────────────────────────────────────────────
    const userMsg: ChatMessage = {
      id: `user-${Date.now()}`,
      role: "user",
      content: input,
    };
    setMessages([...messages, userMsg]);
    setInput("");
    if (inputRef.current) inputRef.current.style.height = "auto";
    await processChat(userMsg);
  };

  const focusComposer = useCallback((nextValue?: string) => {
    requestAnimationFrame(() => {
      const el = inputRef.current;
      if (!el || el.disabled) return;
      el.focus();
      const end = (nextValue ?? el.value).length;
      el.setSelectionRange(end, end);
    });
  }, []);

  const continuePlaceholder = useMemo(() => {
    if (prefs.submitKey === "shift+enter")
      return t("chat.placeholderContinueShift");
    if (prefs.submitKey === "cmd+enter")
      return t("chat.placeholderContinueCmd");
    return t("chat.placeholderContinueEnter");
  }, [prefs.submitKey, t]);

  const handleMainMoodPick = async (next: MoodPermission) => {
    setMoodPermission(next);
    await patchCompanionMoodPermission(next);
  };

  const toggleChatVoice = () => setChatVoiceOn((v) => !v);

  const [pickerOpen, setPickerOpen] = useState(false);
  const [slashDismissed, setSlashDismissed] = useState(false);
  const [highlightIndex, setHighlightIndex] = useState(0);
  const slashIntent = input.trimStart().startsWith("/");
  const slashQuery = slashIntent ? input.trimStart().slice(1) : "";
  const slashOpen = slashIntent && !slashDismissed;
  const menuOpen = pickerOpen || slashOpen;
  const menuItems = filterChatCapabilities(slashOpen ? slashQuery : "", (key) => t(key));
  const highlightedItem = menuItems[Math.min(highlightIndex, menuItems.length - 1)];

  useEffect(() => {
    if (!slashIntent) setSlashDismissed(false);
  }, [slashIntent]);

  useEffect(() => {
    setHighlightIndex(0);
  }, [slashQuery, menuOpen]);

  const pickCapability = useCallback((id: string, fillPrompt: boolean) => {
    if (!fillPrompt && capabilityId === id) {
      setCapabilityId(null);
      setPickerOpen(false);
      focusComposer();
      return;
    }
    const cap = getChatCapability(id);
    const nextInput = fillPrompt && cap ? t(cap.promptKey) : input.trimStart().startsWith("/") && cap ? t(cap.promptKey) : null;
    setCapabilityId(id);
    setPickerOpen(false);
    setSlashDismissed(false);
    if (nextInput != null) {
      setInput(nextInput);
      focusComposer(nextInput);
      return;
    }
    focusComposer();
  }, [capabilityId, focusComposer, input, setInput, t]);

  const clearCapability = useCallback(() => {
    setCapabilityId(null);
    setPickerOpen(false);
    focusComposer();
  }, [focusComposer]);

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing) return;
    if (menuOpen) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (menuItems.length === 0) return;
        setHighlightIndex((index) => Math.min(menuItems.length - 1, index + 1));
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        if (menuItems.length === 0) return;
        setHighlightIndex((index) => Math.max(0, index - 1));
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        dismissMenu();
        return;
      }
      if (e.key === "Enter" && !e.shiftKey && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        if (highlightedItem) pickCapability(highlightedItem.id, slashIntent || !input.trim());
        else dismissMenu();
        return;
      }
    }
    const sk = prefs.submitKey;
    const isEnter = e.key === "Enter";
    const triggered =
      (sk === "enter" && isEnter && !e.shiftKey && !e.metaKey && !e.ctrlKey) ||
      (sk === "shift+enter" && isEnter && e.shiftKey) ||
      (sk === "cmd+enter" && isEnter && (e.metaKey || e.ctrlKey));
    if (triggered) {
      e.preventDefault();
      if (!isLoading) handleSubmit();
    }
  };

  const fillOnPick = slashOpen || !input.trim();
  const companionLabel = companionName || t("chat.companionFallbackName");
  const empty = messages.length === 0;
  const activeCapability = getChatCapability(capabilityId);
  const dismissMenu = useCallback(() => {
    setPickerOpen(false);
    setSlashDismissed(slashIntent);
  }, [slashIntent]);
  const capabilityBar = (
    <ChatCapabilityBar
      activeId={capabilityId}
      companionOn={companionOn}
      companionName={companionLabel}
      empty={empty}
      menuOpen={menuOpen}
      items={menuItems}
      highlightIndex={highlightIndex}
      busy={isLoading}
      fillOnPick={fillOnPick}
      t={t}
      onPick={pickCapability}
      onDismiss={dismissMenu}
      onToggleCompanion={() => setCompanionOn((on) => !on)}
      onOpenMenu={() => {
        if (menuOpen) return dismissMenu();
        setSlashDismissed(false);
        setPickerOpen(true);
        setHighlightIndex(0);
        focusComposer();
      }}
      onHighlight={setHighlightIndex}
    />
  );

  const composer = (
    <div className="chat-column">
      {chatVoiceTip && (
        <p role="status" className="mb-2 rounded-xl bg-[var(--status-warning-bg)] px-3 py-2 text-sm text-[color:var(--status-warning-text)]">
          {chatVoiceTip}
        </p>
      )}
      <div
        className="chat-composer card-surface relative"
        onKeyDown={(event) => {
          if (event.key === "Escape" && !event.defaultPrevented) {
            if (menuOpen) dismissMenu();
            else if (chatPermOpen) setChatPermOpen(false);
            else return;
            focusComposer();
          }
        }}
        onBlur={(event) => {
          if (menuOpen && !event.currentTarget.contains(event.relatedTarget)) dismissMenu();
        }}
      >
        {(activeCapability || companionOn) && (
          <div className="flex flex-wrap items-center gap-2 px-3 pt-2 text-[13px]">
            {activeCapability && (
              <button type="button" onClick={clearCapability} title={t("chat.capabilityClear")}
                aria-label={t("chat.capabilityClear") + " · " + t(activeCapability.labelKey)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[color:var(--chat-tint)] px-2.5 py-1.5 hover:bg-[var(--nav-active-fill)]">
                {t(activeCapability.labelKey)} <X className="size-3.5" aria-hidden />
              </button>
            )}
            {companionOn && (
              <span className="truncate px-1 text-[color:var(--chat-muted)]">{t("chat.companionThread", { name: companionLabel })}</span>
            )}
          </div>
        )}
        <MultimodalInput
          ref={multimodalRef}
          inputRef={inputRef}
          rows={empty ? 2 : 1}
          suggestionListId={menuOpen && highlightedItem ? "chat-capability-options" : undefined}
          activeSuggestionId={menuOpen && highlightedItem ? `chat-option-${highlightedItem.id}` : undefined}
          value={input}
          onChange={setInput}
          onKeyDown={handleKeyDown}
          files={attachedFiles}
          onFilesChange={setAttachedFiles}
          placeholder={isLoading ? t("chat.inputLocked") : empty ? t("chat.inputPlaceholder") : continuePlaceholder}
          disabled={isLoading}
        />
        <ChatInputToolbar
          capabilities={capabilityBar}
          multimodalRef={multimodalRef}
          moodPermission={moodPermission}
          onMoodPick={(next) => void handleMainMoodPick(next)}
          chatPermOpen={chatPermOpen}
          onChatPermOpenChange={setChatPermOpen}
          chatPermRef={chatPermRef}
          moodPreferMenuAbove={!empty}
          chatVoiceOn={chatVoiceOn}
          onVoiceToggle={toggleChatVoice}
          isLoading={isLoading}
          canSubmit={!!input.trim() || attachedFiles.length > 0}
          onSubmit={() => handleSubmit()}
          onStop={stopGeneration}
          submitAriaLabel={t("chat.send")}
          idPrefix={empty ? "hero" : "footer"}
          t={t}
        />
      </div>
    </div>
  );

  return (
    <div className="chat-page page-canvas flex min-w-0 flex-1 flex-col">
      <section className="min-h-0 flex-1 overflow-y-auto" aria-label={t("chat.sessionActive")}>
        {empty ? (
          <ChatEmptyHero
            t={t}
            quickStarts={CHAT_CAPABILITIES.filter((item) => item.featured)}
            onPick={(id) => pickCapability(id, true)}
          >
            {composer}
          </ChatEmptyHero>
        ) : (
          <div className="chat-column space-y-5 pt-5 sm:space-y-7 sm:pt-8">
            {messages.map((m) => {
              const showWaiting =
                isLoading &&
                Boolean(liveActivity) &&
                m.role === "assistant" &&
                m.id === messages[messages.length - 1]?.id &&
                !assistantHasProgress(m);
              if (showWaiting) {
                return (
                  <p
                    key={m.id}
                    role="status"
                    className="py-1 text-[15px] text-[color:var(--chat-muted)]"
                  >
                    {liveActivity}
                  </p>
                );
              }
              if (m.role === "user") {
                return (
                  <div key={m.id} className="flex justify-end">
                    <p className="max-w-[90%] rounded-2xl rounded-br-md bg-[color:var(--chat-tint)] px-4 py-2.5 text-base leading-7 whitespace-pre-wrap [overflow-wrap:anywhere] sm:max-w-[80%]">
                      {m.content}
                    </p>
                  </div>
                );
              }
              // Earlier sessions appended the trace badge to the answer itself.
              const badge = m.traceId ? t("chat.traceLine", { id: m.traceId }) : "";
              const answer = badge && m.content.endsWith(badge) ? m.content.slice(0, -badge.length) : m.content;
              return (
                <div key={m.id} className="chat-answer">
                  {m.liveTools && m.liveTools.length > 0 && (
                    <div role="status" className="mb-2 flex flex-wrap gap-2">
                      {m.liveTools.map((tool) => {
                        const activityKey = toolActivityKey(
                          tool.name,
                          tool.phase === "result" ? "result" : "call",
                          tool.preview || m.content,
                        );
                        const failed = tool.ok === false || activityKey.endsWith("Failed");
                        return (
                          <span
                            key={`${m.id}-${tool.id}-${tool.phase}-${failed ? "failed" : "ok"}`}
                            className={`rounded-lg px-2.5 py-1 text-[13px] font-medium select-none ${
                              failed
                                ? "bg-[var(--status-danger-bg)] text-[color:var(--status-danger-text)]"
                                : "bg-[var(--nav-active-fill)] text-[color:var(--foreground)]"
                            }`}
                          >
                            {t(activityKey)}
                          </span>
                        );
                      })}
                    </div>
                  )}
                  <MediaRenderer content={answer} />
                  <RecipeResultCards cards={m.recipeCards} />
                  <ChatTrace
                    message={m}
                    active={isLoading && m.id === messages[messages.length - 1]?.id}
                  />
                </div>
              );
            })}
            <div ref={messagesEndRef} />
          </div>
        )}
      </section>
      {!empty && <footer className="z-20 shrink-0 pt-2 pb-[max(1rem,env(safe-area-inset-bottom))] sm:pb-6">{composer}</footer>}
    </div>
  );
}
