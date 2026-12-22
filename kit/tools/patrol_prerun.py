#!/usr/bin/env python
"""巡检 pre-run hook：每轮开始前一次取齐本轮现场（会话 / 队列 / 库 / 待办），只读。

为什么要有这个脚本：巡检每 10 分钟一轮、一天 64 轮，每轮都要把「谁在等一句话、
有没有待派单、有没有滞留」等现场重新翻查一遍（2026-12-15 基线：68 秒/轮、27.6 次
工具调用/轮）。同一份现场被 `idle_watch.py`、`next_action.py`、`wait_audit.py`、
会话库与队列快照各读一遍，固定成本就落在了重复读取上。本脚本把这些读取收进一次调用：

- WAIT 现场：直接调用 `idle_watch.scan()`，阈值、历史窗口、定时会话分档全部沿用原函数
  的常量与实现，不在这里重新写一份判据；
- dispatch 现场：直接调用 `next_action.scan()`，动作、理由码与退出码口径与 `next_action.py`
  逐字同源；
- 库 / 会话等待：直接调用 `wait_audit.scan()`；
- 队列：只读会话库的 `agent_input_queue_snapshots`，排除宿主内部控制条目，只报「哪些会话
  有几条未消费排队消息」；
- 派发包台账：只读汇总 `dispatch_ledger.scan_packs()`（超期未回执与交付落点核验失败），
  不替代独立命令 `check_dispatch_packs.py`，不改变预检退出码与回退语义。

**它不是判定者，报绿也不等于巡检通过。** 预检进程退出码只表示「预检本身有没有取齐现场」：

    0 = 预检完成（现场汇总已取齐）——**不代表没有 WAIT、也不代表可以跳过原始命令**
    2 = 预检失败；此时自动回退原路径，照常运行 `idle_watch.py` 与 `next_action.py`，
        并把原始命令的输出与退出码原样带出来

所以下列做法都是错的：把预检退出 0 当成「巡检通过」；跳过 `idle_watch.py`；预检结论与
原始命令冲突时静默采信预检。预检只给汇总，**结论仍以原始命令的原文与退出码为准**；冲突时
用 `--verify` 显式报出分歧，且以原始命令为准。本脚本一行都不写：两个库都用 `mode=ro` +
`PRAGMA query_only=ON` 打开，不落盘缓存、不跨轮复用、不建文件、不改阈值、不改任何判据。

用法（在仓库根 {{WORKSPACE}}）：

    python tools/patrol_prerun.py                    # 人读：本轮现场汇总（退出码只表示预检是否成功）
    python tools/patrol_prerun.py --json             # 机器读：结构化结果
    python tools/patrol_prerun.py --verify           # 同一现场跑原始命令逐项对拍；有分歧退出 1 并报分歧
    python tools/patrol_prerun.py --project ai-workspace
    python tools/patrol_prerun.py --wait-minutes 60 --since-hours 72

退出码（默认模式）：0 预检完成（内含 `idle_watch.exit_code` / `next_action.exit_code` 才是原判定
的退出码）；2 预检失败并已回退原路径。`--verify` 模式额外有 1 = 预检与原始命令不一致（以原始
命令为准）。参数或库缺失都走「失败即回退原路径」，不会装成「没活」或「预检绿色」。
"""
from __future__ import annotations

