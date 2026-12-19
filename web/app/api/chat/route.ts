import {
  generateTextOnly,
  TextGenerateError,
  type TextGenerateMessage,
} from "@/lib/server/text-generate";

export const maxDuration = 300;

/**
 * One-shot text completion for editor helpers (article polish, AI completion,
 * TAPD drafting). It runs one Harness sdk-minimal completion through the
 * backend: no tools, no memory, no session. Conversations use
 * /api/agent/chat/stream instead.
 */
export async function POST(req: Request) {
  const body = (await req.json().catch(() => ({}))) as {
    messages?: { role?: string; content?: string }[];
    input?: string;
  };
  const messages: TextGenerateMessage[] = (body.messages ?? [])
    .filter((m) => typeof m?.content === "string" && m.content.trim())
    .map((m) => ({
      role: m.role === "system" || m.role === "assistant" ? m.role : "user",
      content: m.content as string,
    }));
  if (!messages.length && typeof body.input === "string" && body.input.trim()) {
    messages.push({ role: "user", content: body.input.trim() });
  }
  if (!messages.length) {
    return Response.json({ error: "messages 不能为空" }, { status: 400 });
  }
  try {
    return Response.json({ content: await generateTextOnly(messages) });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : String(error);
    const status = error instanceof TextGenerateError ? error.status : 502;
    return Response.json({ error: message }, { status });
  }
}
