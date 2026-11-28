#!/usr/bin/env python
"""无人值守派单的前置检查：读中心库算下一步该做什么，只读，不出手。

为什么要有这个脚本：库里排着 planned 单、有验收完没合的单、有等验收的单，这些
事以前靠协调会话记得去看。做成定时任务之后有两个问题必须当场解决，而且它们都
不是「记得更勤」能解决的：

1. **空转要钱。** 池子是空的、在途单还在跑的时候，定时任务醒来一次就要读一遍
   上下文、开一轮对话。所以「有没有活」这件事必须由一个不看脸的脚本回答：它算
   不出下一步就退出 2，调度侧据此不启动对话。**判据是退出码，不是输出里的一句话。**
2. **故障不许变成「没活」。** 库读不开、库版本不对、项目归属查不出——这些是
   不知道，不是空闲。两者混在一起最糟：调度侧会安安静静地不干活，而现场是坏
   的。所以本脚本的退出码与同目录的 `wait_audit.py` 相反：`wait_audit` 用 2 表示
   「库有问题」，这里 2 表示「没活」，**出错一律 1**。本脚本的时间阈值只有两个，都在下面：
   验收在飞的 `REVIEW_IN_FLIGHT_SECONDS`（从 `task_center` 取）与空判据单的
   `BLANK_CRITERIA_GRACE_SECONDS`（本文件里）。

五个结果，一次只给一个（互斥）：

    dispatch_execute  池子里有可领的单 —— 派执行会话
    dispatch_review   有单在等验收、且还没有验收会话在飞 —— 派验收会话
    merge             有已验收未合并的   —— 合并
    fix_pool          池子里只剩躺了很久的空判据单 —— 点名它，人补判据或取消
    nothing           以上都没有 / 有在途单挡着 / 暂停中 / 验收在飞

**`fix_pool` 是 AW-138 补的第五档，它属于「有活」而不是「没活」。** 在这之前，
池子里只剩空判据的 `planned` 单时，它只是 `skipped` 里的一行、`action` 仍是 `nothing`——
而那种单永远领不走（`claim_ticket` 报 `CRITERIA_NOT_JUDGEABLE`），于是「池子里有活、
只是没人能领」被报成了「没活」，两张空判据单在池子里躺了一整天没人知道。现在只要
这种单的 `created_at` 已经超过 `BLANK_CRITERIA_GRACE_SECONDS`（一天），
它就单独成一档被点名。**阈值只有那一个来源**（本脚本的 `BLANK_CRITERIA_GRACE_SECONDS`），
本脚本与文档都不许各写一个数。

**它是「只报不改」的最后一档。** 两条出路都要人或协调会话动手：`revise_ticket` 补上
至少一条可判定条件，或 `cancel_ticket` 承认不做了。本脚本既不写判据也不取消单——
库仍然是 `mode=ro`，一行都不写；替人做决定会让「这张单为什么没了」无迹可查。

**报过之后要退避，报到第 N 轮要升级（AW-140）。** AW-138 让这一档「有活」，代价是
「没人处理就每轮再报一次」：同一张单、同一句话，一天下来烧掉几十轮，而输出一字不变。
现在每一次点名都要先落一条 `record_pool_report` 事件（`task_center` 的同名写操作，
本脚本只读），读侧按这张单已经报过几次决定三件事：

- **还没报过 → 原样点名**（第 1 轮，行为与 AW-138 一致）；
- **报过、但还没到下一次的时间 → 这一轮不点名**（`reason_code=blank_criteria_backoff`，
  退出 2）。退避阶梯是 `POOL_REPORT_BACKOFF_SECONDS`：第 1 次之后 2 小时、第 2 次之后
  6 小时、第 3 次之后 24 小时，此后一直 24 小时；
- **报到第 `POOL_REPORT_ESCALATE_AFTER` 轮 → 升级**（`reason_code=blank_criteria_escalate`）：
  不再原样重报，人话换成「建一张 planned 单把这件事变成可验收的活，或用 ask_ticket 落一个
  问题」，两条老出路（`revise_ticket` / `cancel_ticket`）照旧。

**「报过几次」只存在库里，不靠会话记忆。** 一条 `record_pool_report` 事件 = 这张单被
点名一次；换一个会话、换一台机器读同一个库，算出来的轮次与下一次时间一模一样。
本脚本不写这条记录（它只读），所以空判据档的人话里会把要落的记录名写出来：不落，
下一轮就会从头再报一遍——这一点也写在 `docs/无人值守派单.md` §3.2。

**优先级：验收 > 合并 > 派执行 > 补池子。** 前三个的理由不是偏好：`awaiting_review` 在
`DISPATCH_BUSY` 的口径里算在途（`task_center/core.py` 的 `ACTIVE_TICKET_STATES`），
它不在这个循环里被挪走，池子里的单一张也领不出来——所以它是唯一会卡住整条链的
动作，先做它。合并不挡任何派发，晚一轮没关系。

**验收派出去之后不再重复派（AW-133）。** 只看「在等验收 + 没有 `reviews` 行」是不够的：
验收会话要跑几分钟才落结论，在这段窗口里库与几轮之前一模一样，于是同一张单会
被连续几轮派第二个、第三个验收会话。所以派验收时要先落一条 `review_dispatched`
事件（`task_center` 的同名写操作），本脚本见到它就**不再**把这单算成 `dispatch_review`，
改把人读那一句写成「验收在飞」——`review_in_flight` 数组里带单号、提交与已经等了
多久。窗口是 `task_center.core.REVIEW_IN_FLIGHT_SECONDS`（30 分钟）：超时还没有
`reviews` 行就自动回落成可派，因为验收会话可能根本没起来。

**「已经派了验收」与「能不能派执行」是两条判据，不许混用（AWK-127）。**
`review_dispatched` 只回答「这张单的验收是不是已经派出去了」（用来压住重复派），它不进
`BLOCKING_STATES`、也不挡合并。能不能派执行看的是另一件事：**`claim_ticket` 此刻会不会
被拒**——同项目只要还有一张 `awaiting_review`，`DISPATCH_BUSY` 就点它的名，所以这一档
不给 `dispatch_execute`。判据挂在「有没有那张单」上，不挂在「有没有那条事件」上：事件过
30 分钟会回落、验收从没派过的单也一样，那两种现场 claim 一样报忙，而输出要是给了执行，
就白开一轮会话去领一张领不走的单——2026-11-28 05:12 的现场就是这么空的转：说派 AWK-126，
claim 必被 AWK-125 的 `awaiting_review` 拒。可领单照旧留在 `candidates` 里，只是这一轮
不是它——「这一轮不做」和「这张单不存在」是两件事。

**与「在途」的关系。** 在途的四个状态在库里是一条线（`ACTIVE_TICKET_STATES`，claim 的
`DISPATCH_BUSY` 认的就是它），在本脚本里分成两层。先看这一组：

    dispatching  已领取、还没绑定执行会话（下一步是 bind_session，不是再领一张）
    running      执行会话在跑
    blocked      开了工在等一句话（PRD-005）

这三张出现时整轮早退（`nothing` + `reason_code=in_flight`）：派什么都领不走，先等它收尾。
再看剩下那个：

    awaiting_review  成果在验收

它**不**早退——它自己这一档就是「派验收」，另有已验收待合的单也照合——但它占着 claim，
所以**派执行这一档要让给它**。这一处不是把在途集合改小：`DISPATCH_BUSY` 一行没动，本脚本
也不替它做判断，只是把「这一轮我这个动作会不会被拒」问清楚。

**合并候选的两条限制，都写在输出里，不悄悄丢掉。**

- 只认「提交里记了分支头（`submissions.head_sha`）」的单。合并要合的是一棵树；
  没记分支头的提交是合并流程建立之前直接做在 master 上的，库里没有任何可合的
  东西（`AW-004`~`AW-022` 就是这一类，`docs/closing.md` 与 `AGENTS.md` 都写着
  不要替它们补记录）。它们进 `skipped`，带条数与单号，人看得见要不要处理。
- 已有 `merges` 行的单不算未合并。

**一个没有任何提交的 `done` 单不进 `skipped`，进 `stop`**：那是数据不自洽（验收
必须基于一次提交），不是「历史遗留」，得当故障报出来。

用法（在仓库根 {{WORKSPACE}}）：

    python tools/next_action.py                  # 人读：一句话
    python tools/next_action.py --json           # 机器读：结构化结果 + human 字段
    python tools/next_action.py --project ai-workspace
    python tools/next_action.py --pause-file <路径>   # 换暂停标记的位置

退出码：**0 = 有活（三个动作之一）；2 = 没活（含暂停中、有在途单挡着）；1 = 出错**
（库不存在/读不开/版本不对/缺表、项目归属查不出、参数写错）。1 与 2 分得开，
是这个脚本存在的理由之一。

`--project` 不传时按「已登记项目里 root 是当前目录上级的那个」推断；推断不出、
或有多个同样深度的候选，都报错退出 1——项目归属不许猜（`AGENTS.md` 硬规则一）。

暂停：标记文件存在就退出 2 并说明「暂停中」，一个动作都不给。默认位置
`{{WORKSPACE}}/.data/dispatch-paused`；要临时停掉整条无人值守循环，建这个空文件
就够了（`docs/无人值守派单.md`「怎么暂停」）。
"""
from __future__ import annotations

