#!/usr/bin/env python
"""悬空扫描：我在等你一句话，而你并不知道。

为什么要有这个脚本：工单体系管得住「有单在跑」的会话，管不住主任务。主任务里
最常见的一种悬空是——我抛出一个问题、一张提问卡，然后这一轮结束；主人没看见，
会话就静静躺在那里几小时。这件事以前只能靠人翻会话列表发现，或者靠巡检碰运气。

判据只有一条：**最后一个说话的人是谁**。

- 末条是我、且是在问（问句或提问卡），之后没有主人说话 → 我在等 → 等待时长
  达到 `--wait-minutes`（默认 30）记 `WAIT`，达到 `--stalled-minutes`（默认 120）
  另标 `STALLED`。
- 末条是我、但不是问句 → 这一轮收口了，`OK`，不报；**例外**：这个会话用
  `send_to_session` 把活派给下游后还在等对方回话/回执，超过阈值仍无入站回话且
  对应运行时台账交付未核验通过时，报 `reason=waiting_downstream`，写明在等谁与
  等待时长（见 `judge_downstream`）。
- 末条是主人、之后没有我的话 → 我该动了没动，记 `OWNER_SPOKE_NO_REPLY`，
  与上面同样按等待时长分级、同样计入 WAIT。
- 末条是别的会话 `send_to_session` 打进来的消息 → **不算主人答复**，不看它，
  继续往前找到真正的最后一句人话再判。

主人 vs 同伴的判法：把 `messages.agent_meta` 当 JSON 解出来，**只看顶部键**。
顶部有 `origin` 或 `agent-request` 的是别的会话打进来的（协调会话派单、同伴回执），
判同伴、不算答复；顶部没有这两个键而有 `sourceDevice` 的才是主人说的；其余（空、
`{}`、解不开的老数据）当未知，按「不是主人答复」处理。

**不能用子串包含判**（以前就是 `'"sourceDevice"' in raw`）。消息的正文也装在这份
元数据里，正文提到同名键就能把它骗到：`a7e4ca66` 里主人手打的那条，顶部只有
`sourceDevice`，正文里却出现了 `agent-request` 字样，子串判会把它算成同伴说的——
主人的话被当成别人代发的，方向正好相反。顶部键优先于正文内容。

单子 vs 主任务：`attempts.session_id`、`attempts.coordinator_session_id` 与
`reviews.reviewer_session_id` 三者的并集里的会话算「单子侧」。验收会话两个尝试字
段都不占，不并进来就会落进「没绑过工单的 = 主任务」那个桶，于是验收完了、单也关
了的一条会话照样能把闸门永久点亮。绑在**仍在跑**的尝试上的会话不报——那种沉默归工单流程管，
报进来只会淹没真正没人管的主任务；绑在已终结尝试上、但工单还没关的会话照报，
kind 记 `ticket_side`，因为那时它已经退回成一条普通会话了。

两类历史默认不报（`--include-history` 才列出来，标 `HISTORICAL`，且**都不计入
退出码**）：

- `closed_ticket`：绑的工单状态已是 `done` / `cancelled`。那种会话早已交差，
  末条问句没人回也不再需要谁去管。
- `stale_window`：等待时长超过 `--since-hours`（默认 24 小时）。算的是**等待时长**
  （末条人话到现在），不是会话创建时间——三天前建、五分钟前刚问的会话仍该报。

**跳过也要打出来。** 末行固定写出「关单历史 N 条」「超窗口 M 条」，即使全部被
跳过、一条都不报也一样。静默丢弃会让闸门看起来永远绿或永远红，两种都不能用。

**定时任务自己开的会话另起一档。** 巡检每 10 分钟新开一个会话、每个都留一句问话，
于是「谁在等我一句话」这个名字下的名单基本是自己的巡检：2026-11-25 实测 22 条
WAIT 里 21 条是定时会话，真正在等人的那条要人从噪音里挑。判据是库里的
`sessions.source`（值 `'scheduler'`），**不是标题前缀**——标题可以改，source 不能。
定时会话仍要可见（它们卡住也是问题），所以它们单独列在 `SCHEDULED` 段、单独计数，
只是不计入 `summary["wait"]`、不进退出码。`--json` 里是两个数组（`waiting` /
`scheduled`），两个长度相加等于 `summary["total_wait"]`。

只读：会话库照 `tools/session_roster.py` 的写法用 `mode=ro` 加 `PRAGMA query_only=ON`
打开，一行都不写；工单库同样只读；运行时台账目录（可用 `--packs-dir` 指定）也只读扫描。
缺库是错误（`DB_NOT_FOUND`），不是「没有悬空」。

    python tools/idle_watch.py                       # 人读：WAIT 段 + SCHEDULED 段 + 末行合计
    python tools/idle_watch.py --json                # 结构化结果
    python tools/idle_watch.py --wait-minutes 60     # 换阈值
    python tools/idle_watch.py --since-hours 72      # 换历史窗口（默认 24）
    python tools/idle_watch.py --include-history     # 连关单/超窗口的一并列出
    python tools/idle_watch.py --workdir D:/x --workdir D:/y
    python tools/idle_watch.py --sessions-db <cindy 库> --db <工单库>

退出码：0 = 没有 WAIT；1 = 有 WAIT；2 = 参数或库有问题（原因写 stderr，
缺库打印 `DB_NOT_FOUND`）。缺席与「没有悬空」必须分开，否则这个工具白做。
定时会话那一档只算「看得见的噪音」，不参与退出码：只剩它们时退出码是 0。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

import dispatch_ledger

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / ".data" / "task-center.sqlite3"
DEFAULT_WORKDIRS = ("{{WORKSPACE}}", "D:/cindy-harmony-app")

# 问句识别：末尾的问号，或收尾段里的「我在等你表态」说法。
# 判据看收尾语义，不把长总结正文中的「待你补的素材」等陈述当问句：
# 只在末尾两段（收尾段，兼容问句后附记录路径）查 mark/表态说法；
# 「待你」也不做裸子串，只认「待你确认/待你回复」这类等待表态搭配。
# 放成模块常量，测试能直接打到（不靠复述一份正则）。
QUESTION_MARKS = ("？", "?")
QUESTION_MARKERS = (
    "要不要",
    "等你",
    "你定",
    "你说一句",
    "回我一句",
    "回一句",
    "需要你",
    "你说了算",
)
# 「待你」只认等待用户表态的动词搭配，不认「待你补的素材」「待你补充的截图」
# 这种名词性陈述（85b1fba2 的早间总结曾被裸「待你」子串误判为问句）。
WAIT_PHRASE_PATTERNS = (
    re.compile(r"待你\s*(?:回复|回覆|答复|确认|决定|定夺|表态|拍板|说一声|回一声|给个话)"),
)

# 参与「最后一句人话」判定的角色。thinking / tool_use / tool_result 是过程，
# 不是人话：只看它们会把我自己干活时的中间叙述当成末条。
CONVERSATIONAL_ROLES = ("assistant", "user", "ask_user")
ASSISTANT_SIDE_ROLES = ("assistant", "ask_user")

# 尝试还活着 = 这张单的沉默归工单流程管，不在这里报。
ACTIVE_ATTEMPT_STATES = ("dispatching", "running", "submitted", "blocked")

# 会话是谁开的：库里 `sessions.source` 取这个值的就是定时任务自己开的会话。
# 判据只认这一列，不认标题前缀（`[Schedule] ...` 只是现场观察，标题改得动）。
SCHEDULER_SOURCE = "scheduler"

WAIT = "WAIT"
SCHEDULED = "SCHEDULED"
STALLED = "STALLED"
OWNER_SPOKE_NO_REPLY = "OWNER_SPOKE_NO_REPLY"
WAITING_DOWNSTREAM = "waiting_downstream"
MAIN_TASK = "main_task"
TICKET_SIDE = "ticket_side"
HISTORICAL = "HISTORICAL"

# 工单已经关了：绑在它上面的会话不再需要谁去回，默认不报。
CLOSED_TICKET_STATES = ("done", "cancelled")

# 两类历史的标签：末行按这两个名字分开数条数。
HISTORY_CLOSED = "closed_ticket"
HISTORY_STALE = "stale_window"

# 默认历史窗口（小时）：比这更久的等待标 HISTORICAL。算的是等待时长，不是会话创建时间。
DEFAULT_SINCE_HOURS = 24.0

# 一次只看最后几条人话就够了：末条、以及它前面那几条同伴消息。
TAIL_MESSAGES = 5


class WatchError(RuntimeError):
    """查不出结论时的唯一异常：带一句人能读的原因，由 main 打到 stderr。"""


# ---------------------------------------------------------------- 时间与文本


def now_ms() -> int:
    return int(time.time() * 1000)


def as_millis(value) -> int:
    """库里的时间戳统一成毫秒。

    现场是毫秒整数；万一哪天换成秒，`10**11` 这条界线能把 2026 年以前的时间
    分出来，不至于把 195 分钟算成 195 毫秒。
    """
    number = int(value or 0)
    if number and number < 10**11:
        number *= 1000
    return number


def message_text(raw) -> str:
    """`messages.content` 是 JSON 字符串：dict 取 `text`，普通字符串直接用。"""
    if raw is None:
        return ""
    text = raw if isinstance(raw, str) else str(raw)
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return text
    if isinstance(parsed, dict):
        for key in ("text", "content", "message"):
            value = parsed.get(key)
            if isinstance(value, str):
                return value
        return ""
    if isinstance(parsed, str):
        return parsed
    return text


def closing_segment(text: str) -> str:
    """取收尾段：最后一个空行之后的两段（兼容问句后附记录路径）。

    长总结的正文段落（例如「待你补的素材」）不参与问句/等待表态判定；
    超过两段时只保留末尾两段，正文陈述不会因为某个词把完成总结误判成问句。
    """
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    if not paragraphs:
        return ""
    return "\n\n".join(paragraphs[-2:])


def is_question(text: str) -> bool:
    """末条是不是在问：问句/等待表态看收尾语义，正文陈述不算。"""
    stripped = (text or "").strip()
    if not stripped:
        return False
    closing = closing_segment(stripped)
    # 问号收句（含问句后附记录路径时问号在收尾段前一段末尾）优先。
    if re.search(r"[?？]\s*(?:\n|$)", closing):
        return True
    if closing.endswith(QUESTION_MARKS):
        return True
    if any(marker in closing for marker in QUESTION_MARKERS):
        return True
    return any(pattern.search(closing) for pattern in WAIT_PHRASE_PATTERNS)


def is_scheduled_source(value) -> bool:
    """这条会话是不是定时任务自己开的：判据是 `sessions.source`，不是标题前缀。

    本机实测 `source` 的取值：`desktop` / `scheduler` / `bot` / `feishu` /
    `learn` / `side-chat`。只有 `scheduler` 是定时任务开的；拿
    `title.startswith("[Schedule]")` 判会随标题一起飘，标题能改，这一列不能。
    大小写与两侧空白归一，其余一律当非定时。
    """
    return str(value or "").strip().casefold() == SCHEDULER_SOURCE


def meta_kind(agent_meta) -> str:
    """一条 user 消息是谁说的：`owner` / `peer` / `unknown`。

    把元数据当 JSON 解出来，**只看顶部键**：

    - 顶部有 `origin` 或 `agent-request` → `peer`（别的会话打进来的：协调会话派
      单、同伴回执），两者与 `sourceDevice` 同时出现时也以它为准；
    - 否则顶部有 `sourceDevice` → `owner`（主人本人）；
    - 其余（空串、`{}`、解不开的、不是对象的）→ `unknown`，按「不是主人答复」
      处理——宁可多报一次悬空，也不要把它当成已回。

    **不用子串包含判**（以前是 `'"sourceDevice"' in raw`）。消息的正文也装在这份
    元数据里，正文提到同名键就能骗到它：`a7e4ca66` 里主人手打的那条顶部只有
    `sourceDevice`、正文里出现了 `agent-request` 字样，子串判会判成 `peer`，把
    主人的话当成同伴说的。只看顶部键，正文写什么都不影响结论。
    """
    raw = agent_meta or ""
    if not isinstance(raw, str):
        raw = str(raw)
    if not raw.strip():
        return "unknown"
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return "unknown"
    if not isinstance(parsed, dict):
        return "unknown"
    if "origin" in parsed or "agent-request" in parsed:
        return "peer"
    if "sourceDevice" in parsed:
        return "owner"
    return "unknown"


# ---------------------------------------------------------------- 库


def read_only(path) -> sqlite3.Connection:
    """只读打开：`mode=ro` + `PRAGMA query_only`，与 session_roster 同一写法。"""
    # `as_uri()` 不接相对路径：给了相对的 --db 会抛 ValueError 而不是一句人话。
    path = Path(path).absolute()
    if not path.is_file():
        raise WatchError(f"DB_NOT_FOUND：库不存在：{path}")
    try:
        conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
    except sqlite3.Error as exc:
        raise WatchError(f"DB_NOT_FOUND：打不开库 {path}（{exc}）") from exc
    return conn


def cindy_home() -> Path:
    override = os.environ.get("CINDY_HOME")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "Cindy"
    return Path.home() / "AppData" / "Roaming" / "Cindy"


def default_sessions_db(home: Path | None = None) -> Path | None:
    """默认会话库：`cindy-*.db` 里 mtime 最新的那个（排除备份与 WAL/SHM）。"""
    home = Path(home) if home else cindy_home()
    if not home.is_dir():
        return None
    candidates = []
    for path in home.glob("cindy-*.db"):
        name = path.name.lower()
        if ".bak" in name or name.endswith("-shm") or name.endswith("-wal"):
            continue
        if not path.is_file():
            continue
        candidates.append(path)
    if not candidates:
        return None
    return max(candidates, key=lambda item: item.stat().st_mtime)


def ticket_states(conn: sqlite3.Connection) -> dict[str, str]:
    """工单号 → 工单状态。

    `tickets` 表不在（老库、只造 attempts 的夹具）就返回空：这时状态算「未知」，
    按未关单处理——宁可多报一次悬空，也不要把一条真悬空当成历史静默丢掉。
    """
    table = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='tickets'"
    ).fetchone()
    if table is None:
        return {}
    try:
        rows = conn.execute("SELECT id, state FROM tickets").fetchall()
    except sqlite3.Error:
        return {}
    return {row["id"]: (row["state"] or "") for row in rows}


def bound_sessions(conn: sqlite3.Connection) -> dict[str, dict]:
    """会话标识 → {"alive": 是否仍绑在活着的尝试上, "closed": 是否只绑在已关的单上}。

    三个来源的并集：执行会话（`session_id`）、协调会话（`coordinator_session_id`）
    与验收会话（`reviews.reviewer_session_id`）。同一条会话可能出现在多条尝试上，
    只要有一条还活着就算活着。

    验收会话只按工单状态判关单、不看尝试是否活着：它不是执行会话，它的沉默本来
    就不归工单流程管——工单还在 `awaiting_review` / `rework` 时，验收会话等人的那
    句照样要报。并进来之后，「绑单已 done / cancelled 默认不报」这条规则自动盖到
    它身上，不用另写一套静音逻辑。

    `closed` 取「这条会话所有能查到状态的工单都已关单」：一条会话同时挂在一张
    已关单和一张状态未知的单上时，它仍然算没关——那种沉默还是要人看。
    """
    table = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='attempts'"
    ).fetchone()
    if table is None:
        raise WatchError("SCHEMA_MISMATCH：工单库里没有 attempts 表，无法区分单子与主任务")
    columns = {row[1] for row in conn.execute("PRAGMA table_info(attempts)")}
    states = ticket_states(conn)
    select = "SELECT session_id, coordinator_session_id, state"
    select += ", ticket_id FROM attempts" if "ticket_id" in columns else \
        ", NULL AS ticket_id FROM attempts"
    marks: dict[str, dict] = {}
    try:
        rows = conn.execute(select).fetchall()
    except sqlite3.Error as exc:
        raise WatchError(f"SCHEMA_MISMATCH：读不了 attempts 表（{exc}）") from exc
    for row in rows:
        alive = (row["state"] or "") in ACTIVE_ATTEMPT_STATES
        state = states.get(row["ticket_id"]) if row["ticket_id"] else None
        for key in ("session_id", "coordinator_session_id"):
            value = row[key]
            if not value:
                continue
            mark = marks.setdefault(value, {"alive": False, "states": []})
            mark["alive"] = mark["alive"] or alive
            if state:
                mark["states"].append(state)
    for row in reviewer_attempts(conn, columns):
        state = states.get(row["ticket_id"]) if row["ticket_id"] else None
        mark = marks.setdefault(
            row["reviewer_session_id"], {"alive": False, "states": []}
        )
        if state:
            mark["states"].append(state)
    return {
        key: {
            "alive": mark["alive"],
            "closed": bool(mark["states"])
            and all(state in CLOSED_TICKET_STATES for state in mark["states"]),
        }
        for key, mark in marks.items()
    }


def reviewer_attempts(conn: sqlite3.Connection, attempt_columns) -> list[sqlite3.Row]:
    """验收会话 → 它验的那张单的工单号。

    挂法：`reviews.reviewer_session_id` → `reviews.submission_id` = `submissions.id`
    → `submissions.attempt_id` = `attempts.id` → `attempts.ticket_id` → `tickets.state`。
    验收会话既不是执行会话也不是协调会话，不并进单子侧就会被当成主任务。

    缺 `reviews` / `submissions` 表（老库、只造 attempts 的夹具）就没有这一路来源，
    返回空数组；`attempts` 没有 `ticket_id` 列时同样拿不到工单号，两种都按「状态
    未知」处理——默认不报历史，也不把一条真悬空静默丢掉。
    """
    names = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"reviews", "submissions"}.issubset(names):
        return []
    ticket_column = "a.ticket_id" if "ticket_id" in attempt_columns else \
        "NULL AS ticket_id"
    try:
        return conn.execute(
            "SELECT r.reviewer_session_id AS reviewer_session_id,"
            f" {ticket_column}"
            " FROM reviews r"
            " JOIN submissions s ON s.id = r.submission_id"
            " JOIN attempts a ON a.id = s.attempt_id"
        ).fetchall()
    except sqlite3.Error:
        return []


def normalize_workdir(value) -> str:
    """路径比较口径：反斜杠归一、去尾斜杠、大小写不分（Windows）。"""

    text = str(value or "").strip().replace("\\", "/").rstrip("/")
    return text.casefold()


def scanned_sessions(conn: sqlite3.Connection, workdirs) -> list[sqlite3.Row]:
    """扫一遍会话表，返回要看的行（含 `source`：定时那一档按它判）。

    `source` 取不到（老库、只造了几列的夹具）就补一个 `NULL AS source`：那一列
    不存在时不能把整个扫描当成 SCHEMA_MISMATCH，否则工具在旧库上直接用不了。
    取不到时全部按非定时处理——宁可多报一次，也不要默默把一条真悬空当噪音。
    """
    wanted = {normalize_workdir(item) for item in workdirs}
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
        source_column = "source" if "source" in columns else "NULL AS source"
        rows = conn.execute(
            "SELECT id, title, working_dir, status, hidden_at,"
            f" {source_column}"
            " FROM sessions"
            " WHERE hidden_at IS NULL AND (status IS NULL OR status != 'archived')"
        ).fetchall()
    except sqlite3.Error as exc:
        raise WatchError(f"SCHEMA_MISMATCH：读不了 sessions 表（{exc}）") from exc
    return [row for row in rows if normalize_workdir(row["working_dir"]) in wanted]


def tail_messages(conn: sqlite3.Connection, session_id: str) -> list[sqlite3.Row]:
    placeholders = ",".join("?" for _ in CONVERSATIONAL_ROLES)
    try:
        return conn.execute(
            "SELECT role, content, created_at, agent_meta, rewind_at"
            " FROM messages"
            f" WHERE session_id=? AND rewind_at IS NULL AND role IN ({placeholders})"
            " ORDER BY created_at DESC, rowid DESC"
            f" LIMIT {TAIL_MESSAGES}",
            (session_id, *CONVERSATIONAL_ROLES),
        ).fetchall()
    except sqlite3.Error as exc:
        raise WatchError(f"SCHEMA_MISMATCH：读不了 messages 表（{exc}）") from exc


def _message_columns(conn: sqlite3.Connection) -> set[str]:
    try:
        return {row[1] for row in conn.execute("PRAGMA table_info(messages)")}
    except sqlite3.Error:
        return set()


def _rewind_clause(columns) -> str:
    return " AND rewind_at IS NULL" if "rewind_at" in columns else ""


def dispatch_events(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    """会话里最近的 `send_to_session` tool_use 派发记录（只读）。

    数据源是会话库 `messages` 表的 `role='tool_use'`：`content` 是 JSON，含
    `toolName` 与 `input`。支持 `mcp:cindy_helper:call_tool` 的
    `{name: 'send_to_session', args: {...}}` 形态与直接 toolName 形态。
    """
    columns = _message_columns(conn)
    if not columns:
        return []
    try:
        rows = conn.execute(
            "SELECT id, content, created_at FROM messages"
            " WHERE session_id=? AND role='tool_use'"
            + _rewind_clause(columns)
            + " ORDER BY created_at DESC, rowid DESC",
            (session_id,),
        ).fetchall()
    except sqlite3.Error:
        return []
    events = []
    for row in rows:
        try:
            parsed = json.loads(row["content"] or "")
        except (TypeError, ValueError):
            continue
        if not isinstance(parsed, dict):
            continue
        tool_name = str(parsed.get("toolName") or "")
        payload = parsed.get("input") if isinstance(parsed.get("input"), dict) else {}
        is_send = tool_name == "send_to_session" or tool_name.endswith(":send_to_session")
        if not is_send and payload.get("name") == "send_to_session":
            is_send = True
        if not is_send:
            continue
        args = payload.get("args") if isinstance(payload.get("args"), dict) else payload
        target = args.get("target_session_id") or args.get("targetSessionId")
        tool_use_id = parsed.get("toolUseId") or parsed.get("tool_use_id")
        if not target and tool_use_id:
            target = dispatched_target_from_result(conn, session_id, tool_use_id, columns)
        message = args.get("message") or ""
        slug = None
        if isinstance(message, str):
            found = dispatch_ledger.DISPATCH_SLUG_RE.search(message) or \
                dispatch_ledger.PACK_SLUG_RE.search(message)
            if found:
                slug = found.group(1)
        events.append({
            "message_id": row["id"],
            "created_at": as_millis(row["created_at"]),
            "target_session_id": target,
            "slug": slug,
            "tool_use_id": tool_use_id,
            "message": message if isinstance(message, str) else "",
        })
    return events


def dispatched_target_from_result(conn, session_id, tool_use_id, columns):
    """create 模式的 send_to_session 在 tool_result 里返回新建会话 id。"""
    if "tool_use_id" not in columns:
        return None
    try:
        rows = conn.execute(
            "SELECT content FROM messages"
            " WHERE session_id=? AND role='tool_result' AND tool_use_id=?"
            + _rewind_clause(columns)
            + " ORDER BY created_at DESC, rowid DESC LIMIT 3",
            (session_id, tool_use_id),
        ).fetchall()
    except sqlite3.Error:
        return None
    for row in rows:
        try:
            parsed = json.loads(row["content"] or "")
        except (TypeError, ValueError):
            continue
        if not isinstance(parsed, dict):
            continue
        for key in ("target_session_id", "session_id", "sessionId", "created_session_id"):
            value = parsed.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def answered_after(conn: sqlite3.Connection, session_id: str, at_ms: int) -> bool:
    """派发之后有没有对方/主人的入站 user 消息（回话或新指令都算已恢复对话）。"""
    columns = _message_columns(conn)
    if not columns:
        return False
    try:
        row = conn.execute(
            "SELECT 1 FROM messages WHERE session_id=? AND role='user'"
            + _rewind_clause(columns)
            + " AND created_at>? LIMIT 1",
            (session_id, at_ms),
        ).fetchone()
    except sqlite3.Error:
        return False
    return row is not None


def latest_open_dispatch(conn: sqlite3.Connection, session_id: str, at_ms: int):
    """最近一次仍未收到入站回复的派发；最新派发已回话则不再判等下游。"""
    events = dispatch_events(conn, session_id)
    for event in events:
        if event["created_at"] > at_ms:
            continue
        if answered_after(conn, session_id, event["created_at"]):
            return None
        return event
    return None


RECEIPT_PATTERNS = (
    re.compile(r"(?:^|\n)\s*[A-Za-z]{2,}-\d+\s*/\s*状态"),
    re.compile(r"状态\s*(?:为|是|[:：])?\s*(?:awaiting_review|rework|done|rejected|running|blocked|submitted|accepted)", re.I),
    re.compile(r"submission_id\s*[=：:]", re.I),
    re.compile(r"head_sha\s*[=：:]", re.I),
    re.compile(r"review(?:_id|\s+id)?\s*[=：:]?\s*[0-9a-fA-F]{8,}", re.I),
    re.compile(r"(?:^|\n)\s*结论\s*[:：]"),
)
CONCLUSION_PATTERNS = RECEIPT_PATTERNS + (
    re.compile(r"(?:^|\n)\s*(?:提交完毕|验收完成|已完成|已处理|已答复|结案|收口)"),
    re.compile(r"提交完毕|验收完成|已处理完毕"),
)


def is_directed_session_target(target) -> bool:
    """send_to_session 的派发对象应是会话 id 或 <device>::<sessionId>。

    `cindy://session/...` 链接或带 `?device=` 的分享链接不是合法目标会话 id，
    这一类不算「派给下游」。
    """
    if not target:
        return False
    text = str(target).strip()
    if not text:
        return False
    low = text.lower()
    if low.startswith(("http://", "https://", "cindy://")):
        return False
    if "?device=" in low or "~~~~~~~~~~" in text:
        return False
    if "/" in text or "?" in text or " " in text:
        return False
    return True


def message_is_receipt_format(message: str) -> bool:
    return any(pattern.search(message or "") for pattern in RECEIPT_PATTERNS)


def message_is_conclusion_format(message: str) -> bool:
    return any(pattern.search(message or "") for pattern in CONCLUSION_PATTERNS)


def same_session_target(target, session_id) -> bool:
    if not target or not session_id:
        return False
    target_text = str(target).strip()
    wanted = str(session_id).strip()
    if target_text == wanted:
        return True
    if "::" in target_text and target_text.rsplit("::", 1)[-1] == wanted:
        return True
    return wanted in target_text


def authority_sessions(ticket_conn: sqlite3.Connection, session_id: str) -> set[str]:
    """这笔会话的 owner / 协调 / 请求方（给它们发的是回执或确认，不是派下游）。"""
    names = {row[0] for row in ticket_conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    result: set[str] = set()
    if "attempts" not in names:
        return result
    attempt_cols = {row[1] for row in ticket_conn.execute("PRAGMA table_info(attempts)")}
    ticket_cols = ({row[1] for row in ticket_conn.execute("PRAGMA table_info(tickets)")}
                   if "tickets" in names else set())
    ticket_ids = set()
    try:
        rows = ticket_conn.execute(
            "SELECT ticket_id, coordinator_session_id FROM attempts WHERE session_id=?",
            (session_id,),
        ).fetchall()
        for row in rows:
            if row["ticket_id"]:
                ticket_ids.add(row["ticket_id"])
            if row["coordinator_session_id"]:
                result.add(row["coordinator_session_id"])
        if {"reviews", "submissions"}.issubset(names):
            rows = ticket_conn.execute(
                "SELECT a.ticket_id AS ticket_id, a.coordinator_session_id AS coordinator"
                " FROM reviews r JOIN submissions s ON s.id = r.submission_id"
                " JOIN attempts a ON a.id = s.attempt_id"
                " WHERE r.reviewer_session_id=?",
                (session_id,),
            ).fetchall()
            for row in rows:
                if row["ticket_id"]:
                    ticket_ids.add(row["ticket_id"])
                if row["coordinator"]:
                    result.add(row["coordinator"])
        if "tickets" in names and ticket_ids:
            select_cols = ["owner_session_id"]
            if "requester_session_id" in ticket_cols:
                select_cols.append("requester_session_id")
            placeholders = ",".join("?" for _ in ticket_ids)
            rows = ticket_conn.execute(
                f"SELECT {', '.join(select_cols)} FROM tickets"
                f" WHERE id IN ({placeholders})",
                tuple(ticket_ids),
            ).fetchall()
            for row in rows:
                for col in select_cols:
                    if row[col]:
                        result.add(row[col])
    except sqlite3.Error:
        return result
    return result


def last_inbound_peer_sender(conn: sqlite3.Connection, session_id: str, before_ms: int):
    """派发前最近一条入站同伴消息的发送方：回给对方不算派下游。"""
    columns = _message_columns(conn)
    if not columns:
        return None
    try:
        rows = conn.execute(
            "SELECT content, agent_meta, created_at FROM messages"
            " WHERE session_id=? AND role='user'"
            + _rewind_clause(columns)
            + " ORDER BY created_at DESC, rowid DESC LIMIT 20",
            (session_id,),
        ).fetchall()
    except sqlite3.Error:
        return None
    for row in rows:
        if as_millis(row["created_at"]) >= before_ms:
            continue
        raw = row["agent_meta"] or ""
        try:
            meta = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            continue
        if not isinstance(meta, dict):
            continue
        origin = meta.get("origin")
        if isinstance(origin, dict):
            sender = origin.get("senderSessionId") or origin.get("sessionId")
            if isinstance(sender, str) and sender.strip():
                return sender.strip()
        request = meta.get("agent-request")
        if isinstance(request, dict):
            sender = request.get("senderSessionId") or request.get("sessionId")
            if isinstance(sender, str) and sender.strip():
                return sender.strip()
        if "origin" in meta or "agent-request" in meta:
            return None
        if "sourceDevice" in meta:
            return None
    return None


def dispatch_is_receipt_or_notification(dispatch: dict) -> bool:
    """按消息格式判回执/通知，不靠正文里出现「回执」等裸关键词。

    工作区派单规矩本身就要求「完成后发回执」；单看这个词会把真派任务误排除。
    """
    message = dispatch.get("message") or ""
    if not message:
        return False
    if "主持直发派发包：" in message or "派发包落点：" in message:
        return False
    return message_is_receipt_format(message)


def assistant_closing_after(tail: list[sqlite3.Row], dispatch_at: int) -> bool:
    """看派发后末条助手消息：只有命中结构化结案/状态回执格式才算已收口。

    不要求末条必须命中一份固定等待词表：没命中结案格式的（包括
    「已安排下游制作会话处理」这种自然表述）仍按等下游继续判。
    """
    text = ""
    latest = -1
    for item in tail:
        if item["role"] != "assistant":
            continue
        at = as_millis(item["created_at"])
        if at < dispatch_at:
            continue
        if at >= latest:
            latest = at
            text = message_text(item["content"])
    if not text.strip():
        return False
    return message_is_conclusion_format(text)


def dispatch_qualifies_for_wait(dispatch: dict, tail: list[sqlite3.Row],
                                session_id: str, sessions_conn: sqlite3.Connection,
                                ticket_conn: sqlite3.Connection) -> bool:
    """按派发对象与会话关系判是否真正派给下游；回执/确认/结案不报。"""
    target = dispatch.get("target_session_id")
    if not is_directed_session_target(target):
        return False
    authorities = authority_sessions(ticket_conn, session_id)
    if any(same_session_target(target, item) for item in authorities):
        return False
    peer_sender = last_inbound_peer_sender(
        sessions_conn, session_id, dispatch.get("created_at", 0))
    if peer_sender and same_session_target(target, peer_sender):
        return False
    if dispatch_is_receipt_or_notification(dispatch):
        return False
    if assistant_closing_after(tail, dispatch.get("created_at", 0)):
        return False
    return True


def _dispatch_matches_ledger(dispatch: dict, record: dict, session_id: str) -> bool:
    slug = dispatch.get("slug")
    if slug and record.get("slug") == slug:
        return True
    target = str(dispatch.get("target_session_id") or "")
    if target and record.get("target_session_id") == target:
        return True
    if record.get("session_id") == session_id:
        try:
            delta = dispatch["created_at"] - int(record.get("dispatched_at_ms") or 0)
        except (TypeError, ValueError):
            return False
        if -5 * 60000 <= delta <= dispatch_ledger.RECEIPT_MATCH_WINDOW_MS:
            return True
    return False


def delivery_verified_for_dispatch(dispatch: dict, session_id: str,
                                   ledger_records: list[dict], verify_cache: dict) -> bool:
    """对应运行时台账里的交付落点已核验通过：等下游已恢复，不报悬空。"""
    for record in ledger_records:
        if not _dispatch_matches_ledger(dispatch, record, session_id):
            continue
        key = record.get("_path") or record.get("slug")
        if key not in verify_cache:
            verify_cache[key] = dispatch_ledger.verify_record(record)
        if verify_cache[key].get("ok"):
            return True
    return False


# ---------------------------------------------------------------- 判定


def judge(tail: list[sqlite3.Row], at_ms: int, wait_minutes: float, stalled_minutes: float):
    """看一个会话的最后几条人话，返回记录或 None。

    「不是主人说的话」不算答复：从末尾往前跳过连续的同伴/未知 user 消息，
    停在第一条真正算数的人话上。
    """
    index = 0
    while index < len(tail) and tail[index]["role"] == "user":
        if meta_kind(tail[index]["agent_meta"]) == "owner":
            break
        index += 1
    if index >= len(tail):
        return None
    last = tail[index]
    role = last["role"]
    at = as_millis(last["created_at"])
    minutes = round(max(0.0, (at_ms - at) / 60000.0), 1)

    if role == "ask_user":
        reason = "ask_card"
    elif role == "assistant":
        if not is_question(message_text(last["content"])):
            return None  # 末条是我、但不是问句：这一轮收口了
        reason = "assistant_question"
    else:  # 主人说了话，之后没有我
        reason = "owner_no_reply"

    if minutes < wait_minutes:
        return None
    return {
        "message_at": at,
        "waiting_minutes": minutes,
        "reason": reason,
        "stalled": minutes >= stalled_minutes,
    }


def judge_downstream(dispatch: dict, tail: list[sqlite3.Row], at_ms: int,
                     wait_minutes: float, stalled_minutes: float):
    """派给下游后一直没回话/没回执：末条不是问句也报等下游。"""
    dispatch_at = int(dispatch.get("created_at") or 0)
    assistant_at = 0
    for item in tail:
        if item["role"] == "assistant":
            assistant_at = max(assistant_at, as_millis(item["created_at"]))
    wait_from = max(dispatch_at, assistant_at) if assistant_at else dispatch_at
    minutes = round(max(0.0, (at_ms - wait_from) / 60000.0), 1)
    if minutes < wait_minutes:
        return None
    target = dispatch.get("target_session_id") or "下游会话"
    return {
        "message_at": wait_from,
        "waiting_minutes": minutes,
        "reason": WAITING_DOWNSTREAM,
        "stalled": minutes >= stalled_minutes,
        "waiting_for": target,
        "dispatch_at": dispatch_at,
        "dispatch_message_id": dispatch.get("message_id"),
        "dispatch_slug": dispatch.get("slug"),
    }


def scan(sessions_conn: sqlite3.Connection, ticket_conn: sqlite3.Connection,
         workdirs, wait_minutes: float = 30, stalled_minutes: float = 120,
         at_ms: int | None = None, since_hours: float = DEFAULT_SINCE_HOURS,
         include_history: bool = False, packs_dir=None) -> dict:
    """扫一遍，返回结构化结果（人读输出与 --json 都从这里出）。

    `summary["wait"]` 只数**进了退出码**的条目，且只数非定时会话。历史条目
    （关单历史、超窗口）无论 `include_history` 打不打出来，都只进
    `summary["historical"]` 与两个 `skipped_*` 计数，不进 `wait`——否则
    `--include-history` 会让闸门重新变红。

    定时任务开的会话（`sessions.source == 'scheduler'`）另进 `scheduled` 数组与
    `summary["scheduled"]`，**不进** `wait`、不进退出码。它们不套历史两档：定时
    会话本身就是噪音，套上超窗口会让计数与屏幕上看到的行对不上。两个数组的长度
    相加就是 `summary["total_wait"]`（这次扫出的 WAIT 总数）。
    """
    at_ms = now_ms() if at_ms is None else int(at_ms)
    bound = bound_sessions(ticket_conn)
    packs_path = Path(packs_dir) if packs_dir else dispatch_ledger.default_packs_dir()
    ledger_records, _legacy, _errors = dispatch_ledger.load_ledgers(packs_path)
    verify_cache = {}
    window_minutes = max(0.0, float(since_hours)) * 60.0
    records = []
    scheduled_records = []
    skipped_active = 0
    skipped_closed = 0
    skipped_stale = 0
    scanned = 0

    for row in scanned_sessions(sessions_conn, workdirs):
        scanned += 1
        session_id = row["id"]
        mark = bound.get(session_id) or {}
        if mark.get("alive"):
            skipped_active += 1  # 单子还在跑：它的沉默归工单流程
            continue
        tail = tail_messages(sessions_conn, session_id)
        scheduled = is_scheduled_source(row["source"])
        verdict = judge(tail, at_ms, wait_minutes, stalled_minutes) if tail else None
        if verdict is None and not scheduled:
            dispatch = latest_open_dispatch(sessions_conn, session_id, at_ms)
            if (dispatch is not None
                    and dispatch_qualifies_for_wait(
                        dispatch, tail, session_id, sessions_conn, ticket_conn)
                    and not delivery_verified_for_dispatch(
                        dispatch, session_id, ledger_records, verify_cache)):
                verdict = judge_downstream(dispatch, tail, at_ms,
                                           wait_minutes, stalled_minutes)
        if verdict is None:
            continue
        history_kind = None
        if not scheduled:
            if mark.get("closed"):
                history_kind = HISTORY_CLOSED  # 单已关：这条沉默不再需要人回
                skipped_closed += 1
            elif verdict["waiting_minutes"] > window_minutes:
                history_kind = HISTORY_STALE  # 等太久了：先当成账，不再当成待办
                skipped_stale += 1
        verdict["historical"] = history_kind is not None
        verdict["history_kind"] = history_kind
        verdict["scheduled"] = scheduled
        verdict["session_id"] = session_id
        verdict["title"] = row["title"] or ""
        verdict["kind"] = TICKET_SIDE if session_id in bound else MAIN_TASK
        if scheduled:
            # 定时会话仍要可见（它们卡住了也是问题），只是另起一档、单独计数。
            scheduled_records.append(verdict)
            continue
        if verdict["historical"] and not include_history:
            continue
        records.append(verdict)

    records.sort(key=lambda item: (-item["waiting_minutes"], item["session_id"]))
    scheduled_records.sort(
        key=lambda item: (-item["waiting_minutes"], item["session_id"])
    )
    waiting = [item for item in records]
    actionable = [item for item in records if not item["historical"]]
    return {
        "generated_at": datetime.datetime.fromtimestamp(
            at_ms / 1000, tz=datetime.timezone.utc
        ).isoformat(),
        "workdirs": list(workdirs),
        "wait_minutes": wait_minutes,
        "stalled_minutes": stalled_minutes,
        "since_hours": since_hours,
        "include_history": include_history,
        "scanned": scanned,
        "waiting": waiting,
        "scheduled": scheduled_records,
        "summary": {
            "wait": len(actionable),
            "wait_minutes": sum(1 for item in actionable if item["waiting_minutes"] >= wait_minutes),
            "stalled": sum(1 for item in actionable if item["stalled"]),
            "main_task": sum(1 for item in actionable if item["kind"] == MAIN_TASK),
            "ticket_side": sum(1 for item in actionable if item["kind"] == TICKET_SIDE),
            "waiting_downstream": sum(1 for item in actionable
                                      if item["reason"] == WAITING_DOWNSTREAM),
            "skipped_active_ticket": skipped_active,
            "skipped_closed_ticket": skipped_closed,
            "skipped_stale": skipped_stale,
            "historical": len(records) - len(actionable),
            "scheduled": len(scheduled_records),
            "total_wait": len(records) + len(scheduled_records),
        },
    }


# ---------------------------------------------------------------- 输出


def human_line(item: dict) -> str:
    """`WAIT 195min main_task <36 位 id> <标题> [STALLED] [OWNER_SPOKE_NO_REPLY]`。

    历史条目换成 `HISTORICAL closed_ticket 6000min ...`，定时会话换成
    `SCHEDULED 195min ...`，两者一眼能看出它不进退出码。会话标识原样整段打印：
    截断或拼接的 id 拿去搜是搜不到的。
    """
    if item.get("scheduled"):
        head = SCHEDULED  # 定时任务自己开的会话：单列一档，不进 WAIT 名单
    elif item.get("historical"):
        head = f"{HISTORICAL} {item.get('history_kind') or HISTORY_STALE}"
    elif item["stalled"]:
        head = f"{WAIT} {STALLED}"
    else:
        head = WAIT
    minutes = item["waiting_minutes"]
    minutes_text = f"{int(minutes)}min" if float(minutes).is_integer() else f"{minutes}min"
    fields = [head, minutes_text, item["kind"], item["session_id"], item["title"]]
    if item["reason"] == "owner_no_reply":
        fields.append(OWNER_SPOKE_NO_REPLY)
    elif item["reason"] == "ask_card":
        fields.append("[ASK_CARD]")
    elif item["reason"] == WAITING_DOWNSTREAM:
        fields.append(f"[WAITING_DOWNSTREAM -> {item.get('waiting_for') or '下游会话'}]")
    return " ".join(fields).rstrip()


def summary_line(result: dict) -> str:
    summary = result["summary"]
    wait = result["wait_minutes"]
    stalled = result["stalled_minutes"]
    wait_text = f"{int(wait)}" if float(wait).is_integer() else f"{wait}"
    stalled_text = f"{int(stalled)}" if float(stalled).is_integer() else f"{stalled}"
    line = (
        f"合计：扫描 {result['scanned']} 个会话；WAIT {summary['wait']} 条"
        f"（≥{wait_text} 分钟 {summary['wait_minutes']} 条，"
        f"≥{stalled_text} 分钟 {summary['stalled']} 条）；"
        f"主任务 {summary['main_task']} 条，单子侧 {summary['ticket_side']} 条；"
        + (f"等下游 {summary['waiting_downstream']} 条；"
           if summary.get("waiting_downstream") else "")
        + f"在跑工单跳过 {summary['skipped_active_ticket']} 条；"
        f"关单历史 {summary['skipped_closed_ticket']} 条；"
        f"超窗口 {summary['skipped_stale']} 条"
    )
    # 列出历史条目时说明一句：否则「WAIT 0 条」与满屏 HISTORICAL 行看起来像打架。
    if result.get("include_history") and summary["historical"]:
        line += f"（--include-history 已列出 {summary['historical']} 条历史）"
    return line


def scheduled_line(result: dict) -> str:
    """定时会话那一档的计数行：单列在 SCHEDULED 段，不进 WAIT、不进退出码。

    永远打印，包括 0 条：这一行本身就是「我确实看过定时这一档」的取证。
    """
    count = result["summary"]["scheduled"]
    return (
        f"定时巡检会话：跳过 {count} 条"
        f"（source='{SCHEDULER_SOURCE}'，已单列在 {SCHEDULED} 段，"
        "不计入 WAIT、不进退出码）"
    )


def render_human(result: dict) -> str:
    """WAIT 段 → SCHEDULED 段（单独一段）→ 定时计数行 → 合计（永远最后一行）。

    合计必须留在末行：别人按末行判「WAIT 几条」，往上插行不插在它后面就行。
    """
    lines = [human_line(item) for item in result["waiting"]]
    scheduled = result.get("scheduled") or []
    if scheduled:
        lines.append("")  # 定时那一档单独一段，与 WAIT 名单分开读
        lines.extend(human_line(item) for item in scheduled)
    lines.append(scheduled_line(result))
    lines.append(summary_line(result))
    return "\n".join(lines)


# ---------------------------------------------------------------- 入口


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="idle_watch.py",
        description="扫一遍会话库：谁在等我一句话而我不知道（只读）。",
        epilog="退出码：0 没有 WAIT；1 有 WAIT；2 参数或库有问题。",
    )
    parser.add_argument(
        "--workdir", action="append", default=None, metavar="PATH",
        help="要扫的项目目录，可重复；默认 {{WORKSPACE}} 与 D:/cindy-harmony-app",
    )
    parser.add_argument(
        "--sessions-db", default=None, metavar="PATH",
        help="Cindy 会话库；默认取 Cindy 目录下 mtime 最新的 cindy-*.db",
    )
    parser.add_argument(
        "--db", default=None, metavar="PATH",
        help=f"工单中心库（用来区分单子与主任务）；默认 {DEFAULT_DB}",
    )
    parser.add_argument("--wait-minutes", type=float, default=30.0, metavar="N",
                        help="等待多久算 WAIT（默认 30）")
    parser.add_argument("--stalled-minutes", type=float, default=120.0, metavar="N",
                        help="等待多久另标 STALLED（默认 120）")
    parser.add_argument("--since-hours", type=float, default=DEFAULT_SINCE_HOURS,
                        metavar="H",
                        help="等待超过这么多小时的历史条目标 HISTORICAL、不计入退出码"
                             "（默认 24；算的是等待时长，不是会话创建时间）")
    parser.add_argument("--include-history", action="store_true",
                        help="连关单历史与超窗口的条目一并列出（仍不计入退出码）")
    parser.add_argument("--packs-dir", default=None, metavar="PATH",
                        help="主持直发派发包根目录（用来判断交付是否已核验通过）；默认主检出 .data/untracked/dispatch-packs")
    parser.add_argument("--json", action="store_true", help="输出结构化结果")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    try:  # Windows 控制台默认 GBK，中文与 emoji 一打印就 UnicodeEncodeError
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    try:
        args = parse_args(sys.argv[1:] if argv is None else list(argv))
    except SystemExit as exc:  # --help 走这里，退出码 0；参数错是 2
        return int(exc.code or 0)

    if args.wait_minutes <= 0 or args.stalled_minutes <= 0 or args.since_hours <= 0:
        print("错误：--wait-minutes / --stalled-minutes / --since-hours 必须是正数",
              file=sys.stderr)
        return 2

    sessions_path = Path(args.sessions_db) if args.sessions_db else default_sessions_db()
    if sessions_path is None:
        print(f"DB_NOT_FOUND：找不到 Cindy 会话库（在 {cindy_home()} 下没有 cindy-*.db）",
              file=sys.stderr)
        return 2
    ticket_path = Path(args.db) if args.db else DEFAULT_DB
    workdirs = list(args.workdir) if args.workdir else list(DEFAULT_WORKDIRS)

    sessions_conn = ticket_conn = None
    try:
        sessions_conn = read_only(sessions_path)
        ticket_conn = read_only(ticket_path)
        result = scan(sessions_conn, ticket_conn, workdirs,
                      wait_minutes=args.wait_minutes,
                      stalled_minutes=args.stalled_minutes,
                      since_hours=args.since_hours,
                      include_history=args.include_history,
                      packs_dir=args.packs_dir)
    except WatchError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        for conn in (sessions_conn, ticket_conn):
            if conn is not None:
                conn.close()

    result["sessions_db"] = str(sessions_path)
    result["db"] = str(ticket_path)
    if args.json:
        payload = {key: value for key, value in result.items()}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(render_human(result))
    return 1 if result["summary"]["wait"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