import argparse
import datetime
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
for _path in (ROOT, TOOLS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import dispatch_ledger  # noqa: E402  (先补 sys.path 再导入)
import idle_watch  # noqa: E402
import next_action  # noqa: E402
import wait_audit  # noqa: E402

EXIT_OK = 0
EXIT_DIVERGED = 1
EXIT_FAILED = 2

# 预检成功的退出码含义，写进输出里，免得有人把 0 当成「没有 WAIT」。
EXIT_CODE_NOTE = (
    "退出码 0 = 预检完成（不是巡检通过）；WAIT/dispatch 结论仍以 idle_watch.py 与 "
    "next_action.py 的原文与退出码为准"
)

VERDICT_NOTE = (
    "预检只读，不是判定者（预检退出 0 不是巡检通过）：不得因预检退出 0 跳过 "
    "idle_watch.py / next_action.py；预检结论与原始命令冲突时以原始命令为准并显式报分歧"
)


class PrecheckError(RuntimeError):
    """预检本身取不齐现场：由调用方自动回退原路径，不冒充「没有 WAIT / 没活」。"""


# ---------------------------------------------------------------- 现场取齐


def read_only(path) -> sqlite3.Connection:
    """只读打开：`mode=ro` + `PRAGMA query_only=ON`，与 idle_watch / wait_audit 同一写法。"""
    path = Path(path).absolute()
    if not path.is_file():
        raise PrecheckError(f"DB_NOT_FOUND：库不存在：{path}")
    try:
        conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
    except sqlite3.Error as exc:
        raise PrecheckError(f"DB_NOT_FOUND：打不开库 {path}（{exc}）") from exc
    return conn


def default_ticket_db() -> Path:
    """默认工单库与 next_action / wait_audit 同源：主检出那一份（工作树里也能找对）。"""
    return next_action.default_ticket_db()


def default_sessions_db() -> Path | None:
    """默认会话库与 idle_watch / wait_audit 同源：Cindy 目录下 mtime 最新的 cindy-*.db。"""
    return idle_watch.default_sessions_db()


def queue_snapshot(sessions_conn: sqlite3.Connection) -> dict:
    """只读汇总会话库里的未消费排队消息（`agent_input_queue_snapshots`）。

    为什么只认这一张表：宿主的队列就在这张快照表里，除此之外没有第二份可靠来源。
    表不存在（旧库、夹具库）时返回 `available: false` 与空列表——不假装队列为空，
    也不去猜别的表。

    `payload` 是 JSON 数组，里面既有用户排队的消息（带 `clientId`/`text` 等），也有宿主
    内部控制条目（带 `type`，例如 `orca-report-stop`）。控制条目不是「人在排队的消息」，
    不计数；解析不开的行同样跳过、不编一个数。每条会话只报条数与更新时间，正文只留
    前 80 字的预览（不改变任何内容）。
    """
    names = {
        row[0]
        for row in sessions_conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    if "agent_input_queue_snapshots" not in names:
        return {"available": False, "sessions": [], "note": "会话库没有队列表"}
    try:
        rows = sessions_conn.execute(
            "SELECT session_id, payload, updated_at FROM agent_input_queue_snapshots"
            " ORDER BY updated_at DESC"
        ).fetchall()
    except sqlite3.Error as exc:
        raise PrecheckError(f"SCHEMA_MISMATCH：读不了队列快照表（{exc}）") from exc
    sessions = []
    for row in rows:
        try:
            payload = json.loads(row["payload"] or "[]")
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, list):
            continue
        queued = [
            item
            for item in payload
            if isinstance(item, dict) and "type" not in item
        ]
        if not queued:
            continue
        preview = ""
        for item in queued:
            text = item.get("text") or item.get("persistedContent") or ""
            if isinstance(text, str) and text.strip():
                preview = text.strip().replace("\r", " ").replace("\n", " ")[:80]
                break
        sessions.append({
            "session_id": row["session_id"],
            "queued": len(queued),
            "updated_at": row["updated_at"],
            "preview": preview,
        })
    return {"available": True, "sessions": sessions, "note": ""}


def wait_entry_line(item: dict) -> str:
    """WAIT 集合里的一项，去掉会随秒数漂移的时长字段：对拍比的是集合不是分钟小数。"""
    return "|".join([
        str(item.get("session_id") or ""),
        str(item.get("kind") or ""),
        str(item.get("reason") or ""),
        "STALLED" if item.get("stalled") else "",
        "SCHEDULED" if item.get("scheduled") else "",
        str(item.get("history_kind") or ""),
    ])


def wait_signature(result: dict) -> dict:
    """`idle_watch.scan()` 的 WAIT 集合（含定时那一档单列），逐项可排序、可比较。"""
    return {
        "waiting": sorted(
            wait_entry_line(item) for item in (result.get("waiting") or [])
        ),
        "scheduled": sorted(
            wait_entry_line(item) for item in (result.get("scheduled") or [])
        ),
    }


def dispatch_signature(result: dict) -> dict:
    """`next_action.scan()` 的 dispatch 结论摘要：动作/理由/候选/单据，逐项可比。"""
    def ids(items):
        return sorted(
            str(item.get("ticket_id"))
            for item in (items or [])
            if isinstance(item, dict) and item.get("ticket_id")
        )

    dispatch = result.get("dispatch") or {}
    ticket = result.get("ticket") or {}
    candidates = {
        key: sorted(str(value) for value in (values or []))
        for key, values in (result.get("candidates") or {}).items()
    }
    return {
        "action": result.get("action"),
        "reason_code": result.get("reason_code"),
        "ticket_id": ticket.get("id"),
        "dispatch_ticket_id": dispatch.get("ticket_id"),
        "candidates": candidates,
        "in_flight": ids(result.get("in_flight")),
        "review_in_flight": ids(result.get("review_in_flight")),
        "fix_pool": ids(result.get("fix_pool")),
    }


def gather(sessions_conn, ticket_conn, ticket_path, workdirs, *,
           now_ms=None, wait_minutes=30.0, stalled_minutes=120.0,
           since_hours=idle_watch.DEFAULT_SINCE_HOURS, include_history=False,
           project_id=None, cwd=None, pause_path=None,
           idle_minutes=wait_audit.SESSION_IDLE_MINUTES, packs_dir=None) -> dict:
    """在给定的只读连接上把本轮现场一次取齐（判据全部来自原模块）。

    `now_ms` / `now` 可显式传：用例据同一时刻对拍预检与原始命令，不靠两次现取 now
    碰巧一致。三份扫描共用同一个时刻，避免一轮里「WAIT 看此刻、dispatch 看下一刻」。
    """
    now_ms = idle_watch.now_ms() if now_ms is None else int(now_ms)
    now = datetime.datetime.fromtimestamp(
        now_ms / 1000.0, tz=datetime.timezone.utc
    )
    idle_result = idle_watch.scan(
        sessions_conn, ticket_conn, workdirs,
        wait_minutes=wait_minutes,
        stalled_minutes=stalled_minutes,
        at_ms=now_ms,
        since_hours=since_hours,
        include_history=include_history,
    )
    idle_exit = 1 if idle_result["summary"]["wait"] else 0
    dispatch_result = next_action.scan(
        ticket_conn, project_id, pause_path=pause_path, cwd=cwd, now=now,
    )
    dispatch_exit = next_action.exit_code(dispatch_result["action"])
    audit_result = wait_audit.scan(
        ticket_conn, sessions_conn, now=now, idle_minutes=idle_minutes,
    )
    audit_exit = 1 if audit_result["hits"] else 0
    queue = queue_snapshot(sessions_conn)
    packs = dispatch_ledger.scan_packs(
        packs_dir,
        now_ms=now_ms,
        include_alert=False,
        http_timeout=2.0,
    )
    return {
        "schema": 1,
        "precheck": "ok",
        "generated_at": now.isoformat(),
        "db": str(ticket_path),
        "sessions_db": "",
        "workdirs": list(workdirs),
        "read_only": True,
        "verdict_policy": "summary_only",
        "exit_code_note": EXIT_CODE_NOTE,
        "note": VERDICT_NOTE,
        "idle_watch": {
            **idle_result,
            "exit_code": idle_exit,
            "wait_signature": wait_signature(idle_result),
        },
        "next_action": {
            **dispatch_result,
            "exit_code": dispatch_exit,
            "dispatch_signature": dispatch_signature(dispatch_result),
        },
        "wait_audit": {**audit_result, "exit_code": audit_exit},
        "queue": queue,
        "dispatch_packs": {**packs, "exit_code": packs["exit_code"]},
    }


def precheck(ticket_path, sessions_path, workdirs, **kwargs) -> dict:
    """打开两个只读连接、校验工单库 schema、取齐现场；失败统一抛 PrecheckError。"""
    ticket_path = Path(ticket_path)
    sessions_path = Path(sessions_path)
    ticket_conn = sessions_conn = None
    try:
        ticket_conn = read_only(ticket_path)
        sessions_conn = read_only(sessions_path)
        try:
            next_action.check_schema(ticket_conn, ticket_path)
        except next_action.PlannerError as exc:
            raise PrecheckError(str(exc)) from exc
        result = gather(
            sessions_conn, ticket_conn, ticket_path, workdirs, **kwargs
        )
        result["sessions_db"] = str(sessions_path)
        return result
    except PrecheckError:
        raise
    except (idle_watch.WatchError, wait_audit.AuditError, sqlite3.Error) as exc:
        raise PrecheckError(str(exc)) from exc
    except Exception as exc:  # 预检任何一步坏掉都回退原路径，不装成汇总结论
        raise PrecheckError(f"{type(exc).__name__}: {exc}") from exc
    finally:
        for conn in (ticket_conn, sessions_conn):
            if conn is not None:
                conn.close()


# ---------------------------------------------------------------- 对拍与回退


def compare_results(prerun: dict, original_idle: dict, original_idle_exit: int,
                    original_dispatch: dict, original_dispatch_exit: int) -> dict:
    """预检汇总与原始命令的逐项对拍；有分歧时**以原始命令为准**并逐条报出。

    对拍项：WAIT 集合（等待名单与定时会话名单）、idle_watch 退出码、dispatch 签名
    （动作 / 理由 / 候选 / 单据 / 在飞）、next_action 退出码。时长小数（等待分钟）
    不参与比较：那是两次现取 now 的自然漂移，不是判定分歧。
    """
    divergences = []
    pre_idle_exit = prerun["idle_watch"]["exit_code"]
    if pre_idle_exit != int(original_idle_exit):
        divergences.append({
            "section": "idle_watch", "check": "exit_code",
            "prerun": pre_idle_exit, "original": int(original_idle_exit),
        })
    pre_sig = prerun["idle_watch"]["wait_signature"]
    orig_sig = wait_signature(original_idle)
    for key in ("waiting", "scheduled"):
        if pre_sig.get(key) != orig_sig.get(key):
            divergences.append({
                "section": "idle_watch", "check": f"{key}_set",
                "missing_from_prerun": sorted(
                    set(orig_sig.get(key) or []) - set(pre_sig.get(key) or [])
                ),
                "extra_in_prerun": sorted(
                    set(pre_sig.get(key) or []) - set(orig_sig.get(key) or [])
                ),
                "prerun": pre_sig.get(key),
                "original": orig_sig.get(key),
            })
    pre_dispatch_exit = prerun["next_action"]["exit_code"]
    if pre_dispatch_exit != int(original_dispatch_exit):
        divergences.append({
            "section": "next_action", "check": "exit_code",
            "prerun": pre_dispatch_exit, "original": int(original_dispatch_exit),
        })
    pre_dispatch = prerun["next_action"]["dispatch_signature"]
    orig_dispatch = dispatch_signature(original_dispatch)
    if pre_dispatch != orig_dispatch:
        changed = sorted(
            key for key in set(pre_dispatch) | set(orig_dispatch)
            if pre_dispatch.get(key) != orig_dispatch.get(key)
        )
        divergences.append({
            "section": "next_action", "check": "dispatch_signature",
            "changed_fields": changed,
            "prerun": pre_dispatch,
            "original": orig_dispatch,
        })
    return {
        "ok": not divergences,
        "authority": "original",
        "policy": "冲突时以原始命令为准，不静默采信预检；分歧逐条报出",
        "divergences": divergences,
        "prerun_exit_codes": {"idle_watch": pre_idle_exit,
                              "next_action": pre_dispatch_exit},
        "original_exit_codes": {
            "idle_watch": int(original_idle_exit),
            "next_action": int(original_dispatch_exit),
        },
        "prerun_wait_signature": pre_sig,
        "original_wait_signature": orig_sig,
        "prerun_dispatch_signature": pre_dispatch,
        "original_dispatch_signature": orig_dispatch,
    }


def run_original(script_name: str, args: list[str], timeout: int = 180) -> dict:
    """真的运行一次原始命令（子进程），返回退出码、输出与能解析的 JSON。"""
    command = [sys.executable, str(TOOLS / script_name), *args]
    try:
        proc = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "command": command, "exit_code": None, "stdout": "",
            "stderr": f"RUN_FAILED：{exc}", "result": None,
        }
    parsed = None
    try:
        parsed = json.loads(proc.stdout) if proc.stdout.strip() else None
    except ValueError:
        parsed = None
    return {
        "command": command,
        "exit_code": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "result": parsed,
    }


