---
type: product-surface
title: 专业助手 Labs
description: Labs 卡片、助手目录和 Agent 注册表如何对应；客服是独立引擎，Claude Code、OpenClaw 和 Hermes 不在入口里。
tags: [labs, assistants, agents, catalog]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-26T08:04:26.052Z
sources:
  - id: openwiki-source-5a124e025a6cbae6593bc56c
    resource: repo://backend/agents/product_manager_agent.py
  - id: openwiki-source-bc19abeec82393d491a34623
    resource: repo://backend/core/assistant_catalog.py
  - id: openwiki-source-fcffbe3e28749eaf9a39557c
    resource: repo://backend/main.py
  - id: openwiki-source-507f23cdeba925841471dfa8
    resource: repo://backend/services/customer_service_engine.py
  - id: openwiki-source-b3cc746913eae05df4666245
    resource: repo://web/app/labs/page.tsx
generated: { by: "cursor", at: "2026-11-26T08:04:26.052Z" }
---

<!-- openwiki: broken internal link [/openwiki/agents/routing-and-chat.md] link "/openwiki/agents/routing-and-chat.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
<!-- openwiki: broken internal link [/openwiki/frontend/product-surfaces.md] link "/openwiki/frontend/product-surfaces.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
垂直助手有三份名单，并不完全重合。`/labs` 决定用户能点进哪张卡片；`assistant_catalog` 决定主对话如何用关键词把请求送到某个 `agent_id`，并给出深链；`AgentRegistry` 决定这个 id 能不能真正跑起来。路由细节见 [Agent 注册、路由与对话](/openwiki/agents/routing-and-chat.md)，页面壳见 [前端产品入口](/openwiki/frontend/product-surfaces.md)。

## 三份名单怎么对齐

同时出现在 Labs 卡片、目录和注册表里的助手是：

| 卡片 | agent_id | 页面 |
| --- | --- | --- |
| 产品经理 | `product_manager_agent` | `/product-manager` |
| 法律顾问 | `legal_agent` | `/legal-advisor` |
| 广告投放 | `ad_campaign_agent` | `/ad-campaign` |
| 商务合作 | `business_partnership_agent` | `/business-partnership` |
| 采购 | `procurement_agent` | `/procurement-assistant` |
| 游戏美术 | `game_art_agent` | `/game-art` |
| 游戏策划 | `game_design_agent` | `/game-design` |
| 程序员 | `programmer_agent` | `/programmer` |
| 电脑助手 | `system_assistant` | `/system-assistant` |
| 桌面操作员 | `desktop_operator_agent` | `/desktop-operator` |

目录里还有图片编辑、图片超分、短剧、播客和音乐。它们已注册，深链在 `/media/*` 或 `/create/podcast`，不在 `/labs` 卡片上。工作台侧栏会高亮这些媒体路径。

客服在 Labs 卡片上（`/customer-service`），但不在 `ASSISTANT_CATALOG` 里，注册表也没有客服 Agent。它走 `stream_customer_service_chat`：先把用户消息写入客服会话，再用该工作区的 RAG 检索拼进系统提示，然后用 `get_chat_llm` 流式回答。`use_llm` 为假时只根据检索片段直接回复。空消息发 SSE `error` 后结束。

目录和 Labs 卡片都没有 Claude Code、OpenClaw/lobster 或 Hermes。

## 目录怎样影响主对话

`GET /agent/assistant-catalog` 返回 `list_assistants()`。`iter_keyword_rules()` 把每条的 `intent_keywords` 交给意图路由，优先于手写关键词表。Graph Router 里的 `resolve_assistant_intent` 命中后，直接进入 Chat 图并带上该 `agent_id`，不再进 Orchestrator。

<!-- openwiki: broken internal link [/openwiki/desktop/local-automation.md] link "/openwiki/desktop/local-automation.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
目录还标了风险。程序员、电脑助手和桌面操作员是 `high` 且 `requires_approval=True`。这是目录元数据；真正停住写文件、shell 或系统 recipe 的是本地计算机和系统助手服务，见 [本机自动化与审批](/openwiki/desktop/local-automation.md)。

## 一个 Agent 怎么接到 recipe

以产品经理为例。`get_product_manager_base_agent` 构造 `BaseAgent`，`with_rag=True`、`with_memory=False`，工具是 `PRODUCT_MANAGER_TOOLS` 加上 `skills_list` / `skill_view`。系统提示要求结构化任务优先走 `run_product_manager_recipe`，方法论任务先 `skill_view`。目录里的 `recipe_categories` 是 `market`、`idea`、`product`、`competitor`、`methodology`。其它垂直 Agent 用同一形状：自己的 `AGENT_ID`、一组 recipe 工具，以及目录里的关键词和深链。

客服不走这套工厂。它没有 recipe 分类，检索范围是客服工作区而不是通用知识库工具。
