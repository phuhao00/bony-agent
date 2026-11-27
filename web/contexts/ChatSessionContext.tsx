"use client";

import type { ChatMessage } from "@/lib/chat-message";
import {
  clearMainChatSession,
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
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const saved = readMainChatSession();
    if (saved) {
      setMessages(saved.messages);
      setInput(saved.input);
    }
    setHydrated(true);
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
