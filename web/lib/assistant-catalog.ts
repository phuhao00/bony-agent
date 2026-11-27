export type AssistantRiskLevel = "low" | "medium" | "high";

export type AssistantCatalogEntry = {
  toolKey: string;
  agentId: string;
  displayName: string;
  apiBase: string;
  labsHref: string;
  description: string;
  intentKeywords: string[];
  recipeCategories: string[];
  riskLevel: AssistantRiskLevel;
  requiresApproval: boolean;
};

export const ASSISTANT_CATALOG: AssistantCatalogEntry[] = [
  {
    toolKey: "imageEdit",
    agentId: "image_edit_agent",
    displayName: "图片编辑 Agent",
    apiBase: "/api/tools/image/edit",
    labsHref: "/media/image-edit",
    description: "自然语言修图、局部重绘、去水印、扩图、参考图",
    intentKeywords: [
      "图片编辑", "修图", "改图", "去水印", "局部重绘", "扩图", "参考图", "超分",
      "Logo 动画", "Logo动效", "标志动画", "标志动效", "让 Logo 动起来", "图标动画",
      "logo motion", "logo animation",
    ],
    recipeCategories: ["instruction", "inpaint", "remove", "reference", "outpaint", "upscale", "logo_motion"],
    riskLevel: "low",
    requiresApproval: false,
  },
  {
    toolKey: "opencut",
    agentId: "opencut_agent",
    displayName: "OpenCut 专业剪辑",
    apiBase: "/api/tools/video/opencut",
    labsHref: "/media/opencut",
    description: "借鉴 OpenCut 的专业视频剪辑：裁剪、变速、转场、画中画、字幕、滤镜",
    intentKeywords: [
      "opencut", "专业剪辑", "多轨道", "关键帧", "画中画", "精准裁剪", "高级转场",
      "视频变速", "视频滤镜", "音轨替换", "提取音频", "文字叠加", "拆分视频",
    ],
    recipeCategories: ["cut", "split", "merge", "speed", "overlay", "text", "filter", "audio", "project"],
    riskLevel: "low",
    requiresApproval: false,
  },
];

export const AUTO_ASSISTANT_ID = "auto";

export function getAssistantByAgentId(agentId?: string | null) {
  return ASSISTANT_CATALOG.find((entry) => entry.agentId === agentId) ?? null;
}

