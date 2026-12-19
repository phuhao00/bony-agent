import type {
  AgentChatPreferences,
  WorkspaceContextPayload,
} from "./agent-chat-types";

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

/**
 * JSON body for POST /api/agent/chat/stream. One request is one Harness turn.
 *
 * Only this turn's user text is sent. `threadId` names the conversation: the
 * backend continues that native Harness session, which already holds the
 * earlier turns, so history is never re-sent.
 */
export function buildMainChatStreamPayload(input: {
  text: string;
  threadId: string;
  preferences: AgentChatPreferences;
  workspaceContext?: WorkspaceContextPayload;
  /** Selected composer capability id. It only picks the tool set for this turn. */
  capability?: string | null;
}) {
  const capability = (input.capability || "").trim();
  const body: {
    input: string;
    thread_id: string;
    preferences: AgentChatPreferences;
    capability?: string;
    workspace_context?: WorkspaceContextPayload;
  } = {
    input: input.text,
    thread_id: input.threadId,
    preferences: input.preferences,
  };
  if (capability) body.capability = capability;
  const workspaceContext = input.workspaceContext
    ? buildMainChatWorkspaceContext({
        sourceMessageId: input.workspaceContext.source_message_id,
        mediaAttachments: input.workspaceContext.attachments,
      })
    : undefined;
  if (workspaceContext) body.workspace_context = workspaceContext;
  return body;
}
