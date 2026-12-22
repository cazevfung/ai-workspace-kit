---
name: ticket-dispatch
description: 在本工作区领取工单、派发执行会话、绑定会话、提交成果、发起独立验收、处理报错码时使用。用户说「派发这个工单」「领取」「提交成果」「找人验收」「报错了看不懂」时使用。查需求写法用 prd-authoring，判断下一步用 pdsa-workflow。
---

# 工单派发与回报

顺序不能变，也不能合并成一次调用。**这不是繁琐，是设计**：每一步各自一个事务，中间的外部副作用（创建会话）不可回滚，所以必须落库之后再发生。

```
claim_ticket      → 落库派发意图，工单进 dispatching，返回 attempt_id
   ↓（此处才调用 Cindy 创建会话）
bind_session      → 核对回执目录，绑上 session_id，工单进 running
   ↓
submit_result     → 成果落库 + 摘要，工单进 awaiting_review
   ↓
review_result     → 独立会话逐项判定，进 done 或 rework
```

## 一、命令形状

```bash
# 在仓库根 {{WORKSPACE}} 直接跑，代码已合入 master，不用先 cd
python -m task_center --db <绝对路径> <操作> --request-id <唯一编号> --input <JSON文件>
```

`--request-id` 是**幂等键**：同编号同参数重试返回原回执；同编号不同参数返回 `REQUEST_CONFLICT`。网络抖动、超时、看不懂结果时的正确动作都是「用同一个编号再发一次」，不是换新编号重做。

**执行会话开工用一条命令收敛过程动作**（PRD-001 v0.13 §9d / AC19）：

```bash
python {{WORKSPACE}}/tools/start_ticket.py --ticket <单号> --session-id <执行会话自取的 session id>
```

`--session-id` 必须由执行会话从宿主自取（`cindy_helper` 的 `call_tool` 调 `get_current_session_id`），原样传入，不拼、不缩写；`--db` 可选，默认找到主检出那份库。它按顺序做四步并写清做到哪一步：①只读核对工单存在、当前尝试存在且工单/尝试都在 `dispatching` / `running`（状态不对非零退出且不改库；已绑别的会话报冲突）；②未绑定时调 `bind_session`（同一 session 已绑则幂等跳过，不重复写）；③在项目根建或复用 `.worktrees/<单号>` 与 `ticket/<单号>` 分支（基于 master，冲突非零退出、非 git 项目打印 `non_git` 并跳过）；④打印当前 criteria（id + text）、`prd_refs` 条目原文与回执命令 `python {{WORKSPACE}}/tools/receipt_payload.py --ticket <单号>`。失败非零退出且写清做到哪一步（如「已核对工单，未绑定」）；重复运行幂等，不重复绑定、不建第二个工作树。除 `bind_session` 本身外不做库写入，不改 `task_center` 既有语义。

**派发载体优先复用既有执行会话**：同 Epic 或同领域连续执行包，若存在空闲且写域不冲突的既有执行会话，优先用 `cindy_helper` 的 `send_to_session` 带 `target_session_id` 复用它继续（该会话自己跑 `start_ticket.py` 绑定新 attempt）；无合适会话、需要并行或需要隔离上下文时才新建项目普通会话。`SELF_DISPATCH`（协调会话不能绑自己）与独立验收规则不变。

**目标层与方法层分离**：协调会话给目标层（Why、现状与上下文、边界与契约、成功判据与结果判据），执行会话定方法层（改哪几个文件、补什么测试、怎么验证，自己在 outline 与提交证据里定并说明取舍）。判据只写结果判据加反例加开单前已有的回归闸门，不写要新建的测试文件名、条数工艺或逐份同步文档清单；交付物只写结果形状、给谁看、不覆盖什么，不写编号施工步骤；简报写域写到目录或模块范围。现场段 How 写契约与边界（已定死不许重新决定的接口、数据语义、不能碰的模块），不写「改哪几个文件」。验收按目标判：结果达标但做法不同通过，照处方做结果未达标拒收，`checks` 必含是否服务这一单的 Why。

**执行前 outline 与 brief 注入**：每个执行包开第一张单时（或下一包执行前），派单消息要带 brief 注入条目：简报路径、成功判据、本包在简报 §5 的那一行、边界与不做什么。执行会话第一次编辑前先读简报，并写出 3–7 步 outline：必须含自己写的方案与取舍（不得只复述判据），每步写清对应成功判据、写域、验证方式与已知风险，落 `.data/untracked/<工单>/outline.md` 或用 plan 工具，并在提交摘要/evidence 引用；开工后先向协调会话发一句自己定的方案再继续（不等回复）；不设硬闸门。brief 自动注入由 `dispatch_payload.py --brief` / `start_ticket.py --brief` 实现。

