# PRD-001：基于 Cindy 对话框的 AI 工作体系

- 状态：总体方向与集中工单方案已获用户认可，按阶段推进；本机工单核心与项目候选层已实现并测试，真实会话适配未开始。0.12 只把「回执的收件人是谁、他不在时怎么办、谁有权收尾」定下来：收件人 = 当前 owner、`claim` 之后由派单器接替到常驻会话、`answer_ticket` 与 `record_notice` 同一把尺，并追加 AC15 / AC16 与文末变更记录一行；0.13 追加「派单上下文与 PRD 引用」：工单可选 `prd_refs`、`dispatch_payload.py` 自动装配 PRD 条目与相关单摘要、`tools/start_ticket.py` 一条命令启动需求，并追加 AC17 / AC18 / AC19；0.14 只回填 AC17–AC19 的状态与证据
版本：0.14
日期：2026-12-16
- 所属项目：{{WORKSPACE}}
- 当前实施范围：先建设和测试本机工单核心，再接入真实 Cindy 会话。不开启定时自动化，不修改其他业务项目。

## 1. 我们要解决什么问题

用户希望 AI 能持续推进开发或其他工作，在合适的步骤调用模型、Skills、MCP 和工具，完成执行、检查和返工。用户需要随时知道工作进行到了哪里、结果是否合格，以及哪些事情需要自己决定。

此前的使用体验包括消息串行、子任务创建失败、多项工作在聊天中相互混淆。新方案不以修复旧功能为目标，而是让项目进度和工作依据独立于某一个对话框的记忆存在。

## 2. 已确定的架构边界

1. 不再使用 OmniFlow 插件，也不再使用伙伴功能；不将它们的排障、修复或复用作为前置条件。
2. 协调、规划、执行和验收一律通过 Cindy 普通对话框（session）完成，不用伙伴或协同 Worker 分组替代。
3. AI 工作区是协调项目，不是所有业务工作的执行目录。业务执行与验收必须归属对应业务项目。
4. PRD、工单和验收记录持久保存；聊天历史提供线索，但不是唯一的进度来源。
5. 会话间派发使用 Cindy 原生控制能力，不通过模拟点击聊天框实现。
6. 后续自动化仍使用 Cindy 原生能力；本次没有授权创建或启用定时自动化。
7. 不自动卸载旧插件、关闭旧任务或删除旧资料。

## 3. 第一版要交付什么

第一版先让用户手动触发一个完整工作闭环：

需求与验收条件确定 → 建立工单 → 派发执行 → 提交成果 → 独立验收 → 通过、返工、重新规划或等待决策。

用户应能够从工单找到对应的需求版本、执行会话、实际成果和验收结论。原执行会话中断后，新的会话可以依据这些记录继续工作。

第一版不要求 AI 自主生成任意流程，也不要求复杂看板。先提供可阅读的任务列表和详情，后续看板读取同一份状态，不能另存一份人工同步的进度。

## 4. 各类对话框如何分工

| 对话框 | 项目归属 | 负责什么 | 不得做什么 |
| --- | --- | --- | --- |
| 协调会话 | AI 工作区 | 接收目标、整理优先级、建议下一步、派发已授权工作、向用户提出决策请求 | 不把所有业务项目资料混装进同一上下文，不自行扩大授权范围 |
| 规划会话 | 对应业务项目 | 阅读相关需求，形成计划、步骤与预先确定的验收条件 | 不通过修改需求掩盖执行失败 |
| 执行会话 | 对应业务项目 | 按绑定的工单和需求版本执行，提交成果与检查证据 | 不自行宣布验收通过，不转去其他项目修改材料 |
| 验收会话 | 对应业务项目，使用独立上下文 | 按既定标准检查具体成果，记录结论和理由 | 不只依据执行者总结判断，不暗中降低验收要求 |

上述分工是职责，不意味着每项小任务都要创建四个会话。第一版规划可以由协调会话发起，但业务执行和独立验收必须分开。

**「分开」不能只写在职责表里。** 0.8 之前的情形已经重复发生过：协调会话 claim 之后自己把活儿干完，库里只有一张工单、一条会话，`get_ticket` 看上去一切正常。所以在 0.9 里，这条变成可被拒绝的事实：`claim_ticket` 必须记下发起派发的协调会话标识，`bind_session` 收到同一个标识就返回 `SELF_DISPATCH`，工单停在 `dispatching`。派发就是新开一个会话；没有会话创建能力时按 AGENTS.md 硬规则五处置，不许自己动手。

一个执行会话同一时间只处理一个工单的一个执行尝试。无关工单另建会话；同一任务返工可以复用原会话，但必须产生新的尝试记录，并重新核对需求版本。

## 5. 项目上下文如何加载

每次工作开始时必须明确：项目标识、项目目录、工单、当前步骤、执行尝试，以及所依据的 PRD 和工作流版本。

项目说明应包含目标、范围、主要资料入口、可用工具和审批边界。进入项目的 Skill 负责整理和加载相关内容，不负责凭聊天语义猜测项目归属。

项目归属不明确或与目标目录不一致时，应停止派发并澄清。只绑定项目不代表已经实现文件访问隔离；技术方案还必须确认 Cindy 权限边界，以及如何阻止越界写入。

## 6. PRD 与工作流如何管理

每个业务项目建立 PRD 文件夹。每份 PRD 记录目标、范围、排除项、验收条件、依赖、待决策问题和变更历史。

PRD 可以修订和归档，但历史版本不得被无记录地覆盖。文件夹位置不能成为判断当前有效版本的唯一依据。

一个 PRD 可以拆出多个工单；每个工单必须指向明确的 PRD 版本与验收条件。工作流模板可以复用，但每次运行有独立记录，不能共用“当前步骤”。

