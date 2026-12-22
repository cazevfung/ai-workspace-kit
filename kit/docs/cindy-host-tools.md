# Cindy 宿主工具调用口径：两套项目列表、内层工具与 schema 披露门

> 适用范围：在 Cindy 会话里查项目列表、调 `cindy_helper` 的 `send_to_session` / `list_sessions` / `list_projects` / `get_current_session_id` 等内层工具时。本文的数字与现场来自 2026-12-16 的实测，不是永久口径；工具增减或宿主行为变化后应以当时的 `cindy_mcp_list_tools` 与实测回执为准。

## 一、两套项目列表不是同一份清单

工作区里同时存在两套「项目列表」。先把要回答的问题分清，再选对应的那一个。

| 列表 | 怎么查 | 里面是什么 | 用来做什么 |
| --- | --- | --- | --- |
| 工单库的项目登记（`task_center`） | `python -m task_center --db {{WORKSPACE}}/.data/task-center.sqlite3 list_projects` | 工单体系登记过的 `project_id` / `name` / `root` | 工单归属、建单与派单前的项目身份核对；`probe` 与 `create_ticket` 认的是这一份 |
| Cindy 宿主的项目列表（`cindy_helper` 内层 `list_projects`） | `cindy_mcp_call_tool({server:"cindy_helper", tool:"call_tool", args:{name:"list_projects"}})` | 宿主本地项目记录：`working_dir` / `project_path` / `directory_name` / `alias` / `hidden` / `exists` / `last_used_at`，外加 `total` 与 `projects_root` | `send_to_session` 的 `project_path` 取这里的 `project_path`；它还是宿主界面里可打开的目录清单 |
| 会话历史目录统计（`cindy_helper` 内层 `list_workdirs`） | `cindy_mcp_call_tool({server:"cindy_helper", tool:"call_tool", args:{name:"list_workdirs"}})` | 每个工作目录的 `sessionCount` / `firstSessionAt` / `lastSessionAt` / `agentKinds`，以及 `hasMore` 与 `nextCursor` | 只用于看「会话曾经在哪些目录跑过、多少条」；**不是项目清单，不能拿来当 `project_path` 的来源** |

2026-12-16 实测的对照：

- 工单库 `task_center list_projects`：14 个项目，里面**没有**「我的知识库」。
- Cindy 宿主 `list_projects`：`total` 为 39，其中有 `%USERPROFILE%/Documents/我的知识库`，`exists: true`。
- `list_workdirs`：第一页里同一条目录显示 `sessionCount: 490`、`firstSessionAt` / `lastSessionAt` 等统计字段，但没有 `project_path` 与存在性校验，也不保证与宿主项目清单一一对应；把它的 `workingDir` 直接当项目清单会漏掉项目、也会收进只是跑过会话的临时目录。

因此：

1. 问「这个项目在工单体系里登记了吗」→ 查 `task_center` 的 `list_projects`。
2. 问「`send_to_session` 的 `project_path` 该填哪个路径」→ 查 Cindy 宿主的 `list_projects`，拿它返回的 `project_path` 原值。
3. `list_workdirs` 只当会话历史统计看，不用它替代上面任一份项目清单。

## 二、`cindy_helper` 的门面与内层工具

`cindy_mcp_list_tools({server:"cindy_helper"})` 列出的只是 `cindy_helper` 的**门面工具**。2026-12-16 实测只有 8 个：`ask_user_question_async`、`call_tool`、`list_machines`、`list_tools`、`manage_user_questions`、`request_phone_diagnostic_logs`、`request_remote_control`、`wake_machine`。

`send_to_session`、`list_sessions`、`list_projects`、`list_workdirs`、`get_current_session_id` 等都不在这张门面清单里，它们是 `cindy_helper` 的**内层工具**。门面清单里搜不到不等于不存在。

- 查某个内层工具的 schema：`cindy_mcp_call_tool({server:"cindy_helper", tool:"list_tools", args:{name:"send_to_session"}})`。
- 调用某个内层工具：`cindy_mcp_call_tool({server:"cindy_helper", tool:"call_tool", args:{name:"<工具名>", args:{...}}})`。
- 不要把 `call_tool({name:"list_tools"})` 当成查 schema 的入口：`call_tool` 只会去找名为 `list_tools` 的**内层工具**，结果通常是 `UNKNOWN_TOOL`。查 schema 走门面工具 `list_tools`，即上面的 `tool:"list_tools", args:{name:"..."}`。
- `get_ticket`、`bind_session`、`submit_result` 等工单操作不是 `cindy_helper` 工具，走 `python -m task_center --db {{WORKSPACE}}/.data/task-center.sqlite3 <操作>`；别拿 `call_tool({name:"get_ticket"})` 去找，它会返回 `UNKNOWN_TOOL`。

