/** A capability only chooses the restricted tool set for this one DeepSeek Harness turn. The backend maps id to tools. */

export type ChatCapability = {
  id: string;
  labelKey: string;
  promptKey: string;
  featured?: boolean;
};

export const CHAT_CAPABILITIES: ChatCapability[] = [
  {
    id: "copywriting",
    labelKey: "chat.capabilities.copywriting",
    promptKey: "chat.capabilityPrompts.copywriting",
    featured: true,
  },
  {
    id: "poster",
    labelKey: "chat.capabilities.poster",
    promptKey: "chat.capabilityPrompts.poster",
  },
  {
    id: "script",
    labelKey: "chat.capabilities.script",
    promptKey: "chat.capabilityPrompts.script",
    featured: true,
  },
  {
    id: "video",
    labelKey: "chat.capabilities.video",
    promptKey: "chat.capabilityPrompts.video",
  },
  {
    id: "remix",
    labelKey: "chat.capabilities.remix",
    promptKey: "chat.capabilityPrompts.remix",
  },
  {
    id: "opencut",
    labelKey: "chat.capabilities.opencut",
    promptKey: "chat.capabilityPrompts.opencut",
  },
  {
    id: "longVideo",
    labelKey: "chat.capabilities.longVideo",
    promptKey: "chat.capabilityPrompts.longVideo",
  },
  {
    id: "imageEdit",
    labelKey: "chat.capabilities.imageEdit",
    promptKey: "chat.capabilityPrompts.imageEdit",
  },
  {
    id: "imageHd",
    labelKey: "chat.capabilities.imageHd",
    promptKey: "chat.capabilityPrompts.imageHd",
  },
  {
    id: "imageSr",
    labelKey: "chat.capabilities.imageSr",
    promptKey: "chat.capabilityPrompts.imageSr",
  },
  {
    id: "review",
    labelKey: "chat.capabilities.review",
    promptKey: "chat.capabilityPrompts.review",
    featured: true,
  },
  {
    id: "trends",
    labelKey: "chat.capabilities.trends",
    promptKey: "chat.capabilityPrompts.trends",
  },
  {
    id: "shortDrama",
    labelKey: "chat.capabilities.shortDrama",
    promptKey: "chat.capabilityPrompts.shortDrama",
  },
  {
    id: "podcast",
    labelKey: "chat.capabilities.podcast",
    promptKey: "chat.capabilityPrompts.podcast",
  },
  {
    id: "music",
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
