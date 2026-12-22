#!/usr/bin/env python
"""一条命令启动一张已派发的工单：核对、绑定、建工作树、打印判据与回执命令。

为什么要有这个脚本：T1 的 `prd_refs` 与 T2 的 `dispatch_payload.py` 已经合入，但每张单
开工仍要自己取 session id、读库、调 `bind_session`、建工作树、找回执命令——诊断里
120 个执行会话第一次编辑前中位 42 次工具调用，其中 9 次就是这些过程动作。这个脚本把
四步收敛成一条命令（PRD-001 v0.13 §9d / AC19）：

    python {{WORKSPACE}}/tools/start_ticket.py --ticket AW-196 --session-id <执行会话自取 id>
    python {{WORKSPACE}}/tools/start_ticket.py --ticket AW-196 --session-id <自取 id> --brief <brief.md>

一次调用按顺序完成四步，输出里写清做到哪一步：

1. 只读核对：工单存在，当前 attempt 存在，且工单与尝试都处于 `dispatching` 或
   `running`；尝试已绑到别的会话时报冲突。非这两个状态时非零退出、绝不改库，并
   点名当前状态。所有只读前置检查（含 PRD 引用解析与工作树冲突检查）都在绑定之前
   做完，避免「绑定成功、建工作树失败」留下半截状态。
2. 未绑定时调 `task_center` 的 `bind_session`（可复现的 request-id：
   `start-ticket-<单号>-bind-1`）。当前 attempt 已绑到同一个 session 时幂等跳过，
   不重复写库。
3. 在项目根创建 `.worktrees/<单号>` 与分支 `ticket/<单号>`（基于 master，一律
   `git -C <项目根>`，不依赖当前目录）。目录与分支都已存在且是该分支的工作树时复用；
   目录存在但不是该分支的工作树、或分支已存在却没有工作树时非零退出并写清冲突，
   不强建、不覆盖。项目根不是 git 仓库时跳过并明确打印 `non_git`，仍完成绑定与打印。
4. 打印当前 criteria 全文（id + text）、`prd_refs` 对应条目原文（与 T1/T2 同一口径：
   复用 `dispatch_payload.extract_prd_refs`，只认 Markdown 表格定义行或 2–4 级标题，
   不认正文顺带提到）与回执命令
   `python {{WORKSPACE}}/tools/receipt_payload.py --ticket <单号>`。

失败一律非零退出，输出写清做到哪一步（例如「已核对工单，未绑定」）。除 `bind_session`
本身外不做任何库写入，不改 `task_center` 的既有语义或状态机。

退出码：0 四步完成；非零 参数、库、状态、冲突、绑定或工作树失败（原因写 stderr）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import dispatch_payload  # noqa: E402
import context_pack  # noqa: E402
import orchestration  # noqa: E402
from dispatch_payload import DISPATCHABLE_STATES, PayloadError  # noqa: E402
from notice_payload import default_ticket_db, read_only  # noqa: E402

RECEIPT_COMMAND = "{{WORKSPACE}}/tools/receipt_payload.py"


class StartError(RuntimeError):
    """启动失败：带一句可读原因与失败时已经做到哪一步。"""

    def __init__(self, code, message, progress):
        super().__init__(message)
        self.code = code
        self.message = message
        self.progress = progress


def _read_ticket(db_path, ticket_id, progress):
    """只读取工单、当前尝试与项目根；任何缺失都带进度报错。"""
    try:
        conn, how = read_only(db_path)
    except Exception as exc:
        raise StartError("DB_ERROR", f"中心库读不了：{exc}", progress) from exc
    try:
        row = conn.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
        if row is None:
            raise StartError("NOT_FOUND", f"工单不存在：{ticket_id}", progress)
        ticket = dict(row)
        project = conn.execute(
            "SELECT root FROM projects WHERE id=?", (ticket["project_id"],)
        ).fetchone()
        if project is None or not (project["root"] or "").strip():
            raise StartError(
                "NOT_FOUND",
                f"项目 {ticket['project_id']} 在库里没有登记根目录，无法定位工作树",
                progress,
            )
        attempts = [
            dict(item)
            for item in conn.execute(
                "SELECT * FROM attempts WHERE ticket_id=? ORDER BY rowid", (ticket_id,)
            )
        ]
        return ticket, attempts, project["root"], how
    except StartError:
        raise
    except Exception as exc:
        raise StartError("DB_ERROR", f"读取工单 {ticket_id} 失败：{exc}", progress) from exc
    finally:
        conn.close()


def _current_attempt(ticket, attempts, progress):
    current = ticket.get("current_attempt")
    if not current:
        raise StartError("INVALID_STATE", "工单没有当前尝试（current_attempt 为空）", progress)
    for attempt in attempts:
        if attempt["id"] == current:
            return attempt
    raise StartError(
        "INVALID_STATE", f"当前尝试 {current} 在 attempts 里找不到", progress
    )


def _criteria_of(ticket, progress):
    raw = ticket.get("criteria")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise StartError(
                "INVALID_INPUT", f"工单 criteria 不是合法 JSON（{exc}）", progress
            ) from exc
    if not isinstance(raw, list):
        raise StartError("INVALID_INPUT", "工单 criteria 不是列表", progress)
    return raw


def _prd_refs_of(ticket, project_root, progress):
    """与 dispatch_payload / T1 / T2 同一口径解析 prd_refs 条目原文。

    空 prd_refs 不当作失败（有些单没有声明引用），只是打印「无」；非空时复用
    `dispatch_payload.extract_prd_refs`，只认表格定义行或 2–4 级标题。
    """
    raw = ticket.get("prd_refs")
    refs = []
    if isinstance(raw, str):
        text = raw.strip()
        if text:
            try:
                refs = json.loads(text)
            except json.JSONDecodeError as exc:
                raise StartError(
                    "PRD_REF_NOT_FOUND", f"prd_refs 不是合法 JSON（{exc}）", progress
                ) from exc
    elif raw is not None:
        refs = raw
    if refs is None:
        refs = []
    if not isinstance(refs, list):
        raise StartError("PRD_REF_NOT_FOUND", "prd_refs 不是列表", progress)
    if not refs:
        return None, None, []
    try:
        prd_path, version_line, entries = dispatch_payload.extract_prd_refs(
            ticket, project_root
        )
    except PayloadError as exc:
        raise StartError("PRD_REF_NOT_FOUND", str(exc), progress) from exc
    return prd_path, version_line, entries


def _git(root, args):
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise StartError("GIT_ERROR", f"git 执行失败：{exc}", "") from exc


def _path_key(path):
    return os.path.normcase(str(Path(path).resolve()))


def _worktree_entries(root):
    """`git worktree list --porcelain` -> {规范化路径: 分支短名或 None}。"""
    run = _git(root, ["worktree", "list", "--porcelain"])
    if run.returncode != 0:
        raise StartError(
            "GIT_ERROR",
            f"git worktree list 失败：{(run.stderr or run.stdout).strip()}",
            "",
        )
    entries = {}
    current = None
    for line in run.stdout.splitlines():
        if line.startswith("worktree "):
            current = _path_key(line[len("worktree "):].strip())
            entries[current] = None
        elif line.startswith("branch ") and current is not None:
            branch = line[len("branch "):].strip()
            entries[current] = branch[len("refs/heads/"):] if branch.startswith("refs/heads/") else branch
    return entries


def _preflight_worktree(project_root, ticket_id, progress):
    """只读检查工作树现状；在 bind 之前做完，实现「先检查、后写入」。

    返回 `{"mode": "non_git" | "reuse" | "create", ...}`；冲突直接抛 StartError。
    """
    root = Path(project_root)
    if dispatch_payload.repo_kind_of(root) != "git":
        return {"mode": "non_git", "root": str(root)}
    branch = f"ticket/{ticket_id}"
    rel = f".worktrees/{ticket_id}"
    target = root / ".worktrees" / ticket_id
    worktrees = _worktree_entries(root)
    key = _path_key(target)
    entries_branch = worktrees.get(key)
    branch_exists = _git(root, ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"]).returncode == 0
    path_exists = target.exists()

    if path_exists:
        if key in worktrees and entries_branch == branch:
            return {
                "mode": "reuse",
                "root": str(root),
                "branch": branch,
                "rel": rel,
                "path": str(target),
            }
        existing = "未登记为工作树" if key not in worktrees else f"工作树在分支 {entries_branch or '（detached）'} 上"
        raise StartError(
            "WORKTREE_CONFLICT",
            f"工作树冲突：{target} 已存在，但不是分支 {branch} 的工作树（{existing}）；"
            "不强建、不覆盖，先人工处理",
            progress,
        )
    if branch_exists:
        raise StartError(
            "WORKTREE_CONFLICT",
            f"工作树冲突：分支 {branch} 已存在，但没有对应工作树 {target}；"
            "不强建、不覆盖，先人工处理",
            progress,
        )
    if _git(root, ["show-ref", "--verify", "--quiet", "refs/heads/master"]).returncode != 0:
        raise StartError(
            "WORKTREE_CONFLICT",
            "工作树前置检查失败：仓库里没有 master 分支，无法基于 master 新建工作树",
            progress,
        )
    return {
        "mode": "create",
        "root": str(root),
        "branch": branch,
        "rel": rel,
        "path": str(target),
    }


def _create_worktree(plan, progress):
    root = plan["root"]
    run = _git(
        root,
        ["worktree", "add", plan["rel"], "-b", plan["branch"], "master"],
    )
    if run.returncode != 0:
        detail = (run.stderr or run.stdout or "").strip()
        raise StartError(
            "WORKTREE_FAILED",
            f"git worktree add 失败：{detail}",
            progress,
        )


def _bind(db_path, ticket, attempt, project_root, session_id, progress):
    from task_center import Center

    request_id = f"start-ticket-{ticket['id']}-bind-1"
    result = Center(db_path).execute(
        "bind_session",
        {
            "project_id": ticket["project_id"],
            "ticket_id": ticket["id"],
            "attempt_id": attempt["id"],
            "session_id": session_id,
            "project_root": project_root,
        },
        request_id,
    )
    if not result.get("ok"):
        error = result.get("error") or {}
        code = error.get("code", "BIND_FAILED")
        message = error.get("message", "bind_session 被拒")
        raise StartError(code, f"bind_session 失败（{code}）：{message}", progress)
    return result.get("result") or {}


def run(db_path, ticket_id, session_id, emit, brief_path=None,
        context_pack_file=None, mini_pack=False, no_history=False,
        no_history_reason=None, cross_machine=False, context_pack_url=None,
        context_pack_summary=None, orchestration_file=None, task_id=None,
        single_task_declaration=None, orchestration_url=None,
        orchestration_summary=None):
    """执行四步；每一步完成时用 emit 打印一行，失败抛 StartError。"""
    progress = "尚未开始"
    emit(f"[start_ticket] 工单 {ticket_id}，session_id={session_id}")

    # ① 只读核对：工单、当前尝试、状态、会话冲突，以及绑定前能做的全部前置检查。
    ticket, attempts, project_root, how = _read_ticket(db_path, ticket_id, progress)
    emit(f"读取方式：{how}")
    attempt = _current_attempt(ticket, attempts, progress)
    if ticket["state"] not in DISPATCHABLE_STATES:
        raise StartError(
            "INVALID_STATE",
            f"工单 {ticket_id} 当前状态是 {ticket['state']}，不在 "
            f"{'/'.join(DISPATCHABLE_STATES)} 之内；未改库",
            "已核对工单，未绑定",
        )
    if attempt["state"] not in DISPATCHABLE_STATES:
        raise StartError(
            "INVALID_STATE",
            f"当前尝试 {attempt['id']} 状态是 {attempt['state']}，不在 "
            f"{'/'.join(DISPATCHABLE_STATES)} 之内；未改库",
            "已核对工单，未绑定",
        )
    bound = attempt.get("session_id")
    if bound and bound != session_id:
        raise StartError(
            "SESSION_CONFLICT",
            f"当前尝试已绑定到另一个会话 {bound}，不能改绑到 {session_id}；未改库",
            "已核对工单，未绑定",
        )
    if not bound and ticket["state"] != "dispatching":
        raise StartError(
            "INVALID_STATE",
            f"当前尝试未绑定会话，但工单状态是 {ticket['state']}（bind_session 只接受 dispatching）；未改库",
            "已核对工单，未绑定",
        )
    criteria = _criteria_of(ticket, "已核对工单，未绑定")
    prd_path, version_line, prd_entries = _prd_refs_of(
        ticket, project_root, "已核对工单，未绑定"
    )
    try:
        brief = dispatch_payload.load_brief(brief_path)
    except PayloadError as exc:
        raise StartError("BRIEF_INVALID", str(exc), "已核对工单，未绑定") from exc
    try:
        pack_info = context_pack.validate_options(
            context_pack=context_pack_file,
            mini_pack=mini_pack,
            no_history=no_history,
            no_history_reason=no_history_reason,
            cross_machine=cross_machine,
            context_pack_url=context_pack_url,
            context_pack_summary=context_pack_summary,
            require=False,
        )
    except context_pack.ContextPackError as exc:
        raise StartError("CONTEXT_PACK_INVALID", f"CONTEXT_PACK_INVALID：{exc}", "已核对工单，未绑定") from exc
    try:
        orch_info = orchestration.validate_options(
            orchestration_file=orchestration_file,
            task_id=task_id,
            single_task_declaration=single_task_declaration,
            cross_machine=cross_machine,
            orchestration_url=orchestration_url,
            orchestration_summary=orchestration_summary,
            require=False,
        )
    except orchestration.OrchestrationError as exc:
        raise StartError("ORCHESTRATION_INVALID", f"ORCHESTRATION_INVALID：{exc}", "已核对工单，未绑定") from exc
    worktree = _preflight_worktree(project_root, ticket_id, "已核对工单，未绑定")
    emit(
        f"① 已核对工单：{ticket_id}（工单状态={ticket['state']}，当前尝试 {attempt['id']} "
        f"状态={attempt['state']}，已绑定={'是' if bound else '否'}）"
    )

    # ② 绑定：未绑定就 bind_session；同一会话已绑则幂等跳过。
    if bound == session_id:
        emit(f"② 绑定会话：当前尝试已绑定到同一个 session {session_id}（幂等跳过 bind_session，不重复写入）")
        progress = "已核对工单，已绑定同一会话（幂等），未建工作树"
    else:
        progress = "已核对工单，未绑定"
        _bind(db_path, ticket, attempt, project_root, session_id, progress)
        emit(f"② 绑定会话：bind_session 成功，当前尝试已绑定到 {session_id}（工单进入 running）")
        progress = f"已绑定会话 {session_id}，未建工作树"

    # ③ 工作树：按预检结论创建、复用或 non_git 跳过。
    if worktree["mode"] == "non_git":
        emit(
            f"③ 工作树：non_git（项目根 {Path(project_root).as_posix()} 不是 git 仓库，"
            f"跳过创建 .worktrees/{ticket_id}）"
        )
        progress = f"已绑定会话 {session_id}（non_git，跳过工作树）"
    elif worktree["mode"] == "reuse":
        emit(
            f"③ 工作树：复用已有工作树 .worktrees/{ticket_id}（分支 {worktree['branch']}）"
        )
        progress = f"已绑定会话 {session_id}，已复用工作树"
    else:
        _create_worktree(worktree, progress)
        emit(
            f"③ 工作树：已创建 .worktrees/{ticket_id} 与分支 {worktree['branch']}（基于 master）"
        )
        progress = f"已绑定会话 {session_id}，已创建工作树"

    # ④ 打印 criteria、prd_refs 条目原文与回执命令。
    emit(f"④ criteria（criteria_version={ticket.get('criteria_version')}）：")
    for item in criteria:
        if isinstance(item, dict):
            emit(f"- [{item.get('id', '')}] {item.get('text', '')}")
        else:
            emit(f"- {item}")
    if prd_entries:
        emit(f"prd_refs（{prd_path}，版本行：{version_line or '（未匹配到版本行）'}）：")
        for ref, body in prd_entries:
            emit(f"引用 {ref}：")
            emit(body)
    else:
        emit("prd_refs：（无）")
    if brief is not None:
        emit(f"方案简报：{brief['display_path']}")
        for name in ("用户原话与真实目标", "执行包与顺序"):
            block = brief["sections"][name]
            emit(block["heading"])
            emit(block["body"])
    if pack_info is None:
        emit(
            "⑤ 上下文包：本次未传 --context-pack / --no-history；若本单属于改版 / 重做 / 续做 / "
            "换方向 / 引用既往尝试或跨会话接续，先读派单消息里的上下文包并在 outline 里复述旧坑与正例；"
            "纯新任务应在派单时显式声明本单全新、无历史。"
        )
    elif pack_info["mode"] == "no_history":
        emit("⑤ 上下文包：本单全新、无历史")
        emit(f"无历史声明理由：{pack_info['no_history_reason']}")
        emit("开工复述要求：确认本单无历史可引用，并在 outline 里写清为什么不需要旧上下文与自己的方法取舍。")
    else:
        emit(f"⑤ 上下文包：{pack_info['label']}（{pack_info['path']}）")
        if pack_info.get("url"):
            emit(f"上下文包可读地址：{pack_info['url']}")
        if pack_info.get("summary"):
            emit(f"上下文包关键摘要：{' '.join(str(pack_info['summary']).split())}")
        if pack_info.get("cross_machine"):
            emit(context_pack.CROSS_MACHINE_NOTE)
        emit(context_pack.RESTATE_REQUIREMENT)
        for key in sorted(pack_info["sections"]):
            emit(f"[上下文包:{key}]")
    if orch_info is None:
        emit(
            "⑥ 编排表：本次未传 --orchestration / --single-task-declaration；若本单属于多任务或并行派发，"
            "先读派单消息里的编排表信息（本任务结果包 / 并行组 / 写域冲突范围 / 依赖 / 回执 / 验收）"
            "并在 outline 里对照；单任务简单派发可写一句单任务串行声明。"
        )
    elif orch_info["mode"] == "single":
        emit("⑥ 编排表：单任务串行声明")
        emit(f"单任务串行声明：{orch_info['declaration']}")
        emit("开工提示：按单任务串行执行；若实际发现有多条任务或并行需求，先回主持补写编排表。")
    else:
        task = orch_info["task"]
        emit(f"⑥ 编排表：{orch_info['path']}（本任务 {task['task_id']}）")
        emit(f"结果包与目标：{task['package']}")
        emit(f"并行组：{task['group']}；写域/冲突范围：{task['scope']}")
        emit(f"依赖：{task['deps']}；状态：{task['status']}")
        emit(f"执行设备与会话：{task['resource']}")
        emit(f"回执收件人：{task['receipt']}")
        emit(f"验收标准：{task['accept']}")
        emit(f"停止 / 失败条件：{task['stop']}")
        emit("开工提示：按本任务写域 / 依赖 / 回执与验收执行，不越界写并行组其他任务的冲突范围；依赖未完成不得开工。")
    owner = (ticket.get("owner_session_id") or "").strip()
    if not owner:
        owner = (attempt.get("coordinator_session_id") or "").strip() or "（工单未记录 owner）"
    emit(
        f"回问提示：遇到实质歧义先读 brief/PRD/代码仍不能定，用 send_to_session 给 owner 母会话 "
        f"{owner} 发消息回问（写清工单号、问题、2–4 个选项与后果、已查事实/文件行、建议默认与影响），"
        f"然后结束本轮；工单保持 running。`ask_ticket` 仅可选记录，"
        f"只在需要置 blocked 且 owner 能 `answer_ticket` 时用。"
    )
    emit(f"回执命令：python {RECEIPT_COMMAND} --ticket {ticket_id}")
    emit("完成：四步均已执行。")
    return 0


def main(argv=None):
    try:  # Windows 控制台默认 GBK，中文说明重定向就变乱码
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    parser = argparse.ArgumentParser(
        description="一条命令启动工单：核对 → 绑定 → 建工作树 → 打印判据与回执命令。"
    )
    parser.add_argument("--ticket", required=True, help="工单号，例如 AW-196")
    parser.add_argument("--session-id", required=True, help="执行会话自取的 session id")
    parser.add_argument(
        "--db", default=None, help="中心库路径（默认主检出那份；在 .worktrees/<单号>/ 里跑也能找到）"
    )
    parser.add_argument(
        "--brief", default=None,
        help="方案简报文件；校验合格后打印简报路径与 §1/§5 原文",
    )
    context_pack.add_arguments(parser)
    orchestration.add_arguments(parser)
    args = parser.parse_args(argv)

    if not args.session_id.strip():
        print("错误：--session-id 不能为空", file=sys.stderr)
        return 2

    db_path = Path(args.db) if args.db else default_ticket_db()
    try:
        return run(
            db_path, args.ticket, args.session_id.strip(), print, args.brief,
            context_pack_file=args.context_pack,
            mini_pack=args.mini_pack,
            no_history=args.no_history,
            no_history_reason=args.no_history_reason,
            cross_machine=args.cross_machine,
            context_pack_url=args.context_pack_url,
            context_pack_summary=args.context_pack_summary,
            orchestration_file=args.orchestration,
            task_id=args.task,
            single_task_declaration=args.single_task_declaration,
            orchestration_url=args.orchestration_url,
            orchestration_summary=args.orchestration_summary,
        )
    except StartError as exc:
        print(f"进度：{exc.progress}")
        print(f"错误：{exc.message}", file=sys.stderr)
        return 1
    except Exception as exc:  # 兜底：不留 Traceback 给执行会话
        print("进度：未完成（遇到未预期错误）")
        print(f"错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
