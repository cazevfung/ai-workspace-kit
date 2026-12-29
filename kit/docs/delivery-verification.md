# 交付核验与等待超时兜底指南

> 依据 `PRD/PRD-001-Cindy会话工作体系.md` v0.28 §25。适用于**视频、PSD、图形等所有主持智能**与执行会话，覆盖本地 / 跨机、工单 / 非工单派发。起因：2026-12-21 夜视频主持暖稿 v5 脚本会话报「已上传」，但本机服务器 08:37、08:39 两次 GET v5 均 404、`uploads/` 最新仍是 v4 23:30，回执未送达，制作会话整晚等终稿未开剪。

## 1. 两条硬规则

1. **声称交付必须可核验**：任何任务（本地文件、HTTP 上传、远端产物、脚本 / 文档）声称产出已交付，必须给出可验证**交付落点**（本地绝对路径或 URL）与核验口径；接收方（协调会话或下游）必须按落点当场核验通过，才算交付、才放行下游。口头「已完成 / 已上传 / 已经发过去了」或未送达的回执不算交付。
2. **等待必须有超时与兜底**：等待上游产物或回执必须写清超时时间、超时后的主动检查动作与升级动作；下游不得无期限等待；超过等待窗口仍无有效交付时必须变成可见阻断，不得静默过夜。夜间或长耗时任务在等待前要有定时检查兜底（`cindy_scheduler` 一次性 / 周期检查，或巡检兜底），不能只依赖回执到达自动唤醒。

## 2. 交付落点与核验口径

| 交付类型 | 必须给的落点 | 核验口径（至少一种可机械核对） |
| --- | --- | --- |
| 本地文件 / 目录 | 绝对路径（不要只写「已保存」） | 文件存在、字节数、SHA-256（哈希）；目录列文件与大小 |
| HTTP / 共享上传 | 完整 URL（HTTP）或共享可达地址 | HTTP GET 返回 200 且长度 / 内容匹配预先声明的字节数或哈希 |
| 远端电脑产物 | 远端可读路径，或同步到本机可读落点后的绝对路径 | 本机 / 远端可执行的存在检查 + 字节数 / SHA-256；不能只看远端一句「已上传」；本机读不到远端磁盘时明确声明为远端 / 人工核验并在收到远端回执后登记 `receipt.json` 侧车 |
| 脚本 / 文档改动 | 文件路径 + 版本 / 提交或关键段落标识 | 读文件核对内容 / 行关键字；有仓库时加 `git rev-parse HEAD` 或 diff 摘要 |

**核验命令示例**（可交给 E2 工具或手工照做）：

- 本地文件：核对存在、字节数与 SHA-256（可用 `sha256sum` / PowerShell `Get-FileHash` / Python `hashlib`）。
- HTTP：GET 该 URL，必须 200 且响应长度 / 内容与声明一致；404 / 连接失败按核验失败回报，不写成完成。
- 目录 / 上传目录：列最新文件与时间戳，和声明的文件名、大小对照；服务器日志可作旁证。

**URL 写法边界**：交付落点行里的 URL 与后续中文注释之间要用空白或标点分隔（推荐空格）；工具会按空白、ASCII `; ,` 与中文 / 全角标点（`；，。、：（）【】「」『』《》〈〉〔〕！？`）截断 URL，多目标只取第一个可验证落点，不会把中文注释吞进 URL。URL 本身请使用 ASCII 字符；若路径 / 查询确需含非 ASCII 字符，`verify_delivery.py` / `check_dispatch_packs.py` 会先做 UTF-8 百分号编码再请求并保留原 URL 展示；畸形 URL、非 ASCII 主机名或编码失败只返回结构化 `UNREACHABLE` 结果，不抛未捕获异常。交付落点里的 URL 或本地路径可以正常用 Markdown 反引号或常见引号 / 尖括号包裹（如 `` `http://...` ``），工具提取时会剥掉两端包裹符，不把反引号或引号吞进 target。