执行期间修改 PRD 时，需要说明影响哪些工单、哪些验收需要重做，以及现有执行应该继续、暂停还是重新规划。过期版本的成果不能自动完成新版工单。

第一版固定使用 PDSA 模板，不建设任意拖拽式流程编辑器：

- Plan：确定本次目标、方法、依赖、交付物与验收条件。
- Do：执行工作并提交实际成果与必要证据。
- Study：独立检查成果，并判断偏差来自实现、计划还是外部条件。
- Act：通过后推进；有缺陷则返工；计划不成立则重新规划；缺资料或授权则等待。

## 7. 工单至少记录哪些内容

| 记录 | 必须包含的信息 |
| --- | --- |
| 项目 | 稳定标识、名称、Cindy 项目路径、说明文档入口；登记错了可撤销（有工单时拒绝撤销） |
| PRD | 稳定标识、版本、文档位置、状态与变更说明 |
| 工单 | 标识、项目、PRD 版本、PRD 引用（`prd_refs`，PRD 编号加 R/AC 条目编号，例如 `PRD-001#AC17`）、目标、交付物（主题与形状）、排除项、依赖、验收条件、当前状态、责任人 owner（现在负责收尾的那条会话，可接替） |
| 执行尝试 | 标识、步骤、session、实际目录、模型配置、开始时间、最后活动、结束原因 |
| 成果 | 文件或其他可验证对象的位置、版本或摘要校验信息、检查证据 |
| 验收 | 对应成果版本、检查项、结论、理由、验收 session 与时间 |
| 事件 | 谁在何时触发了什么状态变化，以及依据和关联执行 |

**「谁派的」与「现在谁负责」是两个字段，不是一个。** 执行尝试上的 `coordinator_session_id` 是 *origin*——谁派的这条尝试，历史事实，永不改写；工单上的 `owner_session_id` 是 *owner*——现在谁负责把它收尾，人换了就换（`take_over_ticket`）。`claim_ticket` 同时写下两者（此刻相等）。分开的理由是一条已经付过代价的死锁：派发这张单的会话会被宿主归档，而以前回执的授权就绑在它身上，于是「派发者不在了」直接等于「这张单再没有人能负责」，一张已验收的单永远合不进去（AW-106）。

工单、执行记录、验收结论与事件集中存储在 AI 工作区的 SQLite 数据库，由统一入口更新。PRD 和成果留在各业务项目，中心通过标识、位置与版本关联；项目任务列表是中心数据的视图，不建立第二份可修改状态。

**工作流运行不单独建记录。** PDSA 各步由工单状态、执行尝试与验收记录表达：Plan 对应工单的验收条件与交付物，Do 对应一次执行尝试，Study 对应一次独立验收，Act 对应状态变化。暂停原因写入 `recover_ticket` 的 reason 与事件表。理由：在同一库里再造一份步骤状态，会出现两份进度真相，而这正是本 PRD 要消除的问题。触发再议的条件：出现并行多步骤模板，或需要步骤级审计时，再评估是否升表。

不得让各个 agent 自行写 SQL，或无协调地覆盖同一份 JSON/Markdown 状态文件。第一阶段用 Python 标准库提供本机 JSON 命令入口，以事务处理并发、状态校验与重复请求；不启动公网服务，不把 SQLite 放在同步盘上多机共写。

该入口暂属于同一操作系统账号下的可信协作工具，不是对恶意 agent 的安全隔离层。会话标识与目录字段必须在后续 Cindy 接入时由真实宿主回执核对，不能只凭调用方提供的字符串声称已验证身份。

session 状态和工单状态必须区分：会话运行结束不代表成果已提交，更不代表业务已验收完成。

## 8. 工单如何推进

| 状态 | 意义 | 允许的下一步 |
| --- | --- | --- |
| 待规划 | 目标存在，但执行条件或验收要求还不完整 | 形成计划，或请求用户决策 |
| 待执行 | 计划完整，等待依赖、授权和执行资源满足 | 领取任务并派发 |
| 执行中 | 有明确的有效执行尝试 | 提交成果、报告阻塞、暂停或取消 |
| 待验收 | 成果与证据已提交 | 创建独立验收尝试 |
| 验收中 | 正在检查指定版本成果 | 通过、返工、重新规划或请求决策 |
| 待返工 | 已记录具体缺陷 | 创建新的执行尝试，保留旧记录 |
| 受阻或待决策 | 暂不具备推进条件 | 条件解除并记录依据后恢复 |
| 已完成 | 必要验收通过且证据已记录 | 需求变化时明确重开或创建后续工单 |
| 已取消 | 用户或已授权规则终止工作 | 不自动恢复 |

阻塞记录必须说明原因、解除条件及恢复时应回到哪个步骤，不能只写“卡住了”。只有合法验收结果才能将待验收工作转为完成。

### 开工前的工单闸门

规则本身不够。本工作区前两轮的真实情况是：文档、计划、检验脚本全部做了，**中心库里工单数为 0**——所有改动绕过了工单，因为闸门只检查计划文件，而计划文件不要求有工单。

所以第一道可执行闸门放在改动落盘的那一步，而不是放在提醒里：

1. **任何会写入本仓库或其他业务项目文件的动作，先 claim 一张工单并 bind 本会话。** 只读问答、探查、写计划可以没有工单；一旦要改文件，就必须有。
2. `tools/work_gate.py --ticket <编号>` 核对：工单存在、属于本仓库所属的项目、当前尝试已绑定且处于 `running`。不满足则以非零退出并打印补救命令。**项目归属一律从仓库路径反查**，不接受 `--project` / `TASK_CENTER_PROJECT` 指定别的项目——否则一个残留的变量就能拿 B 项目的工单为 A 项目背书。数据库可用 `TASK_CENTER_DB` 覆盖，供测试与旁路演练使用。
3. 两个仓库都装了 commit 钩子（`.githooks/pre-commit`）：未设置 `TASK_CENTER_TICKET`，或该工单没有活跃尝试，提交直接被拒。
4. 钩子没有隐身开关：0.7 曾经用一个 `.task-center-enforce` 文件当总开关，缺文件就静默放行，比没钩子更危险（验收时被指出）。现在每次提交都核；要关就显式 `git config --unset core.hooksPath`，关的是哪个仓库、代价是什么，都在命令里。

