---
type: workflow
title: 平台发布与定时任务
description: 连接器如何保存登录态并发布，定时任务如何先生成再逐个平台发布，以及能力矩阵和真实连接器不是同一张表。
tags: [publishing, connectors, scheduler, apscheduler]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-26T08:04:26.052Z
sources:
  - id: openwiki-source-01dd296398fd9ebbb0422118
    resource: repo://backend/core/platform_capabilities.py
  - id: openwiki-source-f9ced144b4faa94baa49cb21
    resource: repo://backend/services/scheduler.py
  - id: openwiki-source-57089dcf3b7824ab1d2478a0
    resource: repo://backend/tools/connectors/base.py
  - id: openwiki-source-2a4c5994d44f966e9707de4f
    resource: repo://backend/tools/connectors/manager.py
generated: { by: "cursor", at: "2026-11-26T08:04:26.052Z" }
---

<!-- openwiki: broken internal link [/openwiki/media/generation-pipeline.md] link "/openwiki/media/generation-pipeline.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
发布有两条实现。Agent 和定时任务走 `ConnectorManager` 里已经实现的平台连接器。`platform_capabilities.py` 是另一张动作能力表，目前只描述飞书、Discord、微信、QQ 和钉钉，而且状态都是 `planned`。生成文件从哪来见 [媒体生成与流水线](/openwiki/media/generation-pipeline.md)。

## 连接器

每个平台实现 `BaseConnector`：声明 `platform_name` 和 `required_credentials`，并实现 `verify_connection`、`publish_content`、`get_account_info`。`initialize` 在必填凭证缺失时把状态设为 `ERROR` 并返回假；校验通过才标成 `CONNECTED` 并缓存账号信息。凭证更新会先把状态打回 `DISCONNECTED`。

`ConnectorManager` 是进程内单例。它登记的实现包括 YouTube、Twitter/X、哔哩哔哩、小红书、抖音、快手、视频号、TikTok、微博和飞书。GitHub 条目用的是 `MockConnector`，`supports_real_api` 为假。凭证文件是 `storage/outputs/credentials_store.json`，路径优先用环境变量 `ORIGINAL_PROJECT_DIR`。`start_local.sh` 会设置这个变量。文件内容是登录态，页面不记录字段值。

`connect_platform` 成功后把该平台凭证写入这个文件；磁盘写失败时连接仍留在内存，并打印警告。`disconnect_platform` 删掉该平台条目并标为未连接。`initialize_all` 只对已通过本地凭证校验的连接器做校验，异常被收进日志，不打断其它平台。FastAPI 启动时异步调用它；调度器另外每 30 分钟再跑一次。

`publish_to_platform` 对未知 id 直接返回失败。否则先从磁盘重读该平台凭证，未连接就再 `initialize`。仍失败则返回「平台未连接或认证已过期」，不调用平台发布。成功后才进入该连接器的 `publish_content`。

Agent 工具 `publish_content` 先用 `normalize_publish_media` 把正文和 URL 收成 `storage/outputs` 下的媒体，再以 `content_type="mixed"` 调用 `publish_to_platform`。工具文档列出的平台 id 是小红书、B 站、抖音、Twitter、YouTube、快手、微博。历史写在进程当前目录的 `published_content.json`，不是 `storage/scheduler`。

## 能力矩阵不是发布器

`PLATFORM_PROFILES` 里飞书、Discord、微信、QQ、钉钉的 `status` 都是 `planned`。读类动作可以不审批，发消息、写日历、写多维表格要求审批。`list_platform_profiles` 若拿到连接器状态，会把 `connected` 贴到同 id 的档案上。这张表不驱动 `publish_to_platform`。抖音、小红书、B 站等发布走管理器里的连接器类，不走这份 planned 档案。

## 定时任务

`SchedulerService` 也是单例。APScheduler 没装时 `scheduler` 为 `None`，`start()` 只打警告。装了之后使用 `BackgroundScheduler`，时区 `Asia/Shanghai`。用户任务在 `storage/scheduler/jobs.json`，执行记录在 `storage/scheduler/logs.json`。进程启动时 `scheduler_service.start()`。

内置任务不进用户 JSON，用固定 id 注册：每小时整点抓游戏热点，每 30 分钟重检平台连接，每天 02:00 跑 Dream。注册失败只记错误。

用户任务的 `schedule_type` 为 `cron` 时按五段表达式（分、时、日、月、周）建 `CronTrigger`，缺省 `0 9 * * *`。否则在 `interval_minutes` 为正整数时按分钟间隔；否则用 `interval_hours`，缺省 6 小时。

`_execute_job` 先生成再发布：

- `image` 调用 `generate_image`，从返回文本里提取 `storage/outputs` 下的图片路径；文本含 ❌ 则整次任务失败
- `video` 调用 `generate_video_internal`，失败用返回的 error 抛出
- `article` 调用文案工具，平台参数写死为小红书种草
- `agent` 在互斥锁里临时改 `LLM_PROVIDER` / `LLM_MODEL`，跑完在 `finally` 恢复，避免和在线请求永久串掉供应商
- `companion_nudge` 只改伴侣状态，不清空以外的平台列表会被强制清空，因此不发布
- 其它类型把提示词原文当正文

然后对 `platforms` 里的每个 id 调用 `publish_to_platform`。单个平台异常记入该次 `published_to` 并继续下一个。日志里的生成正文截到 500 字。
