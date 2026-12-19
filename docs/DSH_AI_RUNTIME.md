# DeepSeek Harness AI Runtime

bony-agent 默认用 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 作为 AI 底层。

## 组件

| 组件 | 路径 | 作用 |
|------|------|------|
| Runtime 桥 | `backend/core/dsh_runtime.py` | `DSH_HOME`、profile、provider patch、Harness 池 |
| Chat 模型 | `backend/core/dsh_chat_model.py` | LangChain `BaseChatModel` → `sdk-minimal` 一次性补全 |
| Agent 执行 | `backend/core/augmented_llm.py` | Agent 回合 → `sdk` + MCP |
| 模型目录 | `backend/core/dsh_catalog.py` | 读取已安装 Harness 的 `sdk` profile；自建网关只在显式刷新时读 `/models` |
| 工具 MCP | `backend/services/bony_tools_mcp_server.py` | 只注册当前活跃能力包里的业务工具，按 allow token 过滤 |
| MCP patch | `backend/core/dsh_patches/bony-mcp.patch.yml` | DSH 挂载 bony MCP |
| Vendored SDK | `vendor/deepseek-harness-sdk/` | Python JSON-RPC 客户端 |

## 环境变量

见 `backend/.env.example`：

- 主对话固定 DeepSeek Harness。`AI_RUNTIME=legacy` 不会回退到 ChatOpenAI。
- `DSH_HOME`、`DSH_BIN`、`DSH_MAX_TOKENS`、`DSH_TIME_ZONE`
- `BONY_TOOLS_MCP_PORT` / `BONY_TOOLS_MCP_HOST`
- `DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL`、`LLM_MODEL`
- 其他供应商实现仍留在代码里，但主对话不能切换过去。生图（`generate_image`）与视觉改图（`edit_image`，当配置 `LLM_VISION_MODEL` 时）100% 绑定当前会话配置的 DeepSeek 模型，通过 DeepSeek Harness 原生矢量绘图 + 本地 `resvg` 高清无水印栅格化落盘，绝不切换到任何第三方生图模型；视频工具在未配置对应媒体密钥时诚实报错。

## 运行时二进制

SDK 需要可执行的 `dsh`：

1. 设置 `DSH_BIN` 指向构建产物；或
2. 使用 vendored `vendor/deepseek-harness-sdk/deepseek_harness_runtime/runtime/` 下的平台二进制（`describe_dsh_binary()` 的 `bundled` 来源）；或
3. 安装与 SDK 匹配的官方 `deepseek-harness-runtime-bin` wheel。

当前工作区使用 vendored SDK `0.3.0rc2` 与 runtime `0.3.0-rc.2`。核对时（2026-12）PyPI 上官方 SDK 仍是 `0.3.0rc2`，GitHub 上更新的 rc 标签没有可下载的 runtime 资产，所以没有升级。不要安装同名第三方包，也不要使用未核对的二进制。

健康检查：`GET http://127.0.0.1:8000/health` 会回报 `ai_runtime`、`agent_runtime` 与 `dsh_binary.exists`。

## 模型目录

官方地址（`https://api.deepseek.com` 或带 `/v1`）的可选模型来自已安装 runtime 的 `sdk` profile：`--dump-config`，必要时再读 `--dump-config-schema`。Python SDK 没有 `listModels`。启动和每一轮对话都不请求网络。

自建网关与官方目录分开。未刷新时，只保留当前 `LLM_MODEL`，不猜测型号。只有 `GET /config/provider?refresh=true` 才会用当前密钥请求该网关自己的 `/models`，并且不跟随跳转、不改打其他地址。前端下拉和设置页都读这一个接口。

官方 DeepSeek 走 `deepseek-official`，子进程的 `DEEPSEEK_BASE_URL` 固定为 `https://api.deepseek.com`（官方适配器在 `baseURL` 为空时读这个变量）。自建网关只挂一次 `llm-pi-ai`，只声明当前 `LLM_MODEL`，密钥放在 `BONY_GATEWAY_KEY`；同一个 provider patch 会禁用 `llm-deepseek` / `llm-deepseek-account`，官方适配器既不加载也拿不到网关密钥。

