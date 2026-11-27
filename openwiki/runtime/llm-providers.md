---
type: integration
title: 模型供应商与 FreeLLMAPI
description: LLM_PROVIDER 如何选择供应商；当前本机配置是 freellm 与 gpt-oss-120b，FreeLLMAPI 只做 127.0.0.1:3001 的免登录转发。
tags: [llm, freellm, providers, gpt-oss]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-26T08:04:26.052Z
sources:
  - id: openwiki-source-5e744c545901633371756d30
    resource: repo://backend/.env
  - id: openwiki-source-8999fd1e3c1a7be3f902f940
    resource: repo://backend/.env.example
  - id: openwiki-source-96500f18341c085c7c68ded9
    resource: repo://backend/core/dsh_runtime.py
  - id: openwiki-source-e8938d5230eaf35af609d1bc
    resource: repo://backend/core/llm_provider.py
  - id: openwiki-source-91b6144b5c08b1440f275605
    resource: repo://scripts/start_freellmapi.sh
  - id: openwiki-source-6908b4f47b7ecb2283f15cc2
    resource: repo://tests/test_dsh_runtime.py
  - id: openwiki-source-72369019b957ed7c7f3aaeb0
    resource: repo://vendor/freellmapi/server/src/app.ts
  - id: openwiki-source-305bc578db84532f01d9aa78
    resource: repo://vendor/freellmapi/server/src/lib/config.ts
generated: { by: "cursor", at: "2026-11-26T08:04:26.052Z" }
---

<!-- openwiki: broken internal link [/openwiki/runtime/deepseek-harness.md] link "/openwiki/runtime/deepseek-harness.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
<!-- openwiki: broken internal link [/openwiki/operations/local-development.md] link "/openwiki/operations/local-development.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
聊天走哪家模型由 `LLM_PROVIDER` 和 `LLM_MODEL` 决定，再由 DeepSeek Harness 的 provider 补丁带上 base URL 和密钥环境变量名。运行时选择见 [DeepSeek Harness 运行时](/openwiki/runtime/deepseek-harness.md)。启动转发的脚本见 [本地开发与运行](/openwiki/operations/local-development.md)。

## 两套默认值

代码在没设 `LLM_PROVIDER` 时用 `alibaba`。阿里这条的 `default_model` 是 `qwen-max`，密钥变量是 `ALIBABA_API_KEY` 或 `DASHSCOPE_API_KEY`。`backend/.env.example` 写的也是 `LLM_PROVIDER=alibaba` 和 `LLM_MODEL=qwen-max`。

`freellm` 是另一条配置，不是这个示例默认值。它的 `default_model` 是 `gpt-oss-120b`，可选列表还包括 `gpt-oss-20b`、`Qwen3.8-27B`、`Mistral-Small-3.2-24B-Instruct-2506` 以及 `auto`、`auto:fast`、`auto:cheap`。base URL 来自 `FREELLM_BASE_URL`，未设置时是 `http://127.0.0.1:3001/v1/`。密钥变量名是 `FREELLM_API_KEY`。未知的 `LLM_PROVIDER` 会回退到 `alibaba` 并打警告。

`get_current_model()` 优先用非空的 `LLM_MODEL`，否则用当前供应商的 `default_model`。因此即便选了 freellm 但没写 `LLM_MODEL`，模型 id 仍是 `gpt-oss-120b`。

当前仓库的 `backend/.env` 明确写成 `AI_RUNTIME=dsh`、`LLM_PROVIDER=freellm`、`LLM_MODEL=gpt-oss-120b`。这三行不是示例文件里的阿里默认值。页面不记录密钥。

模块文档列出的供应商还有智谱、Google、DeepSeek、字节、即梦和 OpenAI。它们的密钥只通过各自的环境变量名进入 DSH 补丁、embedding 或视觉 HTTP，不写进补丁正文。`LLM_PROVIDER=deepseek` 时补丁是空的，走官方适配器。`freellm` 会写成 `bony-freellm` 路由。测试 `test_provider_patch_freellm_reuses_llm_pi_ai` 在未设置 `FREELLM_BASE_URL`、模型为 `gpt-oss-120b` 时，要求补丁同时包含 `http://127.0.0.1:3001/v1` 和这个模型 id，并且插件 id 仍是 `llm-pi-ai`。

设置页卡片把 freellm 描述成无需登录的本机 `/v1` 转发，并点名 `gpt-oss-120b`。这和供应商表一致。

## 本机转发进程

`vendor/freellmapi` 是上游项目的裁剪副本。README 写明只保留免费上游 token 的 OpenAI 兼容转发：`/v1/chat/completions`、模型路由和冷却。数据在 `storage/temp/freellmapi`，不入库。

`parseDashboardEnabled` 在 `FREELLMAPI_SERVE_DASHBOARD` 未设置时返回假，只有 `1`、`true`、`yes` 才打开。`serveStaticAssets` 跟这个开关走。启动脚本把它设为 `0`，并监听 `127.0.0.1`，端口默认 3001。仪表板关闭时：

- 不挂载 `/api/auth`（登录和初始化）
- 不提供仪表板静态页
- `/v1` 仍由统一密钥鉴权，不走仪表板会话

`/api/keys` 等管理路由在源码里仍包着 `requireAuth`。没有登录路由、也没有静态后台时，这些路由没有可用的仪表板会话入口。`/api/ping` 不鉴权。

`scripts/start_freellmapi.sh` 在缺构建产物、`storage/temp/freellmapi/.env` 或 `freeapi.db` 时退出，不生成密钥，也不杀其它进程。`start_local.sh` 会 `pkill node`，因此会把已经跑着的转发停掉。

## 和对话的关系

`get_chat_llm` 在非 legacy 时不按供应商 new 一个 ChatOpenAI，而是 `DshChatModel`。供应商表只负责补丁里的 base URL、模型列表和密钥变量名。切到 `AI_RUNTIME=legacy` 后，同一个 `get_provider_config()` 才直接交给 ChatOpenAI。错误类型 `LLMAccessError` 的 `safe_message` 约定不含密钥。