**本地路径含空格边界**：本地绝对路径本身可以包含空格（例如项目目录名为 `PGC UGC数据看板`）；写交付落点时推荐用 Markdown 反引号或常见引号 / 尖括号整体包裹（如 `` `%USERPROFILE%/PGC UGC数据看板/mcp/src/worker.js` ``），或用中文分隔符（`、；，。`）/ ASCII `;` / 换行与后续说明隔开；多个落点建议用反引号逐项列出或分行清单，避免路径与中文描述粘连。工具会先按出现顺序取整体为绝对路径或 URL 的包裹 token（保留内部空格、剥包裹符，普通命令 token 不当作落点）；无包裹时本地路径允许含空格直到上述分隔符 / 括号 / 引号 / 换行边界，遇到「空格 + 中文描述」（如 `D:/.../REPORT.md 本轮记录与相关代码/测试`）时在空格处截断，只留路径 token，不会再吞进中文说明；中文短语中的斜杠（如 `伙伴配置/会话与技能绑定`）不当作 Unix 绝对路径起点，只认前面是行首、空白或分隔标点的 `/` 路径。URL 仍按全角标点 / 空白边界截断。

**本地 `--path` 优先边界**：同一交付块同时写 HTTP 与本地落点，或服务器不支持 GET（如上传服务 GET 返回 404 属设计）时，优先在「核验方式」里明确写出 `verify_delivery.py --path <绝对路径>`（或明确本地落盘为准）；也可在交付落点里写明「（落盘 `<本地绝对路径>`）」「（母机收件落点为 `<本地绝对路径>`）」，并在「核验方式」或「核验失败处理」里声明核对本地文件 / 核对 uploads 落点文件 / 本地落盘为准 / 上传服务 GET 404 属设计。`check_dispatch_packs.py` 对声明了显式 `--path` 绝对路径的派发包最高优先按该路径核验；对上述明确本地收件落点声明（`raw_target` 明确标注母机/本地收件绝对路径 + 核验方式或失败处理声明本地核验）按该本地路径做存在 / 字节数 / SHA-256 核验，不再从交付落点机械取第一个 HTTP URL 做 GET。仅写 HTTP URL、未声明任何本地收件落点的派发包仍按交付落点做 HTTP 核验并如实报 404 / 长度 / 哈希失败，不一律本地优先；本地声明了路径但文件不存在、大小或哈希不符时仍按 `missing` / `mismatch` 报，未超时缺失只 pending 不产生 finding，不静默当通过。

**多文件母机收件目录边界（AW-251）**：一次交付多个文件（例如夜间批量产出 4 个 zip）时，可以在交付落点写多个 HTTP URL 并注明母机收件目录，例如「`http://.../upload/a.zip`、`http://.../upload/b.zip`（母机收件目录为 `D:/out/uploads/`）」，并在核验方式里声明「逐一核对母机 uploads 目录下上述 zip 存在、字节数与回执一致并核对 SHA-256」或「核对 uploads 目录下各文件」。工具会从该目录与各 URL 的 basename 组成预期文件清单，逐一核对存在（若声明则核对大小 / SHA-256）：预期文件缺任一即 `category=missing`，未超时保持 `pending` 不产生 finding，超时后 finding 的 message 点明缺哪些文件；全部齐全且匹配才 `OK`，已有文件大小 / 哈希不符如实报 `mismatch`。**目录存在本身不算通过，只看第一个文件也不算通过**；显式 `verify_delivery.py --path <绝对路径>` 仍最高优先，单文件本地 / 远端人工 / 纯 URL 包保持原行为。

**目录落点文本预期文件名写法（AW-261）**：交付落点是母机收件目录、且一次交付多个或单个明确文件时，可直接在交付落点写「`D:/out/uploads/`（母机收件目录，预期 `A.zip` 与 `B.zip`；预览 http://...）」，并在核验方式写「逐一核对目录下 zip 存在、字节数与回执一致并核对 SHA-256」。工具会从收件目录标记（母机收件目录 / 收件目录 / 以 `/` 结尾的目录路径）识别目录，并从「预期 …」后明确列出的文件名（支持反引号、中文 / 英文引号，以及「与」「、」等分隔的单 / 多文件）组成预期文件清单，逐个核对存在与声明的大小 / SHA-256：全部齐全才 `OK`，缺任一文件为 `missing`（未超时 `pending` 无 finding，超时后 finding 点名缺件），已存在文件大小 / 哈希不符为 `mismatch`；**目录存在本身绝不算通过**。若文件名不预先确定（如「新验证 zip 文件名自定并回执」），不得让工具把目录当文件报 `NOT_A_FILE`，也不得因目录存在判 OK：无回执 / 未登记文件时保持 `pending`，超时后按 `missing`（`reason_code=NO_TARGET`）报；收到回执后用 `record_dispatch_receipt.py --note` 在回执中写明实际文件名（如 `已上传 A.zip`），核验会按目录内登记的文件名逐个核对存在、大小与哈希。既有「多 URL + 母机收件目录」清单、显式 `--path`、单文件本地、远端 / 人工回执与纯 URL HTTP 规则不变。

