# PRD-001：基于 Cindy 对话框的 AI 工作体系

- 状态：总体方向与集中工单方案已获用户认可，按阶段推进；本机工单核心与项目候选层已实现并测试，真实会话适配未开始。0.12 只把「回执的收件人是谁、他不在时怎么办、谁有权收尾」定下来：收件人 = 当前 owner、`claim` 之后由派单器接替到常驻会话、`answer_ticket` 与 `record_notice` 同一把尺，并追加 AC15 / AC16 与文末变更记录一行；0.13 追加「派单上下文与 PRD 引用」：工单可选 `prd_refs`、`dispatch_payload.py` 自动装配 PRD 条目与相关单摘要、`tools/start_ticket.py` 一条命令启动需求，并追加 AC17 / AC18 / AC19；0.14 只回填 AC17–AC19 的状态与证据；0.15 新增 §16「主理会话与方案简报」：主理会话角色、六节方案简报、简报路径与 `brief_gate` 闸门，§12 追加 AC20–AC22，只增不改既有条文与 AC01–AC19；0.16 在 §16 追加拆解规则、验收分档、执行前 outline 与 brief 注入、会话复用四节，§12 追加 AC23–AC25，并同步 `docs/brief-template.md`、`docs/briefs.md`、`AGENTS.md` 与 `ticket-dispatch` SKILL（工具实现另单）；0.17 新增 §17「需求变更与计划对账」：活简报与变更记录、对账五步与六类变化处置、结果包工单粒度、planned 池治理，§12 追加 AC26–AC28，并同步 `docs/brief-template.md`、`docs/briefs.md`、`AGENTS.md` 与 `ticket-dispatch` SKILL（只增不改旧条文）；0.18 新增 §18「上下文落盘与子任务问答」：先落盘再开单（聊天不是执行上下文）、子任务开工自检与默认用 `send_to_session` 消息回问 owner 母会话（`ask_ticket` 仅可选记录，含 blocked 期间不能 submit_result 与 owner 必须 answer_ticket 才回 running 的限制）、母会话指引边界与跨项目自检，§12 追加 AC29–AC31，并同步 `docs/briefs.md`、`AGENTS.md` 与 `ticket-dispatch` SKILL（只增不改旧条文）；0.19 回填 §12 AC20–AC31 状态与证据（AC20–AC29 已验证、AC30/AC31 部分验证，保留原反例）并落盘 `tasks/pilot-R-032-observations.md` 试点观测记录，只改头部与这 12 行，不改正文与 AC01–AC19；0.20 新增 §19「规划准入与防碎片化」：简报 §5 两态（本轮承诺包 / 候选不建单）与承诺包上限 2、别漏=候选映射、planned 准入四问与组合层验收，§12 追加 AC32–AC34，并同步 PRD-014、AGENTS、docs 与 ticket-dispatch SKILL；0.21 回填 §12 AC32–AC34 状态与证据（AC32 已验证、AC33/AC34 部分验证，保留原反例）并记录 cindy-harmony 对账样本（CH-220/221 降候选），只改头部与这 3 行，不改 AC01–AC31；0.22 修 §17 与 §19 的 planned 口径字面冲突（两态口径、planned 只收近期承诺包、已完成承诺包移出计数），头部与变更记录同步；0.23 新增 §20「目标契约式派单」：目标层归协调会话（Why、上下文、边界与契约、结果判据与反例、开单前已有的回归闸门），方法层归执行会话（改哪几个文件、补什么测试、怎么验证自己定并写进 outline 与提交证据），并修正 §16–§19 与它矛盾的旧条文（写域降到目录或模块范围、现场段 How 改为契约与边界、outline 须含自己写的方案与取舍并在开工后发一句方案、三问自检加第四问、验收按目标判且 checks 必含是否服务 Why），§12 追加 AC35 并同步 AC31 的四问自检口径；0.24 新增 §21「上下文包：派单前的上下文编译」：改版 / 重做 / 续做 / 换方向 / 引用既往尝试 / 跨会话接续必须带上下文包（固定八块、从旧会话旧稿与反馈驳回记录取材、提炼不搬运），纯新任务可显式无历史声明或迷你包但不得静默省略，跨机远端读不到本机路径时必须给共享 / HTTP 可读地址或关键摘要并先复述；§12 追加 AC36，并同步模板与入口；0.25 新增 §22「任务编排与并行派发」：主持智能多任务 / 并行派发前先写任务编排表（固定字段、并行三条件、串行与 join、list_machines 与 allow_parallel 上限 2、回执驱动跟踪），适用于视频、PSD 等所有主持与跨机非工单派发，§12 追加 AC37 并同步模板与入口；0.26 新增 §23「主持非工单直接派发包」：主持智能非工单直接 `send_to_session` 派发（含改版 / 重做 / 续做 / 换方向 / 返工）前必须先写派发包，包含四节现场段、上下文包（或显式无历史声明）、任务编排表（或单任务串行声明），跨机必须给可读地址或关键摘要并要求远端先复述；派发包落点 `.data/untracked/dispatch-packs/<slug>/`，入口 `tools/host_dispatch_payload.py` 校验合格才输出完整消息、失败非零且 stdout 零字节；§12 追加 AC38 并同步入口；0.27 新增 §24「无人值守告警去重与冷却」：无人值守代理叫人前先用 `tools/patrol_alert.py` 做跨轮持久化的 key + fingerprint 判定与冷却（默认 6 小时），首次 / 指纹变化 / 冷却到期才提醒、冷却内静默并给下次时间，`check` 只读、`record` 原子写入、状态文件损坏显式报错不静默当首次，§12 追加 AC39 并同步 `docs/无人值守派单.md`；0.28 新增 §25「交付核验与等待超时兜底」：任何声称交付必须给可验证落点（本地绝对路径 / HTTP 地址）与核验口径（存在、字节数、SHA-256 或 HTTP GET 200 / 长度），接收方当场核验通过才算交付，等待必须写超时时间、主动检查与升级动作，夜间 / 长等待须定时检查兜底，适用于视频 / PSD 等所有主持与本地 / 跨机 / 工单 / 非工单，§12 追加 AC40 并同步指南与入口；0.29 新增 §26「值守识别等下游、主持直发运行时台账与自动落地核验」：值守识别派给下游后超时无回话/回执，直发合格落盘同时写结构化运行台账，只读核对命令复用既有交付核验与告警冷却口径列出超期与取不到/不可达/不符，§12 追加 AC41 并同步入口
版本：0.29
日期：2026-12-22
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
| AC20 | 主理会话在非平凡目标开第一张单之前产出可过 `python tools/brief_gate.py <brief.md>` 的六节方案简报（路径 `.data/untracked/briefs/<slug>/brief.md`），六节齐全且正文非空 | 已验证 | 证据：试点方案简报 `.data/untracked/briefs/lead-brief-v2/brief.md` 六节齐全，`python tools/brief_gate.py .data/untracked/briefs/lead-brief-v2/brief.md` 退出 0（闸门通过，六节字数齐全）；简报底座 AW-203 验收通过并合并（review `<session-id>`、merge `fb38a78604d8`）。反例：只写「先思考再开单」口号而没有六节简报，或六节只剩标题、正文为空 |
| AC21 | `AGENTS.md` 入口与 `docs/briefs.md` 写明「非平凡目标先写方案简报再开单」的默认路径、六节模板位置（`docs/brief-template.md`）与闸门命令（`python tools/brief_gate.py <brief.md>`） | 已验证 | 证据：`AGENTS.md`「进来先做什么」与 `docs/briefs.md` 写明先写方案简报再开单的默认路径、六节模板位置 `docs/brief-template.md` 与闸门命令 `python tools/brief_gate.py <brief.md>`（grep 命中）；AW-203 验收通过并合并（review `<session-id>`、merge `fb38a78604d8`）。反例：入口只有一句「先思考」但没给简报路径、模板或命令 |
| AC22 | 试点按方案简报开执行包，并留下与旧流程的对照指标记录（至少含目标完成时间、会话/交接数、用户纠正次数、理解/方案类返工比例） | 已验证 | 证据：`tasks/pilot-R-032-observations.md` 已落盘（本单），含四类指标终值与旧流程基线对照：目标完成时间 01:27:30Z–02:20:00Z 约 52.5 分钟（7 张 AW-203–AW-209 全合并）、会话/交接数 7 单新建 5 个会话（执行 18c74e12 复用 AW-205–209 五单、验收 a7890bea 复用 5 次评审/4 单、主理会话直验 2 单）、用户纠正 6 次、理解/方案类返工 0/7（总 reject 1/8=12.5% 为 AW-204 stderr 实现缺陷）。反例：试点只开单不记录对照指标，或把执行包写成与简报无关的清单 |
| AC23 | 验收分档落地：`SELF_REVIEW` 不变（执行者不能验收自己）；普通单可由主理会话直接做意图验收，`reviewer_session_id` 写主理会话自己且必须重读实际 diff/artifacts 并跑命令；高风险单（schema/数据迁移、安全、跨项目、大范围核心机制、主理会话自己执行过的单）必须另开独立验收会话，且独立验收消息带简报的成功判据与边界；批次/里程碑验收按成功判据做不逐字面挑错 | 已验证 | 证据：规则文本在 PRD-001 §16「验收分档」、`docs/briefs.md` 与 `ticket-dispatch` SKILL；批次/里程碑验收按成功判据做。实单记录：主理会话直验 AW-206（review `<session-id>`、merge `83e774a3485c`）与 AW-208（review `<session-id>`、merge `cbf5dc12cb25`）；独立验收 AW-207（review `<session-id>`、merge `6b5330f45161`）与 AW-209（review `<session-id>`、merge `00dee1a1250e`）。反例：一刀切取消独立验收，或允许执行者自验，或主理会话只看执行者 summary 就 accept |
| AC24 | 拆解规则与简报 §5 四栏写入 PRD 与模板且可检查：五条规则（对应成功判据、写域列出且重叠合并或串行、按结果边界不按截图/控件切、默认从粗开始、简报可随执行修订留理由）与 §5 每条包固定四栏（`包名 / 对应结果与成功判据 / 写域 / 依赖`）见 PRD-001 §16 与 `docs/brief-template.md`，`docs/briefs.md` 同步 | 已验证 | 证据：`grep -c 「写域」` 命中 PRD-001 §16 与 `docs/brief-template.md` 的四栏模板（包名 / 对应结果与成功判据 / 写域 / 依赖）；试点简报 `lead-brief-v2/brief.md` §5 按四栏列表填写 E1–E7；`tools/brief_gate.py` 已实现 §5 四栏检查并有 16 项测试（AW-207 review `<session-id>`、merge `6b5330f45161`）。反例：按截图/界面控件拆单，或 §5 只写一句话不列写域与依赖 |
| AC25 | 会话复用与 brief 注入/outline 口径写入规则与入口：同 Epic/同领域优先复用空闲且写域不冲突的既有执行会话（`send_to_session` 带 `target_session_id`，该会话自己 `start_ticket.py` 绑定新 attempt），无合适或需并行/隔离才新建；执行会话执行前读 brief 并写 3–7 步 outline 且提交时引用；`AGENTS.md` 硬规则五、`docs/briefs.md` 与 `ticket-dispatch` SKILL 同步且不丢 `SELF_DISPATCH`、`start_ticket` 与回执 `target_session_id` | 已验证 | 证据：四处文档关键字（`AGENTS.md` 硬规则五、`docs/briefs.md`、`ticket-dispatch` SKILL、PRD-001 §16）命中且保留 `SELF_DISPATCH`、`start_ticket` 与回执 `target_session_id`（AW-205 review `<session-id>`、merge `82ca5ab522ee`）；真实复用：执行会话 `18c74e12` 连续复用 AW-205→AW-209 五单，验收会话 `a7890bea` 复用 5 次评审/4 单；brief 注入已由 `dispatch_payload.py --brief` / `start_ticket.py --brief` 落地（AW-207 merge `6b5330f45161`），AW-208/209 派单消息含自动注入段；`.data/untracked/AW-205..210/outline.md` 含执行前 outline 且被提交 evidence 引用。反例：仍默认每条单新开执行会话，或派单消息不带 brief 与成功判据，或改 AGENTS 时丢掉 `SELF_DISPATCH` / 回执 `target_session_id` |
| AC26 | 活简报与变更对账记录：每次用户追加新需求或调整方向，先更新对应简报（成功判据 / 边界 / 第 5 节包）并在简报末尾「变更与对账记录」追加一行（日期、用户原话或变化要点、受影响工单、保留/修订/合并/取消/新增的处置与原因）；`docs/brief-template.md` 有该记录可复制模板，`docs/briefs.md` 同步；新单只在写回裁决之后产生 | 已验证 | 证据：`docs/brief-template.md`「变更与对账记录」表头关键字命中；试点简报 `lead-brief-v2/brief.md` 末尾有 4 行对账记录（日期、变化要点、受影响工单 AW-203–AW-208、处置与原因），新单在写回裁决后建立；规则落地 AW-206（review `<session-id>`、merge `83e774a3485c`）与 AW-208（review `<session-id>`、merge `cbf5dc12cb25`）。反例：新方向直接开单不更新简报，或简报一次写死后不再记录变更 |
| AC27 | 对账五步与六类变化处置 + planned 池治理写入规则与入口：PRD-001 §17、`docs/briefs.md`、`AGENTS.md`「进来先做什么」与 `ticket-dispatch` SKILL 写清五步（归类→扫 brief 与 planned/ready/在途单→逐张裁决→先写回 brief→再派单）、六类变化处置（补充细节不开单、改包结果 `revise_ticket`、改边界或不做 `cancel_ticket` 并处理下游、同写域并入现有包、独立结果才新增、全新目标新写 brief 并对旧单逐张裁决）；`planned` 单必须可追溯某份 brief 的包与成功判据，孤儿单先补来源或取消；`cancel_ticket` 不是硬删、留审计，被取消前置不算满足 `blocked_by`（只有 `done` 算） | 已验证 | 证据：PRD-001 §17、`docs/briefs.md`、`AGENTS.md`「进来先做什么」与 `ticket-dispatch` SKILL 写清对账五步、六类变化处置、cancel_ticket 留审计与 blocked_by 下游处理（AW-206 review `<session-id>`、merge `83e774a3485c`）；一次真实新需求触发对账：`lead-brief-v2/brief.md` 变更与对账记录第 3–4 行记用户指出持续新需求与聊天结论未落盘，裁决 AW-206 新增 §17、AW-207 顺延 brief 注入、AW-208 补上下文规则；planned 池可追溯 brief §5 包与判据，无孤儿单。反例：只加新单不裁决旧单，或把 planned 当事诺不动、孤儿单长期留在池里，或取消前置后不处理下游 |
| AC28 | 结果包工单粒度：一张工单 = 一个可独立验收的结果包（不是一功能 / 一按钮 / 一接口 / 一张截图），微功能并入现有包，包内子项用执行会话 checklist / outline 拆步骤不把每步升成独立单，默认从粗、拆分阈值沿用 §16，验收判据写结果级与回归级（什么不能坏） | 已验证 | 证据：PRD-001 §17、`docs/briefs.md` 与 `ticket-dispatch` SKILL 写清结果包粒度（AW-206 review `<session-id>`、merge `83e774a3485c`）；本试点 7 张单按可独立验收的结果包开（规则/工具/回填各成包），无按截图或子步骤拆单；判据写结果级+回归级（如 AW-207 要求 run_tests 1131 项全绿且旧测试不破，AW-209 要求 1145 项全绿）。反例：一功能一单、每子步骤开单，或判据只写单点功能存在（如「接口返回 200」「按钮已添加」） |
| AC29 | 先落盘再开单：母会话在对话里给出的结论、取舍、边界、成功判据先写进 brief 对应节或「变更与对账记录」并过 `brief_gate`，之后才能 `create_ticket` / `claim_ticket` / `revise_ticket` / 派单；给用户的回复只是简报摘要；拿掉聊天，只看 brief + 工单 criteria + 派单现场段（含 brief 注入），新执行会话能复述为什么做、做成什么算成、不做什么；结论变更先更新简报再 revise / 通知 | 已验证 | 证据：PRD-001 §18、`docs/briefs.md` 与 `AGENTS.md` 写清先落盘再开单（AW-208 review `<session-id>`、merge `cbf5dc12cb25`）；试点简报 `lead-brief-v2/brief.md` 有 4 行变更与对账记录，AW-208 与 AW-209 均在更新 brief 之后建立；派单消息已由 `dispatch_payload.py --brief` 自动注入 brief 路径与 §1/§4/§5 原文（AW-207 merge `6b5330f45161`），拿掉聊天仍可复述目标、成功判据与边界。反例：先排单后补结论、关键依据只在聊天里；或只看聊天能讲出目标、brief 里查不到 |
| AC30 | 子任务不确定时的回问默认走 `send_to_session` 消息直连 owner 母会话：执行会话先读 brief/PRD/代码仍不能定，不得猜、不得用同步提问卡，用 `send_to_session` 给 owner（协调会话，id 来自派单消息与 `tickets.owner_session_id`）发消息，写清工单号、问题、2–4 个选项与后果、已查事实/文件行、建议默认与影响，然后结束本轮；工单保持 `running`，不依赖母会话操作工单或数据库；母会话读原问题与 brief，在成功判据/边界/§6 默认值范围内直接 `send_to_session` 回复指引（必要时补进 brief「变更与对账记录」），答后核对队列不误建新任务；`ask_ticket` 仅作可选记录：只在需要置 `blocked` 且 owner 能 `answer_ticket` 时用，`blocked` 期间不能 `submit_result`、owner 必须 `answer_ticket` 才回 `running`（引用 brief 依据），唤回消息可只带 `question_id`；会改判据/范围/接口先更新 brief、必要时 `revise_ticket` 再答；超 brief 权限先请用户拍板；独立验收不参与答题 | 部分验证 | 证据（部分验证）：规则已写入 PRD-001 §18、`docs/briefs.md`、`AGENTS.md` 与 `ticket-dispatch` SKILL（AW-208 review `<session-id>`、merge `cbf5dc12cb25`）；工具已落地：`dispatch_payload.py` / `start_ticket.py` 回问提示与只读 `tools/question_payload.py` 及 11 项测试（AW-209 review `<session-id>`、merge `00dee1a1250e`）。缺口：尚无真实子任务「send_to_session 消息回问 → 母会话消息回复」样本，也无 ask_ticket→answer_ticket 真实样本，故未升为已验证。反例：把 ask_ticket 写成唯一通道（母会话不操作工单就卡死）；猜答案或用同步提问卡；把答案正文复制进消息成为第二份真相；母会话越权直接决定 brief 之外的事 |
| AC31 | 跨项目开工自检与提问触发条件：派单消息带 brief 绝对路径与 §1/§4/§5 原文（`dispatch_payload.py --brief` / `start_ticket.py --brief` 注入）、项目根与项目自身 PRD/AGENTS 引用、owner 母会话 id 与「不确定先问 owner」指令；执行会话先读 brief 与项目规范并写 3–7 步 outline（含自己写的方案与取舍、已知/未知、成功判据、写域、验证、风险），过四问自检（成功判据清楚吗、写域与边界清楚吗、是否有需母会话拍板的歧义、判据里的做法是否真能服务目标并可质疑回问）；任一不清且影响结果就回问；跨项目与自身规范冲突 / 实质歧义回问，不猜、不扩范围、不用同步卡片 | 部分验证 | 证据（部分验证）：brief 路径与 §1/§4/§5 自动注入已落地（AW-207 review `<session-id>`、merge `6b5330f45161`）；PRD-001 §18、`docs/briefs.md`、`AGENTS.md` 与 SKILL 写清自检、已知/未知 outline、项目规范引用、owner 提示与跨项目冲突先回问（0.23 起四问自检与 outline 方案节）（AW-208 review `<session-id>`、merge `cbf5dc12cb25`）；本试点 AW-206–AW-210 outline 含已知/未知。缺口：尚无真实跨项目（业务项目）派单样本，项目自身 PRD/AGENTS 引用与冲突回问未实测，故未升为已验证。反例：只给工单 criteria 不给 brief 与项目规范；或执行会话信息不全仍硬做、遇冲突自行裁量 |
| AC32 | 简报 §5 两态与承诺包上限：PRD-001 §19、`docs/brief-template.md`、`docs/briefs.md` 与 `ticket-dispatch` SKILL 写清 §5 必须分「本轮承诺包」与「候选（不建单）」，承诺包默认最多 2 个且每条含包名 / 对应结果 / 写域 / 依赖 / 为什么不并入现有包或为什么现在做，候选只登记不建 planned、不开单 | 已验证 | 证据：规则与模板已落地（PRD-001 §19、`docs/brief-template.md` 两段式、`docs/briefs.md`、`ticket-dispatch` SKILL 关键字命中；AW-212 review `<session-id>`、merge `797f954bf944`）；`tools/brief_gate.py` 强制两态、承诺包 1–2 与每条五标记，候选不要求四栏、不计上限，旧版单筒列表退出 1（`tools/test_brief_gate.py` 26 项通过；AW-213 review `<session-id>`、merge `c2ea82780a3d`）；机制简报 `.data/untracked/briefs/mechanism-v3/brief.md` 与 cindy-harmony 两态简报均 `python tools/brief_gate.py <brief.md>` 退出 0；全量 `python tools/run_tests.py` 1155 项通过。反例：只有旧版单筒列表、候选也要求建 planned、承诺包无上限或缺「为什么不并入/为什么现在做」 |
| AC33 | 用户「别漏了/记一下/以后做」映射与 planned 准入四问：PRD-001 §19、`AGENTS.md`、`docs/briefs.md` 与 `ticket-dispatch` SKILL 写清别漏/记一下/以后做 = 记候选或并入现有包 checklist，不等于开单；只有现在/下一轮要做或当前目标前置才升承诺包；planned 是近期承诺包不是 backlog；开单前四问（对应哪条成功判据与包 / 为何不能并入同写域包 / 写域是否与 planned/在途重叠及串行说明 / 用户是否现在做）答不出不许建；PRD-014 角色表规划句已去冲突 | 部分验证 | 证据（部分验证）：规则与入口已落地——PRD-001 §19、`AGENTS.md`「别漏了/记一下/以后做」= 候选或并入现有包 checklist、`docs/briefs.md` 与 `ticket-dispatch` SKILL 写清两态、planned 非 backlog 与开单前四问，PRD-014 角色表规划句已去冲突（AW-212 review `<session-id>`、merge `797f954bf944`）；cindy-harmony 对账已把 CH-220/221 取消并降为简报候选（cancelled reason 写明降为简报候选、待 CH-218/CH-219 收口后评估），保留 CH-219 running 与 CH-222 running（落地项目入口模板）。缺口：尚无一份按四问答完再开单的工单文字记录，故标部分验证。反例：用户说「记一下」就直接建 planned、四问答不出仍开单、或把候选建进 planned |
| AC34 | 组合层验收可打回/点名：验收与巡检在逐条 criteria 外判组合层（与现有包重复、同写域无理由并行或未说明串行、按截图/控件或子步骤碎拆），命中可 reject 或在巡检点名；拆解不合理与把候选建成 planned 本身是拒收理由 | 部分验证 | 证据（部分验证）：规则已落地——PRD-001 §19、`docs/briefs.md` 与 `ticket-dispatch` SKILL 写清组合层验收（重复包、同写域无理由并行或未说明串行、按截图/控件或子步骤碎拆可 reject 或巡检点名），拆解不合理与把候选建成 planned 属拒收理由（AW-212 review `<session-id>`、merge `797f954bf944`）；cindy-harmony 对账已按新机制取消 CH-220/221 降候选（保留 CH-219/CH-222）。缺口：尚无一次在验收或巡检中因组合层问题真实打回或点名的样本，故标部分验证。反例：验收只逐条对字面，对重复包、碎拆或无理由并行照单全收 |
| AC35 | 目标契约式派单口径落地：PRD-001、`ticket-dispatch` 与 `prd-authoring` 两个 SKILL、`docs/briefs.md`、`docs/brief-template.md`、`docs/无人值守派单.md` 与 `AGENTS.md` 统一写清目标层与方法层分离——判据只写结果判据加反例加开单前已有的回归闸门，不写新建测试文件名、条数工艺或逐份同步文档清单；交付物写结果形状、给谁看、不覆盖什么，不写编号施工步骤；简报写域降到目录或模块范围；现场段 How 改为契约与边界；outline 须含自己写的方案与取舍并在开工后向协调会话发一句方案；四问自检含第四问；验收按目标判且 `checks` 必含是否服务 Why；本 PRD §16–§19 旧条文与它不矛盾 | 待验证 | 证据：本单（AW-230）E1 交付的规则与入口文档；机械闸门（`create_ticket`/`revise_ticket` 拒绝处方型判据）归 AW-231。反例：只改一处其余仍要求写做法，或验收仍只逐条对字面工序 |
| AC36 | 上下文包机制入口落地：PRD-001 §21、`docs/context-pack-template.md`、`AGENTS.md`、`ticket-dispatch` SKILL、`docs/briefs.md`、`docs/无人值守派单.md` 与 `docs/跨机执行.md` 一致写清——改版 / 重做 / 续做 / 换方向 / 引用既往尝试 / 跨会话接续必须带上下文包（八块：当前任务与要求、历史时间线与已否方向含用户反馈原话、正例参考、反例与禁止重复的坑、权威事实与素材索引、参考会话索引（每个写「看什么、别学什么」）、边界与不做、开工复述）；纯新任务可显式声明无历史或迷你包但不得静默省略；跨机远端读不到本机路径时给共享 / HTTP 可读地址或关键摘要并先复述；本 PRD 不改 task_center schema / 状态机 | 待验证 | 证据：本单（AW-236）E1 交付的规则、模板与入口文档；派单闸门与注入实现归 E2。反例：只写一句「改版要带上下文」没有模板与入口；允许静默省略；鼓励把整段聊天记录全塞进去；跨机只给本机 .data 路径 |
| AC37 | 任务编排与并行派发机制入口落地：PRD-001 v0.25 §22、`docs/orchestration-template.md`、`AGENTS.md`、`ticket-dispatch` SKILL、`docs/briefs.md`、`docs/无人值守派单.md` 与 `docs/跨机执行.md` 一致写清——多任务 / 并行派发前先写任务编排表（结果包与目标、输入 / 上下文包或无历史声明、产物落点与写域 / 冲突范围、依赖、并行组、执行设备与会话、回执收件人、验收标准、停止 / 失败条件、状态）；并行三条件同时成立（无先后依赖、写域 / 产物 / 工程 / 状态互不重叠、设备资源与宿主 / 工单并发额度允许），任一不成立就串行；共享同一剪映草稿 / PSD / 项目文件或后一步吃前一步产出必须串行，汇合另列 join 节点；同设备并行先 `list_machines`，工单同项目默认 1 张在途、`allow_parallel` 上限 2 且写清范围与理由；每条结果包独立会话（或受控复用）且各有上下文包；回执驱动跟踪、不轮内 sleep、漏回执交巡检与 `wait_audit`；单任务可写一句单任务串行声明，多任务 / 并行不得静默省略；适用于视频、PSD 等所有主持；本 PRD 不改 task_center schema / 状态机 | 待验证 | 证据：本单（AW-238）E1 交付的规则、模板与入口文档；结构校验与派单注入归 E2，合并后向视频主持 `<session-id>` 与 PSD 主持 `<session-id>` 发更新消息并由协调会话确认。反例：只写一句「并行前想清楚」没有模板与判据；只管视频不管 PSD / 其他主持；允许共享同一工程或文件的任务并行；要求轮内 sleep 轮询；越界改 schema / 状态机 / 业务项目 / 全局 skill |
| AC38 | 主持非工单直接派发包入口落地：PRD-001 §23、`tools/host_dispatch_payload.py`、`AGENTS.md`、`ticket-dispatch` SKILL、`docs/briefs.md`、`docs/无人值守派单.md`、`docs/跨机执行.md`、`docs/context-pack-template.md` 与 `docs/orchestration-template.md` 一致写清——主持智能非工单直接 `send_to_session` 派发（含改版 / 重做 / 续做 / 换方向 / 返工）前必须先写派发包，包含四节现场段（Why / How / What / 最容易做歪的地方，Why 不得纯指针）、上下文包（八块 / 迷你包或显式「本单全新、无历史」声明）、任务编排表（或单任务串行声明），跨机必须给共享 / HTTP 可读地址或关键摘要并要求远端先复述；派发包落点 `.data/untracked/dispatch-packs/<slug>/`，本地入口校验合格才把完整消息写盘并输出到 stdout，任一条件不满足时非零退出、stdout 零字节、stderr 点名原因；工具复用 `tools/context_pack.py` 与 `tools/orchestration.py` 的校验口径，不写中心库、不创建工单、不自动发送；既有 `dispatch_payload.py` / `start_ticket.py` 对外行为不退化；本 PRD 不改 task_center schema / 状态机 | 待验证 | 证据：本单（AW-240）E1 交付的规则、入口文档与 `tools/host_dispatch_payload.py`。反例：再发一条提醒而不给可执行入口；工具失败先打印半条消息；静默放过无上下文包或无编排声明；跨机只给本机 .data 路径；把日常直发强行变成建工单或越界改宿主工具 / 业务项目 / 全局 skill |
| AC39 | 无人值守告警去重与冷却入口落地：PRD-001 §24、`docs/无人值守派单.md` 与 `tools/patrol_alert.py` 一致写清——无人值守代理调用 `schedule_notify_current_run` 前先用 `check --key KEY --fingerprint FINGERPRINT` 查跨轮状态台账，首次出现 key、fingerprint 变化或同一指纹超过冷却窗口才 `decision: notify` 并在通知成功后 `record`，同一 key 同一指纹冷却窗口内 `decision: silence` 且给出 `next_allowed_at`；默认冷却 6 小时且默认值只在工具一处常量维护，`--cooldown-hours` 可覆盖，`--now` 支持 ISO 回放，默认状态文件 `.data/patrol-alerts.json`（`--state-file` 可覆盖）；`check` 只读不写文件，`record` 原子写入；参数错误退出 1，状态文件损坏或读不出退出 2 并点名路径与错误，不静默当首次也不覆盖损坏文件；工具不写中心库、不发消息、不改调度，不改 `task_center/` schema 与状态机 | 待验证 | 证据：本单（AW-241）E1 交付的规则、文档与 `tools/patrol_alert.py` 及自动化测试。反例：只在提示词里写「别重复」而没有跨轮状态；只看通知次数不看 fingerprint 导致状态变化被静默；状态文件损坏时当首次或清空；`check` 写状态或 `record` 非原子写入；把冷却默认值写死在多处或文档与工具不一致；越界改 schema / 业务项目 / 全局 skill / 宿主调度工具 |
| AC40 | 交付核验与等待超时兜底入口落地：PRD-001 v0.28 §25、`docs/delivery-verification.md`、`AGENTS.md`、`ticket-dispatch` SKILL、`docs/briefs.md`、`docs/无人值守派单.md`、`docs/跨机执行.md`、`docs/context-pack-template.md` 与 `docs/orchestration-template.md` 一致写清——任何声称交付必须给可验证落点（本地绝对路径或 HTTP / 共享地址）与核验口径（存在、字节数、SHA-256 / 哈希或 HTTP GET 200 与长度），接收方当场核验通过才算交付并放行下游，口头「已完成 / 已上传」或未送达回执不算交付，核验失败回报并重试 / 重传；等待上游产物或回执必须写超时时间、超时后的主动检查动作（任务摘要 / 队列 / 上传目录 / 服务器日志 / 文件与 HTTP）与升级动作（催办 / 重发或重传 / 通知用户 / 标记阻塞），下游不得无期限等待、不得静默过夜；夜间 / 长等待须安排 `cindy_scheduler` 或巡检定时检查；适用于视频、PSD 等所有主持与本地 / 跨机 / 工单 / 非工单；默认建议不写死全局唯一超时数值；合并后通知视频主持与 PSD 主持重读确认；本 PRD 不改 task_center schema / 状态机 | 待验证 | 证据：本单（AW-242）E1 交付的规则、指南与入口文档；核验工具与直发包闸门归 E2。反例：只写一句「上传后确认一下」没有落点与核验口径；把口头「已完成」或回执送达当交付；允许无期限等待或只靠回执唤醒；不写夜间 / 长等待定时兜底；只改视频主持漏 PSD；写死唯一超时值；越界改 schema / 状态机 / 业务项目 / 全局 skill |
| AC41 | 值守识别等下游、主持直发运行时台账与自动落地核验入口落地：PRD-001 v0.29 §26、`tools/idle_watch.py`、`tools/host_dispatch_payload.py`、`tools/dispatch_ledger.py`、`tools/check_dispatch_packs.py`、`tools/patrol_prerun.py`、`AGENTS.md`、`ticket-dispatch` SKILL、`docs/无人值守派单.md` 与 `docs/delivery-verification.md` 一致写清——值守能识别「会话把任务派给另一个会话后等待对方回话/回执」并把超过阈值的会话报成悬空，写明在等谁与等待时长，不再要求末条必须是向主人提问的问句；正常收口、已关单、定时任务会话、对方已回话或交付已核验通过的不误报；主持直发派发包校验合格写盘同时落结构化运行台账（派发对象、派发时间、期望回执/超时、交付落点与核验断言），历史派发包缺台账不报错不回溯；确定性只读核对命令列出超期未回执或产物落点核验失败的派发包并区分取不到、不可达与不符，复用既有 `delivery_verification` 核验口径与 `patrol_alert` 告警去重冷却，可接入巡检 pre-run，但不写中心库/会话库、不自动发消息/重传/唤醒下游；本 PRD 不改 task_center schema / 状态机 | 待验证 | 证据：本单（AW-244）E1 交付的规则、文档、工具与自动化测试。反例：末条是助手且非问句就一律判收口、派出去整夜无人报；把定时会话、已关单或已回话的会话误报成悬空；直发只有 dispatch.md 没有运行记录；把「不可达/取不到」当成已交付或静默放过；核对命令写库或自动重发/唤醒；越界改 schema / 状态机 / 业务项目 / 全局 skill |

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

