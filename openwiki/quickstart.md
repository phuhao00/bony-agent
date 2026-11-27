---
type: overview
title: 快速上手
description: 这个仓库是什么、默认怎么跑模型，以及按任务该读哪一页。
tags: [quickstart, overview, navigation]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-26T08:04:26.052Z
sources:
  - id: openwiki-source-5e744c545901633371756d30
    resource: repo://backend/.env
  - id: openwiki-source-96500f18341c085c7c68ded9
    resource: repo://backend/core/dsh_runtime.py
  - id: openwiki-source-e8938d5230eaf35af609d1bc
    resource: repo://backend/core/llm_provider.py
  - id: openwiki-source-6908b4f47b7ecb2283f15cc2
    resource: repo://tests/test_dsh_runtime.py
  - id: openwiki-source-34e150bbd51bf69e3460b12b
    resource: repo://web/app/api/agent/chat/stream/route.ts
  - id: openwiki-source-b2971b09a2685d114cc7c76d
    resource: repo://web/app/components/Sidebar.tsx
  - id: openwiki-source-b3cc746913eae05df4666245
    resource: repo://web/app/labs/page.tsx
  - id: openwiki-source-1ddcf87deadae670da72b991
    resource: repo://web/app/page.tsx
generated: { by: "cursor", at: "2026-11-26T08:04:26.052Z" }
---

Bony 是一个内容生产与分发仓库：Next.js 页面在 3000，FastAPI 在 8000，Agent 通过工具生成文案、图片、视频和音频，再经连接器发布。浏览器标题是「Boni · 波尼」。产品入口不再包含 Claude Code、OpenClaw/lobster 或 Hermes。

## 现在默认怎么思考

`AI_RUNTIME` 未设置时是 `dsh`。一次性补全用 DeepSeek Harness 的 `sdk-minimal`，Agent 回合用带 MCP 工具的 `sdk`。只有把 `AI_RUNTIME` 设成 `legacy` 才回到 ChatOpenAI 和 LangGraph ReAct。构建 Harness 失败不会悄悄改回旧路径。

供应商由 `LLM_PROVIDER` 决定。代码在变量缺失时用阿里通义，默认模型 `qwen-max`。`freellm` 指向本机 `http://127.0.0.1:3001/v1/`，该供应商的默认模型是 `gpt-oss-120b`。当前 `backend/.env` 选择的就是 freellm 和这个模型；`backend/.env.example` 仍是阿里示例。转发进程用 `scripts/start_freellmapi.sh` 单独启动，仪表板默认关闭。不要把密钥写进页面或提交。

## 按任务读哪一页

| 你要弄清的事 | 页面 |
| --- | --- |
<!-- openwiki: broken internal link [/openwiki/architecture/system-map.md] link "/openwiki/architecture/system-map.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| 进程、端口和可选的 OCR / Rust / Go | [系统分层与入口](/openwiki/architecture/system-map.md) |
<!-- openwiki: broken internal link [/openwiki/runtime/deepseek-harness.md] link "/openwiki/runtime/deepseek-harness.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| dsh、legacy、MCP 36850 | [DeepSeek Harness 运行时](/openwiki/runtime/deepseek-harness.md) |
<!-- openwiki: broken internal link [/openwiki/runtime/llm-providers.md] link "/openwiki/runtime/llm-providers.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| 供应商、gpt-oss-120b、本机转发 | [模型供应商与 FreeLLMAPI](/openwiki/runtime/llm-providers.md) |
<!-- openwiki: broken internal link [/openwiki/agents/routing-and-chat.md] link "/openwiki/agents/routing-and-chat.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| 对话如何选中某个 Agent | [Agent 注册、路由与对话](/openwiki/agents/routing-and-chat.md) |
<!-- openwiki: broken internal link [/openwiki/media/generation-pipeline.md] link "/openwiki/media/generation-pipeline.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| 图片落到 `storage/outputs`，八步流水线只记状态 | [媒体生成与流水线](/openwiki/media/generation-pipeline.md) |
<!-- openwiki: broken internal link [/openwiki/publishing/connectors-and-scheduler.md] link "/openwiki/publishing/connectors-and-scheduler.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| 连接器凭证与定时发布 | [平台发布与定时任务](/openwiki/publishing/connectors-and-scheduler.md) |
<!-- openwiki: broken internal link [/openwiki/knowledge/rag-memory-evolution.md] link "/openwiki/knowledge/rag-memory-evolution.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| RAG、记忆、偏好信号 | [知识库、记忆与进化](/openwiki/knowledge/rag-memory-evolution.md) |
<!-- openwiki: broken internal link [/openwiki/desktop/local-automation.md] link "/openwiki/desktop/local-automation.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| 浏览器自动化、桌面和审批 | [本机自动化与审批](/openwiki/desktop/local-automation.md) |
<!-- openwiki: broken internal link [/openwiki/labs/vertical-assistants.md] link "/openwiki/labs/vertical-assistants.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Labs 卡片和助手目录为何不完全一样 | [专业助手 Labs](/openwiki/labs/vertical-assistants.md) |
<!-- openwiki: broken internal link [/openwiki/frontend/product-surfaces.md] link "/openwiki/frontend/product-surfaces.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| 侧栏还留着哪些入口 | [前端产品入口](/openwiki/frontend/product-surfaces.md) |
<!-- openwiki: broken internal link [/openwiki/operations/local-development.md] link "/openwiki/operations/local-development.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| `start_local.sh` 会杀掉 node，FreeLLM 要单独拉起 | [本地开发与运行](/openwiki/operations/local-development.md) |
<!-- openwiki: broken internal link [/openwiki/testing/runtime-and-routing.md] link "/openwiki/testing/runtime-and-routing.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| 哪些行为有测试锁住 | [运行时与路由测试](/openwiki/testing/runtime-and-routing.md) |

## 本地看一眼是否活着

FastAPI 健康检查是 `GET /health`，响应里有 `ai_runtime`。二进制不存在时进程仍可以起来，但 Harness 探针的 `ok` 会是假。前端开发服务器把 `/api/backend` 转到 `127.0.0.1:8000`。主对话再经 `/api/agent/chat/stream` 进入 `POST /agent/chat/stream`。

生成物在 `storage/outputs`，上传在 `storage/uploads`，Harness 家目录默认 `storage/dsh-home`，FreeLLM 数据在 `storage/temp/freellmapi`。这些目录不是源码。