## 三、schema 披露门：第一次直调前先看一眼

宿主对 `cindy_mcp_call_tool` 有一道 schema 披露门：

- 第一次直调某个 `(server, tool)` 组合之前，如果没有先用 `cindy_mcp_list_tools({server, tool})` **精确**看过它的 schema，宿主不会执行这次调用，而是回一条以「Tool call did not run. Check the arguments against the definition …」开头的回执，并附上该工具的定义；定义超过 2048 字时改说去 `cindy_mcp_list_tools` 看。与此同时，这次回执会把该 schema 记为已披露。
- 收到这条回执后，**原样重发**同一条调用就会执行；它不是参数校验失败，不需要改参数、换工具名或重新构造调用。当然，先按回执/定义核对参数是否真的匹配是好事，但不要把「首次未披露」误判成「参数错了」。
- 只传 `server` 列清单（例如 `cindy_mcp_list_tools({server:"cindy_helper"})`）**不算披露**；要精确到 `{server, tool}` 才算。例如既要看内层 schema 又要调内层工具，就分别披露 `(cindy_helper, list_tools)` 与 `(cindy_helper, call_tool)`。
- 同一条 `(server, tool)` 并行发两条时，可能前一条被拒并记账、后一条直接放行；这是披露门记账顺序的结果，不是时好时坏。

正确做法是事前避开这一拒：要直调哪个 `(server, tool)`，先 `cindy_mcp_list_tools({server, tool})` 看精确 schema，再一次调用。

## 四、5–6 步正确调用顺序示例

以「查宿主项目列表，再按 schema 给已有会话发消息」为例：

1. 先披露要用的两个 `cindy_helper` 门面工具：

   ```text
   cindy_mcp_list_tools({server:"cindy_helper", tool:"call_tool"})
   cindy_mcp_list_tools({server:"cindy_helper", tool:"list_tools"})
   ```

2. 查内层工具 schema（例如 `send_to_session`，有需要再查 `list_sessions` / `list_projects`）：

   ```text
   cindy_mcp_call_tool({server:"cindy_helper", tool:"list_tools", args:{name:"send_to_session"}})
   ```

3. 列 Cindy 宿主项目，拿到 `project_path` 原值：

   ```text
   cindy_mcp_call_tool({server:"cindy_helper", tool:"call_tool", args:{name:"list_projects"}})
   ```

4. 取自己的会话标识，或列出会话做核对：

   ```text
   cindy_mcp_call_tool({server:"cindy_helper", tool:"call_tool", args:{name:"get_current_session_id", args:{}}})
   cindy_mcp_call_tool({server:"cindy_helper", tool:"call_tool", args:{name:"list_sessions", args:{workdir:"{{WORKSPACE}}"}}})
   ```

5. 按第 2 步查到的 schema 调 `send_to_session`：新建会话时 `project_path` 取第 3 步宿主 `list_projects` 的 `project_path`；投递给已有会话时显式带 `target_session_id`。回执核查看 `list_sessions` 是否多出新任务。

6. 要读工单或绑定时改走 `task_center` 命令，例如 `python -m task_center --db {{WORKSPACE}}/.data/task-center.sqlite3 get_ticket`，不要经 `cindy_helper` 找工单工具。

**不要写成这样**：把 `cindy_mcp_call_tool({server:"cindy_helper", tool:"list_projects"})` 当成顶层工具调用（`list_projects` 是内层工具，不在 `cindy_helper` 门面上）；或把 `call_tool({name:"list_tools"})` 当成查 schema 的入口（会得到 `UNKNOWN_TOOL`）。正确形态分别是第 3 步的 `tool:"call_tool", args:{name:"list_projects"}` 与第 2 步的 `tool:"list_tools", args:{name:"send_to_session"}}`。

## 五、实测现场（2026-12-16）