## 16. 主理会话与方案简报（0.15）

**主理会话**是直接面向用户目标的那条会话，拥有目标、方案简报与集成责任。它在开第一张工单之前先读项目仓库、相关 PRD、历史决策与验收记录，再用一份六节**方案简报**决定这件事要不要拆、怎么拆、先做哪一块；不再照用户一句话 face value 直接开单。

**六节固定为**：① 用户原话与真实目标及成功判据；② 现状事实与证据；③ 备选方案与取舍（至少两个）；④ 边界与不做什么、风险；⑤ 执行包与顺序；⑥ 未决与默认值。每节都必须写出内容，不能只留标题。

**试点期落点与闸门**：简报写到 `.data/untracked/briefs/<slug>/brief.md`（模板见 `docs/brief-template.md`，用法见 `docs/briefs.md`）。开第一张单前必须跑 `python tools/brief_gate.py <brief.md>` 并退出 0。`brief_gate` 只查结构（六节齐全、正文非空、无裸占位），不判语义质量；质量由独立验收和用户看。

**边界**：小目标可不经工单由主理会话在 `.data` 里做调研与简报，但落仓库仍要工单与独立验收。本轮不改 `work_gate` 与 `SELF_DISPATCH`，是否给主理会话 Epic 执行权留到试点后再定。验收按简报里的成功判据与批次里程碑做，不逐字面挑错，并按目标判（结果达标但做法不同通过，照处方做结果未达标拒收，见 §20）。