def original_args(ticket_path, sessions_path, workdirs, args, *,
                  json_mode: bool) -> dict:
    """给原始命令拼参数：与本次预检读同一份库、同一个项目、同一组阈值。"""
    idle_args = []
    next_args = []
    if json_mode:
        idle_args.append("--json")
        next_args.append("--json")
    idle_args += ["--db", str(ticket_path)]
    if sessions_path is not None and str(sessions_path):
        idle_args += ["--sessions-db", str(sessions_path)]
    for workdir in workdirs:
        idle_args += ["--workdir", str(workdir)]
    idle_args += [
        "--wait-minutes", str(args.wait_minutes),
        "--stalled-minutes", str(args.stalled_minutes),
        "--since-hours", str(args.since_hours),
    ]
    if args.include_history:
        idle_args.append("--include-history")
    next_args += ["--db", str(ticket_path)]
    if args.project:
        next_args += ["--project", args.project]
    if args.pause_file:
        next_args += ["--pause-file", args.pause_file]
    return {"idle_watch.py": idle_args, "next_action.py": next_args}


def fallback_to_originals(ticket_path, sessions_path, workdirs, args,
                          error_text: str) -> dict:
    """预检失败时自动退回原路径：照常跑 idle_watch.py 与 next_action.py。"""
    arg_map = original_args(
        ticket_path, sessions_path, workdirs, args, json_mode=bool(args.json)
    )
    originals = {
        name: run_original(name, argv) for name, argv in arg_map.items()
    }
    return {
        "schema": 1,
        "precheck": "failed",
        "fallback": True,
        "fallback_path": ["idle_watch.py", "next_action.py"],
        "error": error_text,
        "note": "预检失败已自动回退原路径；判定以原始命令的原文与退出码为准",
        "originals": originals,
    }