**等待超时截止时间写法（AW-252）**：跨夜任务可写明确的「到次日 HH:MM 截止」或「次日 HH:MM 截止」（如 `夜间格式学习到次日 07:00 截止；单格式每 2 小时无进展转下一个`），工具会按派发时刻在 Asia/Shanghai 取**派发后最近一次**该 HH:MM 作为截止：当日该时刻仍晚于派发本地时刻则取当日，否则取下一日。跨午夜也这样写即可（例如凌晨 01:32 派发、意图当天 03:00 截止时写 `到次日 03:00 截止`，工具会取当天凌晨 03:00，约 88 分钟后）；**只写裸 `HH:MM 截止` 或带日期时间（如 `2026-12-23 03:00 截止`）目前不被识别**，会回退既有 `wait_timeout_seconds` / 数字时长 / 默认 45 分钟，不要只写裸时刻或日期时间。明确截止优先于文本中出现的「每 2 小时」「约 80 分钟」等子任务时长与台账旧 `wait_timeout_seconds`；没有此类明确截止时间时沿用 `wait_timeout_seconds` 与数字时长解析（如 `60 分钟`），解析不了才回退默认 45 分钟。写法不合法（如 `次日 25:00`）回退既有逻辑，不静默变默认值。建议把总截止时间写成「到次日 HH:MM 截止」，不要把子任务时长写成首个时长。

**远端 / 人工核验边界（AW-250 / R-065）**：跨机派发的交付落点是远端电脑路径（本机读不到远端磁盘），或交付要靠父会话读话题 / 核对回执完成时，不要把它当成普通本机路径让工具去 `verify_local`。在 `verification_method` / `failure_handling` / `raw_target` 任一处明确写远端 / 人工核验声明（如「远端回执给出…」「协调侧核对远端回执与路径」「远端核对」「A-AAA 远端 / 本机」「父会话核对 / 读取 / 回执」「回报父会话」「协调侧读取…话题」「人工核验」「核验回执结论」等），且 `raw_target` 不是 HTTP(S) URL、没有显式本地收件标记（母机收件目录 / 母机收件落点 / 本地收件目录 / 本机收件目录 / 落盘到本地 / 本地落盘等）时，优先级是 **remote/manual 高于 raw_target 里附带的 `D:/…` 或 `/…` 片段**：`dispatch_ledger` / `check_dispatch_packs.py` 归为 `kind=remote`（远端 / 人工核验），不把附带路径当本机文件核验 target，不调用本机 `verify_local` / `verify_http`，不报 `missing` / `NOT_FOUND`。未登记回执且未超时时保持 pending 不产生 finding；超时后 finding 为 `category=manual`、`reason_code=MANUAL_VERIFY`，消息写明「远端/人工核验超时未登记回执」，不再是本机路径不存在；`receipt.json` 登记后按 `RECEIPT_REGISTERED` 处理。**显式本地收件落点 / 收件目录（R-050 / R-052）+ `--path` 优先于远端声明**：raw_target 带母机收件落点 / 母机收件目录 / 本地收件目录或核验方式给出 `--path <绝对路径>` 时仍按 `local` / `local_dir` 逐文件核验；只写普通本地路径、没有远端声明或人工声明的派发包仍按本机 `local` 核验；纯 URL 仍走 HTTP。写 `raw_target` 时建议把每个路径用反引号包裹或分成清单项，避免路径与中文描述粘连，也避免把多目标说明写成碎片斜杠。

**核验失败**：明确写「核验失败：<落点>、期望 <大小/哈希/200>、实际 <不存在/404/不符>」，回报协调会话并走**重试 / 重传**或纠偏；不得把失败写成完成，也不得放行下游；远端离线 / 网络抖动属于「不可达 / 核验未通过」的原因之一，不直接判成内容错误，重试与升级由主持决定。

## 3. 等待超时与超时动作

等待上游产物或回执时，派发包 / 工单 / 消息里必须写明三件事：

