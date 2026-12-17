# 回执落库人的身份面（`record_notice`）

这一份核定一件事：一张单的回执，现在靠什么保证是「该记的那条会话」记的。核定的结论先说：

- 库里只用一句字符串相等来判断这件事——`session_id` 必须等于 `tickets.owner_session_id`。它不是身份认证，`docs/protocol.md` 自己写着「换一个字符串仍然能绕过」。
- 而被比对的这个值，是派单消息按规矩交给执行会话的。于是「把执行会话排除在外」这件事，在结构上没有做到：执行会话手上永远有那个字符串。
- 代写之后，库里没有任何一个字段能分出「执行会话代写」与「协调会话自写」。被跳过的是协调会话收到回执后查一次 `list_sessions`、确认没有误建任务的那一步；而 `merge_ticket` 只要求 `notices` 非空，所以这一步跳过了也照样合得进去。

读者是协调会话（下一次派单前照着核一遍），以及 `PRD-001`、`PRD-013` 的下一次修订（决定要不要收紧、收到什么程度）。本文只核定现状与候选方案，不改任何实现。

## 这份不核定什么

- 不做安全评估。这不是安全边界，改成安全议题就跑偏了：`task_center` 没有宿主访问权，库里也没有可供认证的凭据，见 `docs/protocol.md` 的「协调会话归档之后：owner 与 origin 不是一个字段」，那里对 `take_over_ticket` 的原话是「接替是自报声明，不是认证」。同样的道理在 `record_notice` 上成立——`docs/protocol.md` 写的是「不是身份认证——换一个字符串仍然能绕过」。
- 不改 `task_center/core.py` 的实现、不改 `AGENTS.md` 的硬规则、不改任何闸门判据。
- 不判断「代写」这次做得对不对。事实层面它记下的是真的（回执确实发了）；本文只说它抹掉了什么。

## 一、现在的判据是哪一句

权威在 `docs/protocol.md`（`grep -n "record_notice" docs/protocol.md` 能一次看到全部位置）。身份判据在操作表的 `record_notice` 那一行，原文是：

> session_id 必须等于这张单**当前的 owner**（`tickets.owner_session_id`，claim 时由 `coordinator_session_id` 写下、之后可被 `take_over_ticket` 换掉），否则 NOT_COORDINATOR 且不写行

完整口径见 `docs/protocol.md` 的「回信落库：一张单最多一条 `sent`，没过回执的单合不进去」一节，其中有一段更完整的说法，把它的性质也写了：

> `session_id` 必须等于这张单的 `owner_session_id`（claim 时等于 `coordinator_session_id`，之后可被 `take_over_ticket` 换掉），否则 `NOT_COORDINATOR` 且一行都不写。与 `answer_ticket` 的同名判定一样，这是把「谁发的回执」与**现在负责收尾的那一条**对齐，不是身份认证——换一个字符串仍然能绕过；而 origin（`attempts.coordinator_session_id`）只用于事后追查「当初是谁派的」。

代码里是同一句，`task_center/core.py` 的 `_record_notice` 把它写成一条 `require`，注释也把性质写明了：

> 仍不是防伪：session_id 是自报字符串；这里对齐的是「谁说这声『发了』」。

还有一条容易看成第二道锁：`target_session_id` 也必须等于当前 owner，否则 `NOT_TARGET`。它不能补上任何东西，因为它与 `session_id` 比的是**同一列**。两个判据读同一个值，只说明「写的人知道 owner 是谁」，不说明他是不是 owner。

同节末尾那条边界也一并记住：它只做落库，不投递。库里记的是「某条会话声明它发了、发给了谁」，不是「宿主确认送达」。

## 二、为什么 owner id 一定在派单消息里

派单消息的骨架段由 `python {{WORKSPACE}}/tools/dispatch_payload.py` 打印，其中一行固定是这个形状（`<owner>` 是运行时填进去的 owner 值）：

> 协调会话 id：<owner>（tickets.owner_session_id 的原值，缺了执行会话没处回执）

这一行不是可选的客气话，它有两个硬用处：

1. 执行会话要靠它知道收到哪儿。`python {{WORKSPACE}}/tools/receipt_payload.py --ticket <单号>` 打印的 `target_session_id` 取的就是 `tickets.owner_session_id`；`send_to_session` 少了 `target_session_id` 就是「新建任务」，回执会变成一条新会话，而不是投到原会话。
2. 库里「发给谁」与「谁有权记」是同一列。`docs/无人值守派单.md` 写得很直：「两处不相等就是有工具还在读 origin」。

把两件事并排放，问题就出来了：**判据比的那个值，按设计必须交给它想排除的那一方。** 执行会话只要读过派单消息，就拿到了 `record_notice` 的通行证。

