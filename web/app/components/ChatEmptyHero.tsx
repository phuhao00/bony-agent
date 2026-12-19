"use client";

import type { ChatCapability } from "@/lib/chat-capabilities";
import { BookOpenCheck, Clapperboard, Feather, Sparkles } from "lucide-react";
import type { ReactNode } from "react";

type ChatEmptyHeroProps = {
  t: (key: string) => string;
  quickStarts: ChatCapability[];
  onPick: (id: string) => void;
  children: ReactNode;
};

export function ChatEmptyHero({ t, quickStarts, onPick, children }: ChatEmptyHeroProps) {
  return (
    <div className="flex min-h-full flex-col items-center justify-center pt-6 pb-[clamp(2rem,12dvh,8rem)]">
      <h1 className="mb-7 flex items-center justify-center gap-3 px-4 text-center text-[clamp(1.6rem,3vw,2.25rem)] font-semibold tracking-tight text-balance">
        <Sparkles className="size-7 shrink-0 text-[color:var(--accent)] sm:size-8" aria-hidden />
        {t("chat.heroTitle")}
      </h1>
      {children}
      <div role="group" aria-label={t("chat.heroQuickStart")} className="mt-5 flex flex-col gap-1 sm:flex-row sm:flex-wrap sm:justify-center sm:gap-2">
        {quickStarts.map((item) => {
          const Icon = item.id === "script" ? Clapperboard : item.id === "review" ? BookOpenCheck : Feather;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => onPick(item.id)}
              className="group flex items-center gap-2 rounded-xl px-3 py-2.5 text-sm text-[color:var(--chat-muted)] transition-colors hover:bg-[var(--nav-active-fill)] hover:text-[color:var(--foreground)]"
            >
              <Icon className="size-4 shrink-0 group-hover:text-[color:var(--chat-link)]" aria-hidden />
              {t(item.promptKey)}
            </button>
          );
        })}
      </div>
    </div>
  );
}