1. **超时时间**：具体分钟或小时（默认建议：普通任务等待 10–15 分钟先查一次状态；长任务按预估时长设检查点；夜间等待至少每小时检查或安排定时检查。**不写死全局唯一数值**，具体按任务在派发包写明）。
2. **超时后的主动检查动作**：不能干等——查任务摘要 / 队列（`get_task_digest` / `list_session_queue`）、上传目录与服务器日志、本地与远端文件、HTTP GET 该落点、巡检记录 / `wait_audit` 等；至少列出会实际执行的具体动作。
3. **升级动作**：检查后仍无有效交付时做什么——催办（消息 / `steer`）、按原要求重发 / 重传、标记阻塞并通知用户、或转由巡检升级；必须写清触发条件与执行者，不停留在「请人工确认」。

**下游不得无期限等待**：等待窗口到期仍未核验通过，要在编排表 / 派发包 / 回执里把状态记为「阻塞 / 未交付」并通知协调会话；禁止整夜空等不查状态，禁止只靠回执自动唤醒而不设超时。

## 4. 夜间与长等待的定时检查

夜间、跨时区或预计超过一小时的等待，主持在等待前必须安排**定时检查**兜底（不能只依赖对方回执自动唤醒）：

- 用 `cindy_scheduler` 安排一次性或周期检查（例如夜间每小时、到约定超时时间点各一次），检查内容：产物是否真正落地（文件 / HTTP 200 / 大小哈希）、任务是否仍在跑（任务摘要 / 队列 / 状态）、回执是否到达；
- 或明确交给巡检兜底，并写清检查点与升级条件；
- 到点仍未完成要按第 3 节升级动作提醒或升级（必要时通知用户并标记阻塞），检查结果落回派发包 / 工单 / 台账，避免静默过夜。

## 5. 主持直发派发包的固定字段（供所有主持与 E2 闸门对齐）

主持智能（视频、PSD 等所有主持）非工单直接 `send_to_session` 派发（含改版 / 重做 / 续做 / 换方向 / 返工）时的派发包，除现场段、上下文包与任务编排表外，必须包含以下**交付核验与等待超时兜底**块（字段缺失、空泛或写「无」时校验应拒绝并点名）：

```text
## 交付核验
交付落点：<本地绝对路径或 HTTP / 共享地址>
核验方式：<存在 / 字节数 / SHA-256 或哈希 / HTTP GET 200 与长度>
核验失败处理：<回报给谁、怎么重试或重传>
## 等待超时兜底
超时时间：<具体分钟或小时>
超时后主动检查：<查任务摘要 / 队列 / 上传目录 / 服务器日志 / 文件 / HTTP 的具体动作>
升级动作：<催办 / 重发或重传 / 通知用户 / 标记阻塞>
长等待或夜间检查：<cindy_scheduler 一次性或周期检查 / 巡检兜底与检查点>
```

（这是待填模板；真实派发包必须把占位替换成具体落点、核验口径、超时数值、检查动作与升级动作。E2 的核验工具会对本地路径 / HTTP URL 执行可机械核对的检查；当前模板只定规则与字段，不规定工具参数名。）

## 6. 最小自检

- 每条声称交付是否带可验证落点与核验口径？接收方是否当场核验通过才放行下游？
- 等待是否写了超时时间、超时后的主动检查与升级动作？有没有「整夜等」或「只等回执」？
- 夜间 / 长等待是否安排了 `cindy_scheduler` 或巡检定时检查？
- 核验失败是否回报并重试 / 重传，而不是写成完成？
- 是否适用于视频、PSD 等所有主持与本地 / 跨机 / 工单 / 非工单？有没有写死唯一超时阈值？

## 7. 主持更新

机制合并后，协调会话向视频主持 `<session-id>` 与 PSD 主持 `<session-id>` 发出可执行更新消息（要读 `PRD/PRD-001-Cindy会话工作体系.md` §25、本指南、`AGENTS.md` 与 `docs/无人值守派单.md`，以及以后派发前必须写交付核验与等待超时兜底），并要求它们确认理解。不回溯要求已完成任务重做。

## 8. 工具契约（E2 / AW-243 已落地）

### 8.1 交付核验工具 `tools/verify_delivery.py`

只读核对本地路径或 HTTP URL，不修改文件、不自动重传、不判内容质量、不访问给定 URL 之外的地址；输出结构化 JSON。