import argparse
import datetime
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 状态集合与依赖层的算法都从 task_center 里取，不在这里再写一份：
# 「可领」「未完成前置」「层数」三处口径要与 claim_ticket / list_tickets 逐字同源。
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 分栏判据（真待合并 / 仓库无改动）与 `auto_merge --list` 同源：两处各写一份，
# 就会在同一条现场上给出两个结论，而「哪一栏」决定的是「派不派合并」。
TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import unmerged_scan  # noqa: E402  (先补 sys.path 再导入)
from task_center.core import (  # noqa: E402  (先补 sys.path 再导入)
    ACTIVE_TICKET_STATES,
    CLAIMABLE_STATES,
    POOL_REPORT,
    REVIEW_IN_FLIGHT_SECONDS,
    dependency_depths,
    pending_blockers,
)
from task_center.db import SCHEMA_VERSION  # noqa: E402

# 五个结果的名字：人读输出、--json、退出码共用这一份，不另起别名。
DISPATCH_EXECUTE = "dispatch_execute"
DISPATCH_REVIEW = "dispatch_review"
MERGE = "merge"
FIX_POOL = "fix_pool"
NOTHING = "nothing"
ACTIONS = (DISPATCH_EXECUTE, DISPATCH_REVIEW, MERGE, FIX_POOL, NOTHING)
# 有活的四个。`nothing` 不在里面：退出码 0 只给「这一轮有事可做」。
# `fix_pool` 在里面：它要人（或协调会话）去补判据或取消单，调度侧必须开一轮去看它——
# 报成 2 就又回到了「池子里有活、而循环安静地不动」那个现场（AW-138）。
WORKING_ACTIONS = (DISPATCH_EXECUTE, DISPATCH_REVIEW, MERGE, FIX_POOL)

# 挡住派发的三个状态：`ACTIVE_TICKET_STATES` 去掉 `awaiting_review`（理由见模块头）。
BLOCKING_STATES = tuple(
    state for state in ACTIVE_TICKET_STATES if state != "awaiting_review"
)

# 退出码。2 是「没活」而不是「出错」，与 wait_audit.py 相反，理由见模块头。
EXIT_WORK = 0
EXIT_ERROR = 1
EXIT_IDLE = 2

# 空判据的 `planned` 单在池子里躺多久之后要被人点名（AW-138）。
#
# 背景：`planned` 允许 0 条判据（那是「已经知道要补什么、还写不出验收条件」的念头），
# 但 `claim_ticket` 会报 `CRITERIA_NOT_JUDGEABLE`，所以这种单永远领不走。在 AW-138 之前
# 它只是 `skipped` 里的一行、`action` 仍是 `nothing`——池子里只剩这种单时，无人值守
# 派单器每轮醒来都看见「没活」，于是 AW-134 与 AW-135 两张空判据单在池子里躺了
# 一整天没人知道。
#
# 为什么是 24 小时：建单与补判据本来就可能是两次动作（先记下来、再想清楚），给它一天
# 不会把正常流程报成故障；而「躺了一整天」正是这次被漏掉的现场——一天还没补上，就不该
# 再假定「有人正在补」，该点名了。
#
# 为什么住在这里而不是 `task_center/core.py`：只有本脚本读它（`core.py` 那边没有消费方）。
# 放 core 会让整个文件下移十几行，PRD-014 / PRD-015 / `tasks/independent-review.md` 里
# 那些 `core.py:NNN` 行号引用会当场错位（`tools/ref_gate.py` 会红）——为一个阈值把它们
# 全改一遍，把一个阈值的事变成改了三个文档的事，不值得。
#
# 调这个数只有一个地方：本常量。文档（`docs/无人值守派单.md` §3.1）写的是「一个来源」，
# 不跟着改数；到改的时候两边只改这一个值。
BLANK_CRITERIA_GRACE_SECONDS = 24 * 60 * 60

# 点名报过一次之后，下一轮再点到它之前要等多久（AW-140）。
#
# 起因：AW-138 把空判据单升成一档「有活」，代价是「没人处理就每轮再报一次」——同一张单、
# 同一句话，每轮醒来烧一轮，既没有升级也没有退避。节奏要跟着「人可能还没看见」变慢，
# 不是跟着轮次变多。
#
# 形状：「第 i 次点名之后等 POOL_REPORT_BACKOFF_SECONDS[i-1] 秒」。第 1 次之后 2 小时、
# 第 2 次之后 6 小时、第 3 次之后 24 小时，此后再叫就按最后一个（24 小时）。最后一步与
# 宽限期同量级是有意的：一天一次就够，再密就是在替人记着。
#
# 只在本文件写一次：文档（`docs/无人值守派单.md` §3.2）写的是「一个来源」与当前值，
# 不跟着改数；要调就改这一个元组，两处不必各改一遍。
POOL_REPORT_BACKOFF_SECONDS = (2 * 60 * 60, 6 * 60 * 60, 24 * 60 * 60)

# 报到第几轮就升级（不再原样重报）：这一轮的人话换成「建一张 planned 单 / ask_ticket」。
# 取值不是另一个拍脑袋的数，而是退避阶梯走完一轮的点：1 次原价 + 两次退避之后再叫一次，
# 所以它跟 `POOL_REPORT_BACKOFF_SECONDS` 的长度对得上；改阶梯时这里一起看。
POOL_REPORT_ESCALATE_AFTER = 3

# 每个状态「停在哪一步」的一句人话。加新状态时要在这里补一句，否则会被报成
# 一句泛泛的「在途」——无人值守最不需要的就是这种话。
STEP_TEXT = {
    "dispatching": "已领取、还没绑定执行会话（下一步是 bind_session）",
    "running": "执行会话在跑",
    "blocked": "开了工在等一句话（ask_ticket 落了问题）",
}

REQUIRED_TABLES = (
    "projects", "tickets", "attempts", "submissions", "reviews", "merges",
    "notices", "ticket_links", "questions", "events",
)