## 派单前的上下文包（PRD-001 §21）

改版、重做、续做、换方向、引用既往尝试（旧稿 / 旧素材 / 旧会话 / 旧数据）或跨会话接续的任务，派单前必须按 `docs/context-pack-template.md` 编译上下文包，固定八块：当前任务与用户要求；历史时间线与已否方向（带用户反馈原话）；正例参考；反例与禁止重复的坑；权威事实与素材索引；参考会话索引（每个写「看什么、别学什么」）；边界与不做；开工前复述要求。取材旧会话、旧稿、用户反馈与驳回 / 验收记录、已验证素材与事实，只做提炼不搬运全文（最多 2–4 个关键会话 / 文件），带来源与日期，不写密钥、未公开数据与无关隐私。

纯全新任务可在派单材料里显式写「本单全新、无历史」声明或写迷你包，但不得静默省略；既无上下文包又无无历史声明的不能派发。执行会话开工先读上下文包并复述会避开的旧坑与借用正例（对应旧坑至少两条）再动笔，没复述不算开工。跨机派单时远端读不到本机 `.data`，必须把上下文包上传到共享 / HTTP 可读地址，或把关键摘要贴进派单消息（只给本机路径视为未交付），远端读完同样先复述。规则细见 PRD-001 §21 与 `docs/跨机执行.md`。

## 多任务与并行派发前的编排表（PRD-001 §22）

适用于视频、PSD、图形等所有主持智能，以及本地工单 / 跨机非工单派发：同一轮要派出两条及以上任务或标并行组前，先按 `docs/orchestration-template.md` 写任务编排表，固定字段缺一不可：任务编号、结果包与目标、输入 / 上下文包或无历史声明、产物落点与写域 / 冲突范围、依赖、并行组、执行设备与会话、回执收件人、验收标准、停止 / 失败条件、状态。只有一条简单任务时可写一句单任务串行声明，多任务 / 并行不得静默省略。

并行三条必须同时成立：① 无先后依赖；② 写域 / 产物 / 工程 / 状态互不重叠（目录 / 文件前缀规范化后不重叠、不互为前缀，不共享同一剪映草稿 / PSD / 项目文件 / 仓库同一批文件 / 状态文件）；③ 设备资源与宿主 / 工单并发额度允许（同设备并行先查 `list_machines`；工单同项目默认 1 张在途，`allow_parallel` 并行上限 2 张且写清 `parallel_reason` / `parallel_scope`）。任一不成立就串行；共享同一草稿 / PSD / 项目文件或后一步吃前一步产出必须串行；并行结果汇合另列 join 节点。每条结果包独立会话（或受控复用空闲会话）且各有自己的上下文包；回执驱动跟踪不轮内 sleep，漏回执交巡检与 `wait_audit`；出错走纠偏 / 返工不重复派单。校验闸门与派单注入参数见 `docs/无人值守派单.md`。

## 主持非工单直接派发包（PRD-001 §23）

主持智能不用工单、直接 `send_to_session` 派发新任务或返工（含改版 / 重做 / 续做 / 换方向 / 跨机返工）前，先准备派发包并跑 `python {{WORKSPACE}}/tools/host_dispatch_payload.py` 校验：四节现场段（Why / How / What / 最容易做歪的地方，Why 不得纯指针）、上下文包（八块 / 迷你包或显式「本单全新、无历史」声明）、任务编排表（`--orchestration <文件> --task <编号>`）或单任务串行声明（`--single-task-declaration "单任务串行声明：…"`）；跨机加 `--cross-machine` 并给 `--context-pack-url` 或 `--context-pack-summary`（只给本机 `.data` 路径不算交付）。落点 `.data/untracked/dispatch-packs/<slug>/`（`context.md` / `context-pack.md` / `orchestration.md` / `dispatch.md`）。校验合格才落盘 `dispatch.md` 并把完整消息打印到 stdout（可直接作为 `send_to_session` 的 message）；任一条件不满足时非零退出、stdout 零字节、stderr 点名原因，不写库、不建工单、不自动发送。工具复用 `context_pack` / `orchestration` 与工单派单现场段口径；既有 `dispatch_payload.py` / `start_ticket.py` 不影响。规则细见 PRD-001 §23 与 `docs/无人值守派单.md`。


## 交付核验与等待超时兜底（PRD-001 §25）