### 拆解规则（0.16）

把目标拆成执行包时按五条规则，并写进简报第 5 节：

1. 每包对应一个可独立验收的结果，且映射到简报「成功判据」中的一条；映射不到成功判据的不单独成包。
2. 写域写到目录或模块范围（判断并行冲突用，不是施工清单，不规定改哪几个文件）；两包写域重叠时，必须合并成一包或标明串行顺序，不许并行改同一批文件。
3. 按结果边界切，不按截图、文件或界面控件切；超过约 8 个文件或 400 行改动，或一个包里含两个无关的用户结果时才拆；小于约 100 行且属于同一结果的并回一包。
4. 默认从粗开始：一张 Epic 单加内部 checklist 就能做完的不拆多包；只有确实需要并行、写域天然分离或需要不同验收口径时才拆。
5. 简报第 5 节不是合同：执行中发现两包耦合或某包没有独立价值时，主理会话更新简报，并在变更处留一行修订理由。

第 5 节每条执行包固定写四样：`包名 / 对应结果与成功判据 / 写域 / 依赖`。

### 验收分档（0.16）

- `review_result` 的 `SELF_REVIEW` 不变：只禁止执行过该单的会话担任该单 reviewer，执行者不能验收自己。
- 普通单可由主理会话直接做意图验收：`reviewer_session_id` 写主理会话自己；必须自己重读实际 diff / artifacts 并跑命令核对，不能只看执行者的总结。
- 高风险单必须另开独立验收会话：schema/数据迁移、安全、跨项目、大范围核心机制改动，以及主理会话自己执行过的单，都属于高风险。
- 独立验收会话的消息里必须带简报的成功判据与边界，不只给 criteria；否则它只能逐条对字面、看不到目标。
- 批次/里程碑验收按简报的成功判据做，不逐字面挑错；验收按目标判：结果达标但做法不同通过，照处方做结果未达标拒收，`checks` 必含「是否服务这一单的 Why」。