# 「验收已经派出去了」这件事在 `events` 里的 operation 名，与 `task_center` 的那个写操作同名。
# 同一个名字两种行都会出现：成功那次带 `result`，被拒那次带 `rejected`——只有前者算「已派」。
REVIEW_DISPATCHED = "review_dispatched"


class PlannerError(RuntimeError):
    """查不出结论时的唯一异常：带一句人能读的原因，由 main 打到 stderr。"""


# ---------------------------------------------------------------- 库


def default_ticket_db() -> Path:
    """默认工单库：主检出的 `.data/task-center.sqlite3`。

    在 `.worktrees/<工单号>/` 里跑时，本树没有 `.data`（不入库），按 `ROOT/.data`
    取会报 `DB_NOT_FOUND`——那不是「没活」，是找错了库。所以先看本树，没有就按
    git 的公共目录找到主检出，读主检出那份库（全仓只有一份）。与
    `tools/wait_audit.py` 同一条找法，两个脚本查到不同的库，结论就会打架。
    """
    local = ROOT / ".data" / "task-center.sqlite3"
    if local.is_file():
        return local
    try:
        found = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--git-common-dir"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10,
        )
        output = (found.stdout or "").strip()
        if found.returncode == 0 and output:
            common = Path(output)
            if not common.is_absolute():
                common = (ROOT / common).resolve()
            candidate = common.parent / ".data" / "task-center.sqlite3"
            if candidate.is_file():
                return candidate
    except (OSError, subprocess.SubprocessError):
        pass
    return local


def default_pause_file() -> Path:
    """默认暂停标记：放在工单库旁边（同一个 `.data/`，不入库）。

    跟着库走而不是跟着脚本走，是因为库只有一份、脚本可能在 `.worktrees/<单号>/`
    里跑；两处各认一个位置，就会出现「我建了标记它不认」。
    """
    return default_ticket_db().parent / "dispatch-paused"


def read_only(path) -> sqlite3.Connection:
    """只读打开：`mode=ro` + `PRAGMA query_only`，与 wait_audit / idle_watch 同一写法。"""
    # `as_uri()` 不接相对路径：给了相对的 --db 会抛 ValueError 而不是一句人话。
    path = Path(path).absolute()
    if not path.is_file():
        raise PlannerError(f"DB_NOT_FOUND：库不存在：{path}")
    try:
        conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
    except sqlite3.Error as exc:
        raise PlannerError(f"DB_UNREADABLE：打不开库 {path}（{exc}）") from exc
    return conn


def check_schema(conn, path) -> None:
    """库版本与关键表：对不上就报错，绝不当成「没活」。

    `PRAGMA user_version` 是 schema 版本的唯一来源（`task_center/db.py` 写的就是
    它）；`SCHEMA_VERSION` 从代码里取，不在这里再写一个数——加一级迁移时两处
    不同步，这个脚本就会在旧库上算出一份看着像真的结论。
    """
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    except sqlite3.Error as exc:
        raise PlannerError(f"DB_UNREADABLE：读不出库版本（{exc}）") from exc
    if version != SCHEMA_VERSION:
        raise PlannerError(
            f"SCHEMA_MISMATCH：{path} 是 schema {version}，本脚本按 {SCHEMA_VERSION} 判；"
            "先跑 migrate 再派单，不要按旧库的结论派发"
        )
    present = {
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    missing = [name for name in REQUIRED_TABLES if name not in present]
    if missing:
        raise PlannerError(
            f"SCHEMA_MISMATCH：{path} 缺表 {', '.join(missing)}，算不出下一步"
        )


# ---------------------------------------------------------------- 项目归属


def resolve_project(conn, project_id, cwd: Path) -> sqlite3.Row:
    """定位这一次要在哪个项目里派单：给定了就核对，没给就按路径推断。

    「推断不出就报错」比「拿第一个项目凑一个」重要：把别处的单领出来，代价比
    多问一句高一个数量级（`AGENTS.md` 硬规则一）。
    """
    rows = conn.execute("SELECT id, name, root FROM projects ORDER BY id").fetchall()
    if not rows:
        raise PlannerError("PROJECT_NOT_FOUND：库里没有登记任何项目，先 register_project")
    if project_id:
        for row in rows:
            if row["id"] == project_id:
                return row
        listed = "、".join(row["id"] for row in rows)
        raise PlannerError(f"PROJECT_NOT_FOUND：库里没有 {project_id}（已登记：{listed}）")

    resolved = Path(cwd).resolve()
    matches = []
    for row in rows:
        try:
            root = Path(row["root"]).resolve()
        except (OSError, ValueError):
            continue
        if resolved == root or resolved.is_relative_to(root):
            matches.append((len(root.parts), row))
    if not matches:
        raise PlannerError(
            f"PROJECT_NOT_FOUND：{resolved} 不在任何已登记项目的目录里，"
            "用 --project 指定项目再跑"
        )
    matches.sort(key=lambda item: item[0], reverse=True)
    if len(matches) > 1 and matches[0][0] == matches[1][0]:
        tied = "、".join(row["id"] for depth, row in matches if depth == matches[0][0])
        raise PlannerError(f"PROJECT_AMBIGUOUS：{resolved} 同时属于 {tied}，用 --project 指定")
    return matches[0][1]


# ---------------------------------------------------------------- 四类候选


def project_tickets(conn, project_id, states) -> list[sqlite3.Row]:
    marks = ",".join("?" for _ in states)
    return conn.execute(
        "SELECT * FROM tickets WHERE project_id=? AND state IN (" + marks + ")"
        " ORDER BY created_at, id",
        (project_id, *states),
    ).fetchall()


def latest_submission(conn, ticket_id):
    """该工单全部尝试里 `created_at` 最大的一条提交。

    返工之后 `current_attempt` 指向新尝试，旧提交仍在表里，所以按全部尝试取最新，
    不只看当前尝试（与 `wait_audit.latest_submission` 同一口径）。
    """
    rows = conn.execute(
        "SELECT s.* FROM submissions s JOIN attempts a ON a.id = s.attempt_id"
        " WHERE a.ticket_id=? ORDER BY s.created_at, s.id",
        (ticket_id,),
    ).fetchall()
    return rows[-1] if rows else None


def has_review(conn, submission_id) -> bool:
    row = conn.execute(
        "SELECT 1 FROM reviews WHERE submission_id=? LIMIT 1", (submission_id,)
    ).fetchone()
    return row is not None


def has_merge(conn, ticket_id) -> bool:
    row = conn.execute(
        "SELECT 1 FROM merges WHERE ticket_id=? LIMIT 1", (ticket_id,)
    ).fetchone()
    return row is not None


def _parse_time(value):
    """把库里存的时间读成带时区的 datetime；读不出来返回 None（不拿现在凑一个）。"""
    try:
        stamp = datetime.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=datetime.timezone.utc)
    return stamp


def review_dispatched_events(conn, ticket_id) -> list[dict]:
    """这张单上「验收已经派出去」的事实，按时间从新到旧。

    只认带 `result` 的事件行：同一个 operation 名也会出现在被拒的调用里（`execute()` 与
    `_record_rejection` 都写 `events`），那种行带的是 `rejected`，它说的是「想派但没记成」，
    不是「已经派出去了」。两者混在一起会让一次失败悄悄压住下一轮派发。
    """
    rows = conn.execute(
        "SELECT id, detail, created_at FROM events"
        " WHERE ticket_id=? AND operation=? ORDER BY created_at DESC, id DESC LIMIT 20",
        (ticket_id, REVIEW_DISPATCHED),
    ).fetchall()
    items = []
    for row in rows:
        try:
            detail = json.loads(row["detail"] or "{}")
        except (TypeError, ValueError):
            continue
        result = detail.get("result") if isinstance(detail, dict) else None
        if not isinstance(result, dict):
            continue
        items.append({
            "event_id": row["id"],
            "created_at": row["created_at"],
            "submission_id": result.get("submission_id"),
            "reviewer_session_id": result.get("reviewer_session_id"),
            "note": result.get("note"),
        })
    return items