钩子只能拦住“经过 git 的改动”，也能被 `--no-verify` 绕过。它提高的是默认路径的成本，不是安全边界；判断仍然靠验收。

## 9. 派发和结果回传需要保证什么

1. 先保存工单与派发意图，再调用 Cindy 创建或唤醒会话。
2. 核对并保存回执中的目标 session、实际项目和执行目录；消息投递成功不等于执行已经开始。
3. 目标忙碌并进入队列时，不重复发送相同任务。
4. 回执不确定时，先核对现有会话和执行记录，不盲目再次创建。
5. 执行者按约定提交结构化成果记录。会话间回信只是通知，工单记录才是可恢复依据。
6. 重复提交同一结果不能重复推进下一步；旧尝试迟到的结果不能覆盖新尝试。
7. 失联不直接判定失败。恢复前先核对实际产物、会话和副作用，避免再次执行已成功的动作。
8. 系统不能靠工单防重就宣称所有外部动作只会发生一次。涉及发送、发布、付费等操作，必须另有业务级去重或人工核对。

具体结果提交入口、并发领取和失败恢复机制必须在实现前验证，不能把提示词约定当成程序保证。

### 回执授权：写 owner，不写 origin

回执（`record_notice`）是「做完发一条」这条链的收口。它以前只许「派发这张单的会话」调，而那条会话会消失：

- **消失是可观测的，也是不可预测的。** 宿主会话库 `sessions` 表的 `status` 与 `last_turn_ended_at` / `updated_at` 说得清这件事：2026-11-22 实测，AW-106 的协调会话 `<session-id>` 在 `last_turn_ended_at`（08:04:08.244Z）之后 22 ms 被写成 `status=archived`；同一天另两条调度会话结束了本轮却仍是 `active`。所以规矩是「不要假设一轮结束后的会话还能收信」，不是「它一定归档」。
- **归档之后没有任何东西能替它**：`record_notice` 报 `NOT_COORDINATOR`，`merge_ticket` 报 `NO_NOTICE`，成果在库里、合并进不去。不许让人冒充那条会话的 id——那是在库里写一句假话。

**结论：授权读 owner，审计读 origin。**

| 谁 | 读哪个字段 | 为什么 |
| --- | --- | --- |
| `record_notice` 的 `session_id` 与 `target_session_id` | `tickets.owner_session_id`（当前 owner） | 「谁说这声『发了』、发给谁」是当下的事，人换了就该跟着换 |
| `answer_ticket` 的 `answered_by_session_id`（代答一个问题） | `tickets.owner_session_id`（当前 owner） | 「谁来替人落这句结论」与「谁来记回执」是同一件事：都该是现在负责收尾的那条会话。0.11 漏了这一行，于是接替之后回执能补、问题却谁都答不了（AW-118 在 `blocked` 里挂了 7 个多小时）。
| `report_notice_failure`（执行会话记自己那次失败） | 该尝试绑定的执行会话；目标读 `attempts.coordinator_session_id` | 它说的不是「送达」，而是「我发不出去、发给谁失败了」；它没有 `status` 字段，造不出 `sent` |
| `merge_ticket` 能不能过 `NO_NOTICE`（合并授权的判定） | `tickets.owner_session_id`（**间接**：那道门只看 `notices` 非空，而 `notices` 的行只有当前 owner 有权写） | 「这张单能不能合」最终由现在负责收尾的人决定；origin 不参与。想合一张没人能补回执的单，先把 owner 接替过来 |
| `take_over_ticket` 的 `new_owner_session_id` | 写 `tickets.owner_session_id` | 换的是「现在谁负责」，`revision`、尝试、提交、验收都不动 |
| 验收与事后追查（回执发给了谁、谁派的单） | `attempts.coordinator_session_id` | 这是历史事实，改掉就再也查不出当初是谁派的 |

**代价。** 接替是自报声明不是认证（`new_owner_session_id` 仍是字符串，工具没有宿主访问权）：早接替会让原 owner 随后的 `record_notice` 变成 `NOT_COORDINATOR`——一次可见的失败，不是两条同时成立的真相；`events` 里那次接替带着旧 owner、新 owner 与理由。执行会话不能给自己接替（`TAKEOVER_BY_EXECUTOR`），否则 `SELF_DISPATCH` 从后门失效。`failed` 让合并放行不等于送达：库里「一条 `sent`」与「若干条写清原因的 `failed`」是两种不同的事实。

**收件人是 owner，接替发生在派单那一刻（0.12）。** 上面那张表说的是「谁能写」，这一段说「发给谁、什么时候换人」：