这跟「派发消息里不许写死 session id」不冲突，方向相反：那条禁的是把**执行会话自己**的 id 猜出来写进消息（消息先于会话存在，写什么都是猜的）；这里说的是**收件人**必须给全。一条管「不许猜执行者」，一条管「必须给收件人」。

## 三、代写之后，库里长什么样

`notices` 表的列是固定的十列：`id` / `ticket_id` / `attempt_id` / `origin_session_id` / `status` / `detail` / `created_at` / `target_session_id` / `wake_kind` / `message_id`。**没有一列记「谁写的」。** `_record_notice` 收到 `session_id`、拿它和 owner 比一次、然后就不存了——通过校验的那个字符串用完即丢。

`events` 也补不上。它只有 `ticket_id` / `operation` / `detail` / `created_at` 四列，`detail` 里是 `request_id` 与 `result`，没有调用方。谁在哪台机器上跑的那条命令，库里查不到。

还有一处更容易误读：`origin_session_id` 这一列的含义随操作而变。

| 写它的操作 | `origin_session_id` 记的是谁 | 与写入者是否同一人 |
| --- | --- | --- |
| `record_notice` | 回执的收件人（= 当前 owner） | 不一定，代写时就不是 |
| `report_notice_failure` | 这条尝试绑定的执行会话（`attempts.session_id`） | 是，行里还带 `reported_by_session_id` |

所以一条 `origin_session_id` 等于协调会话的 `sent` 行，读起来很像「协调会话记的」，实际既可能是它自己记的，也可能是别人拿它的 id 记的。字段本身分不出来。

现场证据是 AW-174。`get_ticket` 的 `notices[-1]`：`status=sent`、`origin_session_id` 与 `target_session_id` 都是协调会话、`wake_kind=queued`、`detail` 写的是「已把回执发回原会话」并附了发送回执与队列核对。按这一条线程的记录，这一行是执行会话代记的；同一张单在库里还有第二条 `record_notice` 事件，结果是 `ALREADY_NOTIFIED` 被拒——那是后来又有会话想补记同一条回执。两条事件放在一起，仍然看不出各自是谁。

**代写与自写有没有能看出来的差别？只有约定，不是判据。** 按 `AGENTS.md` 与 `docs/protocol.md` 的口径，协调会话记这条回执时 `wake_kind` 应填 `unknown`，并在 `detail` 里注明「unknown 是占位」——因为那个原值只出现在执行会话的发送回执里。代写者手上恰好有原值，于是常常直接填真值。AW-174 那一条就是 `wake_kind=queued`、`detail` 里没有占位说明，事后知道该看哪里的人能认出它不像协调会话自己写的。但这个差别有两个毛病：它没有任何校验（填什么形状都收），而且代写者照抄约定就能抹掉。所以它只能当线索，不能当判据。

## 四、被跳过的是哪一步，漏了什么

`docs/protocol.md` 的第 5 步写明了协调会话收到回执后的两个动作，第二个就是被跳过的那一个：

> 协调会话收到后 `record_notice` 落库（`wake_kind` 填 `unknown` 并在 `detail` 里注明是占位），再跑一次 `list_sessions` 核对会话列表：没有多出标题等于这份回执的新任务即算送达，多出了就先停掉误建的再带 `target_session_id` 重发。

同节「送达改由一次会话列表核对承担」一段把理由写死了：

> 协调会话收到回执后跑 `cindy_helper` 的 `list_sessions`（按 `workdir`），确认列表里没有多出标题就是这份回执正文的新任务——**没有多出新任务即算送达**。

这一步只能在宿主侧做：`task_center` 看不见会话列表。而代写把这一步的触发点拿掉了——库里已经有一条 `sent`，看起来「回执这条已经闭环」，谁都不必再去核。

跳过它漏掉三件事：

1. **误建的会话没人停。** 宿主把回执当成新建任务时，那条新会话只出现在 `list_sessions` 里。`record_notice` 对 `wake_kind=created` 有特判（落 `failed`、`NOTIFY_CREATED_TASK`、命令非零退出），但前提是那个值真的进了库；代写者填的是自己那条投递的真实回执（`queued`），库里就没有 `created` 的痕迹。2026-11-17 一天里误建了四条任务，事后问「AW-031 到底谁在跑」时会话列表里出现三条同名任务，就是这个漏法的后果。
2. **「送达」只剩一句自报。** 库里那条 `sent` 原本要配一次宿主侧核对，才构成「送达」这个结论；核对没了，`sent` 就退化成「有人宣告发了」。
3. **合并不再拦得住。** `merge_ticket` 的判据是 `notices` 非空（`NO_NOTICE`），`failed` 也算走过。代写之后 `notices` 非空，于是「回执发了、也核过了」与「回执被代记、核从来没做」在库里是同一个形状，合并照常通过。

