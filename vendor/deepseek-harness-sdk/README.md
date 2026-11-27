# Vendored DeepSeek Harness Python SDK

Source snapshot of `deepseek-ai/deepseek-harness` Python packages:

- `deepseek_harness` — JSON-RPC client / high-level turns API
- `deepseek_harness_runtime` — runtime resolver (needs a built `dsh` binary)

## Runtime binary

The client launches `dsh --profile sdk|sdk-minimal`. Provide one of:

1. Install a published `deepseek-harness-runtime-bin` wheel when available on PyPI
2. Set `DSH_BIN` to a built `dsh` executable from a deepseek-harness checkout (`pnpm run build` then the packaged CLI)
3. Build via `scripts/build-exe-for-python-sdk.ts` and place the platform exe under `deepseek_harness_runtime/runtime/`

Without a runtime binary, set `AI_RUNTIME=legacy` to fall back to ChatOpenAI (emergency only).
