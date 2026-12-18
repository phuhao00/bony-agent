# DeepSeek Harness AI Runtime

bony-agent 默认用 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 作为 AI 底层。

## 组件

| 组件 | 路径 | 作用 |
|------|------|------|
| Runtime 桥 | `backend/core/dsh_runtime.py` | `DSH_HOME`、profile、provider patch、Harness 池 |
| Chat 模型 | `backend/core/dsh_chat_model.py` | LangChain `BaseChatModel` → `sdk-minimal` 一次性补全 |
| Agent 执行 | `backend/core/augmented_llm.py` | Agent 回合 → `sdk` + MCP |
| 工具 MCP | `backend/services/bony_tools_mcp_server.py` | 全量 LangChain 工具 Streamable HTTP |
| MCP patch | `backend/core/dsh_patches/bony-mcp.patch.yml` | DSH 挂载 bony MCP |
| Vendored SDK | `vendor/deepseek-harness-sdk/` | Python JSON-RPC 客户端 |

## 环境变量

见 `backend/.env.example`：

- `AI_RUNTIME=dsh`（默认）或 `legacy`
- `DSH_HOME`、`DSH_BIN`、`DSH_MAX_TOKENS`、`DSH_TIME_ZONE`
- `BONY_TOOLS_MCP_PORT` / `BONY_TOOLS_MCP_HOST`
- `DEEPSEEK_API_KEY`（`LLM_PROVIDER=deepseek` 或官方适配器）
- 既有 `LLM_PROVIDER` / `LLM_MODEL` / 各厂商 Key 仍用于 provider 映射与媒体/视觉

## 运行时二进制

SDK 需要可执行的 `dsh`：

1. 设置 `DSH_BIN` 指向构建产物；或
2. 使用 vendored `vendor/deepseek-harness-sdk/deepseek_harness_runtime/runtime/` 下的平台二进制（`describe_dsh_binary()` 的 `bundled` 来源）；或
3. 安装匹配平台的 `deepseek-harness-runtime-bin` wheel；或
4. 临时 `AI_RUNTIME=legacy`（ChatOpenAI + LangGraph ReAct）

健康检查：`GET http://127.0.0.1:8000/health` 会回报 `ai_runtime`、`agent_runtime` 与 `dsh_binary.exists`。

对话前与 Harness 创建时都会走 `prepare_chat_provider()`：若 FreeLLM 当前模型在冷却表中，会先改到同供应商目录里另一个未冷却的具体模型（跳过 `auto` / `fusion` 等路由别名，优先同家族如 qwen→qwen，并尽量避开 `claude-*`）；仍不可用时，才在已有密钥的其他供应商上切换一次。Agent 回合与 `DshChatModel` 补全在遇到 429/鉴权失败时也会按同一策略换模并重试一次，并在回复前附上切换说明。

## 启动顺序

1. Bony Tools MCP（`scripts/start_media_mcp.sh` → `services.bony_tools_mcp_server`）
2. FastAPI backend（startup 调用 `ensure_dsh_ready`）
3. Agent / `get_chat_llm` 调用走 DSH
