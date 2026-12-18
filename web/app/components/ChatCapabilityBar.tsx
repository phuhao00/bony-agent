"use client";

import {
  filterChatCapabilities,
  getChatCapability,
  type ChatCapability,
} from "@/lib/chat-capabilities";
import { useEffect, useRef } from "react";

type ChatCapabilityBarProps = {
  activeId: string | null;
  companionOn: boolean;
  companionName: string;
  menuOpen: boolean;
  slashQuery: string;
  highlightIndex: number;
  busy: boolean;
  fillOnPick: boolean;
  t: (key: string, vars?: Record<string, string | number>) => string;
  onPick: (id: string, fillPrompt: boolean) => void;
  onClear: () => void;
  onToggleCompanion: () => void;
  onOpenMenu: () => void;
  onHighlight: (index: number) => void;
};

export default function ChatCapabilityBar({
  activeId,
  companionOn,
  companionName,
  menuOpen,
  slashQuery,
  highlightIndex,
  busy,
  fillOnPick,
  t,
  onPick,
  onClear,
  onToggleCompanion,
  onOpenMenu,
  onHighlight,
}: ChatCapabilityBarProps) {
  const active = getChatCapability(activeId);
  const items = filterChatCapabilities(menuOpen && slashQuery ? slashQuery : "", (key) => t(key));
  const listRef = useRef<HTMLUListElement>(null);
  const safeIndex = items.length === 0 ? 0 : Math.min(highlightIndex, items.length - 1);

  useEffect(() => {
    if (!menuOpen) return;
    const node = listRef.current?.querySelector<HTMLElement>('[data-active="true"]');
    node?.scrollIntoView({ block: "nearest" });
  }, [menuOpen, safeIndex, items.length]);

  return (
    <div className="relative px-3 pb-1 pt-2 sm:px-4">
      <div className="flex min-w-0 items-center gap-2">
        {active ? (
          <div className="flex min-w-0 flex-1 items-center gap-1.5">
            <span className="min-w-0 truncate rounded-full bg-[var(--nav-active-fill)] px-2.5 py-1 text-[12px] font-medium text-[color:var(--foreground)]">
              {t("chat.capabilityActive", { name: t(active.labelKey) })}
            </span>
            <button
              type="button"
              onClick={onOpenMenu}
              className="shrink-0 rounded-full border border-[color:var(--separator-subtle)] px-2.5 py-1 text-[12px] font-medium text-[color:var(--label-secondary)] hover:text-[color:var(--foreground)]"
            >
              {t("chat.capabilityChange")}
            </button>
            <button
              type="button"
              onClick={onClear}
              className="shrink-0 rounded-full px-2 py-1 text-[12px] font-medium text-[color:var(--label-secondary)] underline-offset-2 hover:text-[color:var(--foreground)] hover:underline"
            >
              {t("chat.capabilityClear")}
            </button>
          </div>
        ) : (
          <button
            type="button"
            onClick={onOpenMenu}
            className="shrink-0 rounded-full border border-[color:var(--separator-subtle)] bg-[var(--page-canvas)] px-3 py-1 text-[12px] font-medium text-[color:var(--foreground)] hover:bg-[var(--nav-active-fill)]"
          >
            {t("chat.capabilityInvoke")}
          </button>
        )}
        {busy ? (
          <span className="min-w-0 truncate text-[12px] text-[color:var(--label-secondary)]">
            {t("chat.inputLocked")}
          </span>
        ) : null}
        <button
          type="button"
          onClick={onToggleCompanion}
          aria-pressed={companionOn}
          className={`ml-auto flex h-8 shrink-0 items-center gap-1.5 rounded-full border px-2.5 text-[12px] font-medium ${
            companionOn
              ? "border-[color:var(--accent)] bg-[var(--nav-active-fill)] text-[color:var(--foreground)]"
              : "border-[color:var(--separator-subtle)] text-[color:var(--label-secondary)] hover:text-[color:var(--foreground)]"
          }`}
        >
          <span className="flex h-5 w-5 items-center justify-center rounded-full bg-[color:var(--accent)] text-[10px] font-semibold text-white">
            {(companionName || t("chat.companionFallbackName")).slice(0, 1)}
          </span>
          {t("chat.companionInvoke")}
        </button>
      </div>

      {menuOpen ? (
        <div className="absolute bottom-full left-3 right-3 z-30 mb-2 max-h-[min(16rem,40vh)] overflow-y-auto rounded-2xl border border-[color:var(--separator-subtle)] bg-[var(--card-bg)] p-2 text-[color:var(--foreground)] shadow-lg sm:left-4 sm:right-4">
          <p className="px-2 py-1 text-[11px] font-medium text-[color:var(--label-secondary)]">
            {t("chat.capabilityMenuHint")}
          </p>
          {items.length === 0 ? (
            <p className="px-2 py-2 text-[12px] text-[color:var(--label-secondary)]">
              {t("chat.capabilitySlashEmpty")}
            </p>
          ) : (
            <ul ref={listRef} role="listbox" aria-label={t("chat.capabilityInvoke")} className="grid gap-0.5">
              {items.map((item, index) => (
                <li key={item.id}>
                  <CapabilityOption
                    item={item}
                    active={index === safeIndex}
                    label={t(item.labelKey)}
                    onHover={() => onHighlight(index)}
                    onPick={() => onPick(item.id, fillOnPick)}
                  />
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}
    </div>
  );
}

function CapabilityOption({
  item,
  active,
  label,
  onHover,
  onPick,
}: {
  item: ChatCapability;
  active: boolean;
  label: string;
  onHover: () => void;
  onPick: () => void;
}) {
  return (
    <button
      type="button"
      role="option"
      aria-selected={active}
      data-active={active ? "true" : "false"}
      onMouseEnter={onHover}
      onClick={onPick}
      className={`flex w-full items-center justify-between rounded-xl px-2.5 py-2 text-left text-[13px] text-[color:var(--foreground)] ${
        active ? "bg-[var(--nav-active-fill)]" : "hover:bg-[var(--nav-active-fill)]"
      }`}
    >
      <span>{label}</span>
      <span className="text-[11px] text-[color:var(--label-secondary)]">/{item.id}</span>
    </button>
  );
}