### 执行前 outline 与 brief 注入（0.16）

- 每个执行包开第一张单时，或执行包内下一张单执行前，执行会话必须先读简报：简报路径、成功判据、本包在第 5 节的那一行、边界与「不做什么」随派单消息一起给出（brief 注入）。
- 执行会话在第一次编辑前写出 3–7 步 outline：必须含自己写的方案与取舍（不得只复述判据），每步写清对应的简报成功判据、写域、该步验证方式与已知风险；落在 `.data/untracked/<单号>/outline.md` 或用 plan 工具记录，并在 `submit_result` 的摘要或 evidence 里引用。开工后向协调会话发一句方案再继续（不等回复）。
- 这一条不设硬闸门（先记规矩，不拦提交）；后续由 `dispatch_payload.py` 与 `start_ticket.py` 实现 brief 注入，工具实现另开一单。

### 会话复用（派单载体，0.16）

- 同 Epic 或同领域连续执行包，如果存在空闲且写域不冲突的既有执行会话，优先用 `send_to_session(target_session_id=…)` 复用它继续做下一个包；该会话自己跑 `start_ticket.py` 绑定新的 attempt，不需要新开会话。
- 没有合适的已有会话、需要并行、或需要隔离上下文时才新建执行会话。
- 既有约束不变：`SELF_DISPATCH` 照旧（协调会话不能 `bind_session` 到自己，执行该单的必须是另一个会话）；独立验收规则不变（高风险单与主理会话自己执行的单仍走独立验收会话）。
- 这条口径替代此前「每次派发都默认新开会话」的载体默认值；优先级是：可复用的空闲且写域不冲突的既有执行会话 → 新建项目普通会话 → 一次性子任务（需标注）→ 停下问人。

## 17. 需求变更与计划对账（0.17）

用户会持续追加新需求或调整方向。主理会话不能把每句话直接变成一张新单，而要先把它与已有简报、`planned` / `ready` / 在途工单逐张对账，决定保留、修订、合并、取消还是新增，再决定开不开单；工单也不是「一个功能一个单」，而是按可独立验收的结果包来开。

### 活简报与变更记录

- 简报六节结构不变，且在第一个工单之后仍然是该目标的唯一事实源；成功判据、边界、第 5 节执行包以简报当前版本为准。
- 每次用户追加新需求或调整方向，先更新简报（改成功判据 / 边界 / 第 5 节包），并在简报末尾「变更与对账记录」追加一行：日期、用户原话或变化要点、受影响工单（可写工单号）、处置（保留 / 修订 / 合并 / 取消 / 新增）与原因；旧行不覆盖。
- 禁止把用户每一句话直接变成一张新单；新单只能在完成对账并把裁决写回简报之后产生。

### 对账五步与六类变化处置

对账固定五步：

1. 归类变化：补充细节 / 改包结果 / 改边界或取消 / 同写域新增 / 独立结果新增 / 全新目标。
2. 扫相关简报与库里的 `planned` / `ready` / 在途单，逐张对照它服务哪条成功判据、写域是什么、在新方向下还作不作数。
3. 逐张裁决：保留；用 `revise_ticket` 改交付物 / 判据 / `prd_refs`，判据或范围实质变化时按需 `restart: true`；合并 = 取消拆碎的包并把结果并进一张结果包单；用 `cancel_ticket` 写清原因（如 `superseded by brief vN`）；只有出现独立结果且写域分离才新增。
4. 先把裁决与理由写回简报「变更与对账记录」。
5. 再派单或开单。

六类变化的处置：

| 变化类型 | 处置 |
| --- | --- |
| 补充细节 / 纠正做法 | 不开新单；把细节补进现有包单的 checklist / outline 或简报正文 |
| 改包结果 | 用 `revise_ticket` 改现有单的交付物与判据（必要时 `restart: true`），不另开新单 |
| 改边界或不做 | 用 `cancel_ticket` 取消受影响的单并写原因，同时处理依赖它的下游 |
| 同写域新增 | 并入现有结果包单的 checklist / 判据；写域分离且是独立结果才拆 |
| 独立结果新增 | 写域分离且能映射到成功判据时才新增一单，并写 `blocked_by` / `related` 关系 |
| 全新目标 | 新写一份 brief，并对旧 brief 下所有 `planned` / `ready` 单逐张裁决（保留 / 修订 / 合并 / 取消） |

`cancel_ticket` 不是硬删：记录留在库里作审计。被取消的前置单不算满足 `blocked_by`（只有 `done` 才算），所以取消带下游的单时必须逐张处理依赖它的单，不能留下游卡死。

### 结果包工单粒度

- 一张工单 = 一个可独立验收的结果包，不是「一个功能 / 一个按钮 / 一个接口 / 一张截图」。
- 包内子项由执行会话在自己的 checklist 或 outline 里拆步骤，不把每个子步骤升成独立单；默认从粗开始，拆分阈值沿用 §16：超过约 8 个文件或 400 行改动且含两个无关用户结果、需要并行、写域天然分离或验收口径不同才拆，小于约 100 行且属同一结果的并回；微功能并入现有包。
- 验收判据写用户可见的结果级条件与回归级条件（什么不能坏），不写只证明单点功能存在的条件（如「接口返回 200」「按钮已添加」），也不写要做的新测试文件名、条数工艺或逐份同步文档清单这类验证工艺；只写结果判据加反例加开单前已存在的回归闸门。交付物写结果形状、给谁看、不覆盖什么，不写编号施工步骤。验收看整体结果与回归，不逐字面挑错。

### planned 池治理

- `planned` 只收已写进某份简报「本轮承诺包」的近期要执行结果包，不是 backlog；必须能追溯到该承诺包与成功判据（试点期在简报第 5 节记对应工单号）。候选只登记在简报候选段、不建 planned；无来源的算孤儿单，先补来源或 `cancel_ticket` 取消。
- 每次新需求或方向调整都触发对账；没有新要求时，也至少在开新一轮或下一张单前扫一遍池子：状态、依赖、PRD 版本、是否已被新决定替代。
- 按对账五步逐张裁决；`revise_ticket` 可用于给 `planned` 单改描述 / 判据，`cancel_ticket` 是取消并留审计。不要另做进度台账，中心库仍是唯一进度来源。

## 18. 上下文落盘与子任务问答（0.18）

母会话在对话里说出的结论、取舍、边界与成功判据，只有落进简报与工单才算上下文；执行会话不确定时默认用 `send_to_session` 给 owner（母会话）发消息回问（`ask_ticket` 只作可选记录），而不是猜、也不是用同步提问卡。这一节把这两件事定成可执行动作。

### 先落盘再开单（聊天不是执行上下文）

- 母会话在对话里给用户的结论、取舍、边界、成功判据，必须先写进简报对应节（§1 / §3 / §4 / §5 / §6）或简报末尾「变更与对账记录」，并跑过 `python tools/brief_gate.py <brief.md>`，之后才能 `create_ticket` / `claim_ticket` / `revise_ticket` / 派单；给用户的回复只是简报的摘要，聊天不是执行上下文。
- 判据：拿掉母会话聊天，只看简报 + 工单 criteria + 派单现场段（含 brief 注入），一个新执行会话能复述为什么做、做成什么算成、不做什么；不能就不开单、不派单。
- 结论后续变更时，先更新简报（正文或「变更与对账记录」），再 `revise_ticket` 或通知执行会话；禁止先排单 / 派单、事后才补结论。
- 母会话在聊天里给用户的长结论，落盘后回复里指出对应简报路径或变更记录行即可；未落盘的内容不许出现在工单依据里。

### 子任务开工自检与消息回问（含跨项目）

**开工自检。** 派单消息必须带：简报绝对路径与 §1 / §4 / §5 原文（由 `dispatch_payload.py --brief` / `start_ticket.py --brief` 自动注入）、项目根与项目自身 PRD / AGENTS 引用、owner 母会话 id，以及「不确定先问 owner」的指令。执行会话开工前先读简报与项目规范，写出 3–7 步 outline（含自己写的方案与取舍、已知 / 未知、对应成功判据、写域、验证、风险；不得只复述判据），并用四问自检：

1. 成功判据清楚吗？
2. 写域与边界清楚吗？
3. 是否有需要母会话拍板的歧义（接口、数据 / schema、安全、用户可见行为、取舍、跨项目或与代码现状冲突）？
4. 判据里若规定了做法，它真能服务这一单的目标吗，能不能质疑并回问？

四问都清楚才开工；任一不清且会影响结果就回问；不猜、不自行扩大范围、不用同步提问卡。开工后先向协调会话发一句自己定的方案再继续，不等回复。跨项目同样适用：项目自身规范与简报冲突时先回问，不自行判断取舍。

**回问主通道（消息直连 owner 母会话）。** 执行会话不确定时，先读 brief / PRD / 代码；仍不能定，默认用 `send_to_session` 直接给 owner 母会话（协调会话，id 来自派单消息与 `tickets.owner_session_id`）发消息回问：

1. 消息写清：工单号、问题、2–4 个候选选项与各自后果、已查事实 / 文件行、建议默认与影响；然后结束本轮（不等回复、不轮询）。工单保持 `running`，这条通道不依赖母会话操作工单或数据库。
2. 母会话收到后读原问题与当前简报：在简报成功判据 / 边界 / §6 默认值范围内的，按协调者口径给出指引，直接 `send_to_session` 回复执行会话（必要时把决定补进简报「变更与对账记录」）；执行会话被唤起后按指引继续，不猜、不扩范围；答后核对队列，不误建新任务。
3. 若解答会改变成功判据 / 范围 / 接口，先更新简报、必要时 `revise_ticket`，再回复；超出简报授权范围的目标、预算或重大取舍，先向用户确认并更新简报；独立验收会话不参与答题。

