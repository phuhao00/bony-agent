const BACKEND_URL = process.env.BACKEND_URL || "http://localhost:8000";

export type TextGenerateMessage = {
  role: "system" | "user" | "assistant";
  content: string;
};

/** Backend completion failure, keeping the backend status (e.g. gateway 401/503). */
export class TextGenerateError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

/** One Harness completion through the backend. The frontend never sees provider keys. */
export async function generateTextOnly(
  messages: TextGenerateMessage[],
  options?: { maxOutputTokens?: number; temperature?: number },
): Promise<string> {
  const res = await fetch(`${BACKEND_URL}/config/complete`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      messages,
      temperature: options?.temperature ?? 0.4,
    }),
    cache: "no-store",
  });
  const data = (await res.json().catch(() => ({}))) as {
    content?: string;
    detail?: string;
  };
  if (!res.ok) {
    throw new TextGenerateError(
      typeof data.detail === "string" && data.detail
        ? data.detail
        : `文本生成失败：HTTP ${res.status}`,
      res.status,
    );
  }
  return (data.content || "").trim();
}