适用于视频、PSD 等所有主持智能与本地 / 跨机、工单 / 非工单派发；指南见 `docs/delivery-verification.md`。

- **交付核验**：声称交付（本地文件、HTTP 上传、远端产物、脚本 / 文档）必须给可验证落点（本地绝对路径或 HTTP / 共享地址）与核验口径（存在、字节数、SHA-256 / 哈希、HTTP GET 200 与长度）；接收方当场核验通过才算交付并放行下游；口头「已完成 / 已上传」或未送达回执不算交付；核验失败回报并重试 / 重传，不写成完成。
- **等待超时兜底**：等待上游产物或回执必须写超时时间、超时后主动检查动作（任务摘要 / 队列 / 上传目录 / 服务器日志 / 文件与 HTTP）与升级动作（催办 / 重发或重传 / 通知用户 / 标记阻塞）；下游不得无期限等待，超时必须可见阻断、不得静默过夜。
- **夜间 / 长等待定时检查**：等待前用 `cindy_scheduler` 一次性或周期检查，或巡检兜底；不能只靠回执自动唤醒。超时阈值给默认建议（普通任务 10–15 分钟先查一次、长任务按预估设检查点、夜间至少每小时），不写死全局唯一数值，具体写在派发包 / 工单 / 消息里。
- **直发派发包**：主持非工单直接派发包必须含交付核验与等待超时兜底块（交付落点、核验方式、核验失败处理、超时时间、超时后主动检查、升级动作、长等待或夜间检查），缺失或空泛时校验拒绝输出。

## 值守识别等下游与主持直发运行时台账（PRD-001 §26）

- **等下游识别**：`tools/idle_watch.py` 会在原有判定之外识别「会话用 `send_to_session` 派给另一个会话后等回话/回执」：超过阈值无入站回话且交付未核验通过时输出 `WAIT ... [WAITING_DOWNSTREAM -> <目标会话>]`（`reason=waiting_downstream`，写明等谁与等多久）；不再要求末条是问句。只对真正向下游派任务并等回执的情形报，按派发对象、会话关系与消息格式区分（不靠「回执」等裸关键词，也不靠固定等待词表）：给本人绑单的 owner/协调/请求方发回执、回给最近入站同伴消息发送方、结构化回执格式、误填 cindy:// 链接目标或派发后末条为结构化结案/状态回执的都不报；真派任务含「完成后发回执」与末条自然表述「已安排下游处理」仍报；已收口、已关单、定时任务会话、对方已回话、台账交付已核验通过的不误报；只读不写库。
- **运行时台账**：`tools/host_dispatch_payload.py` 校验合格落盘 `dispatch.md` 时同目录同时写 `dispatch.json`（派发对象、时间、超时、交付落点与核验断言）；历史派发包缺台账不报错不回溯；既有参数与输出形状不变。
- **确定性核对与自动落地核验**：`python tools/check_dispatch_packs.py`（可加 `--json`）只读列出超期未回执或落点核验失败的派发包，复用 `delivery_verification` / `verify_delivery` 实测并区分取不到/不可达/不符，告警冷却复用 `patrol_alert` 去重判定（只读、不自动重传/唤醒），可接入 `patrol_prerun.py` 的 `dispatch_packs` 只读汇总。口径见 `docs/无人值守派单.md` §13 与 `docs/delivery-verification.md` §9。

## 二、每一步的必填字段

| 操作 | 字段 |
| --- | --- |
| `claim_ticket` | `project_id` `ticket_id` `expected_revision` |
| `bind_session` | `project_id` `ticket_id` `attempt_id` `session_id` `project_root` |
| `submit_result` | 上述 + `session_id` `summary` `artifacts` `evidence` `risks` `head_sha`（`git rev-parse HEAD` 的输出，40 位十六进制；它是这次**被验收的那棵树**，合并时拿它比分枝 tip） |
| `review_result` | `project_id` `ticket_id` `attempt_id` `submission_id` `reviewer_session_id` `verdict` `checks` `reason` |

未知字段会被直接拒绝（`INVALID_INPUT`，拼错不会静默忽略——这是好事，别绕过）。