- **回执的收件人只有一个定义：`tickets.owner_session_id`。** `attempts.coordinator_session_id` 只作 origin 审计，不再参与投递。两个只读工具（`tools/receipt_payload.py`、`tools/notice_payload.py`）打印的 `target_session_id` 都取 owner，所以「发给谁」与「谁有权记」永远是同一条会话——两者不相等时，`record_notice` 的 `NOT_TARGET` 就是必然的。
- **接替是派单流程的一步，不是回执失败之后的补救。** 调度建的那种派单会话 claim 完、这一轮结束就归档，「等回执到了再接替」在无人值守下永远晚一步。所以顺序改成：`claim_ticket` → **接替 owner 到一条常驻会话**（`python tools/handover_owner.py --ticket <单号> --to <常驻会话 id> --reason <一句>`，它先核「当前 owner 已不在、目标会话活着、这张单还有收尾动作可做、目标不是执行会话」）→ 才发派单消息。目标会话由人指名，**不是自动接替**；工具只拒绝那些后来会变成死锁或双重收尾的接法（owner 还活着时不许接管、目标已归档不许接、只剩合并时接替没有意义）。
- **没有常驻会话可选时不编一个。** 回执照常发，发不出去就走 `report_notice_failure` 落 `failed` 并写清「目标已归档」；推进交给下一轮 `next_action`，悬空由 `tools/wait_audit.py` 报出。「不知道收件人是谁」与「收件人不在」都落成库里的一行，不落成一句推测。
- **无人值守下不要求回执的 `wake_kind` 落在某个值上。** 没有另一条活会话可读投递回执、可核队列、可插话，所以「`wake_kind` 必须是 `queued` / `already-active`」「回执要 `delivery=steered`」这类条件在无人时不可达成。可满足的写法是：**`notices` 里有一行写清去向与原因**（一条 `sent`，或若干条 `failed` 带宿主原话），`wake_kind` 有原值就照记、没有就记 `unknown` 并在 `detail` 里注明是占位。

**不做什么。** 不拆 `NO_NOTICE`、不改 `send_to_session` 的入参、不做自动接替或自动重派、不冒充已归档会话的标识。操作细节与 AW-106 的复算命令在 `docs/protocol.md` 的「协调会话归档之后：owner 与 origin 不是一个字段」。

### 派发的载体

2026-11-17 的那几轮真实演练（`tasks/real-session-drill.md`）用的是**项目里的普通会话**：`cindy_helper` 的 handoff 类 `send_to_session` 不传 `target_session_id` 时新建任务，指定 `project_path` 与 `title`，新会话出现在该项目会话列表里，可以点开、追问、自己回传结果。

后续几轮退化的原因说清了：先把 `cindy_orca` 的 worker 当成了会话，又把一次性 subagent 当成了会话。两者都不是“项目里的 chat”：Orca worker 在协同面板里，subagent 没有界面。载体优先级因此写死：

1. **项目普通会话**（`send_to_session` 新建，指定 `project_path`）——默认载体。
2. 宿主确实没有新建任务的能力时，才用一次性独立上下文子任务，并在工单的提交说明里标清“载体是一次性子任务，无法追问”。
3. 两者都不可用——停下来告诉人，不许协调会话自己执行（§4、`SELF_DISPATCH`）。

协调会话自己的标识必须向宿主取（当前任务信息、工作区回执里的 session id）。**禁止从临时目录名、运行目录或任何路径猜一个字符串当会话标识**：猜出来的东西会进记录，但对应不到任何会话，比自报字符串更糟。

### 派单上下文与 PRD 引用（0.13）

派单上下文不再只靠协调会话手写现场段。工单先声明它依据 PRD 的哪些条目，派发工具再把条目原文、版本、关联工单摘要与最近一张已合并单的摘要自动装配进消息，让执行会话在第一次编辑之前少做定位与翻查。

**a. 工单可选字段 `prd_refs` 与校验（`INVALID_PRD_REF`）。**

- 字段名：`prd_refs`，工单上的可选字符串数组，0–50 条。
- 每一条格式固定为 `PRD-<三位编号>#<R|AC><两位编号>`，例如 `PRD-001#AC17`、`PRD-013#R2`。
- `create_ticket` 与 `revise_ticket` 接收并校验该字段。出现以下任一情形即报 `INVALID_PRD_REF`，一行不写（不建单、不改单、不落回执行）：①格式不符合上面的正则；②PRD 编号与这张单的 `prd_path` 不匹配（例如单的 `prd_path` 是 `PRD/PRD-013-工单机制的执行面.md`，引用却写成 `PRD-001#AC17`）；③同一张单里出现重复引用；④在该 `prd_path` 的当前文件里找不到对应条目（R 条目表的一行，或 AC 表的一行）。
- `planned` 状态的单可以为空（念头可以先落库）；`dispatch_payload.py` 派发时要求非空，并逐条解析成功才允许输出。

**b. `dispatch_payload.py` 自动装配与失败闸门（`PRD_REFS_MISSING` / `PRD_REF_NOT_FOUND`）。**

- 在现有骨架段与手写现场段之外，自动装配三段内容，并在输出里明确标注为自动生成（不是协调会话手写）：①按 `prd_refs` 从 `prd_path` 当前文件逐字抽取各条目原文，并带 `prd_path` 与 PRD 版本行；②通过 `ticket_links` 关联的工单号与状态摘要（`blocked_by` / `related`）；③同一 `prd_path` 最近一张已合并单的 `submissions.summary` 一行（没有就省略，不编造）。
- 现场段 `Why` / `How` / `What` / `最容易做歪的地方` 四节必须照旧由人写，并照旧过现有校验；自动段不能替代现场段，现场段也不能为空。
- 失败形态：缺 `prd_refs`（空数组或未给）时非零退出，stdout 一个字节都不打印，stderr 点名 `PRD_REFS_MISSING`；任一引用解析不到（格式坏、编号与 `prd_path` 不匹配或条目在文件里找不到）时非零退出，stdout 一个字节都不打印，stderr 点名 `PRD_REF_NOT_FOUND` 并指出是哪一条。不许打印半条消息。

**c. 骨架段的命令在任何项目根都能直接复制执行。**