代码里不再维护 DeepSeek 模型 id、默认值或元数据：`PROVIDERS["deepseek"]` 的 `default_model` 和 `available_models` 都为空，`get_current_model()` 在官方地址上取 Harness 目录的默认值，在网关上只取 `LLM_MODEL`。`tests/test_dsh_native.py::test_no_deepseek_model_ids_are_hand_maintained` 会扫描后端和前端相关文件。

## 工具与回合

主对话一次请求就是一次 Harness `sdk` 回合。能力 id 只选择工具包（`agents/chat_toolsets.py`，未选能力用 `creative_agent`）。

工具来源：MCP 桥启动时读取 `register_active_agents()` 的能力包和 `resolve_augmented_tools()`（记忆、知识库、联网搜索），直接导出 LangChain 工具已有的名称、描述和 `args_schema`，不另写转发工具或第二份 schema。Harness 用官方 `@deepseek-ai/dsh-mcp-client` 发现和调用这些工具。MCP 公开名是 `mcp__bony__<原名>`。

每个回合的工具集写成 `DSH_HOME/tool-allow/<token>.txt`，MCP 地址带 `?allow=<token>`。未带或带错 token 时看不到任何工具，名单外的调用直接返回错误。`bony_call_tool`、`bony_list_tools`、`publish_content`、`agent_reach_install`、shell 和仓库工具不会进入 allow list。`search_knowledge_base` 的知识库范围由桥在服务端固定，模型参数无法扩大范围。`tests/test_dsh_native.py::test_every_capability_discovers_exactly_its_tools_over_mcp` 会对默认工具集和 15 个能力逐一通过真实 MCP 校验：列出的工具等于工具集、schema 一致、越权调用被拒。

## 仍保留的适配层

这些是 Harness 没有、项目必须自己做的部分：

- `core/dsh_catalog.py`：把 runtime 的 profile 配置和网关 `/models` 整理成一个接口给设置页和下拉框。
- provider patch：自建网关的 `llm-pi-ai` 配置、官方适配器禁用、凭据环境变量隔离。
- MCP 桥：把现有 LangChain 工具暴露成 MCP、allow token 过滤、知识库范围固定。
- `ToolEventTracker` / `StreamTextTracker`：把 Harness 事件映射成 UI 的 SSE（`text / tool_call / tool_result`），工具结果到达即推送。
- 错误映射：401/503 原样上报，不切换对话供应商；媒体工具缺少对应密钥或鉴权失败时一次性给出明确提示。
- 工具活动名称（中文可读名）和 `harness_turn` trace。

两个 profile 都把 jsonl compression 固定为 `none`。`session/query` 只发送 `sessionId` 和 `contentBlocks`。

## 原生会话

多轮对话的历史只存在 Harness 会话里（`DSH_HOME/sessions/--<cwd>--/<sid>/session.v4.jsonl`），业务代码不拼接历史文本。每一轮只发送这一轮的输入。

