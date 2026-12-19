import { NextRequest, NextResponse } from "next/server";
import { generateTextOnly } from "@/lib/server/text-generate";

export interface StoryboardScript {
  title: string;
  theme: string;
  frames: {
    id: string;
    prompt: string;
    description: string;
    duration: number;
  }[];
}

export async function POST(req: NextRequest) {
  try {
    const body = await req.json();
    const { topic, frameCount = 4, style = "电影感" } = body;
    if (!topic) {
      return NextResponse.json({ error: "缺少主题描述" }, { status: 400 });
    }

    const systemPrompt = `你是一个专业的视频分镜脚本设计师。请根据用户的主题，生成一个完整的故事板分镜脚本。
每帧对应不同的叙事节拍，画面主体不能相同。视觉风格：${style}。
严格按 JSON 返回，不要 Markdown：
{"title":"...","theme":"${style}","frames":[{"id":"frame_1","description":"...","prompt":"...","duration":3}]}`;

    const userPrompt = `请围绕以下主题创作一个完整故事，拆解为 ${frameCount} 个分镜画面，风格为 ${style}。
主题：${topic}`;

    const aiContent = await generateTextOnly(
      [
        { role: "system", content: systemPrompt },
        { role: "user", content: userPrompt },
      ],
      { temperature: 0.7 },
    );

    let script: StoryboardScript | null = null;
    const jsonMatch = aiContent.match(/\{[\s\S]*"frames"[\s\S]*\}/);
    if (jsonMatch) {
      script = JSON.parse(jsonMatch[0]) as StoryboardScript;
      if (script?.frames) {
        script.frames = script.frames.map((frame, index) => {
          const desc = frame.description || `场景 ${index + 1}`;
          return {
            id: frame.id || `frame_${index + 1}`,
            prompt: frame.prompt || desc,
            description: desc,
            duration: frame.duration || 3,
          };
        });
      }
    }
    if (!script?.frames?.length) {
      return NextResponse.json({ error: "分镜脚本没有生成" }, { status: 502 });
    }
    return NextResponse.json({ script, rawResult: aiContent });
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : "分镜生成失败";
    return NextResponse.json({ error: message }, { status: 500 });
  }
}