def review_in_flight(conn, ticket_id, submission_id, now, stop) -> dict | None:
    """这张单的这一份提交是不是已经有一位验收人在看（AW-133）。

    两个条件同时成立才算在飞：事件指向**当前最新这份提交**、且时间在窗口内
    （`REVIEW_IN_FLIGHT_SECONDS`）。指向旧提交的事件不算——返工后的新提交还没人看过。

    时间读不出来时**按可派处理**：宁可多派一次验收，也不要因为一行脏时间把一张单
    默默押住——那会变成「什么都没发生」的僵局。
    """
    for event in review_dispatched_events(conn, ticket_id):
        if event["submission_id"] and event["submission_id"] != submission_id:
            continue
        stamp = _parse_time(event["created_at"])
        if stamp is None:
            stop.append(
                f"{ticket_id} 有一条 review_dispatched 事件的时间读不出来"
                f"（{event['created_at']!r}），按可派处理"
            )
            continue
        waited = (now - stamp).total_seconds()
        if waited < REVIEW_IN_FLIGHT_SECONDS:
            return {
                "ticket_id": ticket_id,
                "submission_id": submission_id,
                "event_id": event["event_id"],
                "dispatched_at": event["created_at"],
                "waited_seconds": int(waited),
                "expires_in_seconds": int(REVIEW_IN_FLIGHT_SECONDS - waited),
                "reviewer_session_id": event["reviewer_session_id"],
            }
    return None


def pool_report_events(conn, ticket_id) -> list[dict]:
    """这张单「已经被点名报过」的事实，按时间从新到旧（AW-140）。

    只认带 `result` 的事件行：同一个 operation 名也会出现在被拒的调用里（条件不合时
    `execute()` 写的那行带 `rejected`），它说的是「想记但没记成」，不是「已经报过」。
    两者混在一起，会让一次失败把下一轮的点名压住。
    """
    rows = conn.execute(
        "SELECT id, detail, created_at FROM events"
        " WHERE ticket_id=? AND operation=? ORDER BY created_at DESC, id DESC LIMIT 50",
        (ticket_id, POOL_REPORT),
    ).fetchall()
    items = []
    for row in rows:
        try:
            detail = json.loads(row["detail"] or "{}")
        except (TypeError, ValueError):
            continue
        result = detail.get("result") if isinstance(detail, dict) else None
        if not isinstance(result, dict):
            continue
        items.append({"event_id": row["id"], "created_at": row["created_at"]})
    return items


def pool_report_status(conn, ticket_id, now) -> dict:
    """这张单报过几次、这一轮该不该再报、下一次最早什么时候能再报。

    `rounds` 是「已经报过的次数」（不是「将要报第几轮」）：一条事件就是一次点名。
    退避窗口从**最后一次**那条事件算起：`rounds` 次之后等
    `POOL_REPORT_BACKOFF_SECONDS[min(rounds, len)-1]` 秒。

    时间读不出来时**按该报处理**：宁可多叫一次，也不要因为一行脏时间把一张永远领不走
    的单压住——那会变成「什么都没发生」的僵局，而这一档存在的理由就是不让人错过它。
    """
    events = pool_report_events(conn, ticket_id)
    rounds = len(events)
    status = {
        "reported_rounds": rounds,
        "last_reported_at": None,
        "backoff_seconds": None,
        "next_report_at": None,
        "seconds_until_next_report": 0,
        # 与「建单时间读不出来」（AW-138 的 `timestamp_unreadable`）分开一个键：
        # 后者说的是「这张单多大了」，这里说的是「上一次点名是什么时候」。
        "report_timestamp_unreadable": False,
        "due": True,
    }
    if not rounds:
        return status
    status["last_reported_at"] = events[0]["created_at"]
    stamp = _parse_time(events[0]["created_at"])
    if stamp is None:
        status["report_timestamp_unreadable"] = True
        return status
    gap = POOL_REPORT_BACKOFF_SECONDS[
        min(rounds, len(POOL_REPORT_BACKOFF_SECONDS)) - 1
    ]
    next_at = stamp + datetime.timedelta(seconds=gap)
    left = int((next_at - now).total_seconds())
    status.update({
        "backoff_seconds": gap,
        "next_report_at": next_at.isoformat(),
        "seconds_until_next_report": max(left, 0),
        "due": left <= 0,
    })
    return status


def attach_pool_report(conn, entries, now) -> list[dict]:
    """给空判据那一档的每张单补上「报过几次 / 该不该再报 / 是不是该升级」（AW-140）。

    只读：本脚本一行都不写，「报过了」由协调会话或巡检调 `task_center` 的
    `record_pool_report` 落库——读侧只能读台账，不能自己盖章。

    `escalate` 只在「这一轮确实要报」且「这一轮就是第 N 轮」时为真：窗口内本来就不叫，
    不该在那里提升级——否则一天能看到很多次「请升级」，而那正是要消掉的噪音。
    """
    for entry in entries:
        status = pool_report_status(conn, entry["ticket_id"], now)
        status["escalate"] = bool(
            status["due"] and status["reported_rounds"] + 1 >= POOL_REPORT_ESCALATE_AFTER
        )
        entry.update(status)
    return entries


def blank_criteria(raw) -> bool:
    """这条工单的条件是不是一条都没有（`planned` 允许空，其余状态不允许）。

    `tickets.criteria` 存的是 JSON 文本。读不出来的行**不算**空条件：那是脏行，
    不要拿一个解析失败去冒充「念头」把它静默筛掉；它照旧进候选，真有问题
    到 `claim_ticket` 那一步会报出来。
    """
    if not raw:
        return True
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return False  # 读不出来是脏行，不当成「空条件」悄悄筛掉；交给后面当作可领单报出来
    return not value


def blocking_rows(conn, project_id) -> list[dict]:
    """挡住这一轮的在途单，每张带「停在哪一步」。

    工单级状态是权威（`docs/protocol.md` 的「两处都写，权威在工单级」），所以这里
    只看 `tickets.state`；尝试上的状态在 `blocked` 之外不参与判断，避免一条旧尝试
    把一张已经收尾的单报成还在跑。
    """
    items = []
    for row in project_tickets(conn, project_id, BLOCKING_STATES):
        item = {
            "ticket_id": row["id"],
            "title": row["title"],
            "state": row["state"],
            "step": STEP_TEXT.get(row["state"], f"停在 {row['state']}"),
        }
        attempt = None
        if row["current_attempt"]:
            attempt = conn.execute(
                "SELECT id, session_id, state FROM attempts WHERE id=?",
                (row["current_attempt"],),
            ).fetchone()
        if attempt is not None:
            item["attempt_id"] = attempt["id"]
            item["session_id"] = attempt["session_id"]
        if row["state"] == "blocked" and attempt is not None:
            question = conn.execute(
                "SELECT id, question FROM questions WHERE attempt_id=? AND state='open'"
                " ORDER BY asked_at DESC LIMIT 1",
                (attempt["id"],),
            ).fetchone()
            if question is not None:
                item["question_id"] = question["id"]
                item["question"] = question["question"]
                item["step"] = "开了工在等一句话：已落库的开放问题还没人答"
        items.append(item)
    return items