```bash
python {{WORKSPACE}}/tools/verify_delivery.py --path D:/out/暖稿v6/成片.mp4
python {{WORKSPACE}}/tools/verify_delivery.py --path D:/out/暖稿v6/成片.mp4 --expect-size 123456 --expect-sha256 <64位十六进制>
python {{WORKSPACE}}/tools/verify_delivery.py --url http://192.168.1.20:8765/scripts/warm_v5.md --expect-status 200 --expect-length 4096 --expect-sha256 <64位十六进制>
python {{WORKSPACE}}/tools/verify_delivery.py --url http://... --expect-contains "关键文本"
```

- 本地路径核验：文件存在、字节数、SHA-256（`--expect-size` / `--expect-sha256` 可选；不给期望值时仍核对存在并报告大小与哈希）。
- HTTP 核验：只对该 URL 发起 GET，核对状态码（默认期望 200，`--expect-status` 可改）、响应长度（`--expect-length`）、响应 SHA-256（`--expect-sha256`）与可选正文包含（`--expect-contains`）；`--timeout` 设超时秒数（默认 10）。也可把目标作为位置参数自动识别路径或 http(s) URL。
- 输出 JSON 字段：`ok` / `kind`（local/http）/ `target` / `reason_code` / `message` / `checks`（逐项 expected / actual / ok）/ `actual`（存在、大小、sha256、HTTP 状态、长度等）。
- 退出码：0 核验通过；1 核验失败（`reason_code` 区分 `NOT_FOUND` / `NOT_A_FILE` / `UNREADABLE` / `SIZE_MISMATCH` / `HASH_MISMATCH` / `HTTP_STATUS` / `LENGTH_MISMATCH` / `CONTENT_MISMATCH` / `UNREACHABLE`）；2 参数错误。`UNREACHABLE` 表示连接失败 / 超时 / 非 HTTP URL，与 HTTP 状态 / 长度 / 哈希 / 内容不符分开报告；失败信息点名落点、期望值与实际结果。

### 8.2 主持直发派发包闸门 `tools/host_dispatch_payload.py --delivery-verification <文件>`

主持非工单直接派发包必须传 `--delivery-verification <文件>`，文件按第 5 节写出七字段：交付落点、核验方式、核验失败处理、超时时间、超时后主动检查、升级动作、长等待或夜间检查。缺失字段、空字段、裸占位、只写「无」/「没有」/空泛套话（如「有需要再查」）、交付落点不是绝对路径或 HTTP / 共享地址、超时时间没有具体数值与时间单位时，非零退出、stdout 零字节、stderr 点名字段，不落盘 `dispatch.md`（也不写运行时台账）。校验合格时在派发包消息自动注入「--- 交付核验与等待超时兜底（自动注入，不是协调会话手写） ---」块（七个字段 + 可识别的 `verify_delivery.py --path/--url` 命令提示；明确本地收件落点给 `--path "<本地路径>"`，纯 URL 给 `--url` + 交付核验要求：接收方当场核验才放行、失败回报重传、等待超时动作、不得无期限等待或静默过夜），`--json` 回执含 `delivery_verification.fields`、`ledger_path` 与 `runtime_ledger`。校验只判结构与可机械核对字段，不判内容质量、不写死唯一超时阈值、不自动生成落点或超时值；已有上下文包 / 任务编排 / 单任务声明 / 跨机校验照旧，已生成旧派发包不回溯重判。

## 9. 运行时台账与自动落地核验（AW-244 / PRD-001 v0.29 §26）

### 9.1 台账 `dispatch.json`

`host_dispatch_payload.py` 校验合格写盘 `dispatch.md` 时，在派发包同目录（或 `--out` 同目录）同时写结构化运行台账 `dispatch.json`：派发对象（`slug`、可选 `--target-session-id` / `--session-id` / `--target-note`）、派发时间、`wait_timeout` 原始文本与解析秒数 / `timeout_at`、交付落点与可机械核对断言（本地/HTTP、存在、字节数/长度、SHA-256、HTTP 状态、内容包含）、消息 sha256。可选用 `--target-session-id` 记 `send_to_session` 目标会话 id，便于值守核对。

台账只写在 `.data/untracked/dispatch-packs/<slug>/dispatch.json`（或 `--out` 同目录），不写中心库/会话库；既有直发参数、失败零输出与 `dispatch.md` 形状不变；历史派发包缺台账不报错、不回溯；修改台账手动改坏时核对命令会报解析错误退出 2，不静默跳过。

### 9.2 确定性核对命令 `tools/check_dispatch_packs.py`