**`ask_ticket` 是可选记录，不是唯一通道。** 只有需要把工单置为 `blocked`、且 owner 能 `answer_ticket` 时才使用 `ask_ticket`：`question` 同样写清要决定什么、2–4 个选项与后果、已查事实 / 文件行、建议默认，`options` 可带；一条尝试同时只能有一条开放问题，blocked 占用该会话。若用了 `ask_ticket`，落库后给 owner 发一条短消息（工单号 + `question_id` + 一句问题）唤起它，然后结束本轮。`blocked` 期间不能 `submit_result`，owner 必须 `answer_ticket` 才回 `running`；此时母会话答复时同时 `answer_ticket`（`answered_by=coordinator`、`answered_by_session_id` 写自己、引用简报依据）并用 `send_to_session` 唤回执行会话，唤回消息可只带 `question_id`（不复制答案正文，避免第二份真相）。不用 `ask_ticket` 时工单保持 `running`，母会话回复消息后执行会话被唤起继续。

## 19. 规划准入与防碎片化（0.20）

本轮修掉「按截图元素不断开小单」的机制根因：简报 §5 固定分两态、承诺包有上限与「为什么不并入/为什么现在做」、用户说「记一下」不等于开单、planned 只收近期承诺包并在开单前过四问、验收与巡检能看组合层。

### 简报 §5 两态：本轮承诺包 / 候选（不建单）

- 简报第 5 节必须同时写两段：「本轮承诺包」与「候选（不建单）」。承诺包默认最多 2 个（同项目同时未开工）；超过 2 个的必须降回候选，或在简报「变更与对账记录」写清升级理由。
- 承诺包每条必须写：包名 / 对应结果与成功判据 / 写域 / 依赖 / 为什么不并入现有包或为什么现在做；缺项不算写清。写域写到目录或模块范围，用于判断并行冲突，不是施工清单。
- 候选只登记（写清将来要做什么、为什么先不做），不建 planned、不开单；等本轮承诺包完成后对账，再决定是否升级为下一轮承诺包。
- **用户说「别漏了 / 记一下 / 以后做」= 记候选或并入现有包 checklist，不等于开单**；只有现在 / 下一轮要做，或当前目标的前置，才升为本轮承诺包。

### planned 准入：近期承诺包不是 backlog

- 0.20 起收紧 §17 池治理的口径：`planned` 不是 backlog，只收已写进某份简报「本轮承诺包」的近期要执行结果包；候选只登记在简报候选段，不建 planned。已完成承诺包不计入 2 个上限，并在简报第 5 节移出「本轮承诺包」（可注明已完成）。
- 开单（含建 planned）前四问，答不出不许建：① 它对应哪条成功判据与哪个承诺包？② 为什么不能并入同写域的现有包？③ 写域是否与 planned / 在途单重叠，若重叠有没有串行说明？④ 用户是否要现在做（或它是当前目标前置）？
- 同一写域已有 planned / 在途包时，优先并入或标明串行，不新开并行同写域单；新单须写 `blocked_by` / `related` 与串行说明。存量 planned 单下次对账按本节逐张裁决（保留 / 修订 / 合并 / 取消），无来源或只属候选的先取消或补进简报。

### 组合层验收

- 验收与巡检除逐条 criteria 外必须看组合层：与现有包是否重复、同写域是否无理由并行或未说明串行、拆解是否按截图 / 界面控件或子步骤碎拆；命中可在验收中 reject（打回）或在巡检中点名。
- 验收判据保持结果级与回归级；拆解不合理（一功能一单、同写域无理由并行、把候选建成 planned）本身是拒收理由。
- 旧简报下次编辑时按两态模板迁移（旧单筒列表不再通过 `brief_gate`）；历史简报不回头改。

## 20. 目标契约式派单（0.23）

派单程序的职责是把「做什么、做到什么算成、不能越过什么」说清，方法留给执行会话基于上下文自己想。目标层归协调会话，方法层归执行会话；工单状态机、schema、PRD 结构一个都不动，只改填进去的内容与验收口径。

### 目标层归协调会话

- 协调会话写清四样：**Why**（为什么做、不这么做会怎样，1–2 句且能改变执行中的判断）、**现状与上下文**（已核对的事实、约束、之前踩过的坑）、**边界与契约**（已定死不许重新决定的接口、数据语义、不能碰的模块）、**成功判据与结果判据**（可观察的结果加反例，外加开单前就已存在的回归闸门）。
- **判据只写结果判据加反例加开单前已有的回归闸门。** 不写要新建的测试文件名、条数工艺（例如反向注入条数）、逐份同步文档清单、`evidence` 目录这类验证工艺；开单前已经存在、跑得通的回归命令照常可以作为判据。
- **交付物只写结果形状、给谁看、不覆盖什么**；不写编号施工步骤。改哪几个文件、补什么测试、怎么验证，由执行会话自己定。
- **简报写域降到目录或模块范围**（并行冲突判断用），不再写成逐文件施工清单。
- **派单现场段的 How 改为契约与边界**：已定死不许重新决定的接口、数据语义、不能碰的模块，不再规定「改哪几个文件」。

### 方法层归执行会话

- 执行会话的 outline（3–7 步）必须含**自己写的方案与取舍**：基于 Why、上下文与边界，说明打算怎么改、为什么这么改、放弃了什么；只复述判据不算。
- 开工后先向协调会话发一句自己定的方案再继续，不等回复；协调会话发现方案偏离目标时用消息指引或 `steer` 纠偏。
- 自检从三问加到四问；第四问：**判据里若规定了做法，它真能服务这一单的目标吗？能不能质疑并回问？** 质疑走 §18 的消息回问通道（`send_to_session` 给 owner）。

### 验收按目标判

- 验收对照本单的 Why 与成功判据判结果：**结果达标但做法不同，通过；照处方做但结果未达标，拒收。**
- 验收 `checks` 必含一项：成果是否服务这一单的 Why；只逐条对字面工序而不判结果服务的，验收本身不算完成。
- 旧 §16–§19 里与新口径矛盾的表述（写域「预计改动的文件/模块」、现场段 How「改哪几个文件」、outline 只写「拟改文件」、三问自检、验收只逐条对 criteria）已按本节改写；其余条文不变。

## 21. 上下文包：派单前的上下文编译（0.24）

改版、重做、续做、换方向、引用既往尝试或跨会话接续的任务，只把用户原话复制给新会话会让它不知道之前哪里做错、为什么改、哪些正例可参考。协调会话在派单前必须把散落在旧会话、旧稿、用户反馈与驳回/验收记录、已验证素材与事实里的历史，编译成一份结构化**上下文包**，随派单消息交付；新执行会话先读、先复述会避开的旧坑与要借鉴的正例，再动笔。这一节补强 §18 的 brief 注入，不替代方案简报；规则只定结果与边界，不规定工具实现字段或参数名。

### 什么时候必须上下文包

- **必须带上下文包**：改版、重做、续做、换方向、引用既往尝试（旧稿 / 旧素材 / 旧会话 / 旧数据）、跨会话接续、或任何「上一版被否 / 上一单返工 / 需要对照旧结论」的任务。
- **纯全新任务**：可在派单材料里显式写出「本单全新、无历史」声明，或写一份迷你包（至少保留当前任务、历史与已否方向、反例与坑、边界与不做、开工复述）；**不得静默省略**——既没有上下文包、又没有显式无历史声明的，视为派单材料不完整，不能派发。
- 这条要求对本地工单派单与跨机直接发送同样有效（跨机交付要求见下）。

### 从哪里取材

旧会话（任务进展、用户反馈、被否方案）、旧稿与旧文件（版本差异、随手记）、验收与驳回记录、原始需求与 PRD、已验证的素材与权威事实、官方口径与有日期的现场记录。取材时把「听说的」与「查实的」分开，每条尽量带路径 / 会话 id / 日期。

### 固定八块

1. **当前任务与用户要求**：用户原话（保留关键措辞与日期）、真实目标、本单与上一版 / 上一单的关系。
2. **历史时间线与已否方向**：版本 / 会话 / 文件、做过什么、用户反馈原话或驳回 / 验收结论、当前状态（已否 / 保留 / 待定）；已否的写清为什么被否、哪部分仍可复用。
3. **正例参考**：文件 / 素材 / 会话及可取之处、使用方式（直接用 / 只取局部 / 只作参照）。
4. **反例与禁止重复的坑**：曾经做错什么、为什么错、本单明确不要再做的做法与触发回查条件。
5. **权威事实与素材索引**：每条事实 / 素材的权威来源与日期、在本单里怎么用；冲突时哪份为准。
6. **参考会话索引**：最多引用 2–4 个关键会话 / 文件，每个都写「**看什么、别学什么**」；没有就写「无」，不编会话 id。
7. **边界与不做**：本单不做什么、不能碰的模块 / 契约、跨机交付边界。
8. **开工前复述要求**：执行会话动笔前先读上下文包，在开工复述或 outline 里写清会避开的旧坑、会借鉴的正例与参考、已否方向里不能再走的与原因、自己的方法取舍；没复述不算开工。

**提炼不搬运全文**：只引用必要片段，不把大段聊天记录、密钥、未公开数据或无关隐私写进去；模板见 `docs/context-pack-template.md`，试点期与方案简报同目录存放（`.data/untracked/briefs/<slug>/context-pack.md`，跨项目用绝对路径），随派单消息给出指针。

### 跨机交付与执行会话复述

本机 `.data` 路径远端读不到：跨机派单时，协调会话必须把上下文包上传到共享 / HTTP 可读地址，或把关键摘要（何时必须、八块要点、已否方向、正例、反例、边界与复述要求）直接贴进派单消息；只给本机 `.data` 路径视为未交付。远端子任务读完后同样先复述会避开的旧坑与借用正例再开始，回执里写清采用了哪条上下文包（地址或摘要）与复述要点。

### 闸门与入口

- 入口一致：`AGENTS.md`、`ticket-dispatch` SKILL、`docs/briefs.md`、`docs/无人值守派单.md`、`docs/跨机执行.md` 与模板 `docs/context-pack-template.md` 使用同一套口径。
- 本地派单链路在既没有通过结构校验的上下文包、又没有显式「本单全新、无历史」声明时，应拒绝产出派单消息并点名缺什么；上下文包缺节、空节、裸占位、缺反例 / 坑或参考会话索引时同样失败、不输出半条消息；有合规包时派单消息自动注入上下文包指针与开工复述要求。具体校验与注入由后续 E2 工具单实现（本节不规定其字段与参数名）。
- 历史工单不回溯补包，不重写历史简报；机制对生效后的派发生效。

## 22. 任务编排与并行派发（0.25）

主持智能（协调会话，含视频、PSD、图形等所有主持，不只剪视频）在同一轮要派出多条任务或要把任务标成并行时，必须先写一份**任务编排表**，用可检查的判据决定能不能并行、何时必须串行与汇合；适用范围包括本地工单派单、跨机直接发送和非工单任务。单任务简单派发不必写完整表，可写一句单任务串行声明；多任务或并行不得静默省略。模板见 `docs/orchestration-template.md`。

### 固定字段

编排表一行一条任务，字段固定且缺一不可：

