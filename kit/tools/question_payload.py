#!/usr/bin/env python
"""回问怎么发：按工单号生成发给 owner 母会话的 `send_to_session` 完整入参（只读，不改库）。

为什么要有这个脚本：子任务遇到实质歧义时，默认回问主通道是用 `send_to_session`
直接给 owner 母会话发消息（PRD-001 §18 / AC30）。自己拼参数容易漏掉
`target_session_id`（漏了宿主就新建任务），或漏写工单号、执行会话 id 与回问内容。
所以把它做成一条命令：从库里取 owner 与当前尝试绑定的执行会话，整份 args 打印出来，
复制即可。

    python tools/question_payload.py --ticket AW-111 --question "选 A 还是 B？选项与后果……"
    python tools/question_payload.py --ticket AW-111 --question-file .data/untracked/AW-111/q.md

收件人取这张单当前的 `tickets.owner_session_id`（现在负责收尾的会话，通常即派单的
母会话/协调会话）；它为空时才回退当前尝试的 `coordinator_session_id`。消息里写清
工单号、当前尝试绑定的执行会话 id、问题正文，以及「请母会话直接回复本执行会话 id
给出指引」的提示。只读连接的选路与 `notice_payload` 共用一份（`read_only`），
不写库、不建库。

问题为空、缺文件或读不了、工单不存在、缺 owner、缺执行会话 id 时非零退出，
**一个 args 都不打印**：打印出来的都会被复制走，半截或没有 target 的那份发出去
就会变成新建任务。原因只写 stderr。

退出码：0 打印可复制的 send_to_session args；2 参数、库或数据不满足（原因写 stderr）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from notice_payload import (
    PayloadError,
    default_ticket_db,
    pick_attempt,
    ticket_scope,
)


def owner_of(ticket, attempt):
    """回问收件人：当前 owner（tickets.owner_session_id），为空才回退 origin。"""
    owner = (ticket.get("owner_session_id") or "").strip()
    if owner:
        return owner
    coordinator = (attempt.get("coordinator_session_id") or "").strip()
    if coordinator:
        return coordinator
    raise PayloadError(
        f"工单 {ticket['id']} 的尝试 {attempt['id']} 既没有 owner 也没有 "
        "coordinator_session_id：回问没有确定的收件人，不猜一个字符串，也不省掉 "
        "target_session_id 把消息发成一个新任务"
    )


def executor_of(attempt):
    """当前尝试绑定的执行会话 id（提出问题的那条会话）。"""
    executor = (attempt.get("session_id") or "").strip()
    if not executor:
        raise PayloadError(
            f"当前尝试 {attempt['id']} 还没有绑定执行会话（session_id 为空）："
            "先等执行会话 bind_session，再生成回问参数"
        )
    return executor


def load_question(args):
    """从 --question 与/或 --question-file 读出问题正文；空问题报错。"""
    parts = []
    if args.question is not None and args.question.strip():
        parts.append(args.question.strip())
    if args.question_file:
        path = Path(args.question_file)
        if not path.is_file():
            raise PayloadError(f"--question-file 文件不存在或不可读：{args.question_file}")
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            raise PayloadError(
                f"--question-file 读不出来：{args.question_file}"
                f"（{type(exc).__name__}: {exc}）"
            ) from exc
        if not text.strip():
            raise PayloadError(f"--question-file 文件为空：{args.question_file}")
        parts.append(text.strip())
    if not parts:
        raise PayloadError(
            "问题为空：必须提供非空的 --question 或 --question-file，"
            "空回问不打印任何 args"
        )
    return "\n\n".join(parts)


def message_for(ticket, attempt, question):
    """回问正文：工单号、执行会话 id、问题正文、请母会话回复该执行会话的提示。"""
    executor = executor_of(attempt)
    return (
        f"【{ticket['id']} 回问】执行会话 {executor} 遇到需要 owner 母会话拍板的问题：\n"
        f"{question}\n"
        f"请母会话直接回复本执行会话（{executor}）给出指引；"
        "不用操作工单或数据库（工单保持 running）。"
        "若超出方案简报（brief）的成功判据/边界/§6 默认值范围，请先向用户确认并更新简报。"
    )


def render(ticket, attempt, question):
    """整份 send_to_session args：target_session_id 必须是 owner（或回退 origin）。"""
    return {
        "message": message_for(ticket, attempt, question),
        "target_session_id": owner_of(ticket, attempt),
    }


def main(argv=None):
    try:  # Windows 控制台默认 GBK，中文说明重定向就变乱码
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    parser = argparse.ArgumentParser(
        description="从中心库生成回问 owner 母会话的 send_to_session 入参（只读）。"
    )
    parser.add_argument("--ticket", required=True, help="工单号，例如 AW-111")
    parser.add_argument("--project", default=None, help="项目标签；默认按工单号反查")
    parser.add_argument("--db", default=None,
                        help="中心库路径（默认主检出那份；在 .worktrees/<单号>/ 里跑也能找到）")
    parser.add_argument("--question", default=None, help="回问正文（直接给出）")
    parser.add_argument("--question-file", default=None,
                        help="回问正文文件（UTF-8 读取；与 --question 至少一个非空）")
    args = parser.parse_args(argv)

    db_path = Path(args.db) if args.db else default_ticket_db()
    try:
        question = load_question(args)
        ticket, how = ticket_scope(db_path, args.ticket, args.project)
        attempt = pick_attempt(ticket, None)
        send = render(ticket, attempt, question)
    except PayloadError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    print(f"# {ticket['id']}：复制下面那段 JSON，别改 target_session_id")
    print(f"# 读取方式：{how}")
    print("--- send_to_session ---")
    print(json.dumps(send, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
