import type {
  AgentChatPreferences,
  WorkspaceContextPayload,
} from "./agent-chat-types";

export type MainChatStreamMessage = {
  role: string;
  content: string;
};

/** Uploaded image/file metadata. Not a workspace source path. */
export type MainChatMediaAttachment = {
  name?: string;
  type?: string;
  size?: number;
  url?: string;
};

/**
 * Workspace context for the main chat composer.
 * Only uploaded media is forwarded. Repository root, git branch, and
 * source-file attachments are omitted so ordinary messages are not prefixed
 * with a codebase exploration instruction.
 */
export function buildMainChatWorkspaceContext(input: {
  sourceMessageId?: string;
  mediaAttachments?: MainChatMediaAttachment[];
}): WorkspaceContextPayload | undefined {
  const attachments = (input.mediaAttachments ?? []).filter(
    (item) => Boolean(item?.url || item?.name),
  );
  if (!attachments.length && !input.sourceMessageId) return undefined;
  const ctx: WorkspaceContextPayload = {};
  if (input.sourceMessageId) ctx.source_message_id = input.sourceMessageId;
  if (attachments.length) ctx.attachments = attachments;
  return ctx;
}

/** JSON body for POST /api/agent/chat/stream from the main chat page. */
export function buildMainChatStreamPayload(input: {
  messages: MainChatStreamMessage[];
  preferences: AgentChatPreferences;
  workspaceContext?: WorkspaceContextPayload;
  agentId?: string | null;
}) {
  const agentId = (input.agentId || "").trim();
  const body: {
    messages: MainChatStreamMessage[];
    mode: "multi";
    preferences: AgentChatPreferences;
    graph_hint: "chat";
    agent_id?: string;
    workspace_context?: WorkspaceContextPayload;
  } = {
    messages: input.messages.map((message) => ({
      role: message.role,
      content: message.content,
    })),
    mode: "multi",
    preferences: input.preferences,
    graph_hint: "chat",
  };
  if (agentId) body.agent_id = agentId;
  const workspaceContext = input.workspaceContext
    ? buildMainChatWorkspaceContext({
        sourceMessageId: input.workspaceContext.source_message_id,
        mediaAttachments: input.workspaceContext.attachments,
      })
    : undefined;
  if (workspaceContext) body.workspace_context = workspaceContext;
  return body;
}