1. **任务编号**（如 T1；汇合节点如 J1）；
2. **结果包与目标**（做成什么算完成，一句话说清）；
3. **输入 / 上下文包或无历史声明**（每条任务各有自己的上下文包，按 §21；纯全新任务写显式无历史声明，不能只复制用户原话）；
4. **产物落点与写域 / 冲突范围**（目录或文件前缀；跨机写远端可读路径）；
5. **依赖**（前置任务编号，无则「无」）；
6. **并行组**（同组才判并行；串行写「串行」）；
7. **执行设备与会话**（设备 `deviceId` 或本机 + 执行会话：新建或按受控复用规则复用的空闲会话）；
8. **回执收件人**（协调会话 id；跨机为 `<本机 deviceId>::<协调会话 session id>`）；
9. **验收标准**（可逐项核对）；
10. **停止 / 失败条件**（什么情况停、失败后纠偏或返工）；
11. **状态**（待派发 / 进行中 / 待验收 / 完成 / 阻塞 / 取消）。

### 并行判据（三条必须同时成立）

同一并行组内的任务必须同时满足以下三条；**任一条不成立就串行**：

1. **无先后依赖**：互不依赖对方或其它未完成任务产出，后一步不吃前一步结果；
2. **写域 / 产物 / 工程 / 状态互不重叠**：目录、文件前缀、产物路径（规范化后）不重叠、不互为前缀；不共享同一剪映草稿、PSD、项目文件、仓库同一批文件、同一服务或状态文件；
3. **设备资源与宿主 / 工单并发额度允许**：同一设备并行前先查 `list_machines`（在线、CPU / 内存 / 磁盘、运行任务数），同一台电脑一次只放有限条互不冲突任务；工单体系同项目默认 1 张在途单，确需并行用 `allow_parallel` 并写清 `parallel_reason` 与 `parallel_scope`，并行上限 2 张；宿主会话与模型并发额度也要允许。

共享同一剪映草稿 / PSD / 项目文件，或后一步吃前一步产出时，必须串行；并行结果汇合另列 join 节点（写清接入依赖、汇合产出、验收、设备会话、回执与停止条件），不塞进某条并行任务里。

### 规模、会话与跟踪

- 每条结果包开自己的执行会话；允许按 §16 受控复用空闲且写域不冲突的既有会话，但不能把互斥任务塞进同一会话；每条任务各有自己的上下文包，跨机给可读地址或摘要。
- 同设备并行先查 `list_machines` 资源与宿主并发，控制数量；工单同项目默认 1 张在途、`allow_parallel` 并行上限 2 张并写明理由与范围。
- 回执驱动跟踪：完成后按结构化回执回报协调会话并落库；**不轮内 sleep 轮询**等回执；漏回执交给巡检与 `wait_audit` 发现；出错走纠偏或返工（消息指引 / `steer` / `recover_ticket` / 重新派发），不重复派单、不并行覆盖同一产物。
- 编排表状态随回执更新；阻塞 / 失败写清原因与下一步。

### 闸门与入口

- 结构校验必须拒绝：缺字段、空字段、裸占位（`<...>` / TODO / TBD / `{{...}}`）、缺依赖 / 回执收件人 / 验收标准 / 停止失败条件。
- 并行冲突必须拒绝并点名：同一并行组内两条任务写域 / 产物重叠（规范化后相等或互为前缀），或同一并行组内存在依赖关系；串行或单任务编排照常通过。
- 真实本地派单命令在校验合格后把本任务的结果包 / 并行组 / 冲突范围 / 依赖 / 回执与验收信息注入派单消息，不合格时非零退出、stdout 零字节、不输出半条消息；执行会话开工命令能读到或提示编排信息。具体校验与注入由后续 E2 工具单实现（本节不规定其字段与参数名）；校验只判结构与可机械检查的冲突，不判语义质量、不自动生成任务或替主持做业务判断。
- 一致入口：`AGENTS.md`、`ticket-dispatch` SKILL、`docs/briefs.md`、`docs/无人值守派单.md`、`docs/跨机执行.md` 与 `docs/orchestration-template.md` 使用同一口径，适用于所有主持（视频、PSD、图形等）与本地 / 跨机派发。
- 机制合并后，由协调会话向现有视频主持 `<session-id>` 与 PSD 主持 `<session-id>` 发出可执行更新消息（要读哪些文件、以后并行前要做什么），并要求它们确认理解；不回溯要求历史任务补编排表。

## 23. 主持非工单直接派发包（0.26）

主持智能（协调会话，含视频、PSD、图形等所有主持）在不创建工单、直接用 `send_to_session` 派发任务时，过去可以裸发一条消息：没有现场段、没有上下文包、没有任务编排声明，R-041/R-042 的规则虽然写进了 §21/§22，但确定性闸门只接在工单派单链路上。本节把既有规则接到非工单直发路径上：主持直发前先写一份**派发包**并跑本地入口校验，合格后再把完整消息发给 `send_to_session`。本节与 §21/§22 是同一套口径，不重写规则，也不替主持做业务判断；校验只判结构与可机械检查的冲突，不判语义质量，不宣称能拦住绕过入口的裸发。

### 派发包固定四块

主持非工单直接派发（含改版 / 重做 / 续做 / 换方向 / 引用既往尝试 / 跨机返工）前，派发包必须包含：

1. **现场段**：Why / How / What / 最容易做歪的地方 四节；Why 写这一单为什么这么做、1–2 句且能改变执行中的判断，不得只是纯指针（与工单派单现场段同一口径）。
2. **上下文包或显式无历史声明**：改版 / 重做 / 续做 / 换方向 / 引用既往尝试 / 跨会话接续按 §21 带完整八块或迷你包；纯全新任务显式写「本单全新、无历史」及理由，不得静默省略。
3. **任务编排表或单任务串行声明**：多任务 / 并行按 §22 写固定字段任务编排表并标明本任务编号；单任务简单派发写一句「单任务串行声明：…」（须含「单任务」与「串行」），不得静默省略。
4. **跨机可读交付**：跨机派发（`--cross-machine`）时远端读不到本机 `.data` 路径，必须给共享 / HTTP 可读地址或关键摘要（只给本机路径视为未交付），并要求远端先复述会避开的旧坑与借用正例。

### 落点与本地入口

- **落点**：`.data/untracked/dispatch-packs/<slug>/`（跨项目用绝对路径），推荐 `context.md`（现场段）、`context-pack.md`（上下文包）、`orchestration.md`（多任务编排表或单任务声明）与校验后的 `dispatch.md`（完整消息）。主持直发不依赖工单或方案简报，不再沿用「与 brief 同目录」的假设。
- **入口**：`python {{WORKSPACE}}/tools/host_dispatch_payload.py --slug <slug> --context <现场段文件>`，按实际情况加 `--context-pack <上下文包文件>`（或 `--mini-pack`）/ `--no-history --no-history-reason "理由"`、`--orchestration <编排表文件> --task <任务编号>` 或 `--single-task-declaration "单任务串行声明：…"`、`--cross-machine` 加 `--context-pack-url <地址>` 或 `--context-pack-summary <摘要>`；可选 `--out`。
- **成功与失败**：校验全部通过时写盘 `<slug>/dispatch.md` 并把同一条完整消息打印到 stdout；任一条件不满足（缺现场段、Why 纯指针、缺上下文包又无无历史声明、缺编排表又无单任务声明、上下文包 / 编排表结构不合格、同并行组写域重叠或含依赖、跨机只给本机路径）时非零退出、stdout 零字节、stderr 点名原因、不落盘。工具不写中心库、不创建工单、不自动调用 `send_to_session`。
- **口径复用**：校验直接复用 `tools/context_pack.py`（八块 / 迷你包 / 无历史声明 / 跨机可读交付）与 `tools/orchestration.py`（固定 11 字段 / 单任务声明 / 并行写域重叠 / 同组依赖），现场段复用 `tools/dispatch_payload.py` 的四节与 Why 纯指针判据，不另造一套字段或冲突规则；既有工单派单 `dispatch_payload.py` / `start_ticket.py` 对外行为不退化（不传编排参数时旧路径照旧）。
- **一致入口**：`AGENTS.md`、`.agents/skills/ticket-dispatch/SKILL.md`、`docs/briefs.md`、`docs/无人值守派单.md`、`docs/跨机执行.md`、`docs/context-pack-template.md` 与 `docs/orchestration-template.md` 使用同一口径。本节对应 §12 AC38。

## 24. 无人值守告警去重与冷却（0.27）

无人值守代理每轮是新会话，轮与轮之间没有记忆。只在提示词里写「同一阻塞别重复提醒」记不住也判不了：同一张单、同一个锁屏设备，仍会每 30 分钟再叫人一次，把真正需要人处理的新阻塞淹没在同义消息里。本节给「叫人」加上跨轮可持久化的判定：叫人前先查本地的告警状态账本，冷却窗口内对同一阻塞静默，首次 / 状态变化 / 冷却到期才重新提醒。本节对应 §12 AC39。

### 状态账本与判定入口

- **入口**：`python {{WORKSPACE}}/tools/patrol_alert.py`，两个子命令 `check`（只读判定）与 `record`（通知成功后写入台账）。
- **默认状态文件**：`{{WORKSPACE}}/.data/patrol-alerts.json`，`--state-file` 可覆盖；状态字段按 key 保存 `fingerprint` 与 `last_notified_at`。
- **默认冷却窗口**：6 小时，`DEFAULT_COOLDOWN_HOURS` 只在 `tools/patrol_alert.py` 一处维护；`--cooldown-hours` 可覆盖，`--now` 支持 ISO 时间用于回放与测试。
- **key / fingerprint 约定**：key 标识告警对象，例如 `ticket:CH-242` 或 `topic:cc-team-lock`；fingerprint 是描述当前阻塞状态的稳定文本，至少包含对象/工单状态、`next_action`、阻塞原因与要人做的事的摘要。同一阻塞未变化时重复使用同一串，任何一项变化都必须换新的 fingerprint（变化即重新提醒，不得因为冷却内而静默）。

### 先 check，再决定通知或静默，通知成功后 record

| `check` 结果 | 含义 | 这一轮怎么做 |
| --- | --- | --- |
| `decision: notify`（`first_seen`） | 该 key 还没有台账记录 | 调用 `schedule_notify_current_run`，成功后立刻 `record` |
| `decision: notify`（`fingerprint_changed`） | 阻塞状态或要做的事变了 | 重新叫人并 `record` 新指纹 |
| `decision: notify`（`cooldown_expired`） | 同一指纹已超过冷却窗口 | 到点再提醒一次并 `record` 新时间 |
| `decision: silence`（`cooldown_active`） | 同一 key 同一指纹仍在冷却窗口内 | **不重复叫人**，改调 `schedule_silence_current_run`（必要时在结论里写「已通知过，下次允许时间 next_allowed_at」），不写台账 |

`check` 一行都不写：不建状态文件、不建目录、不改台账。`record` 用同目录临时文件加原子替换写入，写失败不会留下半个 JSON；默认参数一条命令即可，不需要代理自己拼 JSON。

### 状态文件损坏与退出码

- 参数错误退出 `1` 并点名哪一项（例如缺 `--fingerprint`、`--cooldown-hours` 不为正、`--now` 不是 ISO 时间）。
- 状态文件不是合法 JSON、字段形状不对或读不出时退出 `2`，stderr 点名文件路径与错误：**不得静默当成首次通知，也不得清空或覆盖损坏文件**；修好文件或人工核对后再继续。
- 工具不写中心库、不发消息、不改调度或 `task_center/` schema / 状态机；正常运行时 `check`/`record` 返回 `0`。

### 命令示例

```bash
# 叫人前先查（只读）
python {{WORKSPACE}}/tools/patrol_alert.py check \
  --key ticket:CH-242 \
  --fingerprint "rework|dispatch_execute|5KPBB 锁屏离线|人工解锁设备" --json

# notify 之后立刻记账（原子写入）
python {{WORKSPACE}}/tools/patrol_alert.py record \
  --key ticket:CH-242 \
  --fingerprint "rework|dispatch_execute|5KPBB 锁屏离线|人工解锁设备"

# 回放与调窗口（测试 / 排查用）
python {{WORKSPACE}}/tools/patrol_alert.py check --key ticket:CH-242 \
  --fingerprint "..." --cooldown-hours 2 --now 2026-12-22T02:00:00+08:00 --json
```

