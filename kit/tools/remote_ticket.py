#!/usr/bin/env python
"""跨机工单登记与按设备查询（PRD-019 v0.1 R2 / AW-229）。

两个子命令：

    python tools/remote_ticket.py bind --ticket AW-xxx --session-id <deviceId>::<sessionId>
    python tools/remote_ticket.py bind --ticket AW-xxx --session-id <sessionId> --device <deviceId>
    python tools/remote_ticket.py list --device <deviceId>

为什么要有这个脚本：

- `bind` 是协调会话登记「这张单绑定到哪台电脑上的哪条远端会话」的入口：它读当前
  attempt 与项目登记根，调 `bind_session`（仍拒 `SELF_DISPATCH`），把裸 session_id
  写进 `attempts.session_id`、把 `deviceId` 写进 `attempts.executor_device`。
  远端电脑不访问中心库，所以这一步由本机协调方做。
- `list` 按 `deviceId` 只读列出跨机工单（在途与历史都列），每项带工单号、项目、
  状态、设备、远端会话与带 `?device=` 的链接；没有记执行设备的本地普通单不会混入。

`--session-id` 可以传 `list_sessions(device=...)` 返回的 `<deviceId>::<sessionId>`，
脚本把前缀拆出来当设备；也可以分两个参数传裸 session id 与 `--device`。两处都给了
但互相不一致时报 `INVALID_INPUT`，不猜。

退出码：0 成功；1 中心库拒绝（`ok: false`，原因在 JSON 里）；2 参数、库或数据不可读。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from notice_payload import default_ticket_db, read_only  # noqa: E402
from task_center import Center  # noqa: E402
from task_center.core import ACTIVE_TICKET_STATES  # noqa: E402
from task_center.sessions_context import session_url  # noqa: E402


class CliError(RuntimeError):
    """读不了库或参数不满足：退出码 2，不写任何行。"""


def _db_path(value):
    return Path(value).absolute() if value else default_ticket_db()


def _read_ticket(db, ticket_id):
    try:
        conn, _ = read_only(db)
    except Exception as exc:
        raise CliError(f"中心库读不了：{exc}") from exc
    try:
        row = conn.execute(
            "SELECT t.id, t.project_id, t.state, t.current_attempt, p.root"
            " FROM tickets t LEFT JOIN projects p ON p.id=t.project_id WHERE t.id=?",
            (ticket_id,)).fetchone()
        if row is None:
            raise CliError(f"工单不存在：{ticket_id}（库：{db}）")
        return dict(row)
    except CliError:
        raise
    except Exception as exc:
        raise CliError(f"读取工单 {ticket_id} 失败：{exc}") from exc
    finally:
        conn.close()


def cmd_bind(args):
    db = _db_path(args.db)
    ticket = _read_ticket(db, args.ticket)
    if not ticket.get("current_attempt"):
        raise CliError(f"{args.ticket} 没有当前尝试（state={ticket.get('state')}），先 claim_ticket")
    payload = {
        "project_id": ticket["project_id"],
        "ticket_id": ticket["id"],
        "attempt_id": ticket["current_attempt"],
        "session_id": args.session_id,
        "project_root": args.project_root or ticket["root"],
    }
    if args.device:
        payload["device"] = args.device
    request_id = args.request_id or f"remote-ticket-{ticket['id']}-bind-{uuid4().hex}"
    response = Center(db).execute("bind_session", payload, request_id)
    print(json.dumps(response, ensure_ascii=False, allow_nan=False))
    return 0 if response.get("ok") else 1


def list_remote_tickets(db, device):
    """只读查某台设备的跨机工单：同一张单只回一条（当前尝试优先，否则最近一次匹配）。"""
    try:
        conn, how = read_only(db)
    except Exception as exc:
        raise CliError(f"中心库读不了：{exc}") from exc
    try:
        rows = conn.execute(
            "SELECT t.id AS ticket_id, t.project_id, t.state, t.created_at,"
            " a.id AS attempt_id, a.session_id, a.executor_device,"
            " CASE WHEN t.current_attempt = a.id THEN 1 ELSE 0 END AS is_current, a.rowid AS attempt_row"
            " FROM tickets t JOIN attempts a ON a.ticket_id=t.id"
            " WHERE a.executor_device=? ORDER BY t.created_at, t.id, a.rowid",
            (device,)).fetchall()
    except Exception as exc:
        raise CliError(f"按设备查询失败（schema 是否已升到带 attempts.executor_device 的版本？）：{exc}") from exc
    finally:
        conn.close()
    chosen = {}
    order = []
    for row in rows:
        item = dict(row)
        ticket_id = item["ticket_id"]
        if ticket_id not in chosen:
            order.append(ticket_id)
            chosen[ticket_id] = item
        elif item["is_current"] or not chosen[ticket_id]["is_current"]:
            # 当前尝试优先；两者都不是当前尝试时取最后一条（最近一次匹配）。
            if item["is_current"] or not chosen[ticket_id]["is_current"]:
                chosen[ticket_id] = item
    items = []
    for ticket_id in order:
        item = chosen[ticket_id]
        items.append({
            "ticket_id": item["ticket_id"],
            "project_id": item["project_id"],
            "state": item["state"],
            "in_flight": item["state"] in ACTIVE_TICKET_STATES,
            "device": item["executor_device"],
            "session_id": item["session_id"],
            "session_url": session_url(item["session_id"], item["executor_device"]),
            "attempt_id": item["attempt_id"],
            "created_at": item["created_at"],
        })
    return {"ok": True, "device": device, "count": len(items), "items": items, "read_mode": how}


def cmd_list(args):
    db = _db_path(args.db)
    device = (args.device or "").strip()
    if not device or any(character.isspace() for character in device):
        raise CliError("--device 需要非空且不含空白的 deviceId")
    result = list_remote_tickets(db, device)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="remote_ticket.py",
        description="跨机工单：bind 登记执行设备与远端会话，list 按设备列出在途与历史工单。",
    )
    parser.add_argument("--db", help="中心库路径（缺省按工作区找 .data/task-center.sqlite3）")
    sub = parser.add_subparsers(dest="command", required=True, metavar="{bind,list}")

    bind = sub.add_parser("bind", help="把当前尝试绑定到远端会话（可带 deviceId）")
    bind.add_argument("--db", help=argparse.SUPPRESS, default=argparse.SUPPRESS)
    bind.add_argument("--ticket", required=True, help="工单号")
    bind.add_argument("--session-id", required=True,
                      help="远端会话 id：<deviceId>::<sessionId> 或裸 sessionId（裸 id 另给 --device）")
    bind.add_argument("--device", help="执行设备 deviceId（取 list_machines 的 deviceId）")
    bind.add_argument("--project-root", help="项目根；缺省取库内登记的 root")
    bind.add_argument("--request-id", help="幂等请求编号；缺省每次生成")
    bind.set_defaults(func=cmd_bind)

    listing = sub.add_parser("list", help="按 deviceId 只读列出跨机工单（在途与历史）")
    listing.add_argument("--db", help=argparse.SUPPRESS, default=argparse.SUPPRESS)
    listing.add_argument("--device", required=True, help="设备 deviceId")
    listing.set_defaults(func=cmd_list)
    return parser


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except CliError as exc:
        print(f"remote_ticket.py: {exc}", file=sys.stderr)
        return 2
    except (sqlite3.Error, OSError, ValueError) as exc:
        print(f"remote_ticket.py: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