**派发执行会话时必须显式指定模型，不再依赖继承。** `send_to_session` 的 create 模式（不传 `target_session_id`）里显式传 `model: "deepseek/deepseek-v4.1-flash"` 与 `effort: "high"`；这两个参数只在 create 模式生效，jump 模式（带 `target_session_id` 投递）忽略，不改既有会话。旧的「派发不指定模型、一律继承当前会话模型」口径作废：协调会话现在常驻 k3，它的模型会随讨论阶段变化，继承会把 k3 带进执行会话，而执行会话要的是稳定、便宜、跑出过基线的 flash。模型 id 先用 `list_available_models` 核对（本机经 `xd` provider 提供的精确 id 就是这个），与 provider / Agent 不匹配时创建前就失败，不会静默降级。这一段只定执行会话用哪个模型，派发顺序一字不变（claim → 创建会话 → bind_session → submit_result → review_result）。

### 派单消息由命令生成骨架与自动段、由人写现场

claim 之后跑 `python {{WORKSPACE}}/tools/dispatch_payload.py --ticket <单号> --context <现场段文件>`。输出分三段（骨架段 + 自动生成段 + 现场段），**整条消息不交给机器**：库里只有标题、交付物、判据，生成不出这一单的现场；把整条交给机器，等于把执行会话的上下文抽干。

- **骨架段（机器写）**：工单与项目根 / 协调会话 id（`tickets.owner_session_id`）/ 开工第一步 / 开工方式（git 或 non_git）/ 回执怎么发。别手写、也别改输出里的值——这五行以前散在三处散文模板里，抄漏一行当场没有反应，事后查 `notices` 才发现（NC-007：派单消息只剩一句「做完回我一声」，执行会话 158 次工具调用里 `send_to_session` 出现 0 次）。执行会话拿到自取的 session id 后用 `python {{WORKSPACE}}/tools/start_ticket.py --ticket <单号> --session-id <自取>` 开工：一条命令完成只读核对（状态/冲突，不改库）→ `bind_session`（同会话已绑幂等跳过）→ 建或复用 `.worktrees/<单号>` 与 `ticket/<单号>`（冲突非零、非 git 打印 `non_git`）→ 打印 criteria、`prd_refs` 条目原文与回执命令 `python {{WORKSPACE}}/tools/receipt_payload.py --ticket <单号>`；失败非零并写清做到哪一步。
- **自动生成段（机器装配）**：标明「自动生成：PRD 引用与相关单」，含 `prd_refs` 的 PRD 版本行与条目原文、`ticket_links` 的相关单 / 最近已合并单摘要；`prd_refs` 为空或解析不到时工具非零退出、stdout 零字节，stderr 点名 `PRD_REFS_MISSING` 或 `PRD_REF_NOT_FOUND`。别手写这一段。
- **现场段（人写）**：黄金圈 **Why**（这一单为什么这么做，1–2 句，必须能改变执行中的判断）/ **How**（契约与边界：已定死不许重新决定的接口、数据语义、不能碰的模块，不写「改哪几个文件」）/ **What**（交付物：结果形状、给谁看、不覆盖什么，不写编号施工步骤）+ **最容易做歪的地方**（派单前三条质询的落点），写在文件里用 `--context` 传，工具原样接在分隔线后面，一个字不改。判据只写结果判据加反例加开单前已有的回归闸门，不写要新建的测试文件名、条数工艺或逐份同步文档清单。

**工单的 Why 在派单时定格**：之后意图演化走 `revise_ticket` 或 `steer`，执行会话不追新版。

**机器只判三件事：在不在、空不空、是不是纯指针。** 缺 `--context`、文件不存在、内容为空、缺四节里任一节、某节正文为空、Why 整段只写「见 PRD」这类指向，都非零退出、stdout 一个字节都不打印、stderr 点名缺哪一节——半条派单消息被贴出去，比没有更贵。**Why 写得好不好机器判不了**，那是验收会话的事，所以别把这条写成「生成器保证 Why 有效」。

取数与回执方向同一套——同一个库、同一张单、收件人取同一列 `tickets.owner_session_id`（`record_notice` 的授权与 target 读的也是它），不读环境变量、不猜字符串。取不到同样一行都不给：owner 为空、这张单没有尝试、状态不在 `dispatching` / `running` 之内时非零退出。`--json` 给机器读。

## 三、回执要核对什么

派发会话之后，宿主回执里至少看三样：

1. **实际项目目录**：与 `projects.root` 一致，作为 `bind_session` 的 `project_root` 传进去。不一致就是 `PROJECT_MISMATCH`，走 `recover_ticket`，不许硬绑。
2. **session_id**：真正落到那条会话上的标识，不是请求编号。
3. **投递成功 ≠ 已开始执行**。状态是 `dispatching` 就还是没开始；要等绑定。
4. **这张单牵扯到的会话链接**：`get_ticket` 回执里的 `sessions` 给出请求方 / 协调 / 执行 / 验收 / 回执收件人五项，每项带 `session_url`（`cindy://session/<id>?device=<deviceId>`）。派发与验收的消息里带上这几条，接收方不用你手抄 session id；`stale` 为 true 的注明是旧会话，`device` 为 null 时链接不带 device 参数，不自行补。口径见 `docs/protocol.md` 的「一张单牵扯到哪些会话、哪条消息」。