## 25. 交付核验与等待超时兜底（0.28）

2026-12-21 夜事故：视频主持审暖稿到 v4 后，v5 脚本任务声称「已上传」，但本机服务器 08:37、08:39 两次 GET v5 均 404、`uploads/` 最新仍是 v4 23:30，回执也未送达，制作会话整晚等终稿未开剪。根因是把口头「已完成 / 已上传」当成交付、下游无期限等待且无人主动检查。这一节把**交付核验**与**等待超时兜底**定为所有主持智能（视频、PSD、图形等，适用本地 / 跨机、工单 / 非工单派发）的固定规则；操作指南与派发包字段见 `docs/delivery-verification.md`。

### 交付核验

- **交付必须可核验**：任何任务声称产出已交付（本地文件、HTTP 上传、远端产物、脚本 / 文档改动），必须给出可验证**交付落点**（本地绝对路径或 HTTP / 共享地址）与核验口径：本地文件核对存在、字节数、SHA-256（哈希）；HTTP 核对 GET 200 与长度 / 内容；远端产物核对远端可读路径或同步后的本机可读落点与大小 / 哈希；脚本 / 文档核对文件内容与版本 / 提交标识。
- **接收方当场核验**：协调会话或下游必须按落点当场核验通过，才算交付并放行下游；口头「已完成 / 已上传 / 已经发过去了」、未送达的回执、未核验的声称都不算交付。
- **失败回报与重传**：核验失败要写明落点、期望值与实际结果（不存在 / 404 / 大小或哈希不符 / 不可达），回报协调会话并按失败处理，走重试 / 重传或纠偏；不得把失败写成完成。远端离线 / 网络抖动按「不可达 / 核验未通过」回报，不直接当成内容错误，重试与升级由主持决定。

### 等待超时兜底

- 等待上游产物或回执必须写明**超时时间**、**超时后主动检查动作**与**升级动作**；下游不得无期限等待，超过等待窗口仍无有效交付必须变成可见阻断，不得静默过夜。
- 超时后主动检查至少会实际执行：查任务摘要 / 队列（`get_task_digest` / `list_session_queue`）、上传目录与服务器日志、本地与远端文件、对落点做 HTTP GET、巡检 / `wait_audit` 等；不能只等回执自动唤醒。
- 升级动作写清触发条件与执行者：催办（消息 / `steer`）、按原要求重发 / 重传、标记阻塞并通知用户、或交巡检升级。
- 超时阈值给默认建议（普通任务 10–15 分钟先查一次状态、长任务按预估设检查点、夜间至少每小时或定时检查），**不写死全局唯一数值**；具体超时与动作在派发包 / 工单 / 消息里写明。

### 夜间与长等待的定时检查

夜间、跨时区或预计超过一小时的等待，主持在等待前必须安排定时检查兜底：用 `cindy_scheduler` 一次性 / 周期检查（检查产物是否真正落地、任务是否仍在跑、回执是否到达），或明确交巡检兜底并写清检查点；到点仍未完成按升级动作提醒或升级（必要时通知用户并标记阻塞），检查结果落回记录，避免静默过夜。

### 入口与闸门

- 主持智能（视频、PSD 等所有主持）非工单直接派发的派发包，除现场段、上下文包与任务编排表外，必须包含交付核验与等待超时兜底块（交付落点、核验方式、核验失败处理、超时时间、超时后主动检查、升级动作、长等待或夜间检查）；字段缺失、空泛或只写「无」时校验应拒绝输出、点名原因、stdout 零字节。
- 本地 / 跨机派发与工单派单同样适用：派单消息 / 工单判据写清交付落点与核验方式、等待超时与升级动作；跨机派单落点必须是远端可读 / 可 GET 的路径或 HTTP 地址，只给本机 `.data` 路径或口头声称不算交付，远端先复述再执行。
- 一致入口：`AGENTS.md`、`ticket-dispatch` SKILL、`docs/briefs.md`、`docs/无人值守派单.md`、`docs/跨机执行.md`、`docs/context-pack-template.md`、`docs/orchestration-template.md` 与 `docs/delivery-verification.md` 使用同一口径；具体核验工具与派发包闸门由后续 E2 工具单实现（本节不规定工具参数名）。
- 合并后由协调会话向视频主持 `<session-id>` 与 PSD 主持 `<session-id>` 发出可执行更新消息（要读哪些文件、以后派发前要写交付核验与等待超时兜底）并要求确认；不回溯要求已完成任务重做，不抢跑当前主持的 v5 补传与剪辑恢复。

## 26. 值守识别等下游、主持直发运行时台账与自动落地核验（0.29）

2026-12-21 夜视频主持事故里，制作会话把活派给下游脚本会话后整夜空等，v5 声称「已上传」但本机落点取不到、回执没送到主持；§25 已补交付核验与等待超时规则与直发闸门，但机器值守这一面仍是空的：`idle_watch` 只认「末条是向主人提问」的悬空，工单侧巡检只读工单库扫不到非工单直发，直发包只有 `dispatch.md` 没有运行时台账也没人回查交付落点。本节补齐三处机器检测面；操作口径见 `docs/无人值守派单.md` 与 `docs/delivery-verification.md`。本节对应 §12 AC41。

### 值守识别等待下游

- `tools/idle_watch.py` 在原有「提问卡 / 助手问句 / 主人说完未回」判定之外，识别一个会话把任务派给另一个会话后等待对方回话或回执：数据源是会话库 `messages` 表 `role='tool_use'` 的 `send_to_session` 派发记录（支持 `mcp:cindy_helper:call_tool` 嵌套形态与 create 模式 `tool_result` 返回的目标会话 id），并参考运行时台账判断交付是否已核验通过；不为此在会话库/工单库写运行态。
- 派发后超过阈值没有任何对方入站回话、且对应交付未核验通过时，`idle_watch` 报成 `WAIT`（`reason=waiting_downstream`），写明在等谁（目标会话）与等待时长；阈值沿用 `idle_watch` 既有参数（默认 30 分钟 WAIT、120 分钟 STALLED），可调；不再要求末条必须是向主人提问的问句。
- 只对**真正向下游派任务并等对方回执**的情形报：按**派发对象、会话关系与消息格式**区分，不靠正文里出现「回执」等裸关键词，也不要求末条助手命中固定等待词表。执行/验收会话给本人绑单的 owner / 协调 / 请求方会话发回执后正常结束、主持回给最近一条入站同伴消息的发送方、`send_to_session` 消息是结构化回执格式（工单号 / 状态、submission_id / head_sha / review id、结论字段）、目标不是合法会话 id（如误填 `cindy://` 分享链接）、或派发后末条助手是结构化结案/状态回执的，都不算等下游；真派任务（含消息写「完成后发回执给我」）后末条写「已派给下游…等它」「已安排下游…处理」等自然表述仍继续判等下游。
- 反例与不误报：正常已收口、已关单（`closed_ticket` 历史档）、超窗口（`stale_window`）、绑在活着的工单尝试上的会话、定时任务会话（`scheduler` 单列 `SCHEDULED` 档不进退出码）、对方已入站回话、对应运行时台账交付落点已核验通过的，都不报成悬空。`idle_watch` 只读会话库与工单库，不自动发消息、不自动唤醒下游。

### 主持直发运行时台账

- `tools/host_dispatch_payload.py` 校验合格写盘 `dispatch.md` 时，同目录同时写结构化运行台账 `dispatch.json`：派发对象（slug、可选 `target_session_id` / `session_id` 与说明）、派发时间、期望回执/交付超时（原始文本、解析秒数与 `timeout_at`）、交付落点与可机械核对的核验断言（本地/HTTP、存在、字节数/长度、SHA-256、HTTP 状态、内容包含）、消息摘要。
- 台账落在 `.data/untracked/dispatch-packs/<slug>/` 或 `--out` 同目录，只写自己的数据文件，不写中心库/会话库；既有命令行参数、必填校验失败零输出、成功 stdout 与 `dispatch.md` 形状不变；历史派发包没有 `dispatch.json` 时跳过、不报错、不回溯。
- 核对命令默认从台账的 `wait_timeout` 解析超时；解析不了时回退默认 45 分钟并在输出里写明 `timeout_source=default`，阈值只在工具一处维护。

### 自动落地核验与确定性核对

- `tools/check_dispatch_packs.py` 只读扫描派发包台账，列出「已派发、超期没有回执或产物落点核验未通过」的派发包；支持人读与 `--json`；退出码区分 0 无发现、1 发现超期或核验失败、2 参数 / 台账解析 / 告警状态文件错误；台账损坏报出原因而非静默。
- 交付落点实测复用 `tools/delivery_verification.py` / `tools/verify_delivery.py` 既有口径（本地路径与 HTTP 的存在、字节数、SHA-256、状态、长度、内容），并把结果分成取不到（missing）、不可达（unreachable）、大小/哈希/状态/内容不符（mismatch）；取不到与不可达都不算通过、不得写成已交付。
- 超期/核验失败告警去重复用 `tools/patrol_alert.py` 的 `load_state` / `decide` 冷却语义（只计算 `notify` / `silence` 与 `next_allowed_at`），不自动写告警状态、不发消息、不自动重传或唤醒下游；通知成功后由调用方按 `patrol_alert record` 记账。
- `tools/patrol_prerun.py` 只读汇总 `dispatch_packs` 核对结果与退出码，不替代独立核对命令，也不改变预检失败回退原路径与原始命令为准的语义。

### 一致入口

`AGENTS.md`、`.agents/skills/ticket-dispatch/SKILL.md`、`docs/无人值守派单.md` 与 `docs/delivery-verification.md` 使用同一口径；本 PRD 不改 `task_center` schema / 状态机、不自动重派或唤醒下游。

## 变更记录