def review_candidates(conn, project_id, stop, in_flight=None, now=None) -> list[dict]:
    """在等验收的单。取不到提交、或已经有验收结论的，进 `stop` 而不是候选。

    验收已经派出去且还在窗口内的单进 `in_flight`，**不进**候选：同一份成果派两个验收人
    是重复劳动，一个 accept 一个 reject 还会把状态机推出两条路。它也不是 `stop`——
    没有出错，只是该等。
    """
    items = []
    in_flight = in_flight if in_flight is not None else []
    now = now or datetime.datetime.now(datetime.timezone.utc)
    for row in project_tickets(conn, project_id, ("awaiting_review",)):
        submission = latest_submission(conn, row["id"])
        if submission is None:
            stop.append(
                f"{row['id']} 状态是 awaiting_review，但库里没有任何提交——"
                "验收没有可依据的东西，需要人看这一行"
            )
            continue
        if has_review(conn, submission["id"]):
            stop.append(
                f"{row['id']} 已有验收结论（提交 {submission['id']} 有 review 行），"
                "工单状态还停在 awaiting_review——状态机慢一步，需要人把它走完"
            )
            continue
        pending = review_in_flight(conn, row["id"], submission["id"], now, stop)
        if pending is not None:
            in_flight.append(pending)
            continue
        items.append({
            "ticket_id": row["id"],
            "title": row["title"],
            "state": row["state"],
            "revision": row["revision"],
            "criteria_version": row["criteria_version"],
            "submission_id": submission["id"],
            "head_sha": submission["head_sha"],
            "base_sha": submission["base_sha"],
            "summary": submission["summary"],
        })
    return items


def merge_candidates(conn, project_id, skipped, stop, repo_root=None) -> list[dict]:
    """已验收但库里没有合并记录的单。

    只认提交里记了分支头的：合并要合的是一棵树，没记分支头的提交是合并流程之前
    直接做在 master 上的，库里没有可合的东西。这一类进 `skipped` 并带条数，不悄悄
    丢掉（`docs/无人值守派单.md`「merge 的前置与拒绝条件」）。

    第二类不进候选也不算「没活」：**仓库无改动**的单（`head_sha` 与 `base_sha` 相同，
    说明这次尝试没造出提交；且仓库里没有 `ticket/<单号>` 分支）。它的改动本来就不在
    仓库里，没有可合的树，`auto_merge --ticket` 第 2 步就跑不动；把它当 `merge` 报
    出来，就是每轮派一件永远做不成的事，后面排着的单全被堵住（AW-147 的现场）。
    **项目根不是 git 仓库**（AW-151）也归这一类：那里从来没有仓库，提交的两棵树是
    NULL 而不是某个占位 sha，更没有分支可合。
    判据与 `auto_merge --list` 的「仓库无改动」一栏同源（`tools/unmerged_scan.py`）；
    判不确定就归回真待合并。
    """
    items = []
    historical = []
    no_change = []
    probe = unmerged_scan.RepoProbe()
    for row in project_tickets(conn, project_id, ("done",)):
        if has_merge(conn, row["id"]):
            continue
        submission = latest_submission(conn, row["id"])
        if submission is None:
            stop.append(
                f"{row['id']} 是 done，但库里没有任何提交——合并没有可合的树，需要人看"
            )
            continue
        head = submission["head_sha"]
        # 先问「有没有可合的树」再问「有没有分支头」：非 git 项目（AW-151）的提交
        # `head_sha` 是 NULL，但它不属于「合并流程之前的直接提交」，它本来就没有仓库可合。
        found = probe.no_repo_change(repo_root, row["id"], head, submission["base_sha"])
        if found is not None:
            no_change.append({"ticket_id": row["id"], "basis": found["basis"]})
            continue
        if not head:
            historical.append(row["id"])
            continue
        items.append({
            "ticket_id": row["id"],
            "title": row["title"],
            "state": row["state"],
            "head_sha": head,
            "created_at": row["created_at"],
            "submission_id": submission["id"],
            "notice_count": conn.execute(
                "SELECT COUNT(*) FROM notices WHERE ticket_id=?", (row["id"],)
            ).fetchone()[0],
        })
    if historical:
        skipped.append({
            "reason": "no_branch_head",
            "detail": "done 且无合并记录，但提交里没有分支头（合并流程之前的直接提交，"
                      "库里没有可合的东西；要不要补记录由人决定）",
            "ticket_ids": historical,
        })
    if no_change:
        skipped.append({
            "reason": unmerged_scan.NO_REPO_CHANGE,
            "detail": "done 且无合并记录，但没有可合的树：本次尝试没造出提交"
                      "（head_sha 与 base_sha 相同）、仓库里也没有 ticket/<单号> 分支"
                      "（改动本来就不在仓库里）。不是待合并，也不进 archived；" + "；".join(
                          f"{item['ticket_id']}：{item['basis']}" for item in no_change),
            "ticket_ids": [item["ticket_id"] for item in no_change],
            "bases": no_change,
        })
    # 先验收的先合：同一份 master 上少积一层。排序按 created_at，与池子视图的
    # 「同层按 created_at」一个习惯，不按单号字符串比大小（AW-9 与 AW-10 会排反）。
    items.sort(key=lambda item: (item["created_at"], item["ticket_id"]))
    return items


def execute_candidates(conn, project_id, skipped, stale=None, now=None) -> list[dict]:
    """池子里可领的单：状态可领、`blocked_by` 全部 done、且写得出验收条件。

    `claimable` 的定义从 `task_center.core` 取（`CLAIMABLE_STATES` +
    `pending_blockers`），与 `list_tickets --planned` 那一列同源：这里多出来的只有
    「挑哪一张」，不重新定义什么叫可领。排序也与池子视图一致：依赖层数升序，
    同层按 `created_at`。

    **条件空着的单不算可领**（AW-109）：`planned` 允许 0 条条件，那是「已经知道要补
    什么、还写不出验收条件」的念头；`claim_ticket` 会报 `CRITERIA_NOT_JUDGEABLE`。
    不在这里筛掉的话，无人值守派单器会一圈一圈地派一张永远领不走的单。

    **躺太久的还给一份到 `stale`**（AW-138）：它永远是 `skipped` 里的 `no_criteria`，
    但只写这一行不够——`action` 仍是 `nothing`，于是这种单被「没活」替它报平安。
    所以 `created_at` 超过 `BLANK_CRITERIA_GRACE_SECONDS` 的那些另进 `stale`，由
    `scan()` 升成 `fix_pool` 点名。阈值不在这里再写一个数：本文件只有上面那一处。
    时间读不出来时**按超期处理并标 `timestamp_unreadable`**：宁可多报一次（成本是一轮
    会话），也不要因为一行脏时间把一张永远领不走的单静默筛掉。
    """
    stale = stale if stale is not None else []
    now = now or datetime.datetime.now(datetime.timezone.utc)
    rows = project_tickets(conn, project_id, CLAIMABLE_STATES)
    depths = dependency_depths(conn, [row["id"] for row in rows])
    ordered = sorted(
        rows, key=lambda row: (depths.get(row["id"], 0), row["created_at"], row["id"])
    )
    items, waiting, blank = [], [], []
    for row in ordered:
        if blank_criteria(row["criteria"]):
            entry = {
                "ticket_id": row["id"],
                "state": row["state"],
                "created_at": row["created_at"],
            }
            blank.append(entry)
            stamp = _parse_time(row["created_at"])
            if stamp is None:
                stale.append({
                    **entry,
                    "age_seconds": None,
                    "timestamp_unreadable": True,
                })
                continue
            age = (now - stamp).total_seconds()
            if age >= BLANK_CRITERIA_GRACE_SECONDS:
                stale.append({**entry, "age_seconds": int(age),
                              "timestamp_unreadable": False})
            continue
        pending = pending_blockers(conn, row["id"])
        if pending:
            waiting.append({
                "ticket_id": row["id"],
                "blocked_by": [{"ticket_id": item["id"], "state": item["state"]}
                               for item in pending],
            })
            continue
        items.append({
            "ticket_id": row["id"],
            "title": row["title"],
            "state": row["state"],
            "revision": row["revision"],
            "criteria_version": row["criteria_version"],
            "prd_path": row["prd_path"],
            "prd_sha256": row["prd_sha256"],
            "depth": depths.get(row["id"], 0),
        })
    if waiting:
        skipped.append({
            "reason": "blocked_by_pending",
            "detail": "可领状态但有前置单没 done（只有 done 算满足，cancelled 也算没满足）",
            "tickets": waiting,
        })
    if blank:
        skipped.append({
            "reason": "no_criteria",
            "detail": ("池子里的念头：条件还空着，领走也验收不了（claim_ticket 会报 "
                       "CRITERIA_NOT_JUDGEABLE）；先 revise_ticket 补至少一条可判定条件。"
                       "其中躺过一天的会升成 fix_pool 单列一格（补判据 / cancel_ticket）"),
            "tickets": blank,
        })
    return items


