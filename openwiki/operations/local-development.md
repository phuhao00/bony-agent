---
type: operations
title: 本地开发与运行
description: 本地端口、解释器选择、一键脚本会杀掉哪些进程，以及 FreeLLMAPI 为什么要单独启动。
tags: [operations, local-dev, ports, freellmapi]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-26T08:04:26.052Z
sources:
  - id: openwiki-source-8999fd1e3c1a7be3f902f940
    resource: repo://backend/.env.example
  - id: openwiki-source-91b6144b5c08b1440f275605
    resource: repo://scripts/start_freellmapi.sh
  - id: openwiki-source-92a8bed296068380c3ab9632
    resource: repo://scripts/start_media_mcp.sh
  - id: openwiki-source-3f1abceccc2d6fbbaa849868
    resource: repo://start_local.sh
generated: { by: "cursor", at: "2026-11-26T08:04:26.052Z" }
---

<!-- openwiki: broken internal link [/openwiki/runtime/deepseek-harness.md] link "/openwiki/runtime/deepseek-harness.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
<!-- openwiki: broken internal link [/openwiki/runtime/llm-providers.md] link "/openwiki/runtime/llm-providers.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
日常 API 在本机 8000，页面在 3000。DeepSeek Harness 用的工具 MCP 在 36850。免费模型转发不在这组进程里，要单独用 `scripts/start_freellmapi.sh` 听 127.0.0.1:3001。运行时开关见 [DeepSeek Harness 运行时](/openwiki/runtime/deepseek-harness.md) 和 [模型供应商与 FreeLLMAPI](/openwiki/runtime/llm-providers.md)。

## 一键脚本实际做什么

`start_local.sh` 在仓库根目录执行，日志追加到 `logs/start.log`。它声明不使用系统 `/tmp`。

清理阶段很宽：向 8000、8001、3000、1420、50051、50052、50053 上的进程发 `kill -9`，然后 `pkill -9` 掉 `node`、`python3`、`parser-service`、`directory-service` 以及 bony/media MCP 进程。因此它会停掉已经在跑的 FreeLLMAPI（那是 node 进程），即使 FreeLLM 的端口 3001 不在这份端口清单里。`backend/.env.example` 写明不要用这个脚本来拉起转发。

解释器按文件存在与否选择，脚本本身不创建虚拟环境：

1. `backend/.venv/bin/python3`
2. 仓库根 `.venv/bin/python3`
3. 仓库根 `venv/bin/python3`

三个都不存在就退出，并提示先运行 `./backend/setup_venv.sh`。随后用该解释器在 `backend/` 里执行 `uvicorn main:app --host 0.0.0.0 --port 8000 --reload`，日志是 `logs/agent.log`。它最多等 45 秒看 `http://127.0.0.1:8000/health`；超时仍继续后面的服务。

接着 source `scripts/start_media_mcp.sh`。`START_MEDIA_MCP` 不是 `1` 时跳过。默认端口 `BONY_TOOLS_MCP_PORT` 或 `MEDIA_MCP_PORT`，否则 36850，绑定 `127.0.0.1`，模块是 `services.bony_tools_mcp_server`。端口上已有进程就复用，不再起一个。Backend 启动事件也会准备同一条 MCP，所以两边可能只有一个真正在听。

之后还有原生桌面 sidecar、OCR（50051）、Rust 解析（50052）和 Go 目录服务（50053）。某一段构建或端口失败会警告并跳过，不让整份脚本停在那里。前端在 `web/` 执行 `npm run dev -- -H 0.0.0.0`，没有 `node_modules` 时才会 `npm install`。脚本结束时打印 Backend `http://localhost:8000` 和 Frontend `http://localhost:3000`。sidecar 端口从 `storage/temp/sidecar.port` 读取。

环境变量只导出 Playwright 浏览器目录、`BACKEND_URL` 和餐费公网域名等非密钥项。注释写明 LLM 密钥只从 `backend/.env` 读，不要在脚本里 export，否则会盖过文件。

## FreeLLMAPI 单独启动

`scripts/start_freellmapi.sh` 不杀其它 node 或 python。它要求：

- `vendor/freellmapi/server/dist/index.js` 已构建
- `storage/temp/freellmapi/.env` 存在
- `storage/temp/freellmapi/data/freeapi.db` 存在

然后固定 `HOST=127.0.0.1`，`PORT` 默认 3001，`FREELLMAPI_SERVE_DASHBOARD=0`，在 `vendor/freellmapi` 里 `exec node server/dist/index.js`。数据留在 `storage/temp/freellmapi`，不进 git。缺构建产物、本地 env 或数据库时脚本直接退出，不生成密钥。

## 配置与前端命令

`backend/.env.example` 里 `AI_RUNTIME=dsh`。`LLM_PROVIDER` 示例是 `alibaba`，`LLM_MODEL` 示例是 `qwen-max`。freellm 的地址示例是 `http://127.0.0.1:3001/v1`，密钥变量名是 `FREELLM_API_KEY`，示例文件里是注释，不是可用密钥。

前端包脚本只有 `next dev`、`next build`、`next start` 和 `eslint`。业务 API 不在 `npm run dev` 里，页面通过 `BACKEND_URL` 或 `/api/backend` 重写访问 8000。

## 和存储的关系

生成媒体在 `storage/outputs`，上传在 `storage/uploads`，RAG 在 `storage/rag`，记忆在 `storage/memory`，进化信号在 `storage/evolution`。FreeLLM 的库和 sidecar 端口文件在 `storage/temp`。这些都是运行时数据；一键脚本不会清空它们。
