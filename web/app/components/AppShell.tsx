"use client";

import { ChatBackgroundActivity } from "@/components/ChatBackgroundActivity";
import { TaskRunningIndicator } from "@/components/TaskRunningIndicator";
import { useAuth } from "@/contexts/AuthContext";
import { useChatSession } from "@/contexts/ChatSessionContext";
import { useTranslation } from "@/hooks/useTranslation";
import { PanelLeft } from "lucide-react";
import { usePathname } from "next/navigation";
import { useCallback, useState } from "react";
import { ChatNewSessionButton } from "./ChatNewSessionButton";
import Sidebar from "./Sidebar";

// 不需要 Shell（侧边栏、导航等）的路径前缀
const PUBLIC_PATHS = ["/login"];

// 隐藏侧边栏、全屏沉浸的页面（含飞书 H5 餐费上传/历史）
const IMMERSIVE_PATHS = [
  "/companion",
  "/architecture",
  "/meal/upload",
  "/customer-service",
  "/media/opencut",
  "/create/podcast",
  "/media/music",
  "/media/short-drama",
];

function ChatActions() {
  const { t } = useTranslation();
  const { messages, isLoading, clearSession } = useChatSession();
  return (
    <div className="flex min-w-0 flex-1 items-center justify-end gap-1 md:gap-3">
      {messages.length > 0 && (
        <ChatNewSessionButton
          onClick={clearSession}
          label={t("chat.newChat")}
          hint={t("chat.newChatHint")}
          disabled={isLoading}
        />
      )}
      <TaskRunningIndicator />
    </div>
  );
}

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { loading } = useAuth();
  const { t } = useTranslation();

  const isPublic = PUBLIC_PATHS.some((p) => pathname.startsWith(p));
  const isChat = pathname === "/";
  const isImmersive = IMMERSIVE_PATHS.some((p) => pathname.startsWith(p));
  const [mobileNavPath, setMobileNavPath] = useState<string | null>(null);
  const setMobileNavOpen = useCallback((open: boolean) => {
    setMobileNavPath(open ? pathname : null);
  }, [pathname]);
  if (mobileNavPath !== null && mobileNavPath !== pathname) setMobileNavPath(null);

  // 公开页面（登录页）：直接全屏渲染，不带任何 Shell
  if (isPublic) {
    return <>{children}</>;
  }

  // 业务页面：认证加载中时，用遮罩阻止内容闪现
  if (loading) {
    return (
      <div className="brand-shell-bg flex h-screen w-screen items-center justify-center">
        <div className="flex flex-col items-center gap-3">
          <div className="h-10 w-10 animate-spin rounded-full border-2 border-orange-400 border-r-pink-400 border-t-violet-500 border-b-transparent border-l-orange-300/40" />
          <p className="text-sm text-gray-400">{t("appShell.verifying")}</p>
        </div>
      </div>
    );
  }

  // 已登录或已关闭认证：渲染完整 Shell
  return (
    <div className={`brand-shell-bg flex min-w-0 ${isChat ? "h-dvh" : "h-screen"}`}>
      {!isImmersive && (
        <Sidebar
          mobileOpen={mobileNavPath === pathname}
          onMobileOpenChange={setMobileNavOpen}
        />
      )}
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        {!isImmersive && (
          <header className={`flex h-12 shrink-0 items-center gap-2 border-b border-[color:var(--separator-subtle)] bg-[var(--shell-bg)] px-3 ${isChat ? "chat-header z-30 md:h-[58px] md:border-0 md:px-5" : "md:hidden"}`}>
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              aria-label={t("common.expandSidebar")}
              className="flex size-9 shrink-0 items-center justify-center rounded-lg text-[color:var(--foreground)] hover:bg-[var(--nav-active-fill)] md:hidden"
            >
              <PanelLeft className="h-5 w-5" strokeWidth={2.25} aria-hidden />
            </button>
            <span className="truncate text-sm font-semibold text-[color:var(--foreground)] md:hidden">
              {t("common.appName")}
            </span>
            {isChat && <ChatActions />}
          </header>
        )}
        <main className="workspace-main-fill flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto overflow-x-hidden overscroll-y-contain">
          {children}
        </main>
      </div>
      <ChatBackgroundActivity />
    </div>
  );
}