**收尾方向的回执只有一条。** 执行会话交回成果时只发一条：工单号 + 状态 + 提交 sha 或 review_id，正文里不写 `wake_kind`，也不再为它另发一条消息——那个值只出现在 `send_to_session` 的发送回执里，一条消息写不出自己这一条的结果，所以这条消息本就不承担报送原值的职责。**这条消息的参数不用自己找：`python {{WORKSPACE}}/tools/receipt_payload.py --ticket <单号>` 直接打印 `send_to_session` 的完整 args（`message` + `target_session_id`）。** `send_to_session` 在工具列表里可能搜不到这个名字（按名字搜会返回空或 `UNKNOWN_TOOL`），经 `cindy_helper` 的 `call_tool` 调即可；`target_session_id` 不能省——省了就是新建任务。首次直调 `cindy_mcp_call_tool` 的某个 `(server, tool)` 前，先用 `cindy_mcp_list_tools({server, tool})` 精确看 schema（只列 server 不算）；查 `cindy_helper` 内层工具 schema 用 `cindy_mcp_call_tool({server:"cindy_helper", tool:"list_tools", args:{name:"<工具名>"}})`，被「Tool call did not run…」拒是首次未披露的披露门、原样重发即执行，不是参数错；`send_to_session` 的 `project_path` 取 Cindy 宿主 `list_projects`，不是 `task_center list_projects`，详见 `docs/cindy-host-tools.md`。那张单的尝试上没有 `coordinator_session_id` 时这条命令会非零退出、一个 args 都不打印，那是「没有可发的收件人」，不是可以绕过去的提示。协调会话收到后 `record_notice` 落库，`wake_kind` 填 `unknown`（只校验形状、不按白名单收），并在 `detail` 里写明「本次 `wake_kind` 未取到，`unknown` 是占位」——这一列留不下「这是推定」的标记，不写 `detail` 就分不出库里的值是事实还是推定。

**收件人是当前 owner，不是「谁派的」。** `python {{WORKSPACE}}/tools/receipt_payload.py --ticket <单号>` 打印的 `target_session_id` 取 `tickets.owner_session_id`（现在负责收尾的那条会话），`attempts.coordinator_session_id` 只作 origin 审计。无人值守时派单器 `claim` 之后要先把它接到一条活着的常驻会话（`python tools/handover_owner.py --ticket <单号> --to <会话 id> --reason <一句>`），别让回执天生就没有收件人。

**送达不看投递回执，查一次会话列表。** 协调会话收到回执后跑 `cindy_helper` 的 `list_sessions`（按 `workdir`），确认列表里没有多出标题就是这份回执正文的新任务——没有多出新任务即算送达。`queued` / `resumed` / `already-active` 都只表示消息进了原会话、没有操作后果，唯一有后果的是宿主把回执当成新建任务，而它在会话列表里看得见；查见多出的那条就停掉（`stop_session_turn`，必要时 `archive_sessions`），再带 `target_session_id` 重发。**无人值守时这条换成可判的替代：** 那时没有活着的会话可以核列表、可以插话，「`wake_kind` 必须是 `queued` / `already-active`」「`delivery=steered`」都做不到——要求的是「`notices` 里有一行写清去向」：发得出去就一条 `sent`，发不出去就 `report_notice_failure` 落 `failed` 并写清目标已归档（宿主原话照抄），推进交给下一轮 `next_action`。

**终态只落库不唤醒。** `done` / `rework` 只落库不唤醒，不为通知再发消息；唤醒只留给 `created` 误建、`blocked`、`ask_ticket` 三种。三份文档说的是同一套做法，完整口径以 `docs/protocol.md` 的「回信落库：一张单最多一条 `sent`，没过回执的单合不进去」一节为准。

