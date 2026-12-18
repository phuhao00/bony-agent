/** Capabilities only choose the tool bundle for this DeepSeek turn. */

export type ChatCapability = {
  id: string;
  agentId: string;
  labelKey: string;
  promptKey: string;
  featured?: boolean;
};

export const CHAT_CAPABILITIES: ChatCapability[] = [
  {
    id: "copywriting",
    agentId: "copywriter_agent",
    labelKey: "chat.capabilities.copywriting",
    promptKey: "chat.capabilityPrompts.copywriting",
    featured: true,
  },
  {
    id: "poster",
    agentId: "media_agent",
    labelKey: "chat.capabilities.poster",
    promptKey: "chat.capabilityPrompts.poster",
    featured: true,
  },
  {
    id: "script",
    agentId: "script_writer_agent",
    labelKey: "chat.capabilities.script",
    promptKey: "chat.capabilityPrompts.script",
    featured: true,
  },
  {
    id: "video",
    agentId: "media_agent",
    labelKey: "chat.capabilities.video",
    promptKey: "chat.capabilityPrompts.video",
  },
  {
    id: "remix",
    agentId: "video_editor_agent",
    labelKey: "chat.capabilities.remix",
    promptKey: "chat.capabilityPrompts.remix",
  },
  {
    id: "opencut",
    agentId: "opencut_agent",
    labelKey: "chat.capabilities.opencut",
    promptKey: "chat.capabilityPrompts.opencut",
  },
  {
    id: "longVideo",
    agentId: "long_video_agent",
    labelKey: "chat.capabilities.longVideo",
    promptKey: "chat.capabilityPrompts.longVideo",
  },
  {
    id: "imageEdit",
    agentId: "image_edit_agent",
    labelKey: "chat.capabilities.imageEdit",
    promptKey: "chat.capabilityPrompts.imageEdit",
  },
  {
    id: "imageHd",
    agentId: "image_hd_agent",
    labelKey: "chat.capabilities.imageHd",
    promptKey: "chat.capabilityPrompts.imageHd",
  },
  {
    id: "imageSr",
    agentId: "image_sr_agent",
    labelKey: "chat.capabilities.imageSr",
    promptKey: "chat.capabilityPrompts.imageSr",
  },
  {
    id: "review",
    agentId: "reviewer_agent",
    labelKey: "chat.capabilities.review",
    promptKey: "chat.capabilityPrompts.review",
  },
  {
    id: "trends",
    agentId: "trend_analyst_agent",
    labelKey: "chat.capabilities.trends",
    promptKey: "chat.capabilityPrompts.trends",
  },
  {
    id: "shortDrama",
    agentId: "short_drama_agent",
    labelKey: "chat.capabilities.shortDrama",
    promptKey: "chat.capabilityPrompts.shortDrama",
  },
  {
    id: "podcast",
    agentId: "podcast_agent",
    labelKey: "chat.capabilities.podcast",
    promptKey: "chat.capabilityPrompts.podcast",
  },
  {
    id: "music",
    agentId: "music_agent",
    labelKey: "chat.capabilities.music",
    promptKey: "chat.capabilityPrompts.music",
  },
];

export function getChatCapability(id: string | null | undefined) {
  if (!id) return null;
  return CHAT_CAPABILITIES.find((item) => item.id === id) ?? null;
}

export function filterChatCapabilities(query: string, labelOf: (key: string) => string) {
  const needle = query.trim().toLowerCase();
  if (!needle) return CHAT_CAPABILITIES;
  return CHAT_CAPABILITIES.filter((item) => {
    const label = labelOf(item.labelKey).toLowerCase();
    return label.includes(needle) || item.id.toLowerCase().includes(needle);
  });
}
