# 文件

- [DeepSeek Harness 运行时](deepseek-harness.md) - 默认 AI_RUNTIME=dsh 时，一次性补全走 sdk-minimal，Agent 回合走带 MCP 的 sdk；只有 legacy 才回到 ChatOpenAI。
- [模型供应商与 FreeLLMAPI](llm-providers.md) - LLM_PROVIDER 如何选择供应商；当前本机配置是 freellm 与 gpt-oss-120b，FreeLLMAPI 只做 127.0.0.1:3001 的免登录转发。
