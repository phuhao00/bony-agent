"use client";

import { useChatSession } from "@/contexts/ChatSessionContext";
import { Loader2 } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

export function ChatBackgroundActivity() {
  const pathname = usePathname();
  const { isLoading: chatLoading, stopGeneration: stopChat } = useChatSession();

  const onChatPage = pathname === "/";
  const chatBusyOffPage = chatLoading && !onChatPage;

  if (!chatBusyOffPage) {
    return null;
  }

  return (
    <div className="pointer-events-none fixed bottom-4 right-4 z-50 flex max-w-sm flex-col gap-2">
      <div className="pointer-events-auto card-surface flex items-center gap-3 rounded-xl border border-[color:var(--separator-subtle)] px-3 py-2.5 shadow-lg">
        <Loader2 className="h-4 w-4 shrink-0 animate-spin text-[color:var(--accent)]" />
        <div className="min-w-0 flex-1 text-sm">
          <p className="font-medium text-[color:var(--foreground)]">
            对话仍在生成中
          </p>
          <Link href="/" className="text-xs text-[color:var(--accent)] hover:underline">
            返回对话页查看
          </Link>
        </div>
        <button
          type="button"
          onClick={stopChat}
          className="shrink-0 rounded-lg border border-[color:var(--separator-subtle)] px-2 py-1 text-xs font-medium"
        >
          停止
        </button>
      </div>
    </div>
  );
}
