---
type: testing
title: 运行时与路由测试
description: test_dsh_runtime、test_graph_router 和 test_orchestrator_graph 各自断言什么；已删除的 lobster 与 coding provider 测试不在工作区。
tags: [testing, pytest, routing, dsh]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-26T08:04:26.052Z
sources:
  - id: openwiki-source-6908b4f47b7ecb2283f15cc2
    resource: repo://tests/test_dsh_runtime.py
  - id: openwiki-source-ab0472a9a0b67ee405dc70af
    resource: repo://tests/test_graph_router.py
  - id: openwiki-source-57e840a08c64fddfa29674a5
    resource: repo://tests/test_orchestrator_graph.py
generated: { by: "cursor", at: "2026-11-26T08:04:26.052Z" }
---

<!-- openwiki: broken internal link [/openwiki/runtime/deepseek-harness.md] link "/openwiki/runtime/deepseek-harness.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
<!-- openwiki: broken internal link [/openwiki/agents/routing-and-chat.md] link "/openwiki/agents/routing-and-chat.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
这三份测试都在文件开头把 `backend` 插进 `sys.path`，然后直接 import 业务模块。它们用 pytest 的函数、`monkeypatch` 和 `pytest.raises`。仓库里的 requirements 文本没有声明 pytest，所以要用已经装了 pytest 的解释器，从仓库根目录跑，例如 `python -m pytest tests/test_dsh_runtime.py tests/test_graph_router.py tests/test_orchestrator_graph.py`。行为对照见 [DeepSeek Harness 运行时](/openwiki/runtime/deepseek-harness.md) 和 [Agent 注册、路由与对话](/openwiki/agents/routing-and-chat.md)。

工作区里已经没有 `tests/test_lobster.py`、`tests/test_lobster_distributed.py` 和 `tests/test_coding_provider.py`。下面只描述还在的文件实际断言的行为。

## DSH 运行时

`tests/test_dsh_runtime.py` 不连真实供应商。它锁住的是接线，不是模型回答质量。

- `messages_to_prompt` 把 System 与 Human 拆开。
- `DshChatModel.invoke` 把用户文本交给 `run_completion`，并把返回串放进消息内容。
- `AI_RUNTIME=dsh` 时 `get_chat_llm` 调用 `build_dsh_chat_model`。构建抛 `RuntimeError` 时测试期望异常原样冒出，匹配 `dsh unavailable`。
- `AI_RUNTIME=legacy` 且供应商为 alibaba 时，`get_chat_llm` 构造 `ChatOpenAI`。测试里的密钥是假值。
- `build_augmented_executor` 在 dsh 下必须调用 `arun_agent_turn`，系统提示含角色句和工具名 `generate_image`，并且 `create_react_agent` 若被调用就失败。
- Planning 的单步执行器同样禁止 `create_react_agent`，并断言 `agent_id` 是 `planning_executor`、工具里有 `generate_image`、该步结果写入 `past_steps` 且 `plan` 被清空。
- 智谱补丁是 `insert` 进 `llm-pi-ai`，路由名含 `bony-zhipu`。freellm 补丁不能再 `insert`，必须复用同一个 `llm-pi-ai`，并包含 `http://127.0.0.1:3001/v1`、`gpt-oss-120b` 和 `bony-freellm`。
- `sdk-minimal` 的额外补丁把 `persistent-bash` 标成 `disabled: true`；`sdk` 没有额外补丁。
- MCP 补丁写入 `BONY_TOOLS_MCP_PORT`，并带 `serverName: bony`。
- `discover_langchain_tools` 在额外加载网页搜索和 RAG 模块后能发现带 search 的工具。
- harness 池对同一 profile、同一指纹、同一组工具名复用实例；工具集或指纹变化会新建，旧实例被 `close`。`sdk-minimal` 与 `sdk` 不是同一个对象。
- 允许列表只露出 `generate_image` 和 `edit_image`，拒绝 `search_web` 和 `bony_call_tool`。允许列表为空时 `search_web` 可以通过。MCP 补丁 URL 带上 `allow=` 和 token。
- 已结算的流文本只产出一次 `po`/`ng`，再喂同一事件得到空列表。
- 流式补全在整轮结束前就交出第一段 `po`。
- 两个 MCP 工具处理函数可以重叠进入，而不是串行等第一个结束。

## 图路由

`tests/test_graph_router.py` 不启动服务：

- 「生成一张海报」和「你好」都进 `orchestrator`。
- 带 `agent_id=copywriter_agent` 的「写文案」进 `chat`，并保留该 id。
- 「请分步规划完整流程」进 `planning`。
- 「生成视频并发布到哔哩哔哩」被认成视频发布请求，图仍是 `orchestrator`，且 `use_publish_pipeline` 为真。
- 强制 `image_edit_agent` 时，封面、banner、宣传图、生成图片进 `orchestrator`，原因是 `generation_overrides_forced_image_edit`。去水印、换背景、参考图重绘仍留在 `chat`。
- `IntentRouter.route("生成一张小红书风格的封面图")` 得到 `media_agent`，置信度至少 0.9。

## 编排器

`tests/test_orchestrator_graph.py` 会碰注册表和图编译，仍然替换掉真实模型：

- 若注册表里没有 `creative_agent` 就登记它，然后 `build_multi_agent_graph("")` 必须返回非空图。
- `creative_agent` 已在 `completed_agents` 里时，supervisor 返回的 `Command` 去向是 `END`，并带非空 `final_response`。这覆盖单步快速结束，不调用监督 LLM。
- `stream_multi_agent` 这条把 `AI_RUNTIME` 设成 `legacy`，并替换 `IntentRouter.route` 与 `_build_react_agent`。它只断言事件类型里有 `start`、`final`，以及 `decision` 或 `agent_result`。它不证明 dsh 路径的事件序列。

## 这些测试不覆盖的事

它们不检查真实 `dsh` 二进制、不访问 3001 上的 FreeLLMAPI、不登录社交平台，也不跑已删除的 lobster 或 Claude Code 路由。编排器流式测试固定在 legacy 桩上，不能当成「默认 dsh 已在多 Agent 流里被测过」。
