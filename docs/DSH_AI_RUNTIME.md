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
2. 安装匹配平台的 `deepseek-harness-runtime-bin` wheel；或
3. 临时 `AI_RUNTIME=legacy`（ChatOpenAI + LangGraph ReAct）

## 启动顺序

1. Bony Tools MCP（`scripts/start_media_mcp.sh` → `services.bony_tools_mcp_server`）
2. FastAPI backend（startup 调用 `ensure_dsh_ready`）
3. Agent / `get_chat_llm` 调用走 DSH