def verify_run(result: dict, ticket_path, sessions_path, workdirs, args) -> dict:
    """同一现场运行原始命令并与预检汇总逐项对拍。"""
    arg_map = original_args(
        ticket_path, sessions_path, workdirs, args, json_mode=True
    )
    idle_run = run_original("idle_watch.py", arg_map["idle_watch.py"])
    next_run = run_original("next_action.py", arg_map["next_action.py"])
    originals = {"idle_watch": idle_run, "next_action": next_run}
    problems = []
    if idle_run["result"] is None:
        problems.append({
            "section": "idle_watch", "check": "original_unreadable",
            "exit_code": idle_run["exit_code"], "stderr": idle_run["stderr"],
        })
    if next_run["result"] is None:
        problems.append({
            "section": "next_action", "check": "original_unreadable",
            "exit_code": next_run["exit_code"], "stderr": next_run["stderr"],
        })
    if problems:
        comparison = {
            "ok": False,
            "authority": "original",
            "policy": "冲突时以原始命令为准，不静默采信预检；分歧逐条报出",
            "divergences": problems,
        }
    else:
        comparison = compare_results(
            result,
            idle_run["result"], idle_run["exit_code"],
            next_run["result"], next_run["exit_code"],
        )
    return {
        "schema": 1,
        "precheck": "ok",
        "comparison": comparison,
        "prerun": result,
        "originals": originals,
        "note": VERDICT_NOTE,
    }


