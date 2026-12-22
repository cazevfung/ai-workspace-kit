#!/usr/bin/env python
"""主持非工单直接派发包：校验现场段 / 上下文包 / 编排表与跨机交付，输出完整消息（PRD-001 §23 / AW-240）。

主持智能（协调会话，含视频、PSD、图形等所有主持）在不创建工单、直接用
`send_to_session` 派发任务时，没有 `dispatch_payload.py` 的骨架段可依托，过去只剩
一条裸消息。这个入口把既有规则接到非工单直发路径上：

- **现场段（必填）**：`--context <文件>` 按 `dispatch_payload.py` 同一口径校验四节
  Why / How / What / 最容易做歪的地方，Why 不得是纯指针；四节缺一、正文为空、
  Why 纯指针都拒绝。
- **上下文包（必填）**：复用 `context_pack.validate_options(require=True)`，必须给
  结构合格的完整 / 迷你上下文包，或显式 `--no-history --no-history-reason "理由"`；
  既无上下文包又无无历史声明、结构不合格（缺节、空节、裸占位、缺反例与坑、参考
  会话索引没写「看什么、别学什么」）同样拒绝。
- **任务编排（必填）**：复用 `orchestration.validate_options(require=True)`，必须给
  `--orchestration <编排表文件> --task <任务编号>` 或 `--single-task-declaration "单任务
  串行声明：…"`；缺编排表又无单任务声明、缺列 / 缺字段 / 空字段 / 裸占位 / 写域重叠 /
  同组依赖等一律拒绝并点名。
- **跨机可读交付**：`--cross-machine` 时只给本机 `.data` 路径不算交付，必须同时给
  `--context-pack-url <共享 / HTTP 可读地址>` 或 `--context-pack-summary <关键摘要>`。
- **交付核验与等待超时兜底（必填，PRD-001 v0.28 §25）**：`--delivery-verification <文件>` 须包含七字段：
  交付落点、核验方式、核验失败处理、超时时间、超时后主动检查、升级动作、长等待或夜间检查；
  缺失 / 空字段 / 裸占位 / 只写「无」或空泛套话、交付落点不是绝对路径或 HTTP / 共享地址、
  超时时间没有具体数值与单位都拒绝并点名。合规时自动注入该块与交付核验命令提示 / 等待超时要求。

校验全部通过才输出完整消息：写盘到 `.data/untracked/dispatch-packs/<slug>/dispatch.md`
（可用 `--out` 指向其他文件或目录）并把同一条消息打印到 stdout，同时在同目录写结构化
运行时台账 `dispatch.json`（派发对象、时间、超时、交付落点与核验断言，供
`check_dispatch_packs.py` 与 `idle_watch.py` 只读核对）。**任一条件不满足时
非零退出、stdout 零字节、stderr 点名原因、不落盘（`dispatch.md` 与 `dispatch.json`
都不写）**——半条消息被贴出去比没有更贵。

工具不写中心库、不创建工单、不自动调用 `send_to_session`，只做本地结构校验与消息
组装；校验只判结构与可机械检查的冲突，不判语义质量。

    python {{WORKSPACE}}/tools/host_dispatch_payload.py --slug 年会温暖版返工 \\
        --context .data/untracked/dispatch-packs/年会温暖版返工/context.md \\
        --context-pack .data/untracked/dispatch-packs/年会温暖版返工/context-pack.md \\
        --single-task-declaration "单任务串行声明：本单只有一条返工任务（年会温暖版 v6），无并行依赖，无并行组；该任务串行执行。"

退出码：0 输出完整消息并落盘；2 参数 / 结构校验不通过（原因写 stderr，stdout 为空）。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import context_pack
import delivery_verification
import dispatch_ledger
import dispatch_payload
import orchestration
from dispatch_payload import PayloadError

ROOT = Path(__file__).resolve().parent.parent

PACKS_SUBDIR = Path(".data") / "untracked" / "dispatch-packs"
# slug 用于拼目录：不允许路径分隔符、首字符不是点、不含冒号等危险字符；中文可作短名。
SLUG_RE = re.compile(r"^[^\s./\\:<>|?*\"][^\s/\\:<>|?*\"\n\r]*$")


class HostDispatchError(ValueError):
    """派发包缺失或结构不合格；main 捕获后非零退出、stdout 保持零字节。"""


def default_data_dir():
    """默认仓库 `.data`：始终落到主检出的那一份，工作树里跑也不会写进 `.worktrees/`。

    全仓只有一份 `.data`：主检出与 `.worktrees/<单号>/` 的 git 公共目录同为
    主检出 `.git`，按 `rev-parse --git-common-dir` 找主检出根；拿不到（非 git）
    才回退本树 `.data`。
    """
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
            return common.parent / ".data"
    except (OSError, subprocess.SubprocessError):
        pass
    return ROOT / ".data"


def validate_slug(slug):
    value = (slug or "").strip()
    if not value:
        raise HostDispatchError(
            "缺 --slug：派发包落点按 .data/untracked/dispatch-packs/<slug>/dispatch.md 组织，"
            "请给一个短名（不含空格与路径分隔符）"
        )
    if not SLUG_RE.match(value) or value in (".", "..") or ".." in value:
        raise HostDispatchError(
            f"--slug {slug!r} 非法：只能是短名（不含空格、路径分隔符或 ..），会拼进派发包落点目录"
        )
    return value


def resolve_output_path(slug, out=None, data_dir=None):
    """派发包落盘路径：默认 `<data>/untracked/dispatch-packs/<slug>/dispatch.md`。

    `--out` 指向 `.md` 文件时按文件写；否则按目录处理并写其下的 `dispatch.md`。
    """
    if out:
        target = Path(out)
        if target.suffix.lower() == ".md":
            return target
        return target / "dispatch.md"
    base = Path(data_dir) if data_dir else default_data_dir()
    return base / "untracked" / "dispatch-packs" / slug / "dispatch.md"


def load_context(context_path):
    if not context_path:
        raise HostDispatchError(
            "缺 --context：现场段（Why / How / What / 最容易做歪的地方）必须由派单人写成"
            "文件传进来；缺了它就不许派发，一条消息都不打印"
        )
    path = Path(context_path)
    if not path.is_file():
        raise HostDispatchError(
            f"--context 文件不存在：{context_path}。现场段必须由派单人写成文件传进来："
            "缺了它就不许派发，一条消息都不打印"
        )
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise HostDispatchError(f"--context 文件读不出来：{context_path}（{exc}）") from exc
    try:
        sections = dispatch_payload.check_context(raw)
    except PayloadError as exc:
        raise HostDispatchError(str(exc)) from exc
    return raw, sections


def validate_pack(context_pack_file=None, mini_pack=False, no_history=False,
                  no_history_reason=None, cross_machine=False,
                  context_pack_url=None, context_pack_summary=None):
    try:
        info = context_pack.validate_options(
            context_pack=context_pack_file,
            mini_pack=mini_pack,
            no_history=no_history,
            no_history_reason=no_history_reason,
            cross_machine=cross_machine,
            context_pack_url=context_pack_url,
            context_pack_summary=context_pack_summary,
            require=True,
        )
    except context_pack.ContextPackError as exc:
        raise HostDispatchError(str(exc)) from exc
    # 无历史声明时 context_pack.validate_options 会提前返回，这里统一再判一次跨机可读交付：
    # 跨机派发必须有可读地址或关键摘要，只给本机路径不算交付。
    url = (context_pack_url or "").strip()
    summary = (context_pack_summary or "").strip()
    if cross_machine and not (url or summary):
        raise HostDispatchError(
            "跨机派发只给本机路径不算合格可读交付（远端读不到本机 .data 路径）："
            "请加 --context-pack-url <共享 / HTTP 可读地址> 或 --context-pack-summary <关键摘要>"
        )
    if info["mode"] == "no_history":
        # validate_options 的无历史分支提前返回，不记录地址 / 摘要；跨机时把给出的值补回消息。
        info["url"] = url or None
        info["summary"] = summary or None
    return info


def validate_orchestration(orchestration_file=None, task_id=None,
                           single_task_declaration=None, cross_machine=False,
                           orchestration_url=None, orchestration_summary=None):
    try:
        return orchestration.validate_options(
            orchestration_file=orchestration_file,
            task_id=task_id,
            single_task_declaration=single_task_declaration,
            cross_machine=cross_machine,
            orchestration_url=orchestration_url,
            orchestration_summary=orchestration_summary,
            require=True,
        )
    except orchestration.OrchestrationError as exc:
        raise HostDispatchError(str(exc)) from exc


def render_injection(pack_info, orch_info):
    """上下文包与任务编排自动注入段（复用现有 render_injection 口径）。

    `context_pack.render_injection` 末尾会带一句给工单链路的
    `start_ticket.py` 开工命令提示；非工单直发没有工单可开，这里去掉那一行，
    其余指针 / 可读地址 / 摘要 / 复述要求 / 跨机说明原样保留。
    """
    lines = []
    for line in context_pack.render_injection(pack_info):
        if line.startswith("开工命令提示："):
            continue
        lines.append(line)
    lines.extend(orchestration.render_injection(orch_info))
    return lines


def build(slug, context_path, context_pack_file=None, mini_pack=False,
          no_history=False, no_history_reason=None, cross_machine=False,
          context_pack_url=None, context_pack_summary=None,
          orchestration_file=None, task_id=None, single_task_declaration=None,
          orchestration_url=None, orchestration_summary=None,
          delivery_verification_file=None,
          out=None, data_dir=None, write=True,
          target_session_id=None, target_note=None, session_id=None,
          now_ms=None):
    """校验全部材料并组装完整消息；任一处不满足抛 HostDispatchError，不产出半条。"""
    slug_value = validate_slug(slug)
    raw, sections = load_context(context_path)
    pack_info = validate_pack(
        context_pack_file=context_pack_file,
        mini_pack=mini_pack,
        no_history=no_history,
        no_history_reason=no_history_reason,
        cross_machine=cross_machine,
        context_pack_url=context_pack_url,
        context_pack_summary=context_pack_summary,
    )
    orch_info = validate_orchestration(
        orchestration_file=orchestration_file,
        task_id=task_id,
        single_task_declaration=single_task_declaration,
        cross_machine=cross_machine,
        orchestration_url=orchestration_url,
        orchestration_summary=orchestration_summary,
    )
    try:
        delivery_info = delivery_verification.validate_options(
            delivery_verification_file=delivery_verification_file, require=True
        )
    except delivery_verification.DeliveryVerificationError as exc:
        raise HostDispatchError(str(exc)) from exc
    output = resolve_output_path(slug_value, out=out, data_dir=data_dir)
    shown_path = str(output).replace("\\", "/")
    lines = [
        f"主持直发派发包：{slug_value}",
        f"派发包落点：{shown_path}",
        "--- 现场段（派单人写的，不是机器生成的） ---",
        raw.rstrip("\n"),
    ]
    lines.extend(render_injection(pack_info, orch_info))
    lines.extend(delivery_verification.render_injection(delivery_info))
    message = "\n".join(lines).rstrip("\n") + "\n"
    ledger = dispatch_ledger.build_record(
        slug_value,
        delivery_info["fields"],
        message,
        now_ms=now_ms,
        target_session_id=target_session_id,
        target_note=target_note,
        session_id=session_id,
    )
    ledger_path = dispatch_ledger.ledger_path_for(output)
    if write:
        try:
            output.parent.mkdir(parents=True, exist_ok=True)
            dispatch_ledger.write_record(ledger_path, ledger)
            output.write_text(message, encoding="utf-8", newline="\n")
        except OSError as exc:
            raise HostDispatchError(
                f"派发包写盘失败：{output}（{type(exc).__name__}: {exc}）"
            ) from exc
    return {
        "slug": slug_value,
        "output_path": str(output),
        "ledger_path": str(ledger_path),
        "runtime_ledger": ledger,
        "context_path": str(context_path),
        "sections": sections,
        "context_pack": {
            "mode": pack_info["mode"],
            "label": pack_info["label"],
            "path": pack_info["path"],
            "url": pack_info["url"],
            "summary": pack_info["summary"],
            "no_history_reason": pack_info["no_history_reason"],
            "cross_machine": pack_info["cross_machine"],
            "mini": pack_info["mini"],
        },
        "orchestration": {
            "mode": orch_info["mode"],
            "label": orch_info["label"],
            "path": orch_info["path"],
            "task": orch_info["task"],
            "declaration": orch_info["declaration"],
            "url": orch_info["url"],
            "summary": orch_info["summary"],
        },
        "delivery_verification": {
            "path": delivery_info["path"],
            "fields": delivery_info["fields"],
        },
        "message": message,
    }


def main(argv=None):
    try:  # Windows 控制台默认 GBK，中文说明重定向就变乱码
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    parser = argparse.ArgumentParser(
        description="主持非工单直接派发前校验现场段 / 上下文包 / 编排表，合格时输出完整派发包消息。")
    parser.add_argument("--slug", default=None,
                        help="派发包短名，落点 .data/untracked/dispatch-packs/<slug>/dispatch.md")
    parser.add_argument("--context", default=None,
                        help="现场段文件（Why / How / What / 最容易做歪的地方 各一节）")
    parser.add_argument("--out", default=None,
                        help="可选输出位置：.md 文件或目录（默认 .data/untracked/dispatch-packs/<slug>/dispatch.md）")
    context_pack.add_arguments(parser)
    orchestration.add_arguments(parser)
    delivery_verification.add_arguments(parser)
    parser.add_argument("--target-session-id", default=None,
                        help="可选：本次 send_to_session 的派发对象会话 id，记入运行时台账便于值守核对")
    parser.add_argument("--target-note", default=None,
                        help="可选：派发对象的一句话说明，记入运行时台账")
    parser.add_argument("--session-id", default=None,
                        help="可选：发起本次派发的会话 id，记入运行时台账")
    parser.add_argument("--json", action="store_true", help="输出一段 JSON，给机器读")
    args = parser.parse_args(argv)

    try:
        payload = build(
            args.slug, args.context,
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
            delivery_verification_file=args.delivery_verification,
            out=args.out,
            write=True,
            target_session_id=args.target_session_id,
            target_note=args.target_note,
            session_id=args.session_id,
        )
    except HostDispatchError as exc:
        # 只写 stderr：stdout 空着，才不会有人把半条消息贴出去。
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(payload["message"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
