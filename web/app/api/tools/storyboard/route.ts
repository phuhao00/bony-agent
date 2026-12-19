import { NextRequest, NextResponse } from "next/server";

const BACKEND_URL = process.env.BACKEND_URL || "http://localhost:8000";

/**
 * 生成单张故事板图片：只走后端 /tools/image，前端不直连任何媒体供应商。
 */
export async function POST(req: NextRequest) {
  try {
    const body = await req.json();
    const { prompt, frameId } = body;

    if (!prompt) {
      return NextResponse.json(
        { error: "缺少图片描述", frameId },
        { status: 400 },
      );
    }

    const backendResponse = await fetch(`${BACKEND_URL}/tools/image`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt }),
      signal: AbortSignal.timeout(60000),
    });
    if (!backendResponse.ok) {
      const detail = await backendResponse.text();
      return NextResponse.json(
        { error: detail || `图片生成失败: ${backendResponse.status}`, frameId },
        { status: backendResponse.status },
      );
    }

    const data = await backendResponse.json();
    const result = String(data.result || "");
    const imageUrl = extractImageUrl(result);
    // 没有图片时一律按失败返回，不显示「已生成」。
    return NextResponse.json({
      frameId,
      imageUrl,
      result,
      error: imageUrl ? undefined : result || "未生成图片",
    });
  } catch (error: any) {
    console.error("Storyboard image generation error:", error);
    return NextResponse.json(
      { error: error.message, result: `生成失败: ${error.message}` },
      { status: 500 },
    );
  }
}

/**
 * 从结果文本中提取图片 URL
 * 与 main.py _extract_video_url_from_result 逻辑保持一致
 */
function extractImageUrl(resultText: string): string | null {
  if (!resultText) return null;

  // 1. 优先: **直接显示:** /abs/path/storage/outputs/<filename>
  //    result 中有 Markdown 加粗标记，用 [^/\n]* 跳过冒号和 ** 等非路径字符
  const directMatch = resultText.match(/直接显示[^/\n]*(\/[^\s]+)/);
  if (directMatch) {
    const absPath = directMatch[1].trim();
    const filename = absPath.split(/[/\\]/).pop();
    if (filename) {
      return `/api/media/${filename}`;
    }
  }

  // 2. 匹配 storage/outputs/<任意文件名>.<图片扩展名>（不限于 UUID）
  const localMatch = resultText.match(
    /storage[/\\]outputs[/\\]([\w\-]+\.(jpg|png|jpeg|gif|webp))/i,
  );
  if (localMatch) {
    return `/api/media/${localMatch[1]}`;
  }

  // 3. 匹配远程 CDN URL
  const urlMatch = resultText.match(
    /https?:\/\/[^\s\n\]"]+\.(jpg|png|jpeg|webp|gif)(\?[^\s\n\]"]*)?/i,
  );
  if (urlMatch) {
    return urlMatch[0];
  }

  return null;
}