**dispatch 完就结束本轮，禁止轮内 sleep 等下游。** 派完就交回这一轮，**唯一续跑点是回执到达时起的新一轮**；回执没到时**由 `python tools/wait_audit.py` 报出**，协调会话**不得在轮内 sleep，也不得 sleep 一阵再查一次库**。为什么会踩进轮内 sleep：终态只落库不唤醒，评审会话那条回执是礼貌不是保证，`send_to_session` 又是入队语义（还可能被宿主当成新任务误建），于是「等回执」在本轮里没有任何可观测的信号——一急就写成 `sleep` 加查库（实测同一条会话日志 31 次，最长 1800 秒）。而轮内 sleep 把一条活轮押在「回执一定会到」上：睡的时候不能纠错、不能响应排队消息。所以等下游的结论只从两处来：下一轮到达的回执，或一次只读巡检 `python tools/wait_audit.py`（六类：等在验收超 4 小时没 review 行、待在验收且提交超过 20 分钟而 `notices` 一行都没有（S3 的分钟级前哨，20 = 巡检 10 分钟 × 2）、`done` 但 `notices` 为空、`done` 但 `merges` 无行、`running` 但执行会话 10 分钟没活动、`running` 且那一轮 turn 挂着超过 6 小时（后者单独一档、单独计数：计时看 `active_turn_started_at`，turn 在跑时 `last_activity_at` 不更新）；前三个阈值出处 `PRD-010` §4.3 S3a / S3 / S4，6 小时那一档的出处是 AW-172 的判据、不是面板信号；有命中退出 1、库有问题退出 2）。

## 派发前的深度质询（功能类工单必做）

claim 之前对着 PRD 与判据自问三条，有一条答不出来就回去补 PRD（走 prd-authoring），不许派：

1. 这份规格哪里最可能被照字面做歪？指出具体一节或一条。
2. 一个有想法的工程师拿到它会先问什么？写出一个问题——写不出来说明规格已足够具体，或你还没读进去。
3. 哪条判据在成果很浅的情况下依然会通过？有就补一条结果级判断类。

把三个答案写进派发消息，让执行会话按「意图」而不只是「指令」干活。

派发消息里带上工单的三行圈（Why/How 为内容、向上追溯用指针），执行会话按意图干活。工单的 Why 在派发时定格；主任务里意图有演化，走 revise 或 steer，执行会话不追新版。验收会话按目标判：结果达标但做法不同通过，照处方做结果未达标拒收；`checks` 必含一项「成果是否服务工单 Why」与「有没有越过 How 里已定死的契约边界」——越线即 fail（PRD-001 §20）。

## 派发前的对账与结果包（PRD-001 §17）

用户追加新需求或调整方向时，不能把每句话直接变成一张新单，先做对账：

- **对账五步**：①归类变化（补充细节 / 改包结果 / 改边界或取消 / 同写域新增 / 独立结果新增 / 全新目标）；②扫相关简报与库里 `planned` / `ready` / 在途单，逐张对照它服务哪条成功判据、写域是什么、还作不作数；③逐张裁决（保留；`revise_ticket` 改交付物 / 判据 / `prd_refs`，必要时 `restart: true`；合并=取消拆碎的包并把结果并进一张结果包单；`cancel_ticket` 写原因如 `superseded by brief vN`；只有缺独立结果与写域才新增）；④先把裁决与理由写回简报「变更与对账记录」；⑤再派单或开单。
- **六类变化处置**：补充细节 / 纠正做法不开新单；改包结果用 `revise_ticket`；改边界或不做用 `cancel_ticket` 并处理依赖下游；同写域同验收并入现有包 checklist；独立结果且写域分离才新增并写 `blocked_by` / `related`；全新目标新写 brief 并对旧 brief 下所有 `planned` / `ready` 单逐张裁决。
- `cancel_ticket` 不是硬删，留审计；被取消的前置不算满足 `blocked_by`（只有 `done` 算），取消带下游的单必须逐张处理下游。
- **工单 = 结果包**：一张单对应一个可独立验收的结果包，不是「一个功能 / 一个按钮 / 一个接口 / 一张截图」；包内子项用执行会话自己的 checklist / outline 拆步骤，不把每个子步骤升成独立单；默认从粗开始，拆分阈值沿用 PRD-001 §16，微功能并入现有包；验收判据写结果级与回归级（什么不能坏），不写只证明单点功能存在的条件。
- **规划准入与防碎片化（PRD-001 §19）**：简报 §5 固定分「本轮承诺包 / 候选（不建单）」两段；承诺包默认最多 2 个（同项目同时未开工），每条写包名 / 对应结果与成功判据 / 写域 / 依赖 / 为什么不并入现有包或为什么现在做；候选只登记，不建 `planned`、不开单。
- **用户说「别漏了 / 记一下 / 以后做」= 记候选或并入现有包 checklist，不等于开单**；只有现在 / 下一轮要做或当前目标前置才升为本轮承诺包。
- **planned 准入四问**：`planned` 不是 backlog，只收已写进某份 brief「本轮承诺包」的近期结果包（试点期在 brief 第 5 节记工单号）；开单（含建 planned）前四问——对应哪条成功判据与承诺包、为何不能并入同写域包、写域是否与 planned/在途重叠及串行说明、用户是否现在做——答不出不许建；同写域已有 planned/在途包时优先并入或标明串行。无来源孤儿单先补来源或取消；每次新需求或开新一轮 / 下一张单前都扫一遍池子并按对账五步逐张裁决。

