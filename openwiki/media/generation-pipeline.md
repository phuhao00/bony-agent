---
type: workflow
title: 媒体生成与流水线
description: POST /tools/image 如何把图片落到 storage/outputs，以及八步媒体流水线如何只记录状态、不自己生成文件。
tags: [media, image, video, pipeline]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-26T08:04:26.052Z
sources:
  - id: openwiki-source-1f455ad4e2a06260648d25fd
    resource: repo://backend/core/media_models.py
  - id: openwiki-source-7c13812c1f01f9ba9579ff0a
    resource: repo://backend/core/media_pipeline.py
  - id: openwiki-source-fcffbe3e28749eaf9a39557c
    resource: repo://backend/main.py
  - id: openwiki-source-6948d329b6a27d44e9c20009
    resource: repo://backend/tools/audio_tools.py
  - id: openwiki-source-24b67cefc732357327430478
    resource: repo://backend/tools/image_tools.py
  - id: openwiki-source-2325e9670789452cde3045b1
    resource: repo://backend/tools/media_common.py
  - id: openwiki-source-bab8af5e2e7b04ccac9bf48e
    resource: repo://backend/tools/video_tools.py
generated: { by: "cursor", at: "2026-11-26T08:04:26.052Z" }
---

<!-- openwiki: broken internal link [/openwiki/architecture/system-map.md] link "/openwiki/architecture/system-map.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
<!-- openwiki: broken internal link [/openwiki/publishing/connectors-and-scheduler.md] link "/openwiki/publishing/connectors-and-scheduler.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
生成文件和流水线进度是两套机制。`POST /tools/image`（以及视频、音频工具）负责调用供应商并把字节写进 `storage/outputs`。`media_pipeline` 只在任务元数据里记下脚本到发布的八步状态，不代替这些工具。静态访问见 [系统分层与入口](/openwiki/architecture/system-map.md)；发布见 [平台发布与定时任务](/openwiki/publishing/connectors-and-scheduler.md)。

## 从文生图到磁盘

`POST /tools/image` 收到提示词后：

1. 若带了 `reference_image_url`，优先按 `/uploads/` 后的文件名从 `storage/uploads` 读字节。读不到再 HTTP 拉取。失败只打警告，主流程继续。
2. 参考图且当前图片模型的 `api_type` 是 `google_native` 时，先尝试 Gemini 多模态。成功则用 `save_base64_image` 落盘并写一条生成历史，直接返回。失败则把参考图退化为提示词里的文字说明。
3. 口味美术方向若开启，会改写提示词；异常则跳过。
4. 在线程里调用工具 `generate_image`。工具按 `get_current_media_model("image")` 的 `api_type` 选供应商。远程 URL 经 `download_file` 保存；返回文本里的本地路径写成 `./storage/outputs/{文件名}`。
5. 无论工具返回成功或失败字符串，接口都会 `add_generation_record(record_type="image")`，再把 `{result}` 交回调用方。工具内部异常被收成 ❌ 文本，不会变成 HTTP 500；接口自己的异常才是 500。

`download_file` 和 `save_base64_image` 的目录都是 `media_common.OUTPUT_DIR`，即仓库 `storage/outputs`。文件名是 UUID 加后缀。下载前要过 `is_safe_fetch_url`，不安全的 URL 不写盘并返回空字符串。成功后把文件名、类型和时间记入媒体注册表：视频进 `videos`，其它进 `images`。浏览器通过 FastAPI 挂载的 `/media` 读这个目录。

当前媒体模型按模态存在配置里。`get_current_media_model` 先按当前 `LLM_PROVIDER`（默认环境值 `alibaba`）过滤候选，再匹配所选 id。`image_edit` 不过滤供应商，因此对话用通义时超分仍可以选另一家。找不到所选 id 时，以 `openrouter/` 开头的 id 当作手工条目；其它情况回落到该模态的默认模型。

视频走 `POST /tools/video` 及同类路由，工具在拿到远程地址后调用 `download_file`，后缀 `.mp4`。语音合成 `POST /tools/audio/tts` 不经过 `download_file`，直接把字节写到同一个 `OUTPUT_DIR`。图片工具里的记忆写入失败只警告，不撤销已经下好的文件。

## 八步状态机

`PIPELINE_STEP_IDS` 的顺序是 `script`、`storyboard`、`image`、`video`、`voice`、`subtitle`、`remix`、`publish`。模块注释写明：各步的生成仍由现有工具和 API 完成，这里只维护任务状态。

`POST /media-pipeline/start` 用目标文案创建 `media_pipeline` 任务。元数据含 `pipeline_version: 1`、八步初始 `pending`，以及可选的口味元数据。口味模块导入失败不影响建任务。

`POST /media-pipeline/{task_id}/step` 调用 `advance_media_pipeline_step`。未知任务类型、未知 `step_id` 或 status 不在 `pending`、`running`、`completed`、`failed`、`skipped`、`waiting_approval` 之中，抛 `ValueError`，接口返回 409。

任务总状态按这个顺序决定：

- 每一步都是 `completed` 或 `skipped` → 任务 `completed`，进度 100
- 否则只要有一步 `failed` → 任务 `failed`
- 否则只要有一步 `waiting_approval` → 任务 `waiting_approval`
- 否则 → `running`

因此一步失败会盖过其它步的待审批。进度在仍有 `running` 或未全部进入终态时最高 99。

只有本步 status 是 `completed`、artifact 是非空对象，并且调用方打开了 `persist_to_history` 或 `persist_to_knowledge`，才会写生成历史或把摘要送进知识库。历史或知识库失败记在 `last_step_persist.errors`，不把该步改回失败。有 `trace_id` 且 trace 存在时，追加 `media_pipeline_step` 事件，artifact 只留路径类字段的短提示。

`POST /media-pipeline/{task_id}/gate` 把指定步先推进到 `waiting_approval`，并创建能力 `media_pipeline_gate` 的审批。批准或拒绝由审批回调再完成或失败该步。`POST /media-pipeline/{task_id}/research` 用目标或显式查询做联网调研，结果进任务元数据，不生成媒体文件。

## 和 Agent 的关系

`media_agent` 等 Agent 调用的是 `generate_image` 这类工具，不是流水线状态机。流水线要出现成片，调用方必须自己跑工具，再把得到的 `path` 或 `url` 放进对应步的 artifact。状态机不会因为任务被创建就去打图片供应商。