- 现场会话：`<session-id>`，当时在查「我的知识库」应该派到哪个项目。
- 会话日志：`%USERPROFILE%/AppData/Roaming/Cindy/pi-agent-home/sessions/2026-12-16T13-09-07-684Z_01a27ef8-8be3-736d-87df-d359c49a2323.jsonl`。
- 2026-12-16 13:17:08–13:17:36 UTC（约 28 秒、7 个模型轮次）内，先撞到 2 次「Tool call did not run」拒收（13:17:14、13:17:22），又在 13:17:25 撞到 1 次 `UNKNOWN_TOOL`；整场会话的 4 次「Tool call did not run」拒收分布在 13:09:31、13:09:38、13:17:14、13:17:22 UTC，之后才经内层 `list_tools` 拿到 `send_to_session` 的 schema 与宿主 `list_projects`；13:17:14 同一轮并行两条调用时出现一拒一过。
- 同一轮核到的对照：`task_center list_projects` 共 14 个项目，不含「我的知识库」；宿主 `list_projects` 共 39 个项目，包含 `%USERPROFILE%/Documents/我的知识库`（`exists: true`）；`list_workdirs` 里该目录有 490 条会话统计，但只是会话历史统计，不是项目清单。

以上数字与耗时为 2026-12-16 当次观测，写下来是为了说明「为什么不能靠试错摸工具」，不是要求以后每次都对上同一组数字。

## 六、跨机（多设备）工具口径（2026-12-21 实测）

- **设备清单**：`cindy_helper` 门面工具 `list_machines`（先 `cindy_mcp_list_tools({server:"cindy_helper", tool:"list_machines"})` 披露 schema）。返回 `machines.computers[]`，每台带 `deviceId` / `name` / `platform` / `availability`（`available` / `offline` / `remote_control_off` / `control_off` / `update_required` / `unreachable`）、`wol` 与 `status`；`machines.ssh[]` 是 SSH 主机记录（走 `cindy_ssh`，不是 Cindy 任务电脑）。`device` 取值用当次实时返回的 `deviceId`，不写死名字与数量；2026-12-21 当次包含本机 `Cazev's PC 主机`（`isSelf`）、`A-AAA-202611-11`、`小镇社区SSH` 与离线的 `Cazev’s MacBook Air`。
- **`send_to_session` 的 `device` 参数**：仅 create 模式（不传 `target_session_id`）有效，取 `list_machines` 的 `machines.computers[].deviceId`；省略或 `local` 表示当前宿主；不要与 `target_session_id` 同传。新建成功回执带 `wake_kind=created`、`target_session_id`、`sessionUrl`、`project_path`、`working_dir` 与 `provider_device_id`（模型实际由哪台电脑提供，`local` 表示任务所在电脑自己）。目标电脑的项目路径用 `list_projects(device)` 查，执行配置用 `list_tools({name:"send_to_session", device})` 或 `list_available_models(device)` 查。
- **投递已有远端会话**：`send_to_session` 传 `target_session_id` = `<deviceId>::<sessionId>`（`history` 类目 `list_sessions` 用 `device` 参数查到的 `id` 就是这个形式，如 `bbab76a1…::2a68828c-…`），不同时传 `device`。`list_sessions` 的 `device` 取 `local` / `all` / `list_history_devices` 返回的精确 `deviceId`，且必传 `include_deleted` / `limit` / `order`；跨设备结果按设备分组、各自分页。`get_chat_history` 可直接接收远端 session id。远端结果不含 `queuedCount`，发前核对队列用 `get_task_digest`。
- **远端回执来源**：来自远端会话的消息 origin 里 `senderSessionId` 形态是 `<deviceId>::<sessionId>`（另带 `senderSessionTitle`）；协调会话据此核对回执来自哪台电脑上的哪条远端会话，再 `record_notice` 落库。
- **远端会话链接**：`get_ticket` 的 `sessions[*]` 的 `session_url` 本机口径是 `cindy://session/<id>?device=<deviceId>`，`device` 出自本机宿主库 `sessions.agent_device_id`；本机宿主库查不到远端会话时 `device` 是 `null`、链接退回不带 `device=` 的 `cindy://session/<id>`，点开会落回本机。跨机执行设备与远端会话由中心库记录（`PRD/PRD-019-跨机执行与多设备工单跟踪.md` R2，E2 落地），不要手工拼一个假 device。
