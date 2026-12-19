"use client";

import type { ChatCapability } from "@/lib/chat-capabilities";
import { Blocks, Smile } from "lucide-react";
import { useEffect, useRef } from "react";

type ChatCapabilityBarProps = {
  activeId: string | null;
  companionOn: boolean;
  companionName: string;
  empty: boolean;
  menuOpen: boolean;
  items: ChatCapability[];
  highlightIndex: number;
  busy: boolean;
  fillOnPick: boolean;
  t: (key: string, vars?: Record<string, string | number>) => string;
  onPick: (id: string, fillPrompt: boolean) => void;
  onDismiss: () => void;
  onToggleCompanion: () => void;
  onOpenMenu: () => void;
  onHighlight: (index: number) => void;
};

export default function ChatCapabilityBar({
  activeId,
  companionOn,
  companionName,
  empty,
  menuOpen,
  items,
  highlightIndex,
  busy,
  fillOnPick,
  t,
  onPick,
  onDismiss,
  onToggleCompanion,
  onOpenMenu,
  onHighlight,
}: ChatCapabilityBarProps) {
  const listRef = useRef<HTMLUListElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const safeIndex = items.length === 0 ? 0 : Math.min(highlightIndex, items.length - 1);

  useEffect(() => {
    if (!menuOpen) return;
    const node = listRef.current?.querySelector<HTMLElement>('[data-active="true"]');
    node?.scrollIntoView({ block: "nearest" });
  }, [menuOpen, safeIndex, items.length]);

  useEffect(() => {
    if (!menuOpen) return;
    const outside = (event: PointerEvent) => {
      const target = event.target as Element;
      if (!triggerRef.current?.contains(target) && !target.closest("textarea, #chat-capabilities")) onDismiss();
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [menuOpen, onDismiss]);

  const invokeLabel = activeId ? t("chat.capabilityChange") : t("chat.capabilityInvoke");
  const companionLabel = companionOn
    ? t("chat.companionActive", { name: companionName })
    : t("chat.companionInvoke");
  return (
    <>
      <button
        type="button"
        ref={triggerRef}
        onClick={onOpenMenu}
        disabled={busy}
        aria-label={invokeLabel}
        title={invokeLabel + " (/)"}
        aria-expanded={menuOpen}
        aria-controls={menuOpen ? "chat-capabilities" : undefined}
        aria-haspopup="listbox"
        className="chat-control"
      >
        <Blocks className="size-[17px]" aria-hidden />
        <span>{invokeLabel}</span>
      </button>
      <button
        type="button"
        onClick={onToggleCompanion}
        aria-label={companionLabel}
        title={companionLabel}
        aria-pressed={companionOn}
        className="chat-control"
      >
        <Smile className="size-[18px]" aria-hidden />
        <span>{t("chat.companionInvoke")}</span>
      </button>

      {menuOpen ? (
        <div id="chat-capabilities" className={`popover-surface absolute inset-x-0 z-30 overflow-y-auto overscroll-contain rounded-2xl p-2 ${empty ? "top-full mt-2 max-h-[min(16rem,32dvh)]" : "bottom-full mb-2 max-h-[min(18rem,42dvh)]"}`}>
          <p className="px-2 py-1 text-xs text-[color:var(--chat-muted)]">
            {t("chat.capabilityMenuHint")}
          </p>
          {items.length === 0 ? (
            <p className="px-2 py-2 text-[12px] text-[color:var(--label-secondary)]">
              {t("chat.capabilitySlashEmpty")}
            </p>
          ) : (
            <ul id="chat-capability-options" ref={listRef} role="listbox" aria-label={t("chat.capabilityInvoke")} className="grid gap-0.5">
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
    </>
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
      id={`chat-option-${item.id}`}
      aria-selected={active}
      data-active={active ? "true" : "false"}
      onMouseDown={(event) => event.preventDefault()}
      onMouseMove={onHover}
      onFocus={onHover}
      onClick={onPick}
      className={`flex w-full items-center justify-between rounded-xl px-2.5 py-2 text-left text-sm text-[color:var(--foreground)] ${
        active ? "bg-[color:var(--chat-tint)]" : "hover:bg-[var(--nav-active-fill)]"
      }`}
    >
      <span>{label}</span>
      <span className="text-xs text-[color:var(--chat-muted)]">/{item.id}</span>
    </button>
  );
}
