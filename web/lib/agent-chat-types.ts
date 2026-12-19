/** Main chat SSE types. One request is one DeepSeek Harness turn. */

export type AgentChatPreferences = {
  onlineSearchMode?: string;
  chatKnowledgeMode?: string;
  chatKnowledgeScope?: string;
  chatMemoryRecall?: boolean;
  unboundMode?: boolean;
  chatMemoryEnabled?: boolean;
  companionMode?: boolean;
};

export type AgentChatMessage = {
  role: string;
  content: string;
};

export type WorkspaceContextPayload = {
  root?: string;
  attached_files?: string[];
  attachments?: Array<{
    name?: string;
    type?: string;
    size?: number;
    url?: string;
  }>;
  branch?: string;
  source_message_id?: string;
  trace_id?: string;
};

export type AgentChatRequestBody = {
  messages?: AgentChatMessage[];
  input?: string;
  preferences?: AgentChatPreferences;
  workspace_context?: WorkspaceContextPayload;
  capability?: string;
  thread_id?: string;
  stream?: boolean;
};

export type AgentChatSseEvent = {
  type: string;
  content?: string;
  response?: string;
  trace_id?: string;
  provider?: string;
  model?: string;
  capability?: string | null;
  media_url?: string;
  hit_count?: number;
  hit_ids?: string[];
  detail?: string;
  permission_id?: string;
  tool_name?: string;
  tool_input?: Record<string, unknown>;
  title?: string;
  description?: string;
  run_id?: string;
  task_id?: string;
  status?: string;
  recipe_id?: string;
  recipe_name?: string;
  report?: string;
  error?: string;
};
