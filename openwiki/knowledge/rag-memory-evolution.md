---
type: workflow
title: 知识库、记忆与进化
description: 上传文档的 RAG、对话记忆、偏好信号和编译型 wiki 各自存在哪、何时进入下一轮对话。
tags: [rag, memory, evolution, knowledge-graph]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-26T08:04:26.052Z
sources:
  - id: openwiki-source-f28f8cfa60c6eb1b61e5ebf0
    resource: repo://backend/agents/chat_service.py
  - id: openwiki-source-aa24a7541d5e45af29de2b5a
    resource: repo://backend/services/context_knowledge_graph.py
  - id: openwiki-source-53e3782cdd05a6807f131877
    resource: repo://backend/services/evolution_signals.py
  - id: openwiki-source-fb5a86c711060c6044df4cc1
    resource: repo://backend/services/memory_coordinator.py
  - id: openwiki-source-6e0f55d2e12b2739d507dda2
    resource: repo://backend/services/wiki_compiler.py
  - id: openwiki-source-9fc8851d2d14646ba6434778
    resource: repo://backend/tools/rag_tools.py
  - id: openwiki-source-2c0a89c81bb41a6fefdc68b7
    resource: repo://backend/utils/rag_manager.py
  - id: openwiki-source-9c267d6b3f16ae7cd7e73c5e
    resource: repo://backend/utils/vector_store.py
generated: { by: "cursor", at: "2026-11-26T08:04:26.052Z" }
---

<!-- openwiki: broken internal link [/openwiki/agents/routing-and-chat.md] link "/openwiki/agents/routing-and-chat.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
知识库、长期记忆和进化信号是三套存储，不会在一轮对话里自动合并。对话要回忆时走记忆协调器；要查上传文档时 Agent 调用 RAG 工具。上下文页上的知识图谱是当场拼出来的结构图，不是向量库。编译型 wiki 把 trace 和研究结果写成 `storage/wiki` 下的 Markdown，它和本仓库的 OpenWiki 不是同一个目录。对话入口见 [Agent 注册、路由与对话](/openwiki/agents/routing-and-chat.md)。

## 知识库检索

`RAGManager` 用 LlamaIndex 把文档放进 `storage/rag`。上传文件落在 `storage/uploads`，知识库专用副本在 `storage/knowledge`，临时上传在 `storage/temp/knowledge_uploads`。文档元数据和分类分别是 `storage/rag/documents_meta.json` 与 `categories.json`。LlamaIndex 导入失败时管理器不可用。

Agent 工具 `search_knowledge_base` 调用 `get_rag_manager().query`，可以按分类或文档 id 收窄。管理器没初始化时返回错误字符串，不抛到对话进程外。`list_knowledge_categories` 只列分类。默认分类包括未分类、产品文档、技术文档、营销素材、知识沉淀和 FAQ。

这条路径不读 `storage/memory`，也不写偏好信号。

## 记忆协调

长期记忆的所有者是 `VectorStoreManager`。TurboVec 可用且索引文件存在时，用 `storage/memory/agent_memory.tvim` 加 `agent_memory.meta.json`。否则退回 `storage/memory/memories.json`，并标 `use_local_fallback`。

`MemoryCoordinator` 是进程内单例。`prefetch` 向向量库取至多约 8 条再筛到最多 5 条。丢掉 `status` 不是空或 `approved` 的记录，也丢掉当前知识层不可放进提示词的记录。本地 JSON 回退时，查询词对不上的命中会被丢掉。伴侣状态里的 `memory_tag_ids` 最多强制带上 2 条。

`augment_input_with_memory` 只有在 prefetch 得到非空 context 时，才把这段上下文接在用户输入后面。`stream_agent_chat` 先看偏好 `chat_memory_recall`；关掉时不预取。打开时会发 `memory_prefetch` 事件，并把命中 id 写进 trace 元数据。

`after_turn` 不把整段回复写进向量库。它做两件旁路的事：向学习管道追加一条 `chat_turn` 事件（摘要截断），以及在有 session id 时把用户和助手消息写入会话库。任一步失败只记日志。真正写入向量记忆的入口是 `save_memory` 工具和 `save_reflection`：它们先经过 `prepare_memory_write`，只有动作为 `write` 才 `add_memory`。压缩前的 `on_pre_compress` 同样只把通过质量闸门的助手输出记成 `memory_candidate` 事件。

## 进化信号

偏好写在 `storage/evolution/preference_signals.jsonl`。`append_signal` 要求 `target_type`、`target_id`，以及下列信号之一：`upvote`、`downvote`、`thumbs_up`、`thumbs_down`、`comment`、`useful`、`rejected`。其它值直接 `ValueError`。落盘后再尝试追加 `feedback_signal` 学习事件。目标类型是 `memory` 时，再调用 `record_outcome`。文件追加失败和学习事件失败是分开的：JSONL 写成功后，学习管道失败只警告，不回滚信号行。

Dream 摘要是另一份缓存：`storage/evolution/dream_runs/latest/digest.json`。协调器读它，5 分钟内复用进程内缓存；文件不存在就返回空。它不参与 `prefetch` 的向量检索。

## 上下文图谱

`build_context_knowledge_graph()` 每次调用现拼节点。固定枢纽是 FastAPI、Agent 注册表、LangGraph planner 和 RAG。已能取到 API key 的供应商会成为节点，但页面不保存 key。每个已注册 Agent 连到注册表；能力对得上的再连到对应供应商，否则连回 planner。后面还会加上已连接的平台。这张图描述当前进程的装配，不检索文档块，也不替代记忆命中。

## 编译型 wiki

`wiki_compiler` 的根目录是 `storage/wiki`。`ensure_wiki` 创建 `sources`、`entities`、`generated`、`playbooks`，以及索引和日志。`compile_trace_to_wiki`、`compile_research_artifact_to_wiki` 和 `compile_text_to_wiki` 把来源写成带 frontmatter 的页。`page_id` 解析后若逃出这个目录，`_page_path` 抛出 `ValueError`。trace 的来源引用指向 `storage/traces/{id}.json`。

## 谁在对话的哪一步出现

| 步骤 | 所有者 | 写入还是只读 |
| --- | --- | --- |
| 偏好允许时的输入增强 | 记忆协调器 + 向量库 | 只读记忆 |
| Agent 主动查文档 | RAG 工具 | 只读索引 |
| 回合结束 | `after_turn` | 写学习事件和会话消息，不写向量记忆 |
| 用户点赞或点踩 | `evolution_signals` | 追加 JSONL |
| 设置页的结构图 | `context_knowledge_graph` | 现算，不落向量库 |
