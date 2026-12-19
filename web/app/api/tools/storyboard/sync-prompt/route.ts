import { NextRequest, NextResponse } from "next/server";
import { generateTextOnly } from "@/lib/server/text-generate";

export async function POST(req: NextRequest) {
  try {
    const { description } = await req.json();
    if (!description?.trim()) {
      return NextResponse.json({ error: "缺少场景描述" }, { status: 400 });
    }
    const prompt = await generateTextOnly(
      [
        {
          role: "system",
          content:
            "你是专业的 AI 图像提示词工程师。把中文场景描述转换成详细英文提示词。" +
            "忠实还原画面，补充构图、光线和机位。只输出英文提示词，不要解释。",
        },
        { role: "user", content: `中文场景描述：${description.trim()}` },
      ],
      { temperature: 0.3 },
    );
    if (!prompt) {
      return NextResponse.json({ error: "没有生成提示词" }, { status: 502 });
    }
    return NextResponse.json({ prompt });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : "提示词生成失败";
    return NextResponse.json({ error: message }, { status: 500 });
  }
}