- 回执命令写成 `python {{WORKSPACE}}/tools/receipt_payload.py --ticket <单号>`，不再写相对工作区根的 `python tools/receipt_payload.py`。
- `get_ticket` / `bind_session` 给出完整调用形态：`python -m task_center --db {{WORKSPACE}}/.data/task-center.sqlite3 <操作> --request-id <唯一编号> --input -`；执行会话在任意项目根复制即可运行，不必先 `cd` 到工作区。

**d. 新增 `tools/start_ticket.py` 的需求（本轮只写需求，不实现）。**

- 入口：`python {{WORKSPACE}}/tools/start_ticket.py --ticket <单号> --session-id <执行会话自取的 session id>`。
- 一条命令完成四步：①核对工单存在，且当前尝试处于 `dispatching` 或 `running`；②未绑定时用 `bind_session` 把当前尝试绑到该 session（同一会话已绑时幂等返回，不重复写）；③在项目根创建 `.worktrees/<单号>` 与分支 `ticket/<单号>`（已存在就复用或明确报告，不重复建第二个工作树）；④打印当前 criteria、`prd_refs` 对应的条目原文与回执命令。
- 失败时非零退出且不改工单状态，输出要写清做到哪一步（例如「已核对工单，未绑定」）。
- 它不替代独立验收，也不改 `bind_session` 的既有语义。

## 10. 模型、Skills、MCP 和权限如何选择

每个步骤使用明确的执行配置：职责、输入、输出、模型、所需 Skills、允许的工具、验收规则和停止条件。

第一版提供少量固定配置，不要求 AI 自动比较全部模型。模型不可用时报告并按预先授权的规则处理，不擅自切换账号、电脑或供应商。

验收使用独立上下文；可以选不同模型，但不同模型不能代替真实检查。模型与工具的精确可用项，以 Cindy 当前能力查询为准。

## 11. 第一轮试点怎样做

建议使用一个经用户确认的隔离试点项目，完成低风险文档任务，例如按给定材料制作一份检查清单。该例子只用于测试，不代表业务方向已经选定。

先完成一次正常派发和验收，再注入一次缺陷，验证拒收、返工和再次验收。然后模拟执行中断，验证新会话能从记录接手。

增加第二个隔离项目后，再测试跨项目隔离与真实并发。不能仅凭建立了两个 session 就宣称并行成功，必须记录实际执行区间。

通过这些试验后，再接入真实业务项目。试点不涉及发布、删除、付款、对外发消息或改动生产数据。

## 12. 验收标准

状态列只表达该条**是否已被证据满足**：`已验证` 指有可指到的测试或演练记录；`部分验证` 指核心逻辑已验证、端到端场景未验证；`未验证` 指没有任何证据。任何一条都不得用一句概括代替。

| 编号 | 要求 | 状态 | 证据 |
| --- | --- | --- | --- |
| AC01 | 协调、执行与验收使用 Cindy 普通 session，不调用 OmniFlow 或伙伴 | 部分验证 | 架构已定（§2）；本机核心不涉及派发，真实会话适配未开始 |
| AC02 | 每次执行可追溯到明确项目、工单和需求版本；错误项目绑定被拒绝 | 已验证 | `test_binding_wrong_project_directory_rolls_back`、`test_cross_project_query_rejected`、`test_prd_path_cannot_escape_project` |
| AC03 | 用户能从任务列表进入详情，找到 session、成果和验收依据 | 部分验证 | `get_ticket` / `events` 可查全部要素；列表与详情界面未做 |
| AC04 | 执行完成但未验收的工单不显示为已完成 | 已验证 | `test_submit_has_receipt_but_not_done` |
| AC05 | 故意提交的不合格成果被拒收；修复后重验，历史保留 | 已验证 | `test_reject_rework_accept_keeps_both_attempts`、`tasks/real-session-drill.md` |
| AC06 | 原执行会话中断后，新会话依据记录接手，不要求重讲背景 | 已验证（隔离试点） | `tasks/real-session-drill.md` 中断接手演练：执行会话 0d24b667 留下草稿，recover 后由 62cc5384 接管完成 |
| AC07 | 重复派发、重复回报和迟到结果不导致重复推进或错误覆盖 | 已验证 | `test_exact_retry_returns_original_receipt`、`test_two_processes_cannot_claim_twice`、`test_late_recovery_intent_cannot_supersede_new_attempt` |
| AC08 | PRD 变更后识别受影响任务，不把旧结果当新版验收依据 | 已验证 | `test_changed_prd_blocks_submit_until_explicit_revision`、`test_artifact_or_prd_changes_block_acceptance` |
| AC09 | 两个隔离项目中独立任务实际执行区间重叠，且不混用材料 | 部分验证 | `tests/test_concurrency.py` 3 项：两条尝试用 Barrier 同时停在 running，事件时间戳算出区间重叠，串行变异下重叠为负（断言有效）；跨项目查工单 `PROJECT_MISMATCH`、引用他项目文件 `PATH_OUTSIDE_PROJECT`、同会话双绑 `CONFLICT`。`examples/dual_project_drill.py` 实测重叠 0.022 s。执行者仍是本机两条线程，真实 Cindy 会话对并行未做（依赖 AC01 的适配） |
| AC10 | 缺权限、范围冲突或超过返工限制时停止并请求决策 | 部分验证 | `cancel_ticket` / `recover_ticket` 可用；返工上限计数未实现，阻塞无专用状态 |
| AC11 | 没有工单与已绑定尝试时，改动无法落盘 | 部分验证 | `tools/test_work_gate.py` 13 项全列：放行 1（已绑定 running）；拒绝 8（`ready`、只 claim 未绑定、未知工单、跨项目反查、指定他项目、已提交待验收、库缺失、未给工单号）；`--list` 只列活跃尝试 1；无隐身开关 1；真正跑一次 `git commit` 的端到端 2（拦截、放行各一）。未覆盖：`--no-verify` 可绕过，直接写文件不经 git 的路径也拦不住 |
| AC12 | 协调会话不能把工单派给自己：同一会话 claim 与 bind 被拒 | 部分验证 | 0.9 要求：`claim_ticket` 必填 `coordinator_session_id`，`bind_session` 同标识返回 `SELF_DISPATCH`；证据与实现同批交付（AW-006），测试在 `tests/` 里可复跑。未覆盖：标识仍是自报字符串，换一个字符串就绕过了；只能拦住「忘了开新会话」这一类 |
| AC13 | 回执授权读 owner（`tickets.owner_session_id`），审计读 origin（`attempts.coordinator_session_id`）：未接替时非 owner 记回执报 `NOT_COORDINATOR` 且不写行；`take_over_ticket` 之后新 owner 能记回执、`merge_ticket` 能写合并记录，origin 一个字不改 | 已验证 | 证据：`python -m unittest discover -s tests -p "test_owner.py"` 9 项全绿（含未接替时 `NO_NOTICE`、接替后合并通过、origin 不变、四条拒绝路径）；schema 15（14 → 15 加 `tickets.owner_session_id` 并按当前尝试回填；13 → 14 是 AW-106 先落地的 `requester_session_id` 与 `notices.message_id`）见 `test_migrate.py` 的 `test_upgrade_from_v13_adds_owner_session_id_and_backfills_it`。反例：加了 owner 之后变成谁都能写回执，或仍让一个字段同时承担「谁派的」与「谁负责」 |
| AC14 | 执行会话在目标会话归档时有一条落 `failed` 的路径，且造不出 `sent`：`report_notice_failure` 没有 `status` 字段，`session_id` 必须是该尝试绑定的执行会话，`target_session_id` 必须是该尝试的 origin；记完之后 `merge_ticket` 过得去，记录人写在同一次调用的成功事件里 | 已验证 | 证据：`python -m unittest discover -s tests -p "test_notice_failure.py"` 7 项全绿（含带 `status` 报 `INVALID_INPUT`、只有绑定的执行会话能记、记完能合并）。反例：把失败回执记成 `sent`，或放开 `record_notice` 让执行会话宣告送达 |