```bash
python {{WORKSPACE}}/tools/check_dispatch_packs.py
python {{WORKSPACE}}/tools/check_dispatch_packs.py --json
python {{WORKSPACE}}/tools/check_dispatch_packs.py --packs-dir .data/untracked/dispatch-packs --now 2026-12-22T08:00:00+08:00
```

- 只读列出「已派发、超期没有回执或产物落点未核验通过」的派发包；支持人读与 `--json`；退出码 `0` 无发现、`1` 有超期或核验失败、`2` 参数 / 台账解析 / 告警状态文件错误。
- 交付落点实测直接复用 `delivery_verification.py` / `verify_delivery.py` 口径，并分成取不到（`missing`：`NOT_FOUND` / `NOT_A_FILE` / `UNREADABLE` / `NO_TARGET`）、不可达（`unreachable`：`UNREACHABLE`）、大小/哈希/状态/内容不符（`mismatch`）；取不到与不可达都不算通过，不得写成已交付。
- 超时解析：`wait_timeout_raw` 含明确「到次日 HH:MM 截止」/「次日 HH:MM 截止」时，按派发时刻（UTC 时间戳）在 Asia/Shanghai 取派发后最近一次该 HH:MM（当日该时刻仍晚于派发本地时刻则取当日，否则取下一日）计算超时秒数与 `timeout_at`（优先于台账旧 `wait_timeout_seconds` 与文本中的子任务数字时长，`timeout_source=deadline`）；跨午夜也写完整「到次日 HH:MM 截止」。只写裸 `HH:MM 截止` 或带日期时间（如 `2026-12-23 03:00 截止`）目前不被识别，会回退既有逻辑，不要采用。无此类截止时间时按台账 `wait_timeout` 既有数字时长 / 台账秒数解析；解析不了时回退默认 45 分钟并在输出里写 `timeout_source=default`。历史 `dispatch.json` 只读重算展示、不改字节。
- 告警去重复用 `patrol_alert.py` 的冷却判定（`load_state` / `decide`，只算 `notify` / `silence` 与 `next_allowed_at`）；默认状态文件 `.data/patrol-alerts.json`，`--alert-state-file` 可覆盖；本命令只读、不写告警状态、不发消息、不自动重传或唤醒下游，通知成功后由巡检调用 `patrol_alert.py record` 记账。
- 单个派发包的台账读取或核验异常只记入该包的 finding/error 并继续扫描其余包，不中断整轮、不静默当通过；URL 提取按空白与中文标点截断注释、剥掉两端 Markdown 反引号 / 常见引号 / 尖括号包裹符、非 ASCII 路径 / 查询先百分号编码、畸形或非 ASCII 主机 URL 返回结构化 `UNREACHABLE` 且保留原 target 展示。
- 核验目标选择：`verification_method`（或失败处理）显式给出 `verify_delivery.py --path <绝对路径>` 时最高优先按该本地路径做 `kind=local` 核验；`raw_target` 明确标注母机/本地收件绝对路径（如「（落盘 `<路径>`）」「（母机收件落点为 `<路径>`）」）且 `verification_method` 或 `failure_handling` 声明核对本地文件 / 核对 uploads 落点文件 / 本地落盘为准 / 上传服务 GET 404 属设计时，也按该本地路径做 `kind=local` 核验；若 `raw_target` 明确写母机收件目录 / 收件目录 / 以 `/` 结尾的目录路径并在文本「预期 …」列出单 / 多预期文件名（如「`D:/out/uploads/`（母机收件目录，预期 `A.zip` 与 `B.zip`）」），则解析为 `kind=local_dir` 并按这些预期文件逐一核验（齐全 `OK`、缺件未超时 `pending`/超时 `missing`、大小/哈希不符 `mismatch`，目录存在不算通过）；文件名自定并回执的目录包（如「母机收件目录；新验证 zip 文件名自定并回执」）也归 `local_dir`，不报 `NOT_A_FILE`、不因目录存在判 OK，无回执 / 未登记时 `pending` 到超时 `missing`（`NO_TARGET`），收到回执后在 `receipt.json` 的 `note` 写明实际文件名即按目录内该文件核验；若 `raw_target` 同时给出多个 HTTP URL 与明确母机收件目录（「母机收件目录为 `<目录>`」）且核验方式 / 失败处理声明逐一核对目录或核对 uploads 目录下各文件，则按该目录与各 URL basename 的预期文件清单逐一核验为 `kind=local_dir`，不把第一个 URL 当唯一 target 做 HTTP GET（目录存在但文件缺失不算通过，缺失 `pending/missing`、超时 finding 点名缺失文件，大小/哈希不符 `mismatch`）；`host_dispatch_payload.py` 注入的命令提示同步给 `verify_delivery.py --path "<本地路径>"`，纯 URL 无本地收件标注仍给 `--url`。历史 `dispatch.json` 只在读取时归一化 target / kind / timeout 重算展示、不改文件；仅写 URL 未声明本地收件落点的派发包保持从 `raw_target` 取 HTTP 落点、HTTP 走 GET 的既有逻辑。
- `patrol_prerun.py` 只读汇总 `dispatch_packs` 段（不替代独立命令）；`idle_watch.py` 在识别「等下游」时也会读取台账，对应交付已核验通过的不报悬空；同时只对真正向下游派任务并等回执的情形报，按派发对象、会话关系与消息格式区分（不靠「回执」等裸关键词或固定等待词表）：给本人绑单 owner/协调/请求方发回执、回给最近入站同伴发送方、结构化回执格式、误填 `cindy://` 目标或派发后末条为结构化结案/状态回执的不报，真派任务含「完成后发回执」与自然表述「已安排下游处理」仍报。

