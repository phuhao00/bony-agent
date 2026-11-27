---
type: architecture
title: 系统分层与入口
description: FastAPI、Next.js、Agent 工具层、本地存储，以及可选的 OCR、Rust 解析和 Go 目录服务各自负责什么、如何降级。
tags: [architecture, fastapi, nextjs, grpc, storage]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-26T08:04:26.052Z
sources:
  - id: openwiki-source-0d3a919dec22c47f09f24689
    resource: repo://backend_massive_concurrent/cmd/server/main.go
  - id: openwiki-source-c98f6cc785b835ffdfba0afb
    resource: repo://backend_safety/src/main.rs
  - id: openwiki-source-363904ab8c78af2205603e1d
    resource: repo://backend/core/super_agent_api.py
  - id: openwiki-source-fcffbe3e28749eaf9a39557c
    resource: repo://backend/main.py
  - id: openwiki-source-f0887e218698a952d059f868
    resource: repo://backend/services/grpc_client.py
  - id: openwiki-source-0b96eaec8f38966db93d210b
    resource: repo://web/app/layout.tsx
  - id: openwiki-source-e7eca8f7f239774980d634af
    resource: repo://web/next.config.ts
generated: { by: "cursor", at: "2026-11-26T08:04:26.052Z" }
---

<!-- openwiki: broken internal link [/openwiki/agents/routing-and-chat.md] link "/openwiki/agents/routing-and-chat.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
<!-- openwiki: broken internal link [/openwiki/runtime/deepseek-harness.md] link "/openwiki/runtime/deepseek-harness.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
浏览器里的产品是 Next.js，HTTP API 和 Agent 编排在 FastAPI 进程里。图片、视频和发布由同一进程里的 Python 工具完成。OCR、文档/视频解析和目录检索是可选的独立 gRPC 进程，连不上时主流程继续。对话怎么选 Agent 见 [Agent 注册、路由与对话](/openwiki/agents/routing-and-chat.md)；默认模型运行时见 [DeepSeek Harness 运行时](/openwiki/runtime/deepseek-harness.md)。

## 浏览器入口

`web/app/layout.tsx` 是 App Router 根布局。页面包在认证、偏好和聊天会话三个 Provider 里，再交给 `AppShell`。站点标题是「Boni · 波尼」。

开发时，`next.config.ts` 把 `/api/backend/:path*` 重写到 `http://127.0.0.1:8000/:path*`。因此前端用这条前缀访问 FastAPI，而不是在 Next 进程里实现业务 API。`NEXT_STANDALONE=1` 时输出 standalone，并关闭图片优化，供 Electron 打包。

## FastAPI 进程

`backend/main.py` 启动时先加载 `backend/.env`，再用 `apply_project_dotenv_overrides` 让该文件里非空的 LLM 配置盖过 shell 里的同名变量。若仓库里有 `vendor/deepseek-harness-sdk`，把它插到 `sys.path` 前面。Playwright 浏览器目录默认落在仓库的 `.browsers`；ffmpeg / ffprobe 缺失时，尝试把二进制或垫片放到 `storage/bin` 并加入 PATH。这些准备失败不会阻止进程起来。

应用对象是 `FastAPI(title="Media Generation Agent API")`。CORS 来源由 `get_cors_origins()` 决定。作为独立路由挂上的模块是：

- 认证与用户：`auth_router`、`users_router`
- 知识库：`knowledge_router`
- 客服：`customer_service_router`
- 飞书 / Discord 聊天桥：`chat_platform_router`
- 素材元数据：`media_assets`

其余大量端点直接写在 `main.py` 上，包括对话、能力、任务、媒体流水线和定时任务。`storage/outputs` 挂到 `/media`，`storage/uploads` 挂到 `/uploads`，目录不存在会先创建。

当前这份 `main.py` 没有挂载 Claude Code、OpenClaw/lobster 或 Hermes 的产品路由。

## 启动时做什么

`startup` 事件的顺序是：校验 JWT 密钥、初始化认证库，然后尝试拉起 Bony Tools MCP 并 `ensure_dsh_ready()`。Harness 准备失败只记警告，不中断启动。接着启动调度器、恢复 My Computer 未完成索引、刷新餐费提醒、后台拉起原生桌面 sidecar、启动 Figma 插件桥、恢复托管 MCP preset。然后建立 checkpointer、清图缓存并预热多 Agent 图；这一步失败同样只记警告。最后异步初始化平台连接器、准备会话库，并在 Discord 适配器启用时挂上 Gateway。

因此主 API 可以在 DeepSeek Harness、桌面 sidecar 或某个外部桥失败时仍然监听。那些能力要等对应组件就绪后才可用。

## Agent 与工具

Agent 工厂在同一次导入里登记进 `AgentRegistry`，编排图在启动预热时编译。工具是进程内的 Python 函数，由 Agent 回合调用，不是单独的网络服务。媒体生成结果写入 `storage/outputs`，再由 `/media` 提供给浏览器。审批、任务和能力查询集中在 `core/super_agent_api.py`：它把 capability 注册表、`task_manager` 和 `approval_service` 收成 API 响应。Computer Use 任务只有在最近一次审批 id 与已批准 id 一致时才能取出恢复载荷。

## 可选 gRPC 进程

`backend/services/grpc_client.py` 懒加载 insecure channel，默认地址是：

| 客户端 | 默认地址 | 环境变量 | 进程 |
| --- | --- | --- | --- |
| OCR | `localhost:50051` | `OCR_SERVICE_ADDR` | `services/ocr/server.py`，端口 `OCR_PORT` |
| 文档、视频、工作流状态 | `localhost:50052` | `PARSER_SERVICE_ADDR` | Rust `backend_safety`，端口 `PARSER_PORT` |
| 目录、工作流调度 | `localhost:50053` | `DIRECTORY_SERVICE_ADDR` | Go `backend_massive_concurrent`，端口 `DIRECTORY_PORT` |

就绪检查有约 30 秒缓存（`GRPC_READY_CACHE_TTL`）。服务没起来、超时，或生成的 stub 没装上时，对应 `get_*_stub()` 返回 `None` 并打警告。消息大小默认 50 MB（`GRPC_MAX_MESSAGE_MB`）。

Rust 入口同时注册 Document、Video 和 WorkflowState 三个服务，工作流状态存在 `STORAGE_BASE`（默认 `../../storage`）。Go 入口同时注册 Directory 和 WorkflowScheduler，并发步骤上限默认 8（`WORKFLOW_MAX_CONCURRENT`）。FastAPI 不负责拉起这两个进程；本地脚本可以选择启动它们，但主对话和媒体 API 不依赖它们已经在听。

## 边界

- 浏览器不直连 gRPC。它只通过 Next 重写或自己的 route handler 访问 FastAPI。
- 生成文件和上传文件的 HTTP 路径分别是 `/media` 和 `/uploads`，磁盘根都在仓库 `storage/` 下。
- 可选解析服务不可用时，调用方拿到 `None`，而不是让整个 API 进程退出。
- Harness、调度器、sidecar、Figma 桥和多 Agent 预热彼此独立失败；只有 JWT 校验和认证库初始化在启动函数前段，没有被包进同一条「失败即跳过」分支。