| AC15 | 无人值守时回执的收件人是当前 owner，且派单器 `claim` 之后能把 owner 接替到一条活着的常驻会话：接替之后 `python tools/coordinator_state.py --ticket <单号>` 打印 `verdict: OWNER_ACTIVE`，新 owner 的 `record_notice` 落得下去；`answer_ticket` 的代答授权读 owner，与 `record_notice` 同一把尺 | 已验证 | 证据：`python tools/test_handover_owner.py` 10 项全绿（含副本库上「协调会话已归档」的完整现场：`claim` → 接替 → `get_ticket` 的 `owner_session_id` 指向活会话 → 新 owner 的 `record_notice` 成功）；`python -m unittest discover -s tests -p "test_answer_owner.py"` 6 项全绿（接替后新 owner 能代答、origin 被拒、执行会话仍 `SELF_ANSWER`）。反例：接替之后回执能补、问题仍谁都答不了（两把尺）；或为了认归档会话语再加一个白名单 |
| AC16 | 「该不该接替」有前置判据，不是谁想接就能接：当前 owner 在宿主里还活着时拒绝（`OWNER_STILL_ACTIVE`）、目标会话已归档或查不到时拒绝（`TARGET_NOT_ALIVE`）、`done` 且已有合并记录或回执时拒绝（`NOTHING_TO_TAKE_OVER`，合并不认会话）、查不出宿主状态时退出 2（`UNKNOWN`）；每条都一行不写 | 已验证 | 证据：`python tools/test_handover_owner.py` 里四条拒绝用例与 `test_unknown_is_not_a_yes` 各断言退出码与 owner 未变。反例：让一个会话在 owner 还活着时把 owner 接到自己身上，两个会话都以为自己该写合并记录（AWK-103 的现场，靠 `ALREADY_MERGED` 才没写成两条） |
| AC17 | 工单 `prd_refs` 校验可判：在副本库 `create_ticket` 传合法引用（如 `PRD-001#AC17`、且 `prd_path` 匹配）回显成功；传不存在的条目（如 `PRD-001#AC99`）、PRD 编号与 `prd_path` 不匹配、格式错误或重复引用时报 `INVALID_PRD_REF` 且一行不写 | 已验证 | 证据：AW-194（review `<session-id>` accept、合并 `0a6f32c43239`）新增 `tests/test_prd_refs.py` 11 项，全量测试 `tests/ 416 OK；tools/ 673 OK` 合计 1089 项，见 `tasks/closing-R-030.md` §2。反例：非法引用被收下，或拒绝时的错误码不是 `INVALID_PRD_REF` |
| AC18 | `dispatch_payload.py` 自动装配与失败闸门可判：带 `prd_refs` 的单输出里含 PRD 版本行与条目原文、`ticket_links` 相关单摘要，且自动段标明是自动生成；空 `prd_refs` 或解析不到时非零退出、stdout 零字节、stderr 点名 `PRD_REFS_MISSING` 或 `PRD_REF_NOT_FOUND` | 已验证 | 证据：AW-195（review `<session-id>` accept、合并 `bcac56715758`）新增 `tools/test_dispatch_payload.py` 25 项，见 `tasks/closing-R-030.md` §2。反例：输出只有手写现场段没有自动段；或解析失败仍打印半条消息 |
| AC19 | `tools/start_ticket.py` 可判：带合法 ticket 与 session-id 运行后，回执里的尝试已绑定该 session、`.worktrees/<单号>` 存在、criteria 与 `prd_refs` 条目已打印；重复运行幂等；工单/尝试状态不对时非零退出且状态不变 | 已验证 | 证据：AW-196（review `<session-id>` accept、合并 `a998997d7143`）新增 `tools/test_start_ticket.py` 10 项，见 `tasks/closing-R-030.md` §2。反例：脚本跳过 `bind_session` 仍返回 0，或重复运行建出第二个工作树 |