## 执行前自检与问答链路（PRD-001 §18）

**先落盘再开单**：母会话把结论、取舍、边界、成功判据先写进简报对应节或「变更与对账记录」并过 `brief_gate`，才能开单、领取、修订或派单；给用户的回复只是简报摘要；拿掉聊天，只看简报 + criteria + 派单现场段（含 brief 注入）能复述为什么做 / 做成什么 / 不做什么。

**执行前自检（含跨项目）**：派单消息带简报绝对路径与 §1/§4/§5 原文（`dispatch_payload.py --brief` / `start_ticket.py --brief` 注入）、项目根与项目自身 PRD / AGENTS、owner 母会话 id 与「不确定先问 owner」指令。执行会话先读简报与项目规范并写 3–7 步 outline（含自己写的方案与取舍、已知/未知、成功判据、写域、验证、风险），过四问：① 成功判据清楚吗？② 写域与边界清楚吗？③ 是否有需母会话拍板的歧义（接口、数据/schema、安全、用户可见行为、取舍、跨项目或与代码冲突）？④ 判据里若规定了做法，它真能服务这一单的目标吗，能不能质疑并回问？四问都清楚才开工；任一不清且影响结果就回问，不猜、不扩大范围、不用同步提问卡；开工后先向协调会话发一句自己定的方案再继续。

**消息回问是主通道（不依赖母会话操作工单或数据库）**：不确定时先读 brief / PRD / 代码，仍不能定，默认用 `send_to_session` 直接给 owner 母会话（协调会话，id 来自派单消息与 `tickets.owner_session_id`）发消息，写清工单号、问题、2–4 个候选选项与后果、已查事实 / 文件行、建议默认与影响，然后结束本轮（不轮询）；工单保持 `running`。

**`ask_ticket` 仅作可选记录**：只在需要把工单置 `blocked` 且 owner 能 `answer_ticket` 时使用；question 同样写清要决定什么、2–4 个选项与后果、已查事实 / 文件行、建议默认，options 可带；一条尝试同时只能有一条开放问题，blocked 占用会话。`blocked` 期间不能 `submit_result`，owner 必须 `answer_ticket` 才回 `running`。若用了 `ask_ticket`，落库后给 owner 发一条短消息（工单号 + `question_id` + 一句问题）唤起它，然后结束本轮。不用 `ask_ticket` 时工单保持 `running`，母会话回复消息后执行会话被唤起继续。

**母会话指引与解答**：收到子任务消息后读原问题与当前简报；在简报成功判据 / 边界 / §6 默认值范围内给出指引，直接 `send_to_session` 回复执行会话（必要时把决定补进 brief「变更与对账记录」；若用了 `ask_ticket`，同时 `answer_ticket`（`answered_by=coordinator`、`answered_by_session_id` 写自己、引用简报依据），唤回消息可只带 `question_id`，否则消息正文即指引），答后核对队列不误建新任务；会改判据 / 范围 / 接口先更新简报、必要时 `revise_ticket` 再答；超出简报权限先向用户确认并更新简报；独立验收会话不参与答题。跨项目与项目自身规范冲突时同样先回问。

## 四、派发顺序上最容易犯的四个错

1. **先开会话再 claim。** 结果：会话已经在干活，但库里没有这次意图；中断后无法追溯，也无法判断该不该重发。
2. **先写完成果再 claim。** 成果的 PRD 摘要与尝试记录对不上，提交时 `STALE_PRD`。
3. **一个会话连领两个工单。** `attempts.session_id` 上有唯一索引（活跃态），第二个会被拒。要并行就开两个会话。
4. **回执不确定时重开会话。** 正确做法是核对已有会话与执行记录，确认没在跑再决定；重复创建会造出两个都在改同一批文件的会话。

## 五、报错码怎么处置

