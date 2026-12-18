import labels from "@/lib/tool-activity.json";

type ActivityEntry = { call: string; result: string };

const TABLE = labels as Record<string, ActivityEntry>;

const MEDIA_WAITING: Record<string, string> = {
  poster: "chat.toolActivity.generateImage",
  imageHd: "chat.toolActivity.generateImage",
  imageSr: "chat.toolActivity.generateImage",
  imageEdit: "chat.toolActivity.editImage",
  video: "chat.toolActivity.generateVideo",
  longVideo: "chat.toolActivity.generateVideo",
  remix: "chat.toolActivity.remix",
  opencut: "chat.toolActivity.remix",
};

export function bareToolName(raw: string): string {
  const name = raw.trim();
  const prefix = "mcp__bony__";
  if (name.startsWith(prefix)) return name.slice(prefix.length);
  const parts = name.split("__");
  if (parts.length >= 3 && parts[0] === "mcp") return parts.slice(2).join("__");
  return name;
}

const IMAGE_TOOLS = new Set(["generate_image", "edit_image", "seedance_enhance_image"]);
const VIDEO_TOOLS = new Set([
  "generate_video",
  "generate_video_from_image",
  "produce_long_video",
]);

const IMAGE_URL =
  /A2UI_MEDIA:image:\S+|\/api\/media\/[^\s"'<>]+\.(?:png|jpe?g|gif|webp)|storage[/\\]outputs[/\\][^\s"'<>]+\.(?:png|jpe?g|gif|webp)|https?:\/\/[^\s"'<>]+\.(?:png|jpe?g|gif|webp)/i;
const VIDEO_URL =
  /A2UI_MEDIA:video:\S+|\/api\/media\/[^\s"'<>]+\.(?:mp4|webm|mov|avi)|storage[/\\]outputs[/\\][^\s"'<>]+\.(?:mp4|webm|mov|avi)|https?:\/\/[^\s"'<>]+\.(?:mp4|webm|mov|avi)/i;
const MEDIA_FAILURE =
  /出图失败|出视频失败|修图失败|高清或超分失败|长视频失败|没有图像或视频模型|没有生成图片|没有生成视频|HTTP 401|身份验证失败|密钥被供应商拒绝|密钥未配置/;

/** An image or video chip is success only when the reply actually has that file. */
export function mediaResultDelivered(rawTool: string, content: string): boolean {
  const bare = bareToolName(rawTool);
  const text = content || "";
  if (MEDIA_FAILURE.test(text)) return false;
  if (IMAGE_TOOLS.has(bare)) return IMAGE_URL.test(text);
  if (VIDEO_TOOLS.has(bare)) return VIDEO_URL.test(text);
  return true;
}

function failedMediaKey(bare: string): string {
  if (VIDEO_TOOLS.has(bare)) return "chat.toolActivity.generateVideoFailed";
  if (bare === "edit_image" || bare === "seedance_enhance_image") {
    return "chat.toolActivity.editImageFailed";
  }
  return "chat.toolActivity.generateImageFailed";
}

export function toolActivityKey(
  raw: string,
  phase: "call" | "result",
  content = "",
): string {
  const bare = bareToolName(raw);
  if (
    phase === "result" &&
    (IMAGE_TOOLS.has(bare) || VIDEO_TOOLS.has(bare)) &&
    !mediaResultDelivered(bare, content)
  ) {
    return failedMediaKey(bare);
  }
  const entry = TABLE[bare];
  if (entry) return phase === "result" ? entry.result : entry.call;
  return phase === "result" ? "chat.toolActivity.genericDone" : "chat.toolActivity.generic";
}

export function waitingActivity(
  capabilityId: string | null | undefined,
): { key: string; withName: boolean } {
  if (!capabilityId) return { key: "chat.waitingUnderstand", withName: false };
  const media = MEDIA_WAITING[capabilityId];
  if (media) return { key: media, withName: false };
  return { key: "chat.waitingUsing", withName: true };
}

/** Short tool failures stay in the transcript. Drop hints to browse the repo. */
export function userVisibleToolFailure(content: string): string {
  let text = content.trim();
  if (!text || text.length > 500) return "";
  if (text.includes("A2UI_MEDIA:") || text.includes("/api/media/")) return "";
  text = text
    .replace(/Call bony_list_tools first\.?/gi, "")
    .replace(/Do not search the repository[^.]*\.?/gi, "")
    .replace(/search the repository/gi, "")
    .replace(/翻仓库/g, "")
    .replace(/mcp__bony__/g, "")
    .replace(/\s{2,}/g, " ")
    .trim();
  const lower = text.toLowerCase();
  const failed =
    lower.includes("unknown tool") ||
    lower.startsWith("error:") ||
    text.includes("未配置") ||
    text.includes("密钥") ||
    lower.includes("api key");
  return failed ? text : "";
}
