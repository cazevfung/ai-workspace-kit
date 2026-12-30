#!/usr/bin/env python
"""主持直发派发包落盘审计（PRD-001 v0.29 §23/§26 / AW-255）。

R-043 要求主持智能（视频 / PSD / 图形等）非工单直接 `send_to_session` 派发、
返工、续做、换方向或继续既有远端会话的新阶段前，先写派发包并经
`tools/host_dispatch_payload.py` 落盘（`.data/untracked/dispatch-packs/<slug>/`
下同时有 `dispatch.json` 与 `dispatch.md`，含交付核验字段与派发时间/目标）。
过去没有确定性事后扫描：2026-12-23 15:04 PSD 主持向 A-AAA 既有远端会话直接派
LF01 新阶段任务，同窗口没有对应派发包，只能靠人工翻聊天发现。

本工具只读扫描本机 Cindy 会话库最近 N 分钟来自 `--workdir`（默认
`{{WORKSPACE}}`）主持/协调侧的 `send_to_session` 工具调用：

- 识别为任务派发 / 返工 / 续做 / 换方向的调用，候选范围只纳入远端目标
  （`target_session_id` 含 `::` 的 `deviceId::sessionId`，或显式 `device` 远端新建任务）；
  本地目标会话消息（纯 session id、无 `::`）与本地新建任务一律不作为候选或违规；
  过滤调度来源会话 `source='scheduler'` / 标题 `[Schedule]` 开头的自动通知、结构化回执、
  短确认 / 催办、机制提醒 / 确认理解等非任务消息与工单协调派单；
- 检查派发包目录在派发时间附近窗口（默认派发前 30 分钟到后 5 分钟）是否存在
  `dispatch.json` + `dispatch.md`，且 `dispatch.json` 可解析并含交付核验字段；
  包记录 `target_session_id` 时必须与调用目标一致（未记录目标时按时间窗匹配）；
- 有匹配判合规，无匹配报违规（来源会话 id/title、时间、目标会话 / 设备、消息摘要、
  原因 `NO_DISPATCH_PACK`）。

只读：会话库与 task-center 工单库用 `mode=ro` + `PRAGMA query_only=ON` 打开，不改会话库 / 工单库 /
派发包 / 告警状态，不自动发消息、不自动补包、不自动停任务。读不出的会话库或
派发包目录 / 损坏台账 / 显式 task-center 库退出 2 并点名，不静默当成 0 违规。

绑定工单尝试的执行会话（task-center `attempts.session_id`）向 owner/协调会话报
开工方案/进度/回执不属于主持直发，在候选收窄阶段排除；默认只读
`{{WORKSPACE}}/.data/task-center.sqlite3`（可用 `--task-db` 覆盖，缺省库不存在时跳过
该过滤）。

    python tools/host_dispatch_audit.py
    python tools/host_dispatch_audit.py --json
    python tools/host_dispatch_audit.py --since-minutes 180 --now 2026-12-23T16:10:00+08:00
    python tools/host_dispatch_audit.py --sessions-db <cindy 库> --packs-dir <目录> --workdir {{WORKSPACE}}
    python tools/host_dispatch_audit.py --task-db <task-center 库>

退出码：0 = 没有被判违规的任务派发；1 = 存在无对应派发包的违规派发；
2 = 参数错误、会话库 / 派发包目录 / 台账读不出或损坏（原因写 stderr）。
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

import dispatch_ledger

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WORKDIR = "{{WORKSPACE}}"

DEFAULT_SINCE_MINUTES = 180.0
DEFAULT_PACK_BEFORE_MINUTES = 30.0
DEFAULT_PACK_AFTER_MINUTES = 5.0
DEFAULT_SOURCE_WORKDIR = None

REQUIRED_DELIVERY_FIELDS = (
    "raw_target",
    "verification_method",
    "failure_handling",
    "timeout_check",
    "escalation",
    "long_check",
)

# 结构化回执：执行 / 验收会话回给 owner 的格式，不是任务派发。
RECEIPT_TICKET_RE = re.compile(
    r"^\s*[A-Z]{2,6}-\d{1,4}\s*"
    r"(?:/|：|:|已|受阻|完工|完成|提交|状态|结论|返工|blocked|rework|awaiting|submitted)",
    re.I,
)
RECEIPT_FIELD_RE = re.compile(
    r"(?:状态\s*(?:awaiting_review|running|blocked|done|rework|submitted|dispatching)"
    r"|结论\s*(?:accept|reject)"
    r"|review[ _]?id"
    r"|submission_id"
    r"|/\s*状态\s*\w+)",
    re.I,
)
RECEIPT_ARG_KEYS = ("receipt_status", "verdict", "review_id", "submission_id")

# 工单协调派单：有工单号 / 协调会话 id / 开工步骤，走 dispatch_payload，不是主持直发。
TICKET_DISPATCH_PREFIX_RE = re.compile(r"^\s*工单\s*[:：]\s*[A-Z]{2,6}-\d+")
TICKET_REWORK_RE = re.compile(r"^\s*[A-Z]{2,6}-\d{1,4}\s+停在\s")
TICKET_REVIEW_RE = re.compile(r"^\s*你是\s+.*独立验收会话")

# 短确认 / 催办：不是带任务正文的派发。
ACK_RE = re.compile(
    r"收到|好的|谢谢|感谢|已读|请回执|请回复|请确认|麻烦确认|催办|催一下|"
    r"尽快|回我一声|稍等|在吗|^ok$",
    re.I,
)
TASK_HINT_RE = re.compile(
    r"交付|产出|请做|请继续|继续做|重新|重做|修改|版本|上传|下载|文件|zip|"
    r"视频|规范|实现|排查|修复|报告|要求|步骤|任务|派发|先读|复述|清单|"
    r"输出|模板|组件|分类|解剖|阶段|新建|开始做|返工|续做|V\d+|LF\d+",
    re.I,
)

# 非任务派发消息：主持/值守/巡检之间的机制提醒、规范更新、确认理解、审计违规提醒。
# 只收紧候选分类，不改变匹配窗口、输出与退出码；不按会话 id / 标题 / slug 特判。
TASK_BODY_RE = re.compile(
    r"【用户同意推进|用户(?:同意|要求|说)[^\n]{0,20}(?:推进|开始|做)|"
    r"请先读上下文包|先读上下文包并复述|按以下(?:清单|要求|步骤)|请按以下|"
    r"完成后回执|交付到|上传(?:到|母机)|报(?:字节|sha)|"
    r"生成|产出|请做|请继续|重新做|重做|开始做|开干|交付包",
    re.I,
)
MECHANISM_NOTICE_RE = re.compile(
    r"^\s*【(?:机制|规范)(?:提醒|更新)|"
    r"(?:机制提醒|机制更新|规范更新)[^\n]{0,60}"
    r"(?:已合并|重读|确认|规范|文档|规则|R-\d{3})",
)
CONFIRM_NOTICE_RE = re.compile(
    r"已重读|确认理解|(?:已读|已阅读|已确认)[^\n]{0,80}(?:确认|规范|重读)",
)
AUDIT_NOTICE_RE = re.compile(r"NO_DISPATCH_PACK")
AUDIT_NOTICE_HINT_RE = re.compile(r"违规|2\.9|巡检|派发包落盘审计|只提醒")

# 看护提醒 / 进度提醒 / 催办：催促继续既有工作，不是主持直发新任务。
# 按通用文本语义识别，不按会话 id / 标题 / 目标 id 特判。
CARE_REMINDER_RE = re.compile(
    r"【(?:看护|进度|催办)(?:提醒)?|看护提醒|进度提醒|催办提醒|催办[:：]|催一会|催办|催一下|"
    r"别停在|不要空等|还有[^\n]{0,16}小时[^\n]{0,12}到",
    re.I,
)
# 强派发指令：带这些正文特征的仍是真实任务派发，看护/催办语义不得误排。
CARE_TASK_GUARD_RE = re.compile(
    r"【用户同意推进|用户(?:同意|要求|说)[^\n]{0,20}(?:推进|开始|做)|"
    r"请先读上下文包|先读上下文包并复述|按以下(?:清单|要求|步骤)|请按以下|"
    r"完成后回执|交付到|上传(?:到|母机)|报(?:字节|sha)|"
    r"生成(?!器)|请做|重新做|重做|开始做|开干|交付包|新建任务",
    re.I,
)
# 队友/机器人开通与渠道绑定类非任务指令：新建队友/刚建好的队友调用
# manage_teammate_channels / adopt_personal_bot 认领个人飞书机器人、接入/绑定飞书渠道等。
# 按通用文本语义识别，不按会话 id / 标题 / 目标 id / slug 特判；带强任务派发语义的仍当任务。
TEAMMATE_CHANNEL_NOTICE_RE = re.compile(
    r"manage_teammate_channels|adopt_personal_bot|adoptable_personal_bots|teammate_id|"
    r"认领[^\n]{0,20}(?:机器人|飞书|渠道)|"
    r"(?:飞书)?渠道(?:接入|认领|绑定|开通)|"
    r"(?:个人)?飞书(?:个人)?机器人|个人机器人|"
    r"(?:新建|刚建好|新)(?:的)?队友|新队友|"
    r"机器人(?:渠道|接入|绑定|认领|开通)",
    re.I,
)
# 强任务派发守卫：带这些正文特征的仍是真实任务派发，渠道开通语义不得误排。
TEAMMATE_CHANNEL_GUARD_RE = re.compile(
    r"【用户同意推进|用户(?:同意|要求|说)[^\n]{0,20}(?:推进|开始|做)|"
    r"请先读上下文包|先读上下文包并复述|按以下(?:清单|要求|步骤)|请按以下|"
    r"完成后回执|交付到|交付包|上传|生成(?!器)|产出|请做|请继续|"
    r"重新做|重做|返工|续做|开始做|开干|新建任务|制作|撰写",
    re.I,
)
# 调度会话（定时任务 / 看护 / 值守等）：宿主 `sessions.source='scheduler'` 或标题以
# `[Schedule]` 开头。它们的自动 send_to_session 通知不属于主持直发任务，候选收窄阶段排除。
SCHEDULER_TITLE_RE = re.compile(r"^\s*\[Schedule\]", re.I)


class AuditError(RuntimeError):
    """库 / 目录 / 参数问题：main 打到 stderr 并返回 2。"""


def now_ms() -> int:
    return int(time.time() * 1000)


def iso_from_ms(at_ms: int) -> str:
    return datetime.datetime.fromtimestamp(
        at_ms / 1000.0, tz=datetime.timezone.utc
    ).isoformat()


def normalize_path(value) -> str:
    text = str(value or "").strip().replace("\\", "/")
    while text.endswith("/") and len(text) > 1:
        text = text[:-1]
    return text.casefold()


def is_same_or_under(path, root) -> bool:
    child, parent = normalize_path(path), normalize_path(root)
    if not child or not parent:
        return False
    return child == parent or child.startswith(parent.rstrip("/") + "/")


def cindy_home() -> Path:
    override = os.environ.get("CINDY_HOME")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "Cindy"
    return Path.home() / "AppData" / "Roaming" / "Cindy"


def default_sessions_db(home: Path | None = None) -> Path | None:
    home = Path(home) if home else cindy_home()
    if not home.is_dir():
        return None
    candidates = []
    for path in home.glob("cindy-*.db"):
        name = path.name.lower()
        if ".bak" in name or name.endswith("-shm") or name.endswith("-wal"):
            continue
        if path.is_file():
            candidates.append(path)
    if not candidates:
        return None
    return max(candidates, key=lambda item: item.stat().st_mtime)


def open_sessions_db(path) -> sqlite3.Connection:
    target = Path(path).absolute()
    if not target.is_file():
        raise AuditError(f"DB_NOT_FOUND：会话库不存在：{target}")
    try:
        conn = sqlite3.connect(target.as_uri() + "?mode=ro", uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
    except sqlite3.Error as exc:
        raise AuditError(f"DB_ERROR：打不开会话库 {target}（{exc}）") from exc
    return conn


def default_task_db() -> Path:
    """默认只读的 task-center 工单库：主检出 .data/task-center.sqlite3。"""
    try:
        data_dir = dispatch_ledger.default_data_dir()
    except Exception:
        data_dir = ROOT / ".data"
    return Path(data_dir) / "task-center.sqlite3"


def load_execution_session_ids(task_db=None):
    """只读读取 task-center `attempts.session_id` 作为工单执行会话集合。

    显式传入 `task_db` 时缺失/损坏/缺 attempts 表/只读打开失败抛 AuditError（退出 2）；
    未传入时用默认库，默认库文件不存在返回空集合跳过该过滤，不崩。
    """
    explicit = task_db is not None
    target = Path(task_db).absolute() if explicit else Path(default_task_db()).absolute()
    if not target.is_file():
        if explicit:
            raise AuditError(f"TASK_DB_NOT_FOUND：task-center 库不存在：{target}")
        return set()
    try:
        conn = sqlite3.connect(target.as_uri() + "?mode=ro", uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
    except sqlite3.Error as exc:
        raise AuditError(f"TASK_DB_ERROR：打不开 task-center 库 {target}（{exc}）") from exc
    try:
        try:
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        except sqlite3.Error as exc:
            raise AuditError(
                f"TASK_DB_ERROR：task-center 库读不出或损坏 {target}（{exc}）") from exc
        if "attempts" not in tables:
            raise AuditError(
                f"TASK_DB_SCHEMA：task-center 库 {target} 缺少 attempts 表")
        try:
            rows = conn.execute(
                "SELECT DISTINCT session_id FROM attempts "
                "WHERE session_id IS NOT NULL AND TRIM(session_id) != ''"
            ).fetchall()
        except sqlite3.Error as exc:
            raise AuditError(
                f"TASK_DB_ERROR：读不了 task-center attempts 表 {target}（{exc}）") from exc
        return {str(row[0]).strip() for row in rows if str(row[0] or "").strip()}
    finally:
        conn.close()


def load_packs(packs_dir):
    """只读扫描派发包目录，返回 `(packs, legacy_skipped, errors)`。"""
    base = Path(packs_dir)
    if not base.exists() or not base.is_dir():
        raise AuditError(f"PACKS_DIR_NOT_FOUND：派发包目录不存在或不是目录：{base}")
    packs, errors, legacy = [], [], 0
    try:
        entries = sorted(path for path in base.iterdir() if path.is_dir())
    except OSError as exc:
        raise AuditError(f"PACKS_DIR_UNREADABLE：派发包目录读不出 {base}（{exc}）") from exc
    for pack_dir in entries:
        ledger_file = pack_dir / "dispatch.json"
        dispatch_file = pack_dir / "dispatch.md"
        if not ledger_file.is_file():
            if dispatch_file.is_file():
                legacy += 1
            continue
        if not dispatch_file.is_file():
            errors.append({
                "slug": pack_dir.name,
                "path": str(pack_dir),
                "reason": "派发包缺少 dispatch.md，无法确认是已落盘派发包",
            })
            continue
        try:
            dispatch_text = dispatch_file.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            errors.append({
                "slug": pack_dir.name,
                "path": str(dispatch_file),
                "reason": f"dispatch.md 读不出：{type(exc).__name__}: {exc}",
            })
            continue
        if not dispatch_text.strip():
            errors.append({
                "slug": pack_dir.name,
                "path": str(pack_dir),
                "reason": "派发包缺少 dispatch.md 或为空，无法确认是已落盘派发包",
            })
            continue
        try:
            raw = json.loads(ledger_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            errors.append({
                "slug": pack_dir.name,
                "path": str(ledger_file),
                "reason": f"台账读不出或不是合法 JSON：{type(exc).__name__}: {exc}",
            })
            continue
        try:
            record = dispatch_ledger.validate_record(raw, ledger_file)
        except dispatch_ledger.LedgerError as exc:
            errors.append({
                "slug": pack_dir.name,
                "path": str(ledger_file),
                "reason": str(exc),
            })
            continue
        delivery = record.get("delivery") or {}
        missing = [
            name for name in REQUIRED_DELIVERY_FIELDS
            if not str(delivery.get(name) or "").strip()
        ]
        if missing:
            errors.append({
                "slug": pack_dir.name,
                "path": str(ledger_file),
                "reason": "台账缺少交付核验字段：" + "、".join(missing),
            })
            continue
        packs.append({
            "slug": record.get("slug") or pack_dir.name,
            "dir": pack_dir.name,
            "path": str(ledger_file),
            "dispatched_at_ms": int(record["dispatched_at_ms"]),
            "dispatched_at": iso_from_ms(int(record["dispatched_at_ms"])),
            "target_session_id": record.get("target_session_id") or None,
            "session_id": record.get("session_id") or None,
        })
    return packs, legacy, errors


def extract_send_call(content):
    """从 `messages.content` 解析 send_to_session 调用参数；不是则返回 None。

    兼容以 `call_tool` 结尾的工具命名变体（如 `mcp__cindy_helper__call_tool`、
    `mcp:cindy_helper:call_tool`、裸 `call_tool`）嵌套 `{"name":"send_to_session","args":...}`、
    直接 `toolName=send_to_session` 与旧式 `{"name":"send_to_session","args":...}`。
    """
    try:
        parsed = json.loads(content)
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, dict):
        return None
    tool = str(parsed.get("toolName") or "")
    inp = parsed.get("input")
    if tool == "send_to_session" or tool.endswith(":send_to_session"):
        return inp if isinstance(inp, dict) else {}
    if tool == "call_tool" or re.search(r"(?:^|[:_.])call_tool$", tool):
        if isinstance(inp, dict) and inp.get("name") == "send_to_session":
            args = inp.get("args")
            return args if isinstance(args, dict) else {}
        return None
    if parsed.get("name") == "send_to_session" and isinstance(inp, dict):
        return inp
    if parsed.get("name") == "send_to_session" and isinstance(parsed.get("args"), dict):
        return parsed["args"]
    return None


def is_structured_receipt(message, args) -> bool:
    if any(key in args for key in RECEIPT_ARG_KEYS):
        return True
    text = (message or "").strip()
    if RECEIPT_TICKET_RE.match(text):
        return True
    if RECEIPT_FIELD_RE.search(text):
        return True
    return False


def is_ticket_dispatch(message) -> bool:
    text = (message or "").strip()
    if TICKET_DISPATCH_PREFIX_RE.match(text):
        return True
    if TICKET_REWORK_RE.match(text):
        return True
    if TICKET_REVIEW_RE.match(text):
        return True
    if "协调会话 id：" in text and (
            "开工第一步" in text or "回执命令" in text or "start_ticket.py" in text):
        return True
    return False


def is_short_ack(message) -> bool:
    text = (message or "").strip()
    if len(text) > 80:
        return False
    if ACK_RE.search(text) and not TASK_HINT_RE.search(text):
        return True
    if len(text) < 25 and not TASK_HINT_RE.search(text):
        return True
    return False


def is_scheduler_session(session) -> bool:
    """调度来源会话（`source='scheduler'` 或标题 `[Schedule]` 开头）不计主持直发候选。

    只看通用来源特征，不看会话 id / 具体标题 / 目标 id；缺 source/title 的旧
    fixture 返回 False，仍按既有分类逻辑审计。
    """
    if not isinstance(session, dict):
        return False
    source = str(session.get("source") or "").strip().casefold()
    if source == "scheduler":
        return True
    title = str(session.get("title") or "")
    return bool(SCHEDULER_TITLE_RE.match(title))


def is_non_task_notice(message) -> bool:
    """看护/进度提醒/催办、机制提醒、规范更新、确认理解、审计违规提醒不计任务派发违规。

    看护/催办先按通用语义识别，但带强派发指令的仍当任务；其余先排除任务正文
    （含派工指令特征）再匹配提醒语义，避免把「含提醒字样的真实任务」过滤掉。
    """
    text = (message or "").strip()
    if not text:
        return False
    if CARE_REMINDER_RE.search(text) and not CARE_TASK_GUARD_RE.search(text):
        return True
    if (TEAMMATE_CHANNEL_NOTICE_RE.search(text)
            and not TEAMMATE_CHANNEL_GUARD_RE.search(text)):
        return True
    if TASK_BODY_RE.search(text):
        return False
    if MECHANISM_NOTICE_RE.search(text):
        return True
    if CONFIRM_NOTICE_RE.search(text):
        return True
    if AUDIT_NOTICE_RE.search(text) and AUDIT_NOTICE_HINT_RE.search(text):
        return True
    return False


def summarize_message(message, limit=120) -> str:
    collapsed = re.sub(r"\s+", " ", (message or "").strip())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[:limit] + "…"


def match_pack(call_ms, target_session_id, packs, before_ms, after_ms):
    best = None
    best_abs = None
    for pack in packs:
        pack_target = pack.get("target_session_id")
        if target_session_id and pack_target:
            if normalize_path(target_session_id) != normalize_path(pack_target):
                continue
        delta = call_ms - pack["dispatched_at_ms"]
        # pack_ms 落在 [call_ms - before_ms, call_ms + after_ms]
        if delta < -after_ms or delta > before_ms:
            continue
        distance = abs(delta)
        if best is None or distance < best_abs:
            best = pack
            best_abs = distance
    if best is None:
        return None
    return {
        "slug": best["slug"],
        "path": best["path"],
        "dispatched_at": best["dispatched_at"],
        "dispatched_at_ms": best["dispatched_at_ms"],
        "target_session_id": best["target_session_id"],
        "time_delta_seconds": round((call_ms - best["dispatched_at_ms"]) / 1000.0, 1),
    }


def scan(sessions_db=None, packs_dir=None, workdir=DEFAULT_WORKDIR,
         now=None, since_minutes=DEFAULT_SINCE_MINUTES,
         pack_before_minutes=DEFAULT_PACK_BEFORE_MINUTES,
         pack_after_minutes=DEFAULT_PACK_AFTER_MINUTES, include_compliant=False,
         task_db=None):
    if since_minutes is None or since_minutes <= 0:
        raise AuditError("--since-minutes 必须大于 0")
    if pack_before_minutes < 0 or pack_after_minutes < 0:
        raise AuditError("--pack-before-minutes 与 --pack-after-minutes 必须大于等于 0")
    now_value = int(now if now is not None else now_ms())
    cutoff_ms = now_value - int(since_minutes * 60 * 1000)
    before_ms = int(pack_before_minutes * 60 * 1000)
    after_ms = int(pack_after_minutes * 60 * 1000)

    execution_session_ids = load_execution_session_ids(task_db)

    db_path = Path(sessions_db) if sessions_db else default_sessions_db()
    if db_path is None or not str(db_path).strip():
        raise AuditError(
            f"DB_NOT_FOUND：找不到本机 Cindy 会话库（目录：{cindy_home()}），请用 --sessions-db 指定"
        )
    packs_path = Path(packs_dir) if packs_dir else dispatch_ledger.default_packs_dir()
    packs, legacy_skipped, pack_errors = load_packs(packs_path)

    conn = open_sessions_db(db_path)
    try:
        try:
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        except sqlite3.Error as exc:
            raise AuditError(f"DB_ERROR：会话库读不出或损坏 {db_path}（{exc}）") from exc
        if not {"sessions", "messages"}.issubset(tables):
            raise AuditError(
                f"SCHEMA_MISMATCH：会话库 {db_path} 缺少 sessions / messages 表")
        session_columns = {row[1] for row in conn.execute(
            "PRAGMA table_info(sessions)")}
        source_col = "source" if "source" in session_columns else "NULL AS source"
        try:
            session_rows = conn.execute(
                f"SELECT id, title, working_dir, {source_col} FROM sessions"
            ).fetchall()
        except sqlite3.Error as exc:
            raise AuditError(f"DB_ERROR：读不了会话库 sessions 表（{exc}）") from exc
        sessions = {
            row["id"]: {
                "id": row["id"],
                "title": row["title"] or "",
                "working_dir": row["working_dir"] or "",
                "source": row["source"] or "",
            }
            for row in session_rows
        }
        try:
            message_rows = conn.execute(
                "SELECT id, session_id, content, created_at FROM messages "
                "WHERE role='tool_use' AND created_at >= ? AND created_at <= ? "
                "AND content LIKE '%send_to_session%' "
                "ORDER BY created_at, id",
                (cutoff_ms, now_value),
            ).fetchall()
        except sqlite3.Error as exc:
            raise AuditError(f"DB_ERROR：读不了会话库 messages 表（{exc}）") from exc
    finally:
        conn.close()

    candidates, violations, compliant = [], [], []
    for row in message_rows:
        session = sessions.get(row["session_id"])
        if session is None:
            continue
        if not is_same_or_under(session["working_dir"], workdir):
            continue
        if row["session_id"] in execution_session_ids:
            continue
        if is_scheduler_session(session):
            continue
        args = extract_send_call(row["content"])
        if args is None:
            continue
        message = str(args.get("message") or "").strip()
        if not message:
            continue
        if is_structured_receipt(message, args):
            continue
        if is_ticket_dispatch(message):
            continue
        if is_short_ack(message):
            continue
        if is_non_task_notice(message):
            continue
        target_session_id = args.get("target_session_id") or None
        device = args.get("device") or None
        if target_session_id:
            remote = "::" in str(target_session_id)
            target_device = str(target_session_id).split("::", 1)[0] if remote else None
        elif device:
            remote = True
            target_device = str(device)
        else:
            remote = False
            target_device = None
        # 主持直发审计范围限定远端目标（deviceId::sessionId 或显式 device）；
        # 本地目标会话与本地新建任务不属于主持直发，不计候选或违规。
        if not remote:
            continue
        created_at = int(row["created_at"] or 0)
        if 0 < created_at < 10 ** 11:
            created_at *= 1000
        matched = match_pack(
            created_at, target_session_id, packs, before_ms, after_ms)
        item = {
            "dispatched_at": iso_from_ms(created_at),
            "dispatched_at_ms": created_at,
            "source_session_id": row["session_id"],
            "source_session_title": session["title"],
            "source_working_dir": session["working_dir"],
            "target_session_id": target_session_id,
            "target_device": target_device,
            "remote": remote,
            "message_summary": summarize_message(message),
            "message_length": len(message),
            "message_sha256": hashlib.sha256(message.encode("utf-8")).hexdigest(),
            "matched_pack": matched,
            "status": "ok" if matched else "violation",
            "reason": "OK" if matched else "NO_DISPATCH_PACK",
        }
        candidates.append(item)
        if matched:
            compliant.append(item)
        else:
            violations.append(item)

    errors = list(pack_errors)
    exit_code = 2 if errors else (1 if violations else 0)
    result = {
        "generated_at": iso_from_ms(now_value),
        "read_only": True,
        "sessions_db": str(db_path),
        "packs_dir": str(packs_path),
        "workdir": str(workdir),
        "window": {
            "since_minutes": since_minutes,
            "from_ms": cutoff_ms,
            "to_ms": now_value,
            "from": iso_from_ms(cutoff_ms),
            "to": iso_from_ms(now_value),
            "pack_before_minutes": pack_before_minutes,
            "pack_after_minutes": pack_after_minutes,
        },
        "candidates": candidates if include_compliant else candidates,
        "violations": violations,
        "compliant": compliant,
        "errors": errors,
        "summary": {
            "candidates": len(candidates),
            "violations": len(violations),
            "compliant": len(compliant),
            "legacy_skipped": legacy_skipped,
            "errors": len(errors),
        },
        "exit_code": exit_code,
    }
    return result


def render_human(result, include_compliant=False):
    lines = []
    for item in result.get("violations") or []:
        target = item.get("target_session_id") or item.get("target_device") or "（无目标）"
        lines.append(
            f"VIOLATION {item['reason']} time={item['dispatched_at']} "
            f"source={item['source_session_title']}({item['source_session_id']}) "
            f"target={target}"
        )
        lines.append(f"  msg={item['message_summary']}")
    if include_compliant:
        for item in result.get("compliant") or []:
            pack = item.get("matched_pack") or {}
            target = item.get("target_session_id") or item.get("target_device") or "（无目标）"
            lines.append(
                f"OK pack={pack.get('slug')} time={item['dispatched_at']} "
                f"source={item['source_session_title']}({item['source_session_id']}) "
                f"target={target}"
            )
    for error in result.get("errors") or []:
        lines.append(
            f"PACK_ERROR {error.get('path') or error.get('slug')}: {error.get('reason')}")
    window = result["window"]
    summary = result["summary"]
    lines.append(
        f"合计：扫描窗口 {window['since_minutes']:g} 分钟"
        f"（{window['from']} ~ {window['to']}）；"
        f"候选任务派发 {summary['candidates']} 条；"
        f"违规 {summary['violations']} 条；"
        f"合规 {summary['compliant']} 条；"
        f"历史仅 dispatch.md 跳过 {summary['legacy_skipped']} 个；"
        f"错误 {summary['errors']} 条"
    )
    return "\n".join(lines)


def parse_args(argv):
    try:
        default_workdir = str(
            dispatch_ledger.default_data_dir().parent
        ).replace("\\", "/")
    except Exception:
        default_workdir = DEFAULT_WORKDIR
    parser = argparse.ArgumentParser(
        prog="host_dispatch_audit.py",
        description="只读审计主持直发 send_to_session 任务派发是否有对应派发包落盘。",
        epilog="退出码：0 无违规；1 有违规；2 参数或库/台账读不出。",
    )
    parser.add_argument("--sessions-db", default=None, metavar="PATH",
                        help="Cindy 会话库；默认 APPDATA/Cindy 下最新的 cindy-*.db")
    parser.add_argument("--task-db", default=None, metavar="PATH",
                        help="task-center 只读工单库（读 attempts.session_id 排除工单执行会话）；"
                             "默认主检出 .data/task-center.sqlite3，不存在时跳过该过滤")
    parser.add_argument("--packs-dir", default=None, metavar="PATH",
                        help="派发包根目录；默认主检出的 .data/untracked/dispatch-packs")
    parser.add_argument("--workdir", default=default_workdir, metavar="PATH",
                        help="要审计的主持/协调侧会话工作目录（默认主检出根 {{WORKSPACE}}）")
    parser.add_argument("--now", default=None, metavar="ISO",
                        help="回放时间（ISO，测试或排查用；默认当前 UTC）")
    parser.add_argument("--since-minutes", type=float,
                        default=DEFAULT_SINCE_MINUTES, metavar="N",
                        help="扫描最近 N 分钟的 send_to_session 调用（默认 180）")
    parser.add_argument("--pack-before-minutes", type=float,
                        default=DEFAULT_PACK_BEFORE_MINUTES, metavar="N",
                        help="派发包可早于派发多少分钟（默认 30）")
    parser.add_argument("--pack-after-minutes", type=float,
                        default=DEFAULT_PACK_AFTER_MINUTES, metavar="N",
                        help="派发包可晚于派发多少分钟（默认 5）")
    parser.add_argument("--show-compliant", action="store_true",
                        help="人读输出同时列出合规派发（默认只列违规与合计）")
    parser.add_argument("--json", action="store_true", help="输出结构化 JSON")
    return parser.parse_args(argv)


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    parser = parse_args(sys.argv[1:] if argv is None else list(argv))
    try:
        now_value = dispatch_ledger.parse_iso_ms(parser.now)
    except dispatch_ledger.LedgerError as exc:
        print(f"错误：--now 无法解析：{exc}", file=sys.stderr)
        return 2
    try:
        result = scan(
            sessions_db=parser.sessions_db,
            packs_dir=parser.packs_dir,
            workdir=parser.workdir,
            now=now_value,
            since_minutes=parser.since_minutes,
            pack_before_minutes=parser.pack_before_minutes,
            pack_after_minutes=parser.pack_after_minutes,
            include_compliant=True,
            task_db=parser.task_db,
        )
    except AuditError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    for error in result.get("errors") or []:
        print(
            f"错误：PACK_ERROR {error.get('path') or error.get('slug')}: {error.get('reason')}",
            file=sys.stderr,
        )
    if parser.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render_human(result, include_compliant=parser.show_compliant))
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