| 码 | 含义 | 正确动作 |
| --- | --- | --- |
| `DB_NOT_INITIALIZED` | 库不存在 | 核对唯一中心路径；**不要**顺手新建一个备用库 |
| `PROJECT_MISMATCH` | 目录/项目对不上 | 核对回执；`recover_ticket` 后重来 |
| `SESSION_MISMATCH` | 会话与尝试不匹配 | 查清楚是哪条会话提交的 |
| `STALE_REVISION` | 读到的工单已变 | 重新读当前状态再操作 |
| `STALE_ATTEMPT` | 旧尝试迟到的动作 | 放弃这次动作，不要换编号重放 |
| `STALE_PRD` | PRD 改过，成果基于旧版 | 显式 `revise_ticket` 或重新规划，不能直接验收 |
| `ARTIFACT_CHANGED` | 成果被改/删/移出项目 | 重新提交；不要试图让验收绕过 |
| `CONFLICT` / `INVALID_STATE` | 已被领取/已提交/已终结 | 读状态，走正确入口，别硬改 |
| `SELF_REVIEW` | 执行会话想验收自己 | 换一个没执行过该工单的会话 |
| `REQUEST_CONFLICT` | 同编号换了参数 | 查清原请求，不要随意换号重做副作用 |
| `STORAGE_ERROR` | 数据库层问题 | 保留原编号与参数，查清后重试 |
| `SCHEMA_MISMATCH` | 目标文件不是本工具的库 | 停手，确认路径 |

## 六、验收会话的规矩

- **普通单可由主理会话做意图验收**：`reviewer_session_id` 写主理会话自己，但不得是执行过该单的会话（`SELF_REVIEW` 不变）；必须自己重读实际 diff/artifacts 并跑命令核对，不许只看执行者的自述总结。
- **高风险单必须另开独立验收会话**：schema/数据迁移、安全、跨项目、大范围核心机制改动，以及主理会话自己执行过的单。独立验收会话的消息里必须带简报的成功判据与边界，不只给 criteria。
- 批次/里程碑验收按简报的成功判据做，不逐字面挑错；验收按目标判：结果达标但做法不同通过，照处方做结果未达标拒收，`checks` 必含是否服务这一单的 Why。
- 逐项给 `checks`，每项写明通过与否和理由；`verdict=accept` 时不允许有任何失败项。
- 拒收必须写出具体缺陷，让返工有靶子。
- **组合层验收（PRD-001 §19）**：除逐条 criteria 外，还要看组合层——与现有包是否重复、同写域是否无理由并行或未说明串行、是否按截图 / 界面控件或子步骤碎拆；命中可在验收中 reject（打回）或在巡检点名，拆解不合理与把候选建成 planned 本身是拒收理由。

## 七、不确定的时候

- 不确定项目归属 → 跑 `python -m task_center.probe --db <库> --roots <目录> --explain`，把候选摊给人选。**禁止**从聊天内容推断项目。
- 不确定工单当前状态 → `get_ticket`，不要凭记忆。
- 不确定刚才那次调用成没成 → 用同 `request_id` 重发，或 `events` 看有没有落库。

## 八、criteria 只收两种写法

开关单时写的 `criteria` 会被验收会话逐条对；写不可判定的条件，验收就靠嘴上过。所以 `criteria` 只收两种：

1. **命令 + 期望输出。** 写清跑哪条命令、看到什么算过（退出码、行数、某个词出现几次）。例如：`python tools/run_tests.py` 退出 0 且合计不少于 376 项，Tests 与 tools 两处的用例数都打印出来。
2. **`判断类` + 反例。** 这条靠人看，那就必须写出「什么情况算不过」。例如：判断类：两份清单口径是否一致；反例：同一数字在两处写成不同值。

只写「检查一下文档准确」「看是否合理」这类句子，两条都不算——这类条件在验收时既无法判红也无法判绿，最后只能按执行者的自述收下。

**判据只写结果层的判断，不写做法处方**（PRD-001 §20）：只写结果判据加反例加开单前就已存在的回归闸门；不写要新建的测试文件名、条数工艺（如反向注入条数）、逐份同步文档清单或 `evidence` 目录这类验证工艺。开单前已存在且跑得通的回归命令照常可以作判据。交付物写结果形状、给谁看、不覆盖什么，不写编号施工步骤。

## 不要做

- 不手工改数据库、不写 SQL 修状态。
- 不把模拟会话的 id 当成真实 Cindy session 写进库。
- 不在执行者与验收者是同一条会话的情况下走完闭环。
- 不在文档或汇报里把「已提交」说成「已完成」——完成只由验收判定。
