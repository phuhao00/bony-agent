---
type: workflow
title: Agent 注册、路由与对话
description: 统一对话入口如何在 Chat、Planning 与 Orchestrator 三张图之间分发，以及注册表和意图路由如何选定具体 Agent。
tags: [agents, routing, chat, langgraph]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-26T08:04:26.052Z
sources:
  - id: openwiki-source-3372b1e5f8d8eee7163b2927
    resource: repo://backend/agents/chat_graph.py
  - id: openwiki-source-f28f8cfa60c6eb1b61e5ebf0
    resource: repo://backend/agents/chat_service.py
  - id: openwiki-source-19adf4c07bad4f4b2ec9e7c2
    resource: repo://backend/agents/graph_router.py
  - id: openwiki-source-8df252889199e77e6e29864a
    resource: repo://backend/agents/orchestrator.py
  - id: openwiki-source-329570c8fa9e515b7e7cdac3
    resource: repo://backend/agents/planning_bot.py
  - id: openwiki-source-844b0d6c304bed95bea1d772
    resource: repo://backend/agents/registry.py
  - id: openwiki-source-9380956327c1854376c78883
    resource: repo://backend/agents/router.py
  - id: openwiki-source-1b0997f5de943968838c870b
    resource: repo://backend/core/augmented_llm.py
  - id: openwiki-source-fcffbe3e28749eaf9a39557c
    resource: repo://backend/main.py
  - id: openwiki-source-dec0159e4f00cb8f945298d8
    resource: repo://backend/routers/agent_chat_router.py
generated: { by: "cursor", at: "2026-11-26T08:04:26.052Z" }
---

<!-- openwiki: broken internal link [/openwiki/runtime/deepseek-harness.md] link "/openwiki/runtime/deepseek-harness.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
<!-- openwiki: broken internal link [/openwiki/frontend/product-surfaces.md] link "/openwiki/frontend/product-surfaces.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
对话请求先进入统一的 ChatRequest，再由 Graph Router 选择一张图。单 Agent 回合走 Chat 图，明确的多步规划走 Planning 图，其余默认进入 Orchestrator。Orchestrator 的 Supervisor 再用意图路由挑选注册表里的 Agent。运行时细节见 [DeepSeek Harness 运行时](/openwiki/runtime/deepseek-harness.md)；前端入口见 [前端产品入口](/openwiki/frontend/product-surfaces.md)。

## 谁拥有注册表

`AgentRegistry` 是进程内单例。每条记录保存 `agent_id`、工厂函数、描述和能力标签。`get()` 第一次调用工厂并缓存实例；`invalidate()` 只丢掉缓存，不取消注册。找不到 id 时抛出 `KeyError`。

启动时 `backend/main.py` 的 `_init_multi_agent_registry()` 把工厂登记进来。当前登记的 id 是：

- 媒体与剪辑：`media_agent`、`creative_agent`、`video_editor_agent`、`opencut_agent`、`image_edit_agent`、`image_sr_agent`、`image_hd_agent`、`long_video_agent`、`short_drama_agent`、`podcast_agent`、`music_agent`
- 内容：`reviewer_agent`、`copywriter_agent`、`script_writer_agent`、`trend_analyst_agent`
- 代码与本机：`architect_agent`、`code_analyst_agent`、`programmer_agent`、`system_assistant`、`desktop_operator_agent`、`creative_desktop_agent`
- 垂直助手：`product_manager_agent`、`legal_agent`、`ad_campaign_agent`、`business_partnership_agent`、`procurement_agent`、`game_art_agent`、`game_design_agent`

这个函数没有登记 lobster、Claude Code 或 Hermes Agent。同一次启动还会给部分 Agent 挂上 LangServe 风格的直连路由（例如 `/agent`、`/planning`、`/general-agent`），但产品对话不走这些路径。

## 统一入口

产品对话的 HTTP 入口是 `POST /agent/chat/invoke` 和 `POST /agent/chat/stream`。请求体收成 `AgentChatRequestBody`，再变成 `ChatRequest`。`mode` 在转换时固定写成 `multi`。旧的 `POST /multi-agent/invoke` 和 `POST /multi-agent/stream` 只是把 `input`、`agent_id` 和 `session_id` 转给同一套函数。

流式和同步路径都会先 `ensure_chat_credentials()`。失败时，供应商访问错误映射成带安全文案的 HTTP 错误，其它异常经 `scrub_secrets` 后写入 trace 并以 500 返回。成功结束会 `finalize_trace`，并调用 `after_chat_turn` 把本轮输入和回复交给记忆协调器。`thread_id` 若已提供就当作 trace id，否则新建 `agent_chat` trace。