### 9.3 远端 / 人工核验与回执侧车 `receipt.json`（AW-250）

- 识别边界：交付块 `verification_method` / `failure_handling` / `raw_target` 任一处明确声明远端 / 人工核验（远端回执、协调侧核对远端路径、远端核对、A-AAA 远端 / 本机、父会话核对 / 读取 / 回执、回报父会话、协调侧读取话题、人工核验、核验回执结论等），且 `raw_target` 不是 HTTP(S) URL、没有显式本地收件标记（R-050 母机 / 本地收件落点，或母机收件目录 / 本地收件目录 / 落盘到本地 / 本地落盘等）时，`dispatch_ledger` 与 `check_dispatch_packs.py` 归为 `kind=remote`（远端 / 人工核验），不把 `raw_target` 附带的 `D:/…` / `/…` 片段当本机核验 target，不调用本机 `verify_local` / `verify_http`，不报 `missing` / `NOT_FOUND`；显式本地 `--path`、本地收件落点 / 收件目录（R-050 / R-052）仍优先走 `local` / `local_dir` 逐文件核验；普通本地路径无远端声明仍按本机 `local` 核验，纯 URL 仍走 HTTP。`record_dispatch_receipt.py` 与 `dispatch_ledger.validate_record` 使用同一口径，历史 `dispatch.json` 只在读取时归一化、不改字节。
- 未登记回执：远端 / 人工核验包未超时保持 `pending` 不产生 finding；超时后 finding 的 `category` 为 `manual`、`reason_code` 为 `MANUAL_VERIFY`，消息写明「远端/人工核验超时未登记回执」（不是本机路径不存在）。
- 回执登记命令（独立侧车，不改历史台账）：

```bash
python {{WORKSPACE}}/tools/record_dispatch_receipt.py \
  --slug <派发包 slug> \
  --receipt-at 2026-12-22T19:59:00+08:00 \
  --note "<回执要点>"
# 或指定派发包目录：
python {{WORKSPACE}}/tools/record_dispatch_receipt.py \
  --pack-dir {{WORKSPACE}}/.data/untracked/dispatch-packs/<slug> \
  --receipt-at <ISO 时间> --note "<回执要点>"
```

  命令只在该派发包目录下原子写入独立 `receipt.json` 侧车，至少含 `receipt_at`（收到回执时间）、`note`（回执要点）、`recorded_at`（登记时间），不改写 `dispatch.json`、不写 `.data/patrol-alerts.json`、不写中心库 / 会话库。
- `check_dispatch_packs.py` 读取侧车：远端 / 人工核验包登记回执后 `records` 显示 `receipt_present=true`、`receipt_source=sidecar`、`receipt_at`、`receipt_registered=true`，`state=delivered`、`reason_code=RECEIPT_REGISTERED`，不再产生 finding；侧车损坏或缺必填字段记入 `errors` 退出 2，不静默当无回执。**本地 / HTTP 核验包即使登记了 `receipt.json` 也不当通过**，落点缺失 / 大小 / 哈希 / HTTP 状态仍不符时照旧按 `missing` / `mismatch` 失败；历史 `dispatch.json` 与告警文件字节不变。