# ---------------------------------------------------------------- 输出


def render_human(result: dict) -> str:
    idle = result["idle_watch"]
    dispatch = result["next_action"]
    audit = result["wait_audit"]
    queue = result["queue"]
    lines = [
        "预检完成（只读·现场汇总）：退出码 0 只表示预检取齐现场，不是巡检通过；"
        "仍须运行 idle_watch.py 与 next_action.py 并按原退出码判定。",
    ]
    lines.append(
        f"idle_watch：退出码将是 {idle['exit_code']}；"
        + idle_watch.summary_line(idle)
    )
    lines.append("WAIT 集合（与 idle_watch.py 同口径）：")
    signature = idle["wait_signature"]
    if not signature["waiting"]:
        lines.append("  （空）")
    for entry in signature["waiting"]:
        lines.append("  WAIT " + entry)
    for entry in signature["scheduled"]:
        lines.append("  SCHEDULED " + entry)
    lines.append(
        f"next_action：退出码将是 {dispatch['exit_code']}；{dispatch['human']}"
    )
    lines.append(
        f"wait_audit：退出码将是 {audit['exit_code']}；"
        + wait_audit.summary_line(audit)
    )
    packs = result.get("dispatch_packs") or {}
    if packs:
        lines.append(
            f"派发包台账：退出码将是 {packs.get('exit_code')}；"
            + dispatch_ledger.summary_line(packs)
        )
        for line in dispatch_ledger.finding_lines(packs):
            lines.append("  " + line)
    if queue["available"]:
        lines.append(
            f"队列：{len(queue['sessions'])} 个会话有未消费的排队消息"
        )
        for item in queue["sessions"]:
            lines.append(
                f"  QUEUED {item['session_id']} x{item['queued']} "
                f"更新于 {item['updated_at']}"
                + (f" 预览：{item['preview']}" if item["preview"] else "")
            )
    else:
        lines.append("队列：会话库没有队列表，本次不汇报队列")
    lines.append(
        "提醒：预检不替代原始命令；结论以 python tools/idle_watch.py 与 "
        "python tools/next_action.py 的原文与退出码为准，冲突时以原始命令为准并报分歧。"
    )
    return "\n".join(lines)