AC01、AC03、AC10 尚未满足，不得据此宣称全流程可用。

## 13. 后续阶段做什么

人工触发的闭环稳定后，再启用验收通过后的自动推进、定时兜底检查、并发控制、费用与时间上限，以及面向决策和阻塞的看板。

自动推进只能在现有授权范围内进行。用户取消或暂停的工作不能被巡检自动重新启动。需要审批时，审批必须绑定具体动作和版本。

跨设备运行、任意工作流生成、自主修改验收标准、完整 Jira 功能和大规模历史迁移不在第一版范围内。

## 14. 当前能力证据与待验证事项

已读取的 Cindy 工具声明表明：可以指定项目创建普通 session，选择运行模型和目录，可选独立 Git worktree；已有会话忙碌时投递会排队；可以查询 session 运行状态，也有定时自动化入口。

普通独立 session 不自动建立父子编排或结果回传。真实并发、稳定回传、异常恢复与文件访问隔离尚未完成端到端验证。

本 PRD 不以工具声明代替实际测试，也不承诺尚未确认的事件订阅或后台常驻能力。

已实现但 PRD 尚未覆盖落点的：项目候选层（`task_center/probe.py`，只读、不落库）已按派生式方案完成，`SCHEMA_VERSION` 保持 2；它只产出候选，不参与绑定判定，因此不影响 AC02。

## 15. 待决策与已决事项

每条必须有归属：`待决` 或 `已决（日期）｜结论`。只改正文不改这里、或只改这里不改正文，都算没改。

**已决**

| 编号 | 结论 | 影响 |
| --- | --- | --- |
| D1 | 已决（2026-11-17）｜用集中工单方案：SQLite 单机核心优先，先测试再接入真实会话 | §7、§8；本机核心已完成 |
| D2 | 已决（2026-11-17）｜隔离试点在 `_sandbox/` 内进行，不改已有业务项目 | §11；闭环与中断接手已演练 |
| D3 | 已决（2026-11-17）｜工作流运行不单独建记录：PDSA 由工单状态、执行尝试与验收记录表达，暂停原因进 `recover_ticket` 的 reason 与事件；触发再议的条件写在 §7 | §6、§7；不新增 `workflow_runs` 表，schema 升 3 只为交付物字段 |
| D4 | 已决（2026-11-17）｜工单增加必填交付物字段 `deliverable`（schema 3）；`create_ticket` 必填，`revise_ticket` 可选改，不传则保留原值 | §7、§8；`protocol.md` 已同步，新增 3 项测试 |
| D5 | 已决（2026-11-17）｜「改动必须有工单」用 commit 钩子做确定性拦截：先 claim→bind，再提交；只读问答不受约束 | §8 新增「开工前的工单闸门」、§12 AC11、AGENTS.md 硬规则四 |
| D6 | 已决（2026-11-17）｜协调会话只派发不执行：claim 记 `coordinator_session_id`，bind 拒绝同一标识。理由：派发曾经真实发生过（见 `tasks/real-session-drill.md`），后来退化成协调会话自己做，而记录里看不出区别 | §4、§12 AC12、schema 4；已有库用 `migrate` 升级，不重建 |
| D7 | 已决（2026-11-17）｜派发载体优先级：项目普通会话（`send_to_session` 新建，带 `project_path`）→ 一次性子任务（需标注）→ 停下问人。协调会话标识必向宿主取，禁止拆路径名 | §9「派发的载体」；AGENTS 硬规则五 |

**待决**

当前无。新问题按同样格式登记，不直接写进正文。

**下一步动作**（不需要决策，按序做）

1. 为 Cindy 会话派发与结果提交增加适配层，核对真实项目、目录和 session 回执。
2. 用实际会话验证交接、独立验收和恢复，再评估看板及定时自动推进。
3. AC09 的剩余部分：把进程内两条线程换成两条真实 Cindy 会话，与第 1 条共用适配层。

## 变更记录

