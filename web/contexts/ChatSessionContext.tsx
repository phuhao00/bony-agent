"use client";

import type { ChatMessage } from "@/lib/chat-message";
import {
  clearMainChatSession,
  newMainChatThreadId,
  readMainChatSession,
  writeMainChatSession,
} from "@/lib/chat-session-storage";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type Dispatch,
  type MutableRefObject,
  type SetStateAction,
} from "react";

type ChatSessionContextValue = {
  messages: ChatMessage[];
  setMessages: Dispatch<SetStateAction<ChatMessage[]>>;
  input: string;
  setInput: Dispatch<SetStateAction<string>>;
  clearSession: () => void;
  /** Increments whenever clearSession runs; use to reset page-local chat UI. */
  sessionEpoch: number;
  /**
   * Conversation id for the next turn. Created on the first send after a new
   * conversation and kept across reloads, so turns continue one Harness session.
   */
  ensureThreadId: () => string;
  hydrated: boolean;
  isLoading: boolean;
  setIsLoading: Dispatch<SetStateAction<boolean>>;
  abortRef: MutableRefObject<AbortController | null>;
  stopGeneration: () => void;
};

const ChatSessionContext = createContext<ChatSessionContextValue | null>(null);

export function ChatSessionProvider({ children }: { children: React.ReactNode }) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [sessionEpoch, setSessionEpoch] = useState(0);
  const [hydrated, setHydrated] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const threadIdRef = useRef("");
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // SSR-safe: start empty (matches the server render), restore after mount.
  useEffect(() => {
    queueMicrotask(() => {
      const saved = readMainChatSession();
      if (saved) {
        setMessages(saved.messages);
        setInput(saved.input);
        // A snapshot without an id predates native sessions; the next send starts a new one.
        threadIdRef.current = saved.threadId || "";
      }
      setHydrated(true);
    });
  }, []);

  const ensureThreadId = useCallback(() => {
    // Sending always adds a message, so the debounced save below persists the new id.
    if (!threadIdRef.current) threadIdRef.current = newMainChatThreadId();
    return threadIdRef.current;
  }, []);

  useEffect(() => {
    if (!hydrated) return;
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => {
      if (messages.length === 0 && !input.trim() && !isLoading) {
        clearMainChatSession();
        return;
      }
      writeMainChatSession({
        messages,
        input,
        updatedAt: new Date().toISOString(),
        threadId: threadIdRef.current || undefined,
      });
    }, 300);
    return () => {
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    };
  }, [messages, input, hydrated, isLoading]);

  const stopGeneration = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setIsLoading(false);
  }, []);

  const clearSession = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setIsLoading(false);
    setMessages([]);
    setInput("");
    threadIdRef.current = "";
    clearMainChatSession();
    setSessionEpoch((epoch) => epoch + 1);
  }, []);

  return (
    <ChatSessionContext.Provider
      value={{
        messages,
        setMessages,
        input,
        setInput,
        clearSession,
        sessionEpoch,
        ensureThreadId,
        hydrated,
        isLoading,
        setIsLoading,
        abortRef,
        stopGeneration,
      }}
    >
      {children}
    </ChatSessionContext.Provider>
  );
}

export function useChatSession(): ChatSessionContextValue {
  const ctx = useContext(ChatSessionContext);
  if (!ctx) {
    throw new Error("useChatSession must be used within ChatSessionProvider");
  }
  return ctx;
}
