---
type: runtime
title: DeepSeek Harness 运行时
description: 默认 AI_RUNTIME=dsh 时，一次性补全走 sdk-minimal，Agent 回合走带 MCP 的 sdk；只有 legacy 才回到 ChatOpenAI。
tags: [runtime, deepseek-harness, mcp, llm]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-26T08:04:26.052Z
sources:
  - id: openwiki-source-1b0997f5de943968838c870b
    resource: repo://backend/core/augmented_llm.py
  - id: openwiki-source-96500f18341c085c7c68ded9
    resource: repo://backend/core/dsh_runtime.py
  - id: openwiki-source-e8938d5230eaf35af609d1bc
    resource: repo://backend/core/llm_provider.py
  - id: openwiki-source-8ce2d32436953141cb57ded3
    resource: repo://backend/services/bony_tools_mcp_server.py
  - id: openwiki-source-6908b4f47b7ecb2283f15cc2
    resource: repo://tests/test_dsh_runtime.py
generated: { by: "cursor", at: "2026-11-26T08:04:26.052Z" }
---

<!-- openwiki: broken internal link [/openwiki/runtime/llm-providers.md] link "/openwiki/runtime/llm-providers.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
<!-- openwiki: broken internal link [/openwiki/agents/routing-and-chat.md] link "/openwiki/agents/routing-and-chat.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
对话模型默认不直连供应商 SDK，而是进 DeepSeek Harness。`AI_RUNTIME` 未设置或不是 `legacy` 时，`get_chat_llm` 返回 `DshChatModel`。构建失败会把异常抛出去，不会悄悄改回 ChatOpenAI。供应商地址怎么映射见 [模型供应商与 FreeLLMAPI](/openwiki/runtime/llm-providers.md)；Chat 图何时调用它见 [Agent 注册、路由与对话](/openwiki/agents/routing-and-chat.md)。

## 两个 profile

`use_dsh()` 为真的条件只有一个：`ai_runtime()` 不是 `legacy`。默认值是 `dsh`。

| 调用 | profile | 工具 |
| --- | --- | --- |
| `run_completion` / `DshChatModel` | `sdk-minimal` | 不挂 MCP |
| `run_agent_turn` / `stream_dsh_agent_events` | `sdk` | 挂 Bony Tools MCP，且只带该 Agent 的工具名 |

`sdk-minimal` 是纯文本补全。仓库补丁 `sdk-minimal-no-shell.patch.yml` 会关掉自带的 `persistent-bash`，避免模型发出 shell 调用后以空的 `final_response` 结束。`extra_profile_patches("sdk")` 返回空列表，Agent profile 不套这张补丁。

系统提示在补全里拼成 `[System]` / `[User]`，在 Agent 回合里拼成 `[System Instructions]` / `[User Task]`。`DshChatModel.messages_to_prompt` 把多模态内容里的 text 部分抽出来；图片块不会转给 Harness。

进程内 `DshHarnessPool` 按 profile 复用 harness。供应商、模型或工具允许列表变了才会换实例。`shutdown_dsh_runtime` 关掉全部。

## 二进制、家目录和 MCP

`DSH_HOME` 默认是 `storage/dsh-home`。二进制先看 `DSH_BIN`，否则用 `deepseek_harness_runtime.bundled_runtime_path()`。两边都没有时 `describe_dsh_binary` 返回 `exists: false`，不下载。

`ensure_dsh_ready()` 在启动时调用。legacy 模式直接 `ok: true`。dsh 模式会导入 `deepseek_harness`、写 provider 补丁和 MCP 补丁，再看二进制是否存在。缺 SDK 或二进制时 `ok` 为假并带上 error，但 FastAPI 的 startup 只记警告，进程继续听端口。导入失败的异常文本会提示把 `AI_RUNTIME` 设为 `legacy`。

工具桥是 `services.bony_tools_mcp_server`，Streamable HTTP，默认 `127.0.0.1:36850`（`BONY_TOOLS_MCP_PORT`，兼容旧名 `MEDIA_MCP_PORT`）。`ensure_bony_tools_mcp_server` 发现端口已开就复用；否则用仓库 `venv/bin/python`，没有则用当前解释器，日志在 `logs/bony_mcp.log`，最多等 45 秒。`write_mcp_patch` 把补丁模板里的 URL 换成当前端口，并可带 `allow` 查询参数。允许列表是工具名的 sha256 前 16 位，写在 `DSH_HOME/tool-allow/{id}.txt`。sdk 在进程启动时 eager 加载 MCP，所以不同 Agent 用不同 id，避免一个进程看到全部工具。

非 deepseek 供应商会写成 llm-pi-ai 补丁：`sdk-minimal` 用 `insert` 塞进插件，`sdk` 只覆盖已有 `llm-pi-ai` 的 config。自定义插件 id 会被运行时跳过，所以补丁必须沿用 `llm-pi-ai`。`LLM_PROVIDER=deepseek` 时写一份空补丁，走官方适配器，密钥仍来自环境变量名而不是补丁正文。

## legacy 回退

`get_chat_llm` 仅当 `AI_RUNTIME` 去掉空白后等于 `legacy` 时构造 `ChatOpenAI`。`_use_legacy_react` 同样只在这时为真，编排节点才编译 LangGraph ReAct。ReAct 分支里会把环境变量再写成 `legacy` 后取模型，避免在这条路径里又拿到 `DshChatModel`。

测试 `test_get_chat_llm_returns_dsh_by_default` 和 `test_get_chat_llm_does_not_silently_fall_back` 锁住上述行为。`test_get_chat_llm_legacy` 锁住 ChatOpenAI。`test_sdk_minimal_disables_shell_tools` 锁住补丁只作用于 `sdk-minimal`。

## 失败时会怎样

- 二进制缺失：启动探针失败，后续补全或 Agent 回合在真正调用 harness 时失败，不会自动改 runtime。
- MCP 45 秒内没听端口：`ensure_bony_tools_mcp_server` 返回 `ok: false`。Agent 回合仍可能启动，但工具列表为空或连接失败，这不是一次静默的 legacy 切换。
- 健康检查 `GET /health` 在 runtime 为 deepseek-harness 时附上 `describe_dsh_binary()` 的结果，用来区分「配置了 dsh」和「二进制真的在」。
