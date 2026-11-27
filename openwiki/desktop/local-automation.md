---
type: workflow
title: 本机自动化与审批
description: Computer Use、桌面操作、系统助手和本地文件动作各管哪一层，以及能力注册表怎样把高风险动作停在审批上。
tags: [desktop, computer-use, approval, capabilities]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-26T08:04:26.052Z
sources:
  - id: openwiki-source-004606ab03031b4ab921d032
    resource: repo://backend/core/capabilities.py
  - id: openwiki-source-95303129b28a97e8333fd0e4
    resource: repo://backend/core/execution_approval.py
  - id: openwiki-source-ede0cd9c32ab32a273df8c4d
    resource: repo://backend/core/local_computer.py
  - id: openwiki-source-ef3b1da7f2339f7bf799fead
    resource: repo://backend/services/computer_use_service.py
  - id: openwiki-source-2fa548b135d8f2ce1c16aedd
    resource: repo://backend/services/desktop_operator_service.py
  - id: openwiki-source-a2c505b6dd232f2fcf8edc43
    resource: repo://backend/services/system_assistant_service.py
generated: { by: "cursor", at: "2026-11-26T08:04:26.052Z" }
---

<!-- openwiki: broken internal link [/openwiki/agents/routing-and-chat.md] link "/openwiki/agents/routing-and-chat.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
本机动作分成四条路径，不共用一个执行器。浏览器页面由 Computer Use 用 Playwright 推进；已安装软件的 CLI / GUI 计划由桌面操作员生成，真正落地时交给本地计算机服务；安装、网络和文件整理走系统助手的 recipe；读文件、写文件和受限 shell 由 `LocalComputerService` 统一做路径和审计。能力是否要人批，以 `core/capabilities.py` 的 `requires_approval` 为准。Agent 如何被选中见 [Agent 注册、路由与对话](/openwiki/agents/routing-and-chat.md)。

## 能力闸门

每项能力有风险等级和 `requires_approval`。`requires_approval(capability_id)` 只读这条标志。和本机相关的默认是：

- 不需要审批、可无人值守：`browser_control`、`screen_read`、`file_read`、`app_launch`
- 需要审批：`mouse_control`、`keyboard_input`、`file_write`、`file_delete`（critical）、`shell_command`（critical）、`creative_app_script`、`native_desktop_control`

`execution_approval.py` 只服务 Computer Use 的单步。它把 `goto` 映到 `browser_control`，`click` / `scroll` 映到 `mouse_control`，`fill` / `press` 映到 `keyboard_input`，`screenshot` 映到 `screen_read`。能力不需要审批时不建审批单。需要时写入 `approval_service`，并把任务标成 `waiting_approval`，元数据留下 `last_approval_id` 和被挡住的步骤。

## Computer Use

`run_computer_use_session` 用 Playwright 驱动 Chromium，按目标规划若干轮页面步骤。没有当前供应商的 API key，或没有 Playwright，直接返回失败，不启动浏览器。`start_url` 必须是 `http` 或 `https`，除非这次是带合法恢复地址的续跑。同一 `task_id` 已在执行时返回 `busy`。

步数有硬顶：每轮最多 12 步，全程最多 48 步，轮数被夹在 1 到 8（默认 4）。取消、达到总步数，或模型给出 `done`，循环停止。任务元数据里的引擎标记是 `legacy`。

审批不是默认打开的。只有调用方传入 `require_approval=true` 时，才会为当前步骤调用 `create_step_approval`。因此打开网页和截图即使开了审批也不会停（它们的能力不要求审批）；点击和键盘在开了审批时会停。已经批准且与被挡步骤相同的那一步会跳过再次审批，只消费一次。恢复载荷是否允许继续，由任务上的 `approved_approval_id` 是否等于 `last_approval_id` 决定，这层检查在 `super_agent_api.get_task_resume_payload`。

## 本地文件与 shell

`LocalComputerService` 把审计写到 `storage/computer/local_actions.jsonl`，回滚材料放在 `storage/computer/rollback`。路径必须落在允许根目录内，否则拒绝。支持的动作及对应能力是：列目录和读文本（`file_read`）、写文本 / 移动 / 重命名 / 建目录（`file_write`）、删除（`file_delete`）、启动应用（`app_launch`）、shell（`shell_command`）。读文件有字节上限，shell 有超时、参数个数和输出长度上限。

需要审批且来源不是自动执行源时，`run_action` 只创建审批并审计 `waiting_approval`，不执行。直接执行分支只实现列目录、读文本、启动应用和已通过策略检查的 shell。写、删、移动、重命名、建目录不能从这条直接分支跑掉，会抛出 `LocalComputerError`。批准后的继续走 `resume_approved_action`。

shell 在执行前先做策略校验：工作目录必须是允许根下的真实目录，命令长度和参数有上限，并拒绝 shell 元字符。来源是 `creative_apps` 或 `creative_desktop_agent` 时，跳过审批单，但仍先经过这道策略校验。这是桌面操作员提交 CLI 计划时使用的来源。

## 桌面操作员

`desktop_operator_service.plan_automation` 按应用和目标选出策略，本身不执行：

- `cli_batch`：生成创意软件的命令计划
- `launch_only`：计划为 `launch_app`，并标记需要审批
- `gui_native`：计划为 `native_use`，并指向 `run_native_desktop_task`；能力 `native_desktop_control` 要求审批
- `os_script`：附上系统脚本模板，并标记需要审批

`submit_cli_execution` 把计划里的命令交给 `local_computer_service.run_action(action="shell_command")`，元数据来源是 `creative_apps`。`launch_application` 同样走本地计算机的 `launch_app`。脚本草稿写在自动化临时目录，文件名不允许路径分隔或 `..`。

## 系统助手

`system_assistant_service.start_recipe` 按 recipe id 建 `system_assistant` 任务。当前平台不在 recipe 的平台列表里就拒绝。诊断（`network.diagnose`、`env.check_dev_tools`）和整理预览直接跑完。批量应用整理以及 `requires_approval` 的 recipe 调用 `_request_system_approval`：创建审批、把任务停在 `waiting_approval`，返回 `success: false`，此时不执行命令。不需要审批的 recipe 才进入 `_execute_and_complete`。

## 分工

| 路径 | 作用对象 | 默认是否先等人批 |
| --- | --- | --- |
| Computer Use | 浏览器页面 | 否，除非调用方打开 `require_approval` |
| 本地计算机读 / 启动应用 | 允许根内的文件、本机应用 | 否 |
| 本地计算机写、删、shell | 允许根内的文件或终端 | 是；创意软件来源的 shell 仍要过命令策略 |
| 系统助手 recipe | 安装、修复、整理 | 由该 recipe 的 `requires_approval` 决定 |
| 原生 GUI | 任意桌面应用 | 能力要求审批 |

未知动作、越出允许根的路径、以及未批准就调用写/删，都会在服务层失败，而不是交给操作系统碰运气。