# ---------------------------------------------------------------- 算下一步


def scan(conn, project_id, pause_path=None, cwd=None, now=None) -> dict:
    """扫一遍，返回结构化结果（人读输出与 --json 都从这里出）。

    两个时间阈值：**验收在飞**的 30 分钟窗口（`REVIEW_IN_FLIGHT_SECONDS`）与
    **空判据单**的一天期限（`BLANK_CRITERIA_GRACE_SECONDS`）。它们必须存在，否则
    「已派出去」永远不会失效、而「没人能领的念头」永远不会被点名。`now` 可以显式
    传入（用例靠它把事件摆到 31 分钟前、把建单时间摆到两天前），不传就是此刻。
    其余结果全靠库里的状态与依赖边算出来，同一个库同一个 `now` 跑两次结论必然
    一样（`generated_at` 除外）。
    """
    if conn.row_factory is not sqlite3.Row:
        # 调用方拿到的是普通连接（夹具、嵌入式使用）时补上，下面的 row["列名"] 才成立。
        conn.row_factory = sqlite3.Row
    project = resolve_project(conn, project_id, Path(cwd or Path.cwd()))
    pid = project["id"]
    current = now or datetime.datetime.now(datetime.timezone.utc)
    stop: list[str] = []
    skipped: list[dict] = []
    result = {
        "schema": 1,
        "generated_at": _now(),
        "project_id": pid,
        "project_root": project["root"],
        "action": NOTHING,
        "reason_code": "",
        "human": "",
        "ticket": None,
        "dispatch": None,
        "in_flight": [],
        "review_in_flight": [],
        "fix_pool": [],
        "stop": stop,
        "skipped": skipped,
        # 退避与升级的口径从常量里原样拓印出来：人读输出、用例与文档都不必再写一个数。
        "pool_report": {
            "operation": POOL_REPORT,
            "backoff_seconds": list(POOL_REPORT_BACKOFF_SECONDS),
            "escalate_after": POOL_REPORT_ESCALATE_AFTER,
        },
        "candidates": {DISPATCH_REVIEW: [], MERGE: [], DISPATCH_EXECUTE: [], FIX_POOL: []},
    }

    marker = Path(pause_path) if pause_path else default_pause_file()
    if marker.is_file():
        result["reason_code"] = "paused"
        result["human"] = f"nothing：暂停中——{marker} 存在，一个动作都不给"
        result["pause_file"] = str(marker)
        return result

    blocking = blocking_rows(conn, pid)
    if blocking:
        result["in_flight"] = blocking
        names = "、".join(f"{item['ticket_id']}（{item['state']}：{item['step']}）"
                         for item in blocking)
        result["reason_code"] = "in_flight"
        result["human"] = f"nothing：有在途单挡着——{names}；等它收尾再派下一张"
        for item in blocking:
            stop.append(
                f"{item['ticket_id']} 停在 {item['state']}：{item['step']}"
            )
        return result

    # 派执行这一档的闸门：claim 此刻会不会被拒。四个在途状态里三个上面已经早退，剩下
    # `awaiting_review`——它有自己的一档（派验收）、也不挡合并，所以不早退，但同项目还有
    # 单在等验收时不许给 `dispatch_execute`：`DISPATCH_BUSY` 认的就是它（AWK-127）。
    # 判据挂在「有没有这张单」上，不挂在「有没有那条 `review_dispatched` 事件」上：事件
    # 过了窗口会回落、验收从没派过的单也一样占着 claim，挂在事件上就只修好了其中一种现场。
    awaiting_review = project_tickets(conn, pid, ("awaiting_review",))
    reviews = review_candidates(conn, pid, stop, result["review_in_flight"], current)
    merges = merge_candidates(conn, pid, skipped, stop, repo_root=project["root"])
    executes = execute_candidates(conn, pid, skipped, result["fix_pool"], current)
    # 空判据那一档在 AW-138 只管「躺得够久就点名」；AW-140 在这里补上「报过几次、
    # 该不该再报、是不是该升级」——只读台账，不写。
    if result["fix_pool"]:
        attach_pool_report(conn, result["fix_pool"], current)
    result["candidates"] = {
        DISPATCH_REVIEW: [item["ticket_id"] for item in reviews],
        MERGE: [item["ticket_id"] for item in merges],
        DISPATCH_EXECUTE: [item["ticket_id"] for item in executes],
        FIX_POOL: [item["ticket_id"] for item in result["fix_pool"]],
    }

    if reviews:
        pick = reviews[0]
        result["action"] = DISPATCH_REVIEW
        result["reason_code"] = "awaiting_review"
        result["ticket"] = _ticket_head(conn, pick["ticket_id"])
        result["dispatch"] = {
            "ticket_id": pick["ticket_id"],
            "attempt_id": _current_attempt(conn, pick["ticket_id"]),
            "submission_id": pick["submission_id"],
            "head_sha": pick["head_sha"],
            "base_sha": pick["base_sha"],
            "revision": pick["revision"],
            "criteria_version": pick["criteria_version"],
            "summary": pick["summary"],
        }
        result["human"] = (
            f"{DISPATCH_REVIEW}：派验收 {pick['ticket_id']}"
            f"（提交 {pick['submission_id']}，head {_short(pick['head_sha'])}）"
        )
        return _finish(result)

    if merges:
        pick = merges[0]
        result["action"] = MERGE
        result["reason_code"] = "done_not_merged"
        result["ticket"] = _ticket_head(conn, pick["ticket_id"])
        result["dispatch"] = {
            "ticket_id": pick["ticket_id"],
            "submission_id": pick["submission_id"],
            "head_sha": pick["head_sha"],
            "notice_count": pick["notice_count"],
        }
        if pick["notice_count"] == 0:
            stop.append(
                f"{pick['ticket_id']} 的 notices 为空：auto_merge 第 2 步会拒，"
                "先由协调会话 record_notice 再合并"
            )
        result["human"] = (
            f"{MERGE}：合并 {pick['ticket_id']}"
            f"（已验收未合并，head {_short(pick['head_sha'])}）"
        )
        return _finish(result)

    if executes and not awaiting_review:
        pick = executes[0]
        result["action"] = DISPATCH_EXECUTE
        result["reason_code"] = "claimable"
        result["ticket"] = _ticket_head(conn, pick["ticket_id"])
        result["dispatch"] = {
            "ticket_id": pick["ticket_id"],
            "state": pick["state"],
            "revision": pick["revision"],
            "criteria_version": pick["criteria_version"],
            "prd_path": pick["prd_path"],
            "prd_sha256": pick["prd_sha256"],
            "depth": pick["depth"],
        }
        basis = pick["prd_path"] or "（未登记 PRD 路径）"
        result["human"] = (
            f"{DISPATCH_EXECUTE}：派执行 {pick['ticket_id']}"
            f"（{pick['state']}，依据 {basis}）"
        )
        return _finish(result)

    if stop:
        # 一个能自动做的动作都没有，但库里有不自洽的行：说「等人看」，不说「没活」。
        result["reason_code"] = "needs_human"
        result["human"] = "nothing：没有能自动做的动作，需要人看——" + "；".join(stop)
        return _finish(result)

    if result["review_in_flight"]:
        # 验收派出去了、结论还没落库：这一轮什么也不派，但要说清在等谁、还等多久。
        # 它不叫 `in_flight`：那个词说的是「有单挡着派发」，这里只是等一个已经开跑的动作。
        waiting = "；".join(
            f"{item['ticket_id']}（提交 {item['submission_id']}，"
            f"已等 {_waited_text(item['waited_seconds'])}）"
            for item in result["review_in_flight"]
        )
        minutes = REVIEW_IN_FLIGHT_SECONDS // 60
        result["reason_code"] = "review_in_flight"
        result["human"] = (
            f"nothing：验收已经派出去、结论还没落库——{waiting}；"
            f"不再重复派验收，{minutes} 分钟没有 reviews 行就自动回落成可派"
        )
        return _finish(result)

    if result["fix_pool"]:
        # 池子里只剩「永远领不走」的单（AW-138）。它排在三档派发动作之后、`nothing` 之前：
        # 有真能往前走的动作时那个优先，但一旦只剩它们，就不许再说「没活」——
        # 池子里明明有单，只是没人能领。两条出路都要人动手，本脚本一个都不替它做。
        #
        # AW-140 在这里多问两件事：这一轮该不该再叫（退避）、叫到第几轮了（升级）。
        # 两者都只从 `record_pool_report` 台账算，不看会话记忆。
        due = [item for item in result["fix_pool"] if item["due"]]
        if not due:
            # 全在退避窗口里：这一轮不点名，退出 2（调度侧不开会话）。这不是 AW-138 之前的
            # 「静默」：每一张单都已经被点名过至少一次，名字、轮次与下一次时间都在
            # `fix_pool` 数组里，人跑一次 `--json` 就看得到；不落库记录才是真静默。
            waiting = "；".join(
                f"{item['ticket_id']}（已报 {item['reported_rounds']} 轮，"
                f"还剩 {_span_text(item['seconds_until_next_report'])}）"
                for item in result["fix_pool"]
            )
            result["reason_code"] = "blank_criteria_backoff"
            result["human"] = (
                f"nothing：{len(result['fix_pool'])} 张空判据单都还在退避窗口里——{waiting}；"
                "到点之前不再点名（点名记录在库里，换一个会话也读得到），"
                "要提前处理就直接 revise_ticket 补判据或 cancel_ticket"
            )
            return _finish(result)
        escalating = [item for item in due if item["escalate"]]
        if escalating:
            # 报到第 N 轮：换一种叫法。仍然只报不改——建单 / 提问由读它的会话做，
            # 本脚本不写判据、不取消单、也不替你开单。
            pick = escalating[0]
            result["action"] = FIX_POOL
            result["reason_code"] = "blank_criteria_escalate"
            result["ticket"] = _ticket_head(conn, pick["ticket_id"])
            result["dispatch"] = {
                "ticket_id": pick["ticket_id"],
                "ticket_ids": [item["ticket_id"] for item in due],
                "grace_seconds": BLANK_CRITERIA_GRACE_SECONDS,
                # 两条合法出路，都落库、都查得到是谁为什么：补判据 / 承认不做了。
                "outcomes": ["revise_ticket", "cancel_ticket"],
                "escalate": True,
                "reported_rounds": {
                    item["ticket_id"]: item["reported_rounds"] for item in due
                },
                "escalate_after": POOL_REPORT_ESCALATE_AFTER,
                # 升级的两条路，与 `AGENTS.md` 硬规则七（不许同步提问卡）不冲突：
                # `ask_ticket` 是落库的问题，不是卡片。
                "escalation": {
                    "ticket_ids": [item["ticket_id"] for item in escalating],
                    "options": ["create_ticket:planned", "ask_ticket"],
                },
                "report_operation": POOL_REPORT,
            }
            names = "、".join(
                f"{item['ticket_id']}（已连着报过 {item['reported_rounds']} 轮）"
                for item in escalating
            )
            result["human"] = (
                f"{FIX_POOL}：{names}，没人处理（升级门槛是 {POOL_REPORT_ESCALATE_AFTER} 轮）——"
                "这一轮不再原样重报，升级成一件能验收的活：用 create_ticket 建一张 "
                "state=planned 的单（把「补判据 / 取消这几张空判据单」写成可验收条件），"
                "或在本会话持有 running 尝试时用 ask_ticket 落一个问题；"
                "两条老出路仍是 revise_ticket / cancel_ticket。"
                "next_action 只报不改，不会替你开单、写判据或取消单；"
                f"这一轮也要落一条 {POOL_REPORT} 记录，否则下一轮还会再喊一次升级"
            )
            return _finish(_note_backoff(result, due))
        stale = due
        names = "、".join(
            f"{item['ticket_id']}（{item['state']}，{_age_text(item)}，{_rounds_text(item)}）"
            for item in stale
        )
        result["action"] = FIX_POOL
        result["reason_code"] = "blank_criteria"
        result["ticket"] = _ticket_head(conn, stale[0]["ticket_id"])
        result["dispatch"] = {
            "ticket_id": stale[0]["ticket_id"],
            "ticket_ids": [item["ticket_id"] for item in stale],
            "grace_seconds": BLANK_CRITERIA_GRACE_SECONDS,
            # 两条合法出路，都落库、都查得到是谁为什么：补判据 / 承认不做了。
            "outcomes": ["revise_ticket", "cancel_ticket"],
            "escalate": False,
            "reported_rounds": {
                item["ticket_id"]: item["reported_rounds"] for item in stale
            },
            "report_operation": POOL_REPORT,
        }
        result["human"] = (
            f"{FIX_POOL}：池子里 {len(stale)} 张单的验收条件空着、已经躺过 "
            f"{_grace_text()}——{names}；它们永远领不走（claim_ticket 报 "
            "CRITERIA_NOT_JUDGEABLE），两条出路：用 revise_ticket 补至少一条可判定条件，"
            "或用 cancel_ticket 承认不做了。next_action 只报不改，不会替你写判据、也不会替你取消；"
            f"点名之后要落一条 {POOL_REPORT} 记录"
            "（python tools/pool_report.py --project <项目 id> --ticket <单号>），"
            "否则下一轮还会从第 1 轮重报"
        )
        return _finish(_note_backoff(result, due))

    result["reason_code"] = "idle"
    result["human"] = "nothing：没活——池子里没有可领的单，也没有待验收、待合并的单"
    return _finish(result)