- **会话 id**：调用方传 `thread_id`（主界面、聊天平台、桌宠），映射为 `conv-<sha256 前 32 位>`。不传 `thread_id` 的调用（定时任务、API 客户端、一次性补全）每轮都是新会话，走共享池。
- **会话宿主**：`DshConversationHosts` 为每个活跃对话保留一个 Harness 进程（一个会话同一时间只能被一个进程持有，`session.lock`）。宿主键是 `persona 哈希 + allow token`。能力、伴侣模式或模型变化时，关闭旧进程，新进程用 `resume_session` 接上同一会话；runtime 会在历史中追加 "The following replaces the earlier instructions…" 的系统消息和新的工具清单，旧历史保留。回合出错时丢弃该宿主，下一轮从磁盘恢复。
- **上限**：`DSH_MAX_CONVERSATION_HOSTS`（默认 3）和共享池 `DSH_MAX_SHARED_HOSTS`（默认 4），按 LRU 关闭空闲进程，正在用的进程有租约保护。后端重启后，同一 `thread_id` 从磁盘恢复会话。
- **system prompt**：`system-prompt` 插件的 `personaPrefix`，`includeHarnessIdentity: false`。首轮写入会话。
- **主界面**：`web/contexts/ChatSessionContext.tsx` 为每个对话生成 `web-<uuid>`，存进会话快照，刷新后沿用。「新建对话」清空后，下一次发送用新 id；没有 id 的旧快照会拿到新 id，不回放历史。`/agent/chat/stream` 请求体只有 `input`、`thread_id`、`preferences`、`capability`、`workspace_context`，不再有 `messages`。
- **桌宠**：所有路由（纯聊天、工具、Agent）共用 `pet:<thread_id>`，默认 `pet:desktop-pet`。system prompt 只含稳定的人设；情绪、感知、剪贴板、记忆放在本轮的「【本轮上下文】」里。
- **trace**：`trace_id` 每轮新建，`thread_id` 写在 trace metadata 里。

测试：`tests/test_dsh_native.py::test_conversation_continues_native_session`（真实 runtime + 假网关：同宿主续接、只发增量、能力切换走 resume、`close_all` 后从磁盘恢复、新对话隔离），`tests/test_harness_turn.py`、`tests/test_chat_service_messages.py`、`tests/test_companion_pet_router.py`。

跨对话的长期记忆（`save_memory` / `search_memory`）是另一回事：它是用户主动让模型记住的事实，新对话也能检索到。记忆库被后端和 MCP 桥两个进程共用，`utils/vector_store.py` 在读之前检查磁盘变更，写时加文件锁，两边互相看得到、不覆盖（`tests/test_vector_store_shared.py`）。

## 一次性调用与视觉

- `get_chat_llm()` / `complete_text()` → `DshChatModel` → `sdk-minimal`（不带工具，禁 shell）。文案、脚本、趋势、审核、工作流、RAG 的 LlamaIndex LLM（`rag_manager._HarnessLLM`）都走这里。定时任务的 Agent 类任务调用 `invoke_agent_chat`，即一次 `sdk` 回合（不带 `thread_id`）。任务复盘（`reflection_loop`）和 wiki 编译不调用模型，只读取 `harness_turn` trace 的 `tools_used`。
- Web 的 `/api/chat` 是一次性补全代理：`generateTextOnly` → 后端 `/config/complete`，401/503 原样返回。
- 视觉：`run_vision_completion(prompt, [data_uri])` 在 `sdk-minimal` 上发送图片 content block，模型取 `LLM_VISION_MODEL`；未配置时调用方明确报不可用。Computer Use 的 grounding（`services/agent_s/grounding.py`）也走这里，不再直连 OpenAI 兼容接口。
- RAG 的 embedding 需要单独的 embedding 密钥；没有时知识库索引不可用，不会借用对话密钥。

## 已删除的旧运行时

LangServe（`/chat` 等 `add_routes`）、LangGraph（`create_react_agent`、ChatGraph、IntentRouter、orchestrator、planning、checkpoint）、`/multi-agent/*` 路由、`ChatOpenAI` 回退、`dsh_chat_model` 重试死代码都已删除，`requirements.txt` 不再包含 `langgraph*` 和 `langserve`。`BaseAgent` 子类只提供 prompt 和工具 allow list，`arun` 就是一次 Harness 回合。

以后新增模型，改上游 profile 或刷新网关目录，不要再手写一份模型表。以后新增工具，放进对应能力包，由 MCP 发现和 schema 导出，不要另做转发工具。

## 启动顺序

1. Bony Tools MCP（`scripts/start_media_mcp.sh` → `services.bony_tools_mcp_server`）
2. FastAPI backend（startup 调用 `ensure_dsh_ready`）
3. Agent / `get_chat_llm` 调用走 DSH