第三条还有一层：一张单最多一条 `sent`（`one_sent_notice` 部分唯一索引）。协调会话事后发现不对，也补不出第二条 `sent`，只能再记一条 `failed` 说明；而 `failed` 不推动任何状态机。也就是说，事后修正这件事没有自动路径，只能靠人看见。

## 五、可选收紧方案与代价（都不落地）

按「改默认路径」优先于「再加一句自报」排序。

**S1. 加一条与 `SELF_ANSWER` 对称的 `SELF_NOTICE` 守卫。** `answer_ticket` 已经有这个形状：执行会话给自己代答报 `SELF_ANSWER`。`record_notice` 缺这一条——只要收到的 `session_id` 等于本尝试绑定的 `attempts.session_id`，就报 `SELF_NOTICE` 并一行不写。这样执行会话只剩 `report_notice_failure` 这一条正当出口，`sent` 只能由 owner 宣告；而 owner 要宣告，就得先收到回执，于是「收到 → 落库 → 查列表」这一段被链条本身逼出来。
代价：改 `core.py` 与测试；错误码面多一个；仍然只是默认路径（`take_over_ticket` 已经禁止把 owner 接给执行会话，所以默认路径内没有例外，但换一个字符串照旧能绕）。另有一个副作用要接受：已经走了代写的单，落库时不会被追溯，只影响之后的单。

**S2. 让事件记下写入者，零 schema 变更。** `report_notice_failure` 的返回里已经有 `reported_by_session_id`，并把调用者写进 `detail.result`；`record_notice` 没有对应字段。加一个只读字段（例如 `recorded_by_session_id`），`notices` 不动、schema 不升。
代价：同样要改 `core.py` 与测试；它不阻止代写，只是让事后追查有依据。收益与 S1 不重叠：S1 管「不让它发生」，S2 管「发生了查得到」。

**S3. `notices` 加一列 `recorded_by`。** 收益与 S2 相同，代价多一次升 schema 与迁移（含旧库 `NULL` 的语义「那时没记」）。值仍是自报字符串，不比 S2 强。不推荐。

**S4. 把 `list_sessions` 核对做成字段（例如 `delivery_checked=true`）。** 不解决问题：这是同一个写入者自己填的第二句自报，而它要证明的正是「我做了那件只在宿主侧看得见的事」。做成命令也难：没有消息标题或时间窗可对，只能靠猜，误报会立刻把这个检查变成噪声。

**S5. 只改流程（不加代码）。** 派单消息加一句「回执由我记，你不要代记」，并把「回执由 owner 记」写进验收条件。代价接近零，但它不可执行——没有闸门会因为它失败，等于把问题重新交回给自觉。

推荐顺序是 S1 配 S2：S1 把默认路径掰回来，S2 让掰不回来的那部分留得下证据。S3、S4 不单独做，S5 只是补话，不能当方案。

## 六、留给 `PRD-001` / `PRD-013` 下一次修订的四个问题

1. `record_notice` 的授权要不要明确写成「默认路径」而不是「授权」，并在正文里给出这句话所对应的判据（`session_id == owner` 只挡路人，不挡执行会话）？
2. 要不要新增 `SELF_NOTICE` 错误码，还是复用 `NOT_COORDINATOR` 并在 message 里点名「执行会话请走 `report_notice_failure`」？后者不扩错误码面，但两种错因又被压进一个码。
3. 「每个落库操作的事件里记下调用者」要不要成为最小审计面？现在只有 `report_notice_failure` 做到了，其余全靠调用方自报的字段。
4. 无人值守时 owner 是常驻会话，回执的收件人与写入者天然分离；这个场景下代写更容易发生（协调会话可能不在同一条轮次里），要不要单独写一条处置？

## 七、怎么复核

下面每一条都能当场跑，数字与行号以运行时输出为准，本文不抄行号。

```bash
# 身份判据的原句与它的性质（「不是身份认证——换一个字符串仍然能绕过」同节）
grep -n "record_notice" docs/protocol.md

# 代码里的那条 require 与它的注释
grep -n "仍不是防伪" task_center/core.py

# notices 表有没有「谁写的」这一列；应为十列、无 recorded_by
python - <<'PY'
import sqlite3
c = sqlite3.connect('file:.data/task-center.sqlite3?mode=ro', uri=True)
print([r[1] for r in c.execute("PRAGMA table_info(notices)")])
PY

# 代写的现场：一条 sent 行，origin 与 target 都是 owner，事件里看不出谁写的
python -m task_center --db {{WORKSPACE}}/.data/task-center.sqlite3 get_ticket \
  --input <(echo '{"project_id":"ai-workspace","ticket_id":"AW-174"}')
```

最后一条在 Windows 的 `cmd`／PowerShell 里没有进程替换，把 payload 写成文件再用 `--input` 传；本文的这条命令按 Bash 写。