def _note_backoff(result: dict, due: list[dict]) -> dict:
    """同一档里有的到点、有的还在退避：人读那一行补一句，别让后一半消失。"""
    waiting = len(result.get("fix_pool") or []) - len(due)
    if waiting:
        result["human"] += f"；另有 {waiting} 张空判据单还在退避窗口里，到点再点"
    return result


def _finish(result: dict) -> dict:
    """收口：把 `skipped` 里那些「看得见但不派动作」的行缀进人话。

    为什么非要缀在人话里：一次 `done` 无合并记录的单如果没有分支头，它不是没活，
    而是**没有可合的东西**——不派 `merge` 是对的，但让这句结论悄悄消失就说不清了
    （`AGENTS.md` 与 `auto_merge.py --list` 都把这类单摆出来让人判断，这里不能替人
    隐去）。结构化结果里已经是完整的行，人读那一行只补一句「另有 N 张，为什么」。
    """
    notes = []
    # 只有在这一格不是「等验收」本身时才补这句：`nothing / review_in_flight` 的那句话
    # 已经把单号与等待时间写全了，再缀一次就是同一件事说两遍。
    if result.get("reason_code") != "review_in_flight":
        for item in result.get("review_in_flight") or []:
            notes.append(
                f"另有 {item['ticket_id']} 的验收已经派出去（提交 {item['submission_id']}，"
                f"已等 {_waited_text(item['waited_seconds'])}），不再重复派"
            )
    for item in result.get("skipped") or []:
        if item.get("reason") == "no_branch_head":
            ids = item.get("ticket_ids") or []
            notes.append(
                f"另有 {len(ids)} 张 done 且无合并记录，但提交里没有分支头"
                f"（合并流程之前的直接提交，见 skipped）：{'、'.join(ids)}"
            )
        if item.get("reason") == unmerged_scan.NO_REPO_CHANGE:
            ids = item.get("ticket_ids") or []
            notes.append(
                f"另有 {len(ids)} 张 done 且无合并记录，但没有可合的树（本次尝试没造出"
                f"提交，head_sha 与 base_sha 相同、仓库里没有 ticket/<单号> 分支，见 skipped）："
                f"{'、'.join(ids)}——不派合并、也不该进 archived"
            )
    # 已经单列成 `fix_pool` 那一档时不重复：那句话已经把单号与两条出路写全了。
    # 全在退避窗口里的那一档也已经有自己的一句话（带轮次与还剩多久），不再缀一遍。
    if result.get("action") != FIX_POOL and result.get("reason_code") != "blank_criteria_backoff":
        stale = result.get("fix_pool") or []
        if stale:
            notes.append(
                f"另有 {len(stale)} 张空判据的单已经躺过 {_grace_text()}"
                f"（{', '.join(item['ticket_id'] + '，' + _rounds_text(item) for item in stale)}，"
                "见 fix_pool）：补判据（revise_ticket）或 cancel_ticket，"
                "否则它们永远领不走"
            )
    if notes:
        result["human"] = result["human"] + "；" + "；".join(notes)
    return result


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _waited_text(seconds: int) -> str:
    """等待时长的人话：不满一分钟说「1 分钟以内」，别写「已等 0 分钟」——那读起来像没在等。"""
    if seconds < 60:
        return "1 分钟以内"
    return f"{seconds // 60} 分钟"