## 三张图怎么选

`select_graph()` 只返回 `orchestrator`、`planning` 或 `chat`：

1. `graph_hint` 已是这三者之一时直接采用。
2. 请求带了 `agent_id` 时进入 Chat 图，并带上该 id。例外：当前强制的是 `image_edit_agent`，而文本像「生成新图」又不像编辑时，改走 Orchestrator，避免编辑 Agent 在没有源图时拒绝生成。
3. 文本含「分步」「规划」「完整流程」「多步」等规划词时进入 Planning 图。
4. `resolve_assistant_intent()` 命中某个助手时进入 Chat 图并带上该 `agent_id`。
5. 其余进入 Orchestrator。若文本被判定为「生成视频并发布」，附带 `use_publish_pipeline`。

`stream_agent_chat()` 先发出 metadata 和 graph 选择事件，按偏好预取记忆，把工作区上下文拼进输入，然后：

- `chat` 调用 `stream_chat_graph`
- `planning` 调用 `stream_planning_graph`
- 其余调用 `stream_multi_agent`，并传入发布流水线标志

同步的 `invoke_agent_chat()` 使用同一套分支。

## Chat 图

未指定 Agent 时 Chat 图默认 `creative_agent`。它从注册表取出该 Agent 的系统提示、工具和模型。`AI_RUNTIME` 不是 `legacy` 时，回合交给 `stream_dsh_agent_events`（DeepSeek Harness，工具经 bony MCP）。只有 `AI_RUNTIME=legacy` 才编译 LangGraph ReAct。没有消息时流式路径直接产出 `error` 事件。

## Planning 图

Planning 图的节点顺序是 planner → executor → replan。replan 若已写出 `response` 就结束，否则回到 executor。流式包装把 planner 的计划打成 `decision` 事件，把最终 `response` 打成 `graph_id=planning` 的 `final` 事件。

## Orchestrator 与意图路由

`build_multi_agent_graph()` 读取当时注册表里的全部 id。一个都没有就抛出 `RuntimeError`。图以 `supervisor` 为入口，每个已注册 Agent 是一个节点，执行完回到 supervisor。存在 `storage/outputs` 时还会挂上 `publish_pipeline`，它结束后也回到 supervisor。编译结果按 API key 摘要、当前供应商、当前模型和 `ai_runtime()` 缓存。

Supervisor 的第一次决策：

- `use_publish_pipeline` 为真时直接进入 `publish_pipeline`，不调用意图路由。
- 否则 `IntentRouter.route()` 决定第一个 Agent。若文本像必须联网的查询、目标 Agent 具备联网能力、且在线搜索偏好不是 `off`，会先同步检索并把结果作为额外 Human 消息注入。检索失败时改为要求 Agent 自己调用 `search_web`。

`IntentRouter` 只在注册表给出的可用 id 中选择。顺序是：

1. `resolve_assistant_intent()` 的智能命中。
2. `_KEYWORD_RULES` 子串匹配。规则来自助手目录加上媒体、剪辑、文案、脚本、热点、代码等手写表，先命中先返回。
3. 都未命中时，用 `get_chat_llm(temperature=0.0)` 做一次分类，15 秒超时。返回的 id 必须在注册表中且可用，置信度记为 0.75。
4. LLM 失败或返回未知 id 时回退 `creative_agent`；若它不可用则回退 `media_agent`，置信度 0.5。

第一次 Agent 跑完后，若它属于单步结束集合（包括 `media_agent`、`creative_agent`、剪辑类、文案脚本、审核、架构、代码分析、系统助手和程序员），supervisor 不再问模型，直接结束。其余情况由 LLM 决定下一个 Agent 或结束；LLM 无决策时用 `_fallback_supervisor_decision`。

## 失败与不变量

- 图选择发生在 Agent 执行之前。强制 `agent_id` 不会进入 Planning 或 Orchestrator，除非触发图片生成对 `image_edit_agent` 的覆盖。
- 意图路由不会把请求派给未注册 id。LLM 分类的候选列表就是 `registry.list_all()` 与可用集合的交集。
- 注册表覆盖写同名 id 时打警告并替换工厂；已缓存实例要等 `invalidate` 才会按新工厂重建。
- 多 Agent 图缓存键包含运行时名称。切换 `AI_RUNTIME`、供应商或模型后，下一次构建不会复用旧图。