| 版本 | 日期 | 变更 |
| 0.14 | 2026-12-16 | 回填 AC17–AC19 状态与证据：AC17 / AC18 / AC19 由「待验证」改为「已验证」，证据分别引 AW-194（review `<session-id>`、合并 `0a6f32c43239`、`tests/test_prd_refs.py` 11 项 + 全量 1089 项）、AW-195（review `<session-id>`、合并 `bcac56715758`、`tools/test_dispatch_payload.py` 25 项）、AW-196（review `<session-id>`、合并 `a998997d7143`、`tools/test_start_ticket.py` 10 项）与 `tasks/closing-R-030.md` §2，保留原反例；仅此三行状态与证据、头部版本与本条记录变动，其余条文与 AC01–AC16 零改动 |
| 0.13 | 2026-12-16 | 追加「派单上下文与 PRD 引用」（AW-193，依据 2026-12-16 派单机制诊断）：①`§7` 工单行补可选 `prd_refs`（`PRD-<三位编号>#<R|AC><两位编号>`，0–50 条，`create_ticket` / `revise_ticket` 校验，非法报 `INVALID_PRD_REF`）；②`§9` 末尾新增「派单上下文与 PRD 引用（0.13）」：`dispatch_payload.py` 自动装配 PRD 条目原文/版本/相关单摘要与最近已合并单摘要，缺引用或解析失败分别报 `PRD_REFS_MISSING` / `PRD_REF_NOT_FOUND` 且 stdout 零字节，骨架段命令改成绝对路径，并登记 `tools/start_ticket.py` 四步需求（本轮只写需求不实现）；③`§12` 表尾追加 AC17 / AC18 / AC19（待验证，各带反例）。`§1`–`§6`、`§8`、`§10`–`§15` 与 AC01–AC16 零改动 |
| 0.12 | 2026-11-23 | 把「回执的收件人是谁、他不在时怎么办、谁有权收尾」定下来（AW-122）：①收件人只有一个定义——`tickets.owner_session_id`，两个只读工具打印的 `target_session_id` 都取它，origin 只作审计；②接替从「回执失败后的补救」改成「派单流程的一步」：`claim_ticket` 之后、发派单消息之前，派单器用 `tools/handover_owner.py` 把 owner 接到一条活着的常驻会话（工具先核「当前 owner 已不在、目标会话活着、这张单还有收尾动作可做、目标不是执行会话」，owner 还活着或目标已归档都拒绝），不新增宿主能力、不自动接替；③`answer_ticket` 的代答授权从 origin 改成 owner，与 `record_notice` 同一把尺（0.11 的表格漏了这一行，结果接替之后回执能补、问题谁都答不了）；④无人值守下不再要求 `wake_kind` 落在 `queued` / `already-active`，改成「`notices` 有一行写清去向」。新增 §9 的四条说明与 AC15 / AC16；§1–§8、§10–§15 与 AC01–AC14 零改动。`docs/protocol.md`、`docs/无人值守派单.md`、`AGENTS.md` 与代码同一工单同步 |
| 0.11 | 2026-11-22 | 把「授权」与「审计」拆成两个字段（AW-114）：`attempts.coordinator_session_id` 只表示 origin（谁派的，历史事实，永不改写），新增 `tickets.owner_session_id` 表示 owner（现在谁负责收尾，`take_over_ticket` 可接替）。schema 顺延到 15：AW-106 先落地、已占用 14（`tickets.requester_session_id` 与 `notices.message_id`），14 → 15 才加 owner 并按当前尝试回填。`record_notice` 的授权与投递目标、合并的闭环判定读 owner；执行会话自己那次没送到的回执走 `report_notice_failure`（只落 `failed`，没有 `status` 字段所以造不出 `sent`）。起因是 AW-106：`done` + `accept` + `notices` 0 + `merges` 0，派发它的协调会话被宿主归档，`NOT_COORDINATOR` 与 `NO_NOTICE` 合起来把这张单锁死。新增 §9 子节「回执授权：写 owner，不写 origin」、§7 的一段说明与 AC13 / AC14；§1–§6、§8、§10–§15 与 AC01–AC12 零改动（原 §9 其余内容一字未改）。`docs/protocol.md` 与代码归 AW-114，同一工单同步 |
| --- | --- | --- |
| 0.1 | 2026-11-17 | 按用户确定的 Cindy 普通会话架构创建首版；明确排除 OmniFlow 和伙伴。 |
| 0.2 | 2026-11-17 | 用户认可集中工单、分项目资料、统一提交、独立验收并要求推进；确定 SQLite 单机核心优先，明确可信协作及后续真实会话验证边界。 |
| 0.3 | 2026-11-17 | 本机核心完成并通过独立普通会话审查；根据审查修复恢复需绑定尝试、审计状态不被覆盖、外部库校验、PRD 位置快照、已完成工单重开需确认。 |
| 0.4 | 2026-11-17 | §12 验收标准改为带状态与证据的表格，删除「以上均为待实现」的过期概括；§15 拆为已决 D1-D2 与待决 D3-D4；§14 补充项目候选层已完成；补记 workflow 运行记录无落点。正文未改需求条目。 |
| 0.5 | 2026-11-17 | D3 已决：工作流运行不单独建记录，PDSA 由工单、尝试、验收隐式表达（§7 删去对应字段行并写明理由与再议条件）；D4 已决：工单必须记录交付物主题与形状，schema 升 3。新增 `.agents/skills/plan-gate` 与 `tools/doc_gate.py`，规划必须留可校验的计划文件。 |
| 0.6 | 2026-11-17 | §7 项目记录补「可撤销的错误登记」；新增 `list_projects`、`unregister_project`（有工单时拒绝）。§12 AC09 由未验证改为部分验证，挂双项目并发演练与材料隔离证据；未满足清单随之调整。§15 下一步动作第 3 条改为 AC09 的真实会话部分。 |
| 0.7 | 2026-11-17 | 新增 D5 与 §8「开工前的工单闸门」：任何改动先 claim→bind，`tools/work_gate.py` 核对，commit 钩子拦截无工单提交。新增 AC11（部分验证：钩子能拦 git 路径，挡不住 `--no-verify` 与直接写文件）。原因：此前两轮所有改动绕过工单，库里工单数为 0。 |
| 0.8 | 2026-11-17 | 按首次独立验收的拒收意见修正：项目归属只能从仓库反查，关掉 `--project`/`TASK_CENTER_PROJECT` 的旁路；删掉 `.task-center-enforce` 隐身开关（缺文件静默放行）；去掉钩子里的死代码；AC11 证据改按实际用例数计。新增两项真跑 `git commit` 的用例。 |
| 0.9 | 2026-11-17 | 新增 D6 与 AC12：协调会话不得执行，claim 记 `coordinator_session_id`、bind 同标识返回 `SELF_DISPATCH`；schema 升 4，旧库用 `migrate` 升级不重建。原因：早间的派发是真的，之后几轮退化成协调会话自己写完、自己提交，而记录里看不出区别。 |
| 0.10 | 2026-11-17 | 新增 D7 与 §9「派发的载体」：项目普通会话（`send_to_session` 新建）优先，一次性子任务需标注，两者都不可用则停下；协调会话标识必须向宿主取，禁止拆路径名猜。原因：我把 Orca worker 与 subagent 当成了会话，两次都没派到项目里的 chat。 |