def _grace_text() -> str:
    """空判据的期限人话：按天算，不把 86400 秒这种数写进人话。

    取值只从 `BLANK_CRITERIA_GRACE_SECONDS` 推算，不在这里再写一个 24。
    """
    days = BLANK_CRITERIA_GRACE_SECONDS / 86400
    return f"{days:.0f} 天" if days >= 1 else f"{BLANK_CRITERIA_GRACE_SECONDS // 60} 分钟"


def _rounds_text(item: dict) -> str:
    """这张单已经被点名报过几次的人话（AW-140）。只从台账算，不猜。"""
    rounds = item.get("reported_rounds") or 0
    if not rounds:
        return "还没报过"
    return f"已报过 {rounds} 轮"


def _span_text(seconds: int) -> str:
    """剩余时长的人话：不足一分钟不说「0 分钟」，那读起来像已经到点。"""
    seconds = max(int(seconds), 0)
    if seconds < 60:
        return "1 分钟以内"
    if seconds < 3600:
        return f"{seconds // 60} 分钟"
    hours, rest = divmod(seconds, 3600)
    if hours < 24:
        return f"{hours} 小时" + (f" {rest // 60} 分钟" if rest >= 60 else "")
    days, rest = divmod(hours, 24)
    return f"{days} 天" + (f" {rest} 小时" if rest else "")


def _age_text(item: dict) -> str:
    """一张空判据单已经躺了多久的人话；时间读不出来时就说读不出来，不编一个天数。"""
    if item.get("timestamp_unreadable") or item.get("age_seconds") is None:
        return "创建时间读不出来，按超期算"
    seconds = item["age_seconds"]
    if seconds < 86400:
        return f"已经 {max(seconds // 3600, 1)} 小时"
    return f"已经 {seconds // 86400} 天"


def _short(sha) -> str:
    text = (sha or "").strip()
    return text[:8] if text else "无"


def _ticket_head(conn, ticket_id) -> dict:
    row = conn.execute(
        "SELECT id, title, state, revision, criteria_version, prd_path"
        " FROM tickets WHERE id=?", (ticket_id,)
    ).fetchone()
    return dict(row) if row is not None else None


def _current_attempt(conn, ticket_id):
    row = conn.execute(
        "SELECT current_attempt FROM tickets WHERE id=?", (ticket_id,)
    ).fetchone()
    return row["current_attempt"] if row is not None else None


# ---------------------------------------------------------------- 输出与入口


def exit_code(action: str) -> int:
    """有活 0，没活 2。`nothing` 一律 2——包括「有在途单挡着」与「需要人看」：
    这两种调度侧都不该再开一轮对话，区别写在 `reason_code` 与 `stop` 里。"""
    return EXIT_WORK if action in WORKING_ACTIONS else EXIT_IDLE


def render_json(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False, indent=2)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="next_action.py",
        description="读中心库算出无人值守的下一步动作（只读）。",
        epilog="退出码：0 有活；2 没活（含暂停中、有在途单挡着）；1 出错。",
    )
    parser.add_argument(
        "--db", default=None, metavar="PATH",
        help=f"工单中心库；默认 {default_ticket_db()}",
    )
    parser.add_argument(
        "--project", default=None, metavar="ID",
        help="项目 id；不传时按当前目录在哪个已登记项目里推断（推断不出就报错）",
    )
    parser.add_argument(
        "--pause-file", default=None, metavar="PATH",
        help="暂停标记文件；默认放在工单库旁边（`.data/dispatch-paused`），存在即退出 2 并说明暂停中",
    )
    parser.add_argument("--json", action="store_true", help="输出结构化结果")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    try:  # Windows 控制台默认 GBK，中文一打印就 UnicodeEncodeError
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    try:
        args = parse_args(sys.argv[1:] if argv is None else list(argv))
    except SystemExit as exc:  # --help 走这里，退出码 0；参数错是 2，改成 1 免得被当成没活
        code = int(exc.code or 0)
        return code if code == 0 else EXIT_ERROR

    path = Path(args.db) if args.db else default_ticket_db()
    conn = None
    try:
        conn = read_only(path)
        check_schema(conn, path)
        result = scan(conn, args.project, pause_path=args.pause_file)
    except PlannerError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_ERROR
    except sqlite3.Error as exc:
        print(f"DB_UNREADABLE：读库失败（{exc}）", file=sys.stderr)
        return EXIT_ERROR
    finally:
        if conn is not None:
            conn.close()

    if args.json:
        print(render_json(result))
    else:
        print(result["human"])
    return exit_code(result["action"])


if __name__ == "__main__":
    sys.exit(main())