def render_comparison_human(comparison: dict) -> str:
    if comparison["ok"]:
        return (
            "对拍：一致——WAIT 集合与退出码、dispatch 签名与退出码逐项一致（diff 为空）；"
            "仍以原始命令输出为判定依据。"
        )
    lines = [
        "对拍：发现分歧——**以原始命令为准**，不静默采信预检（见下列逐条分歧）："
    ]
    for item in comparison.get("divergences") or []:
        lines.append("  - " + json.dumps(item, ensure_ascii=False))
    return "\n".join(lines)


def render_fallback_human(payload: dict) -> str:
    lines = [
        "预检失败，已自动回退原路径：下面直接运行原始命令 idle_watch.py 与 "
        "next_action.py，判定以它们的原文与退出码为准。",
        f"预检失败原因：{payload['error']}",
    ]
    for name in ("idle_watch.py", "next_action.py"):
        run = payload["originals"].get(name) or {}
        lines.append(
            f"--- {name}（退出码 {run.get('exit_code')}）---"
        )
        if run.get("stdout"):
            lines.append(run["stdout"].rstrip())
        if run.get("stderr"):
            lines.append("[stderr] " + run["stderr"].rstrip())
    return "\n".join(lines)


# ---------------------------------------------------------------- 入口


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="patrol_prerun.py",
        description="巡检 pre-run：只读一次取齐本轮现场，并与原始命令对拍（不替代判定）。",
        epilog=(
            "退出码（默认）：0 预检完成（不是巡检通过）；2 预检失败并回退原路径。"
            "  --verify：另有 1 = 预检与原始命令有分歧，以原始命令为准。"
        ),
    )
    parser.add_argument("--db", default=None, metavar="PATH",
                        help="工单中心库；默认取主检出的 .data/task-center.sqlite3")
    parser.add_argument("--sessions-db", default=None, metavar="PATH",
                        help="Cindy 会话库；默认取 Cindy 目录下 mtime 最新的 cindy-*.db")
    parser.add_argument("--workdir", action="append", default=None, metavar="PATH",
                        help="要扫的项目目录，可重复；默认与 idle_watch.py 相同")
    parser.add_argument("--project", default=None, metavar="ID",
                        help="next_action 的项目 id；不传时按当前目录推断（与 next_action 相同）")
    parser.add_argument("--pause-file", default=None, metavar="PATH",
                        help="暂停标记；默认 next_action 的默认位置")
    parser.add_argument("--wait-minutes", type=float, default=30.0, metavar="N",
                        help="等待多久算 WAIT（默认 30，与 idle_watch 相同）")
    parser.add_argument("--stalled-minutes", type=float, default=120.0, metavar="M",
                        help="另标 STALLED 的阈值（默认 120，与 idle_watch 相同）")
    parser.add_argument("--since-hours", type=float,
                        default=idle_watch.DEFAULT_SINCE_HOURS, metavar="H",
                        help="历史窗口（默认 24，与 idle_watch 相同）")
    parser.add_argument("--include-history", action="store_true",
                        help="连关单/超窗口的历史条目一并列出（仍不计入退出码）")
    parser.add_argument("--packs-dir", default=None, metavar="PATH",
                        help="主持直发派发包根目录；默认主检出 .data/untracked/dispatch-packs")
    parser.add_argument("--now-ms", type=int, default=None, metavar="MS",
                        help="覆盖预检使用的时间戳（毫秒，仅用于同一快照对拍，不改变判据）")
    parser.add_argument("--verify", action="store_true",
                        help="同一现场运行 idle_watch.py 与 next_action.py 逐项对拍；有分歧退出 1")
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
    except SystemExit as exc:  # --help 走这里；参数错按失败回退原路径（退出 2）
        code = int(exc.code or 0)
        return EXIT_OK if code == 0 else EXIT_FAILED

    if (args.wait_minutes <= 0 or args.stalled_minutes <= 0
            or args.since_hours <= 0):
        error = "参数错误：--wait-minutes / --stalled-minutes / --since-hours 必须是正数"
        fallback_workdirs = (
            list(args.workdir) if args.workdir else list(idle_watch.DEFAULT_WORKDIRS)
        )
        return _fail_and_fallback(error, args, None, None, fallback_workdirs)

    ticket_path = Path(args.db) if args.db else default_ticket_db()
    sessions_path = (
        Path(args.sessions_db) if args.sessions_db else default_sessions_db()
    )
    workdirs = list(args.workdir) if args.workdir else list(idle_watch.DEFAULT_WORKDIRS)
    if sessions_path is None:
        return _fail_and_fallback(
            f"DB_NOT_FOUND：找不到 Cindy 会话库（在 {idle_watch.cindy_home()} 下没有 cindy-*.db）",
            args, ticket_path, None, workdirs,
        )

    try:
        result = precheck(
            ticket_path, sessions_path, workdirs,
            now_ms=args.now_ms,
            wait_minutes=args.wait_minutes,
            stalled_minutes=args.stalled_minutes,
            since_hours=args.since_hours,
            include_history=args.include_history,
            project_id=args.project,
            cwd=Path.cwd(),
            pause_path=args.pause_file,
            packs_dir=args.packs_dir,
        )
    except Exception as exc:  # 预检任何失败都回退原路径，不让失败长成结论
        return _fail_and_fallback(str(exc), args, ticket_path, sessions_path, workdirs)

    if args.verify:
        payload = verify_run(
            result, ticket_path, sessions_path, workdirs, args
        )
        comparison = payload["comparison"]
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(render_human(result))
            print(render_comparison_human(comparison))
        return EXIT_OK if comparison["ok"] else EXIT_DIVERGED

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render_human(result))
    return EXIT_OK


def _fail_and_fallback(error: str, args, ticket_path, sessions_path, workdirs) -> int:
    """预检失败：回退原路径并带出原始命令输出；退出码 2 表示这次走的是回退。"""
    if ticket_path is None:
        ticket_path = Path(args.db) if args.db else default_ticket_db()
    if sessions_path is None:
        sessions_path = (
            Path(args.sessions_db) if args.sessions_db else default_sessions_db()
        )
    payload = fallback_to_originals(
        ticket_path,
        sessions_path,
        workdirs,
        args,
        error,
    )
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(render_fallback_human(payload))
    print(f"预检失败，已回退原路径：{error}", file=sys.stderr)
    return EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