| 版本 | 日期 | 变更 |
| 0.29 | 2026-12-22 | 新增 §26「值守识别等下游、主持直发运行时台账与自动落地核验（0.29）」：`idle_watch` 识别派给下游后超时无回话/回执并写明在等谁与等待时长，保留历史/定时/活工单与已回话/已核验不误报；`host_dispatch_payload` 合格落盘同时写 `dispatch.json` 运行时台账，历史派发包缺台账不回溯；新增只读 `check_dispatch_packs.py` 复用既有交付核验口径与 `patrol_alert` 冷却判定，区分取不到/不可达/不符并接入 `patrol_prerun` 只读汇总；§12 追加 AC41（待验证）；同步 `docs/无人值守派单.md`、`docs/delivery-verification.md`、`AGENTS.md` 与 `ticket-dispatch` SKILL。只增，不改既有条文与 AC01–AC40 |
| 0.28 | 2026-12-22 | 新增 §25「交付核验与等待超时兜底（0.28）」：任何声称交付必须给可验证落点（本地绝对路径 / HTTP 地址）与核验口径（存在、字节数、SHA-256 / 哈希或 HTTP GET 200 / 长度），接收方当场核验通过才算交付并放行下游，口头「已完成 / 已上传」或未送达回执不算交付，失败回报并重试 / 重传；等待必须写超时时间、超时后主动检查动作（任务摘要 / 队列 / 上传目录 / 服务器日志 / 文件与 HTTP）与升级动作（催办 / 重发或重传 / 通知用户 / 标记阻塞），下游不得无期限等待、不得静默过夜；夜间 / 长等待须用 `cindy_scheduler` 或巡检定时检查兜底；默认建议不写死唯一超时数值；适用于视频、PSD 等所有主持与本地 / 跨机 / 工单 / 非工单；主持直发派发包须含交付核验与等待超时兜底块，缺失或空泛拒绝输出；合并后通知视频主持与 PSD 主持重读确认；§12 追加 AC40（待验证），同步 `docs/delivery-verification.md`、`AGENTS.md`、`ticket-dispatch` SKILL、`docs/briefs.md`、`docs/无人值守派单.md`、`docs/跨机执行.md`、`docs/context-pack-template.md`、`docs/orchestration-template.md`。只增，不改既有条文与 AC01–AC39 |
| 0.27 | 2026-12-22 | 新增 §24「无人值守告警去重与冷却（0.27）」：无人值守代理叫人前先用 `tools/patrol_alert.py` 做跨轮持久化的 key + fingerprint 判定与冷却（默认 6 小时），首次 / 指纹变化 / 冷却到期才提醒、冷却内静默并给 `next_allowed_at`；`check` 只读、`record` 原子写入、状态文件损坏显式退出 2 点名路径与错误、不静默当首次也不覆盖；工具不写中心库、不发消息、不改调度与 schema；§12 追加 AC39（待验证），同步 `docs/无人值守派单.md`。只增，不改既有 §1–§23 与 AC01–AC38 |
| 0.26 | 2026-12-22 | 新增 §23「主持非工单直接派发包（0.26）」：主持智能非工单直接 `send_to_session` 派发（含改版 / 重做 / 续做 / 换方向 / 返工）前必须先写派发包，包含四节现场段（Why / How / What / 最容易做歪的地方，Why 不得纯指针）、上下文包（八块 / 迷你包或显式无历史声明）、任务编排表（或单任务串行声明）与跨机可读地址 / 摘要；落点 `.data/untracked/dispatch-packs/<slug>/`，本地入口 `tools/host_dispatch_payload.py` 校验合格才落盘并输出完整消息、失败非零且 stdout 零字节、stderr 点名原因；复用 `context_pack` / `orchestration` / `dispatch_payload` 校验口径，不写库、不建工单、不自动发送；§12 追加 AC38（待验证），同步 `AGENTS.md`、`ticket-dispatch` SKILL、`docs/briefs.md`、`docs/无人值守派单.md`、`docs/跨机执行.md`、`docs/context-pack-template.md`、`docs/orchestration-template.md`。只增，不改既有条文与 AC01–AC37 |
| 0.25 | 2026-12-21 | 新增 §22「任务编排与并行派发（0.25）」：主持智能（含视频、PSD、图形等所有主持，本地与跨机）多任务 / 并行派发前先写任务编排表（固定字段：任务编号、结果包与目标、输入 / 上下文包或无历史声明、产物落点与写域 / 冲突范围、依赖、并行组、执行设备与会话、回执收件人、验收标准、停止 / 失败条件、状态）；并行三条件同时成立（无先后依赖、写域 / 产物 / 工程 / 状态互不重叠、设备资源与并发额度允许），任一不成立串行；共享同一剪映草稿 / PSD / 项目文件或后一步吃前一步产出必须串行，汇合另列 join 节点；同设备并行先 `list_machines`，工单同项目默认 1 张在途、`allow_parallel` 上限 2 且写清范围与理由；每条结果包独立会话（或受控复用）且各有上下文包；回执驱动跟踪、不轮内 sleep、漏回执交巡检与 `wait_audit`；单任务可写单任务串行声明但多任务 / 并行不得静默省略；合并后通知视频主持与 PSD 主持重读并要求确认；§12 追加 AC37（待验证），同步 `docs/orchestration-template.md`、`AGENTS.md`、`ticket-dispatch` SKILL、`docs/briefs.md`、`docs/无人值守派单.md`、`docs/跨机执行.md`。只增，不改既有条文与 AC01–AC36 |
| 0.24 | 2026-12-21 | 新增 §21「上下文包：派单前的上下文编译（0.24）」：规定改版 / 重做 / 续做 / 换方向 / 引用既往尝试 / 跨会话接续必须带上下文包，纯新任务可显式无历史声明或迷你包但不得静默省略；取材自旧会话、旧稿、用户反馈与驳回 / 验收记录、已验证素材与事实；固定八块（当前任务与用户要求、历史时间线与已否方向含用户反馈原话、正例参考、反例与禁止重复的坑、权威事实与素材索引、参考会话索引每个写「看什么、别学什么」、边界与不做、开工前复述要求）；提炼不搬运全文；跨机远端读不到本机路径时给共享 / HTTP 可读地址或关键摘要并先复述；§12 追加 AC36（待验证），同步 `docs/context-pack-template.md`、`AGENTS.md`、`ticket-dispatch` SKILL、`docs/briefs.md`、`docs/无人值守派单.md`、`docs/跨机执行.md`。只增，不改既有条文与 AC01–AC35 |
| 0.23 | 2026-12-21 | 新增 §20「目标契约式派单（0.23）」：目标层（Why、上下文、边界与契约、结果判据加反例加已有回归闸门）归协调会话，方法层（改哪几个文件、补什么测试、怎么验证）归执行会话；判据不写新建测试文件名、条数工艺、逐份同步文档清单；交付物只写结果形状、给谁看、不覆盖什么，不写编号施工步骤；简报写域降到目录或模块范围；现场段 How 改为契约与边界；outline 须含自己写的方案与取舍并在开工后发一句方案；三问自检加第四问；验收按目标判且 checks 必含是否服务 Why；同步修正 §16–§19 与它矛盾的旧条文与 AC31，§12 追加 AC35（待验证），头部版本/状态说明与本条记录 |
| 0.22 | 2026-12-17 | 修 §17 与 §19 的 planned 口径字面冲突：§17 改为「planned 只收本轮承诺包、候选只登记不建 planned」；§19 补「已完成承诺包不计入 2 个上限并移出本轮承诺包」；头部版本/状态说明与本条变更记录。只修两处口径句与头部，AC01–AC34 与正文其余部分零改动 |
| 0.21 | 2026-12-17 | 回填 §12 AC32–AC34 状态与证据：AC32 改「已验证」（引 AW-212/AW-213 的 review/merge、两态模板与 brief_gate 检查、mechanism-v3 与 cindy-harmony 两态简报过闸、test_brief_gate 26 项与全量 1155 项）；AC33、AC34 据实写「部分验证」（规则模板与 cindy-harmony 对账已落：CH-220/221 取消降候选、保留 CH-219/CH-222；缺口分别为缺四问文字记录与缺组合层真实打回/点名样本）；每条保留原反例，AC 要求正文与 AC01–AC31 零改动；头部版本/状态说明与本条变更记录 |
| 0.20 | 2026-12-17 | 新增 §19「规划准入与防碎片化（0.20）」：①简报 §5 固定两态「本轮承诺包 / 候选（不建单）」，承诺包默认最多 2 个且每条写包名/对应结果/写域/依赖/为什么不并入现有包或为什么现在做，候选只登记不建 planned；②用户说「别漏了/记一下/以后做」= 记候选或并入现有包 checklist 不等于开单；③planned 收紧为近期承诺包不是 backlog，开单前四问（对应成功判据与包、为何不能并入同写域包、写域重叠与串行说明、用户是否现在做）；④组合层验收可因重复包/同写域无理由并行/碎拆打回或巡检点名；§12 追加 AC32–AC34（待验证，各带证据与反例）；同步 PRD-014、AGENTS、docs/brief-template.md、docs/briefs.md、docs/project-entry.md 与 ticket-dispatch SKILL。只增，不改正文与 AC01–AC31 |
| 0.19 | 2026-12-17 | 回填 §12 AC20–AC31 状态与证据：AC20–AC29 由「待验证」改为「已验证」（引 brief 路径与 brief_gate 退出 0、AGENTS/docs 关键字、`tasks/pilot-R-032-observations.md` 四类指标与基线、AW-206/208 主理会话直验与 AW-207/209 独立验收的 review/merge id、AW-205–209 会话复用与 brief 注入/outline、活简报对账记录、结果包粒度等事实）；AC30、AC31 据实写「部分验证」（规则与工具已落地，但尚无真实消息回问/跨项目派单样本）；每条保留原反例，AC 要求正文与 AC01–AC19 零改动；新增 `tasks/pilot-R-032-observations.md`；头部版本/状态说明与本条变更记录 |
| 0.18 | 2026-12-17 | 新增 §18「上下文落盘与子任务问答（0.18）」：先落盘再开单（结论/取舍/边界/成功判据先写进 brief 对应节或「变更与对账记录」并过 brief_gate，回复只是摘要，拿掉聊天后 brief+criteria+派单现场段可复述目标，结论变更先更新 brief 再 revise/通知）、子任务开工自检（派单带 brief 绝对路径与 §1/§4/§5 原文、项目根与项目规范、owner 母会话 id；outline 含已知/未知与三问自检，含跨项目冲突先回问）、消息回问主通道（send_to_session 给 owner 母会话发工单号+问题+2–4 选项与后果+已查事实+建议默认与影响，结束本轮，工单保持 running 不依赖母会话操作工单；母会话范围内消息回复指引必要时补 brief）、ask_ticket 仅可选记录（需置 blocked 且 owner 能 answer_ticket 时用；blocked 期间不能 submit_result、owner 必须 answer_ticket 才回 running，同时引用 brief 依据并唤回，唤回消息可只带 question_id；超范围先请用户拍板；独立验收不答题）；§12 追加 AC29–AC31（待验证，各带证据与反例）；头部版本与状态说明、本条变更记录；同步 `docs/briefs.md`、`AGENTS.md` 与 `ticket-dispatch` SKILL。只增，不改既有条文与 AC01–AC28 |
| 0.17 | 2026-12-17 | 新增 §17「需求变更与计划对账（0.17）」：活简报与「变更与对账记录」（日期/用户原话或变化要点/受影响工单/保留·修订·合并·取消·新增处置/原因，旧行不覆盖）、对账五步与六类变化处置（`revise_ticket`、`cancel_ticket` 留审计且取消前置不满足 `blocked_by` 需处理下游、同写域并入、独立结果才新增、全新目标新 brief 并逐张裁决旧单）、结果包工单粒度（一张单=可独立验收结果包，子步骤用 checklist/outline 不升子单，微功能并入，判据结果级+回归级）、`planned` 池治理（可追溯 brief 包与成功判据，孤儿先补来源或取消）；§12 追加 AC26–AC28（待验证，各带证据与反例）；头部版本与状态说明、本条变更记录；同步 `docs/brief-template.md` 变更与对账记录模板、`docs/briefs.md` 三小节、`AGENTS.md` 入口一条与 `ticket-dispatch` SKILL。只增，不改既有条文与 AC01–AC25 |
| 0.16 | 2026-12-17 | 在 §16 末尾追加四节：拆解规则（五条与第 5 节四栏 `包名 / 对应结果与成功判据 / 写域 / 依赖`）、验收分档（普通单主理会话意图验收且须读真实产物跑命令，高风险/主理会话自执行单独立验收并带简报，`SELF_REVIEW` 不变）、执行前 outline 与 brief 注入（3–7 步 outline 不设硬闸门，工具注入另单）、会话复用（同 Epic/同领域优先复用空闲且写域不冲突的既有执行会话，保留 `SELF_DISPATCH` 与独立验收）；§12 追加 AC23–AC25（待验证，各带证据与反例）；头部版本与状态说明、本条变更记录；同步 `docs/brief-template.md` §5 四栏、`docs/briefs.md`、`AGENTS.md` 硬规则五与 `ticket-dispatch` SKILL。只增，不改既有条文与 AC01–AC22 |
| 0.15 | 2026-12-17 | 新增 §16「主理会话与方案简报」：主理会话角色、开单前六节方案简报、试点期路径 `.data/untracked/briefs/<slug>/brief.md` 与 `python tools/brief_gate.py <brief.md>` 闸门；§12 追加 AC20–AC22（待验证，各带证据与反例）；头部版本与状态说明、本条变更记录。只增，不改既有条文与 AC01–AC19 |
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
