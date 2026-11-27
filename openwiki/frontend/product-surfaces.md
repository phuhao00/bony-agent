---
type: product-surface
title: 前端产品入口
description: Next.js 侧栏、Labs 和主对话现在通向哪些页面，以及 Claude Code、OpenClaw 和 Hermes 已不在产品入口里。
tags: [frontend, nextjs, navigation, chat]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-26T08:04:26.052Z
sources:
  - id: openwiki-source-34e150bbd51bf69e3460b12b
    resource: repo://web/app/api/agent/chat/stream/route.ts
  - id: openwiki-source-b2971b09a2685d114cc7c76d
    resource: repo://web/app/components/Sidebar.tsx
  - id: openwiki-source-b3cc746913eae05df4666245
    resource: repo://web/app/labs/page.tsx
  - id: openwiki-source-1ddcf87deadae670da72b991
    resource: repo://web/app/page.tsx
  - id: openwiki-source-ee199698e2f27ea1cb1dee10
    resource: repo://web/app/settings/capabilities/page.tsx
generated: { by: "cursor", at: "2026-11-26T08:04:26.052Z" }
---

<!-- openwiki: broken internal link [/openwiki/runtime/llm-providers.md] link "/openwiki/runtime/llm-providers.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
浏览器产品的壳在 `web/app/layout.tsx`：认证、偏好和聊天会话包住 `AppShell`。侧栏决定顶层去哪，主页 `/` 的默认对话走后端 Agent 流。设置页里的供应商卡片可以选本机 FreeLLMAPI，模型路由见 [模型供应商与 FreeLLMAPI](/openwiki/runtime/llm-providers.md)。

## 侧栏还留着什么

`Sidebar.tsx` 的顶层导航是五组，没有 Claude Code、OpenClaw 或 Hermes：

| id | 路径 | 还高亮的子路径 |
| --- | --- | --- |
| chat | `/` | 无 |
| companion | `/companion` | 无 |
| workbench | `/workbench` | 创作、播客、媒体、短剧、音乐、流水线、定时发布、平台、财经、AI 资讯、热点、知识库、审核、历史、创意软件 |
| labs | `/labs` | 客服、Computer Use、系统助手、桌面操作、程序员、产品、法务、广告、商务、采购、游戏美术、游戏策划、Lark CLI、餐费 |
| workflows | `/workflows` | `/workflows` |

设置项是能力、My Computer、My Context、聊天平台和个性化。用户管理只对管理员显示。文案键来自 `web/messages/zh.json`，侧栏本身不写死中文标题。

## Labs 页

`/labs` 的卡片比侧栏的 `ownedPaths` 少一格：没有餐费入口。分组是：

- 助手：客服、产品经理、法务、广告、商务合作、采购、游戏美术、游戏策划
- 自动化：Computer Use、系统助手、桌面操作
- 开发：程序员
- 实验：Lark CLI

页面上没有 `/claude-code`、`/openclaw`、`/hermes-agent`。工作区里这些目录以及 `web/app/api/claude-code`、`web/app/api/hermes`、`web/app/api/lobster` 已经不存在。全库 `web` 下的 TypeScript 里，唯一还出现 “OpenClaw” 的地方是 AI 资讯调研输入框的示例占位，不是导航。

## 主对话走哪条 API

空对话由 `ChatEmptyHero` 提供图片、脚本和规划三类提示。`page.tsx` 的主路径 `processChat` 把历史、`mode: "multi"`、搜索/记忆/知识库偏好和工作区上下文 POST 到 `/api/agent/chat/stream`。

这条 Next 路由不自己跑模型。它把 JSON 原样转到后端 `POST /agent/chat/stream`（`maxDuration` 800 秒）。后端若返回 404，再改打 `POST /multi-agent/stream`。缺消息且没有 `input` 时返回 400。Labs 里的 `AssistantComposer` 也打同一条流。

另一条 `/api/chat` 仍在。主页只在「带图片附件、并且判定为生成类意图」时改走它：先上传参考图，再让这条路由用 AI SDK 调图片、视频、搜索和发布等工具。`AICompletion` 也会直接请求 `/api/chat`。这条路由向 `BACKEND_URL`（默认 `http://localhost:8000`）的 `/config/provider` 取当前供应商；取不到时才退回环境变量里的 OpenRouter 配置。

## 设置里的 FreeLLM 卡片

能力页的供应商展示表包含 `freellm`。卡片文案写的是本机免费转发、`/v1`、无需登录，并点名 `gpt-oss-120b` 和 `FREELLM_API_KEY`。这是设置 UI 的说明，真正的 base URL 和默认模型以后端 `llm_provider` 为准。

## 不变量

- 顶层导航和 Labs 卡片都不再链到已删除的三个产品页。
- 主对话的多 Agent 流经 `/api/agent/chat/stream` 进 FastAPI；`/api/chat` 是带工具的旁路，不是侧栏上的另一个产品。
- 侧栏把 `/meal` 算进 Labs 的高亮范围，但 Labs 卡片列表本身没有餐费。
